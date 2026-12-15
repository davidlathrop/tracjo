"""The retrieval of client ID metadata documents, which must not let
anybody reach the network of the site."""

import io
import socket
from datetime import timedelta

import pytest

from tracjo.core.exceptions import TracError
from tracjo.mcp import clients


def resolve_to(monkeypatch, *addresses):
    def getaddrinfo(host, port, *args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.0.0.1"],
        ["172.16.0.1"],
        ["192.168.1.1"],
        ["169.254.169.254"],
        ["100.64.0.1"],
        ["0.0.0.0"],
        ["224.0.0.1"],
        ["::1"],
        ["fd00::1"],
        ["fe80::1"],
        ["::ffff:127.0.0.1"],
        ["93.184.215.14", "127.0.0.1"],
        [],
    ],
)
def test_private_addresses(monkeypatch, addresses):
    resolve_to(monkeypatch, *addresses)
    with pytest.raises(TracError, match="not public"):
        clients.fetch_metadata("https://app.example/client.json")


@pytest.mark.parametrize(
    "url",
    [
        "https://app.example",
        "https://app.example/",
        "https:///client.json",
        "https://user@app.example/client.json",
        "https://app.example/client.json#x",
        "https://app.example/a/../client.json",
        "https://app.example/a b",
        "https://app.example/caf\xe9",
        "https://app.example:port/client.json",
        "https://[/client.json",
        "https://app.example/" + "x" * 300,
    ],
)
def test_invalid_urls(monkeypatch, url):
    monkeypatch.setattr(socket, "getaddrinfo", None)  # not called
    with pytest.raises(TracError, match="not a valid URL"):
        clients.fetch_metadata(url)


@pytest.fixture
def server(monkeypatch):
    """Have connections answered with ``server.response``, and record the
    address and the host name they are for."""

    class Server:
        response = b""
        connections = []

        def __init__(self):
            self.connections = []

    server = Server()

    class Socket(io.BytesIO):
        def sendall(self, data):
            server.request = data

        def makefile(self, mode):
            return io.BytesIO(server.response)

    class Context:
        def wrap_socket(self, sock, server_hostname):
            server.connections.append((sock, server_hostname))
            return Socket()

    resolve_to(monkeypatch, "93.184.215.14")
    monkeypatch.setattr(
        socket, "create_connection", lambda address, timeout: (address, timeout)
    )
    monkeypatch.setattr(clients.ssl, "create_default_context", Context)
    # http.client wants to set the protocols of the context.
    Context.set_alpn_protocols = lambda self, protocols: None
    Context.check_hostname = True
    return server


def http(body, status="200 OK", headers=""):
    head = f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{headers}\r\n"
    return head.encode() + body


def test_fetch(server):
    server.response = http(b'{"a": 1}', headers="Cache-Control: max-age=600\r\n")
    result = clients.fetch_metadata("https://app.example/client.json?x=1")
    assert result == ({"a": 1}, timedelta(minutes=10))
    # The address that was checked is the one connected to.
    ((address, timeout), hostname) = server.connections[0]
    assert address == ("93.184.215.14", 443)
    assert timeout == clients.TIMEOUT
    assert hostname == "app.example"
    assert server.request.startswith(b"GET /client.json?x=1 HTTP/1.1\r\n")
    assert b"testserver" not in server.request


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (http(b"", "302 Found", "Location: http://127.0.0.1/\r\n"), "HTTP 302"),
        (http(b"", "404 Not Found"), "HTTP 404"),
        (http(b"x" * (clients.MAX_DOCUMENT_SIZE + 1)), "too large"),
        (http(b"<html>"), "Cannot read"),
        (b"garbage", "Cannot read"),
        (b"", "Cannot read"),
    ],
)
def test_fetch_errors(server, response, message):
    server.response = response
    with pytest.raises(TracError, match=message):
        clients.fetch_metadata("https://app.example/client.json")
    assert len(server.connections) == 1
