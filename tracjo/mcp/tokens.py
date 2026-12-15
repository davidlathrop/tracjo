"""Issuing and checking the tokens that MCP clients present.

Personal tokens are created by their users (see `tracjo.mcp.prefs`) or by an
administrator (``tracjo-admin mcp add_token``). The other ones are issued by
the OAuth authorization server (`tracjo.mcp.oauth`): an access token valid
for an hour, and a refresh token that is replaced each time it is used.
"""

import hashlib
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .api import Principal
from .models import AuthorizationCode, Grant, Token

__all__ = [
    "ACCESS_LIFETIME",
    "authenticate",
    "create_personal_token",
    "issue_tokens",
    "new_secret",
    "purge_expired",
    "refresh",
    "revoke",
    "secret_digest",
]

ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=30)

#: The last use of a grant is recorded with this precision.
LAST_USED_INTERVAL = timedelta(minutes=1)

#: Makes the tokens recognizable, for the tools that look for leaked secrets.
PREFIX = "tracjo_"


def new_secret():
    return PREFIX + secrets.token_urlsafe(32)


def secret_digest(secret):
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


def _add_token(grant, kind, lifetime):
    secret = new_secret()
    grant.tokens.create(
        kind=kind,
        digest=secret_digest(secret),
        expires=timezone.now() + lifetime if lifetime else None,
    )
    return secret


def create_personal_token(user, name, scope, lifetime=None):
    """Create a personal token; return its grant and the token, which
    cannot be obtained again."""
    with transaction.atomic():
        grant = Grant.objects.create(user=user, name=name, scope=scope)
        return grant, _add_token(grant, Token.ACCESS, lifetime)


def issue_tokens(grant):
    """Return a new pair of access and refresh tokens for an application."""
    return (
        _add_token(grant, Token.ACCESS, ACCESS_LIFETIME),
        _add_token(grant, Token.REFRESH, REFRESH_LIFETIME),
    )


def _find(secret, kind):
    return (
        Token.objects.select_related("grant__user", "grant__client")
        .filter(digest=secret_digest(secret), kind=kind)
        .filter(Q(expires=None) | Q(expires__gt=timezone.now()))
        .first()
    )


def authenticate(secret):
    """Return the `Principal` that an access token stands for, or `None` if
    the token is not valid."""
    token = _find(secret, Token.ACCESS)
    if token is None or not token.grant.user.is_active:
        return None
    grant = token.grant
    now = timezone.now()
    if grant.last_used is None or now - grant.last_used > LAST_USED_INTERVAL:
        Grant.objects.filter(pk=grant.pk).update(last_used=now)
    return Principal(grant.user, grant.scope, extensible=grant.client is not None)


def refresh(secret, client):
    """Exchange a refresh token of `client` for new tokens: return the
    grant, the access token and the refresh token, or `None`.

    A token used a second time has been stolen, from the application or by
    it: its grant is revoked.
    """
    token = _find(secret, Token.REFRESH)
    if token is None or token.grant.client != client:
        return None
    grant = token.grant
    # Only one of two simultaneous requests gets to mark the token.
    if not Token.objects.filter(pk=token.pk, used=False).update(used=True):
        grant.delete()
        return None
    if not grant.user.is_active:
        return None
    with transaction.atomic():
        return grant, *issue_tokens(grant)


def revoke(secret, client):
    """Revoke the grant that a token of `client` belongs to."""
    Grant.objects.filter(
        client=client,
        pk__in=Token.objects.filter(digest=secret_digest(secret)).values("grant"),
    ).delete()


def purge_expired():
    """Delete what has expired: the codes, the tokens of applications and
    the grants they were the last ones of. Expired personal tokens are kept
    for their users to see."""
    now = timezone.now()
    AuthorizationCode.objects.filter(expires__lt=now - ACCESS_LIFETIME).delete()
    Token.objects.filter(expires__lt=now, grant__client__isnull=False).delete()
    # Grants get their tokens in the transaction that creates them.
    Grant.objects.filter(client__isnull=False).exclude(
        Exists(Token.objects.filter(grant=OuterRef("pk")))
    ).delete()
