"""What lets MCP clients act for a user: applications registered with the
OAuth authorization server, grants, and the tokens issued under them.

Secrets are never stored: the rows hold the SHA-256 digest of tokens and
codes that are random and long enough not to need a password hash.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

__all__ = ["AuthorizationCode", "Client", "Grant", "Token"]


class Client(models.Model):
    """An application known to the authorization server, through dynamic
    registration or through its client ID metadata document. In the latter
    case the `client_id` is the URL of the document, read again after
    `metadata_expires`."""

    client_id = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=255)
    #: One URI per line.
    redirect_uris = models.TextField()
    created = models.DateTimeField(default=timezone.now)
    metadata_expires = models.DateTimeField(null=True, blank=True)
    #: Whether a user ever authorized it. The others are not kept for long.
    authorized = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    @property
    def redirect_uri_list(self):
        return self.redirect_uris.splitlines()


class Grant(models.Model):
    """The permission a user gave to an application (`client`), or to the
    holder of a personal token (no `client`), to act in their name."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mcp_grants"
    )
    client = models.ForeignKey(Client, on_delete=models.CASCADE, null=True, blank=True)
    name = models.CharField(max_length=255)
    #: The widest scope granted: see `tracjo.mcp.api.SCOPES`.
    scope = models.CharField(max_length=20)
    created = models.DateTimeField(default=timezone.now)
    last_used = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created", "id"]

    def __str__(self):
        return f"{self.name} ({self.user})"


class Token(models.Model):
    """An access or refresh token issued under a grant."""

    ACCESS = "access"
    REFRESH = "refresh"

    grant = models.ForeignKey(Grant, on_delete=models.CASCADE, related_name="tokens")
    kind = models.CharField(max_length=10)
    digest = models.CharField(max_length=64, unique=True)
    #: `None` for a personal token that does not expire.
    expires = models.DateTimeField(null=True, blank=True)
    #: Whether a refresh token was exchanged already. It is kept until it
    #: expires, to detect that a stolen token is used a second time.
    used = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.kind} token of {self.grant}"


class AuthorizationCode(models.Model):
    """A code that an application exchanges for tokens, once."""

    digest = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    redirect_uri = models.TextField()
    code_challenge = models.CharField(max_length=128)
    scope = models.CharField(max_length=20)
    expires = models.DateTimeField()
    used = models.BooleanField(default=False)
    #: The grant the code was exchanged for, revoked if the code is used
    #: a second time.
    grant = models.ForeignKey(Grant, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"code for {self.client} ({self.user})"
