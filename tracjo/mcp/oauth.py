"""The OAuth 2.1 authorization server of the MCP endpoint.

It lets users connect applications without handling tokens: the application
sends them to ``/mcp/authorize``, where they log in and say what it may do,
then exchanges the code it gets for tokens. The tokens are only good for the
MCP endpoint of this site.

Applications are public clients, identified by their redirect URI and by
PKCE. They register by themselves (RFC 7591) or are identified by the URL of
a document describing them (OAuth Client ID Metadata Documents).
"""

import base64
import hashlib
import json
import re
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt

from tracjo.core.components import Component
from tracjo.core.config import BoolOption
from tracjo.core.exceptions import TracError
from tracjo.core.project import project
from tracjo.perm.api import PermissionCache
from tracjo.utils.translation import _
from tracjo.web.api import HTTPBadRequest, handled_by

from .api import SCOPES, scope_includes
from .clients import get_client, is_local, redirect_uri_matches, register_client
from .models import AuthorizationCode, Client, Grant
from .server import McpModule
from .tokens import (
    ACCESS_LIFETIME,
    issue_tokens,
    new_secret,
    purge_expired,
    refresh,
    revoke,
    secret_digest,
)

__all__ = [
    "AuthorizationServer",
    "authorize",
    "metadata_url",
    "register",
    "resource_metadata",
    "revoke_token",
    "server_metadata",
    "token",
]

CODE_LIFETIME = timedelta(minutes=5)

#: Registrations per minute from one address.
REGISTRATION_RATE = 20

_code_challenge_re = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_code_verifier_re = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z")


class AuthorizationServer(Component):
    """Lets users connect AI applications to the MCP endpoint from the
    application itself, with OAuth. Without it, applications need a personal
    token, which users create in their preferences."""

    dynamic_registration = BoolOption(
        "mcp",
        "dynamic_registration",
        "true",
        """Whether applications can register by themselves with the
        authorization server. Registering gives no access: users still have
        to authorize the application.""",
    )

    client_metadata_documents = BoolOption(
        "mcp",
        "client_metadata_documents",
        "true",
        """Whether applications can be identified by the URL of a document
        describing them, which the site retrieves when a user is asked to
        authorize the application. The site then needs to reach public web
        servers using HTTPS.""",
    )


# -- metadata


def issuer(request):
    """The identifier of the authorization server: the URL of the site."""
    return request.abs_href().rstrip("/")


def resource(request):
    """The identifier of what the tokens give access to."""
    return request.abs_href.mcp()


def metadata_url(request):
    return request.abs_href(".well-known", "oauth-protected-resource")


def _scope_string(scope):
    """Return a scope with those it includes, as OAuth messages give them."""
    return " ".join(SCOPES[: SCOPES.index(scope) + 1])


@handled_by(AuthorizationServer)
def resource_metadata(request):
    """``/.well-known/oauth-protected-resource[/mcp]`` (RFC 9728)."""
    return JsonResponse(
        {
            "resource": resource(request),
            "resource_name": project.name,
            "authorization_servers": [issuer(request)],
            # What applications should ask for to begin with. They ask for
            # the "admin" scope when a tool needs it.
            "scopes_supported": ["read", "write"],
            "bearer_methods_supported": ["header"],
        }
    )


@handled_by(AuthorizationServer)
def server_metadata(request):
    """``/.well-known/oauth-authorization-server`` (RFC 8414), and
    ``/.well-known/openid-configuration``, the only place where applications
    look below the path of a site that is not at the root of its host."""
    server = AuthorizationServer()
    href = request.abs_href
    metadata = {
        "issuer": issuer(request),
        "authorization_endpoint": href.mcp("authorize"),
        "token_endpoint": href.mcp("token"),
        "revocation_endpoint": href.mcp("revoke"),
        "scopes_supported": list(SCOPES),
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "authorization_response_iss_parameter_supported": True,
        "client_id_metadata_document_supported": server.client_metadata_documents,
    }
    if server.dynamic_registration:
        metadata["registration_endpoint"] = href.mcp("register")
    return JsonResponse(metadata)


# -- errors


class OAuthError(Exception):
    """An error with one of the codes that OAuth defines."""

    def __init__(self, code, description):
        super().__init__(description)
        self.code = code
        self.description = description


def _json(data, status=200):
    return JsonResponse(data, status=status, headers={"Cache-Control": "no-store"})


def _json_error(error, status=400):
    return _json({"error": error.code, "error_description": error.description}, status)


def _post_only(view):
    """Make a view answer the ``POST`` requests of applications, and turn
    `OAuthError` into the response OAuth specifies."""

    @csrf_exempt  # these requests carry no cookie that matters
    @handled_by(AuthorizationServer)
    def wrapper(request):
        if request.method != "POST":
            return HttpResponse(status=405, headers={"Allow": "POST"})
        try:
            return view(request)
        except OAuthError as e:
            return _json_error(e)

    wrapper.__name__ = view.__name__
    wrapper.__doc__ = view.__doc__
    return wrapper


# -- registration


@_post_only
def register(request):
    """``/mcp/register``: dynamic client registration (RFC 7591)."""
    if not AuthorizationServer().dynamic_registration:
        return HttpResponse(status=404)
    address = f"register:{request.META.get('REMOTE_ADDR', '')}"
    if not McpModule().check_rate(address, REGISTRATION_RATE):
        return HttpResponse(status=429, headers={"Retry-After": "60"})
    try:
        client = register_client(json.loads(request.body))
    except (ValueError, RecursionError) as e:
        raise OAuthError("invalid_client_metadata", "The body is not valid.") from e
    except TracError as e:
        raise OAuthError("invalid_redirect_uri", str(e)) from e
    return _json(
        {
            "client_id": client.client_id,
            "client_id_issued_at": int(client.created.timestamp()),
            "client_name": client.name,
            "redirect_uris": client.redirect_uri_list,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        status=201,
    )


# -- authorization


def _single(args, name):
    """Return a parameter that must not be repeated, or `None`."""
    values = args.getlist(name)
    if len(values) > 1:
        raise HTTPBadRequest(_("Invalid request arguments."))
    return values[0] if values else None


def _find_client(args):
    """Return the application that the user comes from and the URI to send
    them back to. Until both are known to be right, errors are shown to the
    user: redirecting them would serve phishing."""
    client_id = _single(args, "client_id")
    try:
        client = client_id and get_client(
            client_id, AuthorizationServer().client_metadata_documents
        )
    except TracError as e:
        raise HTTPBadRequest(str(e)) from e
    if not client:
        raise HTTPBadRequest(
            _(
                "This application is not registered with this site. Remove the "
                "connection in the application and add it again."
            )
        )
    redirect_uri = _single(args, "redirect_uri")
    if redirect_uri is None and len(client.redirect_uri_list) == 1:
        redirect_uri = client.redirect_uri_list[0]
    if not redirect_uri or not redirect_uri_matches(client, redirect_uri):
        raise HTTPBadRequest(
            _("The application asks to send you to an address it did not register.")
        )
    return client, redirect_uri


def _requested_scope(value):
    """Return the widest scope of a ``scope`` parameter."""
    if value is None:
        return "write"
    known = [scope for scope in value.split() if scope in SCOPES]
    if not known:
        raise OAuthError("invalid_scope", f"The scopes are {', '.join(SCOPES)}.")
    return max(known, key=SCOPES.index)


def _check_resource(request, values):
    """Check that the tokens are asked for this site (RFC 8707)."""

    def normalized(uri):
        parts = urlsplit(uri)
        return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/")

    allowed = {normalized(resource(request)), normalized(issuer(request))}
    for value in values:
        try:
            valid = normalized(value) in allowed
        except ValueError:
            valid = False
        if not valid:
            raise OAuthError("invalid_target", "The resource is not of this site.")


def _send_back(request, redirect_uri, state, **params):
    """Redirect the user to the application with the result."""
    params["iss"] = issuer(request)
    if state is not None:
        params["state"] = state
    separator = "&" if urlsplit(redirect_uri).query else "?"
    return HttpResponseRedirect(redirect_uri + separator + urlencode(params))


@handled_by(AuthorizationServer)
def authorize(request):
    """``/mcp/authorize``: ask the user whether the application may act in
    their name."""
    args = request.POST if request.method == "POST" else request.GET
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    request.perm.require("MCP_ACCESS")
    client, redirect_uri = _find_client(args)
    state = _single(args, "state")
    try:
        if _single(args, "response_type") != "code":
            raise OAuthError("unsupported_response_type", "Use 'code'.")
        code_challenge = _single(args, "code_challenge") or ""
        if _single(
            args, "code_challenge_method"
        ) != "S256" or not _code_challenge_re.match(code_challenge):
            raise OAuthError("invalid_request", "PKCE with S256 is required.")
        _check_resource(request, args.getlist("resource"))
        scope = _requested_scope(_single(args, "scope"))
    except OAuthError as e:
        return _send_back(
            request, redirect_uri, state, error=e.code, error_description=e.description
        )

    if request.method == "POST":
        if "approve" not in args:
            return _send_back(request, redirect_uri, state, error="access_denied")
        granted = args.get("granted_scope")
        if granted not in SCOPES or not scope_includes(scope, granted):
            raise HTTPBadRequest(_("Invalid request arguments."))
        purge_expired()
        Client.objects.filter(pk=client.pk).update(authorized=True)
        code = new_secret()
        AuthorizationCode.objects.create(
            digest=secret_digest(code),
            client=client,
            user=request.user,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            scope=granted,
            expires=timezone.now() + CODE_LIFETIME,
        )
        return _send_back(request, redirect_uri, state, code=code)

    labels = {
        "read": _("Read what you can see on this site"),
        "write": _("Read, create and change things in your name"),
        "admin": _("All of this, and delete things permanently"),
    }
    data = {
        "client": client,
        "client_host": urlsplit(client.client_id).hostname
        if client.metadata_expires
        else None,
        "redirect_host": urlsplit(redirect_uri).hostname,
        "redirect_is_local": is_local(redirect_uri),
        "project_name": project.name,
        "scopes": [
            {"name": name, "label": labels[name], "checked": name == scope}
            for name in SCOPES
            if scope_includes(scope, name)
        ],
        "params": [
            (name, value)
            for name in (
                "response_type",
                "client_id",
                "redirect_uri",
                "state",
                "scope",
                "code_challenge",
                "code_challenge_method",
                "resource",
            )
            for value in args.getlist(name)
        ],
    }
    return TemplateResponse(request, "mcp_authorize.html", data)


# -- tokens


def _token_client(request):
    client_id = request.POST.get("client_id")
    client = client_id and Client.objects.filter(client_id=client_id).first()
    if not client:
        raise OAuthError("invalid_client", "Unknown client.")
    return client


def _token_response(grant, access_token, refresh_token):
    return _json(
        {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": int(ACCESS_LIFETIME.total_seconds()),
            "refresh_token": refresh_token,
            "scope": _scope_string(grant.scope),
        }
    )


@_post_only
def token(request):
    """``/mcp/token``: exchange a code or a refresh token for tokens."""
    client = _token_client(request)
    _check_resource(request, request.POST.getlist("resource"))
    grant_type = request.POST.get("grant_type")
    if grant_type == "authorization_code":
        return _token_response(*_exchange_code(request, client))
    if grant_type == "refresh_token":
        tokens = refresh(request.POST.get("refresh_token", ""), client)
        if tokens is None:
            raise OAuthError("invalid_grant", "The refresh token is not valid.")
        return _token_response(*tokens)
    raise OAuthError("unsupported_grant_type", "Use a code or a refresh token.")


def _exchange_code(request, client):
    """Return the grant and the tokens that a code gives."""
    invalid = OAuthError("invalid_grant", "The code is not valid.")
    code = (
        AuthorizationCode.objects.select_related("user")
        .filter(digest=secret_digest(request.POST.get("code", "")), client=client)
        .first()
    )
    if code is None:
        raise invalid
    if not AuthorizationCode.objects.filter(pk=code.pk, used=False).update(used=True):
        # Somebody else has the code: what it gave is not safe any more.
        if code.grant is not None:
            code.grant.delete()
        raise invalid
    verifier = request.POST.get("code_verifier", "")
    digest = hashlib.sha256(verifier.encode("utf-8", "replace")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    if (
        code.expires < timezone.now()
        or request.POST.get("redirect_uri", code.redirect_uri) != code.redirect_uri
        or not _code_verifier_re.match(verifier)
        or not constant_time_compare(code_challenge, code.code_challenge)
        or not code.user.is_active
        or "MCP_ACCESS" not in PermissionCache(code.user.username)
    ):
        raise invalid
    with transaction.atomic():
        grant = Grant.objects.create(
            user=code.user, client=client, name=client.name, scope=code.scope
        )
        AuthorizationCode.objects.filter(pk=code.pk).update(grant=grant)
        return grant, *issue_tokens(grant)


@_post_only
def revoke_token(request):
    """``/mcp/revoke``: end what a token gives access to (RFC 7009)."""
    revoke(request.POST.get("token", ""), _token_client(request))
    return HttpResponse(status=200)
