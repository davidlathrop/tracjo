"""The applications known to the authorization server: how they register, and
which URLs users may be sent back to."""

import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

from tracjo.core.exceptions import TracError

from .models import Client

__all__ = ["get_client", "is_local", "redirect_uri_matches", "register_client"]

#: The limits on the retrieval of client ID metadata documents.
TIMEOUT = 5  # seconds
MAX_DOCUMENT_SIZE = 64 * 1024

#: How long a metadata document is kept, whatever its server says.
MIN_AGE = timedelta(minutes=5)
MAX_AGE = timedelta(days=1)

#: Registered applications that nobody authorized are forgotten after this.
UNUSED_AGE = timedelta(days=1)

_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


def is_local(uri):
    """Whether a URI leads to the computer of the user."""
    return urlsplit(uri).hostname in _LOOPBACK


def is_valid_redirect_uri(uri):
    """Whether users may be sent back to `uri` with an authorization code:
    it must use HTTPS or stay on their computer."""
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises ValueError if it is not valid
    except TypeError, ValueError, AttributeError:
        return False
    if not parts.hostname or "#" in uri or re.search(r"[\x00-\x20\x7f\\]", uri):
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and is_local(uri))


def redirect_uri_matches(client, uri):
    """Whether `uri` is one of the redirect URIs of the client. As RFC 8252
    asks, any port will do on the computer of the user, where applications
    listen on one that is free."""
    if not is_valid_redirect_uri(uri):
        return False
    if uri in client.redirect_uri_list:
        return True

    def without_port(uri):
        parts = urlsplit(uri)
        return parts.scheme, parts.hostname, parts.path, parts.query

    return is_local(uri) and any(
        without_port(uri) == without_port(registered)
        for registered in client.redirect_uri_list
        if is_local(registered)
    )


def _read_metadata(metadata):
    """Return the name and the redirect URIs that the metadata of a client
    give. The URIs that are not allowed here are left out."""
    if not isinstance(metadata, dict):
        raise TracError("The client metadata must be a JSON object.")
    uris = metadata.get("redirect_uris")
    uris = (
        [uri for uri in uris if isinstance(uri, str)] if isinstance(uris, list) else []
    )
    uris = [uri for uri in uris if is_valid_redirect_uri(uri)]
    if not uris:
        raise TracError(
            "The client needs a redirect URI using HTTPS or leading to localhost."
        )
    name = metadata.get("client_name")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    return name[:255] or "MCP client", uris


# -- dynamic client registration


def register_client(metadata):
    """Register an application from its metadata (RFC 7591)."""
    name, uris = _read_metadata(metadata)
    Client.objects.filter(
        metadata_expires=None,
        authorized=False,
        created__lt=timezone.now() - UNUSED_AGE,
    ).delete()
    return Client.objects.create(
        client_id=secrets.token_urlsafe(24), name=name, redirect_uris="\n".join(uris)
    )


# -- client ID metadata documents


def get_client(client_id, fetch_documents=True):
    """Return the application called `client_id`, or `None`. If it is the
    URL of a metadata document, the document is read unless that was done
    recently.

    :raises TracError: if the document cannot be used
    """
    client = Client.objects.filter(client_id=client_id).first()
    if client is not None and client.metadata_expires is None:
        return client
    if not fetch_documents or not client_id.startswith("https://"):
        return None
    if client is not None and client.metadata_expires > timezone.now():
        return client
    metadata, age = fetch_metadata(client_id)
    if not isinstance(metadata, dict) or metadata.get("client_id") != client_id:
        raise TracError("The client metadata document is not about this client.")
    name, uris = _read_metadata(metadata)
    client, _created = Client.objects.update_or_create(
        client_id=client_id,
        defaults={
            "name": name,
            "redirect_uris": "\n".join(uris),
            "metadata_expires": timezone.now() + min(max(age, MIN_AGE), MAX_AGE),
        },
    )
    return client


class _PinnedConnection(http.client.HTTPSConnection):
    """An HTTPS connection to a host at an address that was checked: the
    name is not resolved again, as it could then give another address."""

    def __init__(self, host, port, address):
        context = ssl.create_default_context()
        super().__init__(host, port, timeout=TIMEOUT, context=context)
        self._address = address

    def connect(self):
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def public_address(host, port):
    """Return an address of `host`, which must only have public ones: the
    site must not be used to reach its own network.

    :raises TracError: if it has other ones, or none
    """
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise TracError(f"Cannot find the host of the client: {host}") from e
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses or not all(a.is_global and not a.is_multicast for a in addresses):
        raise TracError(f"The host of the client is not public: {host}")
    return str(addresses[0])


def fetch_metadata(url):
    """Retrieve a client ID metadata document; return the JSON value and how
    long it can be kept.

    :raises TracError: if it cannot be retrieved
    """
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError as e:
        raise TracError("The client identifier is not a valid URL.") from e
    segments = parts.path.split("/")
    if (
        len(url) > 255
        or not parts.hostname
        or parts.path in ("", "/")
        or parts.username is not None
        or "#" in url
        or "." in segments
        or ".." in segments
        or re.search(r"[^\x21-\x7e]", url)
    ):
        raise TracError("The client identifier is not a valid URL.")
    connection = _PinnedConnection(
        parts.hostname, port, public_address(parts.hostname, port)
    )
    try:
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        connection.request(
            "GET", path, headers={"Accept": "application/json", "User-Agent": "Tracjo"}
        )
        response = connection.getresponse()
        # Redirects are not followed: they could lead anywhere.
        if response.status != 200:
            raise TracError(
                f"The client metadata document is not available: HTTP {response.status}"
            )
        body = response.read(MAX_DOCUMENT_SIZE + 1)
        if len(body) > MAX_DOCUMENT_SIZE:
            raise TracError("The client metadata document is too large.")
        cache_control = response.getheader("Cache-Control", "")
        metadata = json.loads(body)
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as e:
        raise TracError("Cannot read the client metadata document.") from e
    finally:
        connection.close()
    match = re.search(r"\bmax-age=(\d{1,9})", cache_control)
    return metadata, timedelta(seconds=int(match[1])) if match else timedelta(hours=1)
