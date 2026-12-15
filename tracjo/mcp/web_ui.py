"""The MCP endpoint of the site, ``/mcp``: the Streamable HTTP transport.

Each request is a ``POST`` answered with one JSON object, which any server
can do. Only the streams of change notifications (``subscriptions/listen``)
stay open: they are served by ASGI servers, where they do not hold a thread,
and end at once on the others.

Applications authenticate with a token in the ``Authorization`` header (see
`tracjo.mcp.tokens`). The cookies of the request are ignored, so that a page
of another site cannot make the browser of a user send requests here.
"""

import asyncio
import base64
import binascii
import json
import re
from urllib.parse import urlsplit

from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import RequestDataTooBig
from django.core.handlers.asgi import ASGIRequest
from django.http import HttpResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt

from tracjo.core.components import registry
from tracjo.web.api import handled_by

from .api import McpContext, McpRequest, Principal
from .server import (
    HEADER_MISMATCH,
    INTERNAL_ERROR,
    INVALID_REQUEST,
    LEGACY_VERSIONS,
    METHOD_NOT_FOUND,
    MODERN_VERSIONS,
    PARSE_ERROR,
    PROTOCOL_VERSION_KEY,
    InsufficientScope,
    McpError,
    McpModule,
    Subscription,
    check_message,
    dumps,
    error_response,
    negotiate,
    request_meta,
    request_scope,
    unsupported_version,
)
from .tokens import authenticate

__all__ = ["challenge", "endpoint"]

#: The scopes asked for when an application has no token yet.
DEFAULT_SCOPES = "read write"

#: The parameter that the ``Mcp-Name`` header repeats, by method.
_NAME_PARAMS = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}

_base64_header_re = re.compile(r"=\?base64\?(.*)\?=\Z")

#: Seconds after which a comment is sent on a silent stream, so that proxies
#: do not close it.
KEEP_ALIVE = 15


class _Connection:
    """Who makes an HTTP request, and how to carry it out for them."""

    def __init__(self, request):
        self.scheme = request.scheme
        self.host = request.get_host()
        self.remote_addr = request.META.get("REMOTE_ADDR", "")
        self.can_subscribe = isinstance(request, ASGIRequest)
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        self.token = token.strip() if scheme.lower() == "bearer" else None

    def authenticate(self):
        """Return the `Principal`, or `None` if the token is not valid."""
        if self.token is None:
            return Principal(AnonymousUser(), "write")
        return authenticate(self.token)

    def context(self, principal, version, capabilities):
        request = McpRequest(
            principal.user, self.scheme, self.host, remote_addr=self.remote_addr
        )
        modern = version in MODERN_VERSIONS
        return McpContext(
            request,
            principal,
            version,
            capabilities,
            can_subscribe=self.can_subscribe and modern,
        )


def challenge(request, status, **params):
    """Return the response asking for a token, or for a better one."""
    from .oauth import AuthorizationServer, metadata_url

    params.setdefault("scope", DEFAULT_SCOPES)
    if registry.is_enabled(AuthorizationServer):
        params["resource_metadata"] = metadata_url(request)
    response = HttpResponse(status=status)
    response["WWW-Authenticate"] = "Bearer " + ", ".join(
        f'{name}="{value}"' for name, value in params.items()
    )
    return response


def _json(data, status=200):
    return HttpResponse(dumps(data), status=status, content_type="application/json")


def _error(error, status, message_id=None):
    return _json(error_response(message_id, error), status)


def _is_foreign(request):
    """Whether a page of another site makes the request."""
    origin = request.headers.get("Origin")
    return origin is not None and urlsplit(origin).netloc != request.get_host()


def _header_value(request, name):
    value = request.headers.get(name)
    match = _base64_header_re.match(value or "")
    if match:
        try:
            return base64.b64decode(match[1], validate=True).decode()
        except binascii.Error, UnicodeDecodeError:
            return None
    return value


def _check_headers(request, message):
    """Check that the headers repeating parts of the message, for the
    servers in between, say the same."""
    method = message["method"]
    expected = {
        "MCP-Protocol-Version": request_meta(message)[PROTOCOL_VERSION_KEY],
        "Mcp-Method": method,
    }
    if method in _NAME_PARAMS:
        expected["Mcp-Name"] = message.get("params", {}).get(_NAME_PARAMS[method])
    for name, value in expected.items():
        if _header_value(request, name) != value:
            raise McpError(
                HEADER_MISMATCH,
                f"Header mismatch: the {name} header is missing or does not "
                f"match the body.",
            )


def _negotiate(request, message):
    """Return the version of the protocol and the capabilities of the
    application, from the message and the headers."""
    if PROTOCOL_VERSION_KEY in request_meta(message):
        _check_headers(request, message)
        return negotiate(message)
    if message["method"] == "initialize":
        return LEGACY_VERSIONS[0], {}
    # The first versions with this transport did not have the header.
    version = request.headers.get("MCP-Protocol-Version", "2025-03-26")
    if version in LEGACY_VERSIONS:
        return version, {}
    if version in MODERN_VERSIONS:
        return negotiate(message)  # says what is missing
    raise unsupported_version(version)


def _status(response, version):
    """The HTTP status of a JSON-RPC response."""
    if "error" not in response or version in LEGACY_VERSIONS:
        return 200
    code = response["error"]["code"]
    return {METHOD_NOT_FOUND: 404, INTERNAL_ERROR: 500}.get(code, 400)


@csrf_exempt
@handled_by(McpModule)
def endpoint(request):
    """``/mcp``."""
    if _is_foreign(request):
        return HttpResponse(status=403)
    if request.method != "POST":
        return HttpResponse(status=405, headers={"Allow": "POST"})

    connection = _Connection(request)
    principal = connection.authenticate()
    if principal is None:
        return challenge(
            request,
            401,
            error="invalid_token",
            error_description="The token is invalid, expired or revoked",
        )
    ctx = connection.context(principal, LEGACY_VERSIONS[0], {})
    if "MCP_ACCESS" not in ctx.perm:
        if connection.token is None:
            return challenge(request, 401)
        error = McpError(INVALID_REQUEST, "MCP_ACCESS privileges are required.")
        return _error(error, 403)
    anonymous = connection.token is None
    key = connection.remote_addr if anonymous else f"user:{ctx.request.authname}"
    if not McpModule().check_rate(key):
        return HttpResponse(status=429, headers={"Retry-After": "60"})

    if request.content_type != "application/json":
        return HttpResponse(status=415)
    try:
        message = json.loads(request.body)
    except RequestDataTooBig:
        return HttpResponse(status=413)
    except ValueError, RecursionError:
        return _error(McpError(PARSE_ERROR, "The body is not valid JSON."), 400)

    if isinstance(message, list) and (
        request.headers.get("MCP-Protocol-Version", "2025-03-26") == "2025-03-26"
    ):
        # Only that version of the protocol has batches.
        return _batch(request, connection, principal, message)
    try:
        return _answer(request, connection, principal, message)
    except InsufficientScope as e:
        response = challenge(request, 403, error="insufficient_scope", scope=e.scope)
        response.content = dumps(error_response(message["id"], e))
        response["Content-Type"] = "application/json"
        return response


def _answer(request, connection, principal, message):
    """Return the HTTP response to a message."""
    message_id = None
    try:
        check_message(message)
        if "id" not in message:
            # No notification of applications means anything here: they
            # cancel a request by closing its connection.
            return HttpResponse(status=202)
        message_id = message["id"]
        version, capabilities = _negotiate(request, message)
        if message["method"] == "subscriptions/listen" and version in MODERN_VERSIONS:
            return _listen(connection, principal, message, version, capabilities)
    except McpError as e:
        return _error(e, 400, message_id)
    response = McpModule().respond(
        message, lambda: connection.context(principal, version, capabilities)
    )
    return _json(response, _status(response, version))


def _batch(request, connection, principal, messages):
    responses = []
    for message in messages:
        try:
            response = _answer(request, connection, principal, message)
        except InsufficientScope as e:
            responses.append(error_response(message["id"], e))
        else:
            if response.content:
                responses.append(json.loads(response.content))
    if not messages:
        return _error(McpError(INVALID_REQUEST, "The batch is empty."), 400)
    return _json(responses) if responses else HttpResponse(status=202)


# -- streams


def _event(message):
    return f"event: message\ndata: {dumps(message)}\n\n"


def _listen(connection, principal, message, version, capabilities):
    def connect():
        """Return the context as it is now: the token may have been revoked
        and the permissions changed since the stream was opened."""
        principal = connection.authenticate()
        if principal is None:
            return None
        ctx = connection.context(principal, version, capabilities)
        return ctx if "MCP_ACCESS" in ctx.perm else None

    ctx = connection.context(principal, version, capabilities)
    subscription = Subscription(message, ctx, connect)
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    if subscription.is_empty:
        events = _event(subscription.acknowledgment()) + _event(subscription.closure())
        response = HttpResponse(events, headers=headers)
    else:
        response = StreamingHttpResponse(_follow(subscription), headers=headers)
    response["Content-Type"] = "text/event-stream"
    return response


async def _follow(subscription):
    """Generate the events of a subscription until it is over. The server
    closes the generator when the application closes the connection."""

    @sync_to_async
    def poll():
        with request_scope():
            return subscription.poll()

    yield _event(subscription.acknowledgment())
    silence = 0
    while True:
        await asyncio.sleep(subscription.INTERVAL)
        notifications = await poll()
        if notifications is None:
            yield _event(subscription.closure())
            return
        for notification in notifications:
            yield _event(notification)
        silence = 0 if notifications else silence + subscription.INTERVAL
        if silence >= KEEP_ALIVE:
            silence = 0
            yield ": keep-alive\n\n"
