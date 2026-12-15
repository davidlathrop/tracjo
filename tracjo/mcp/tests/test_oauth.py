"""The authorization server, and what it refuses."""

import base64
import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import set_script_prefix
from django.utils import timezone

from tracjo.mcp import clients
from tracjo.mcp.models import AuthorizationCode, Client, Grant, Token
from tracjo.mcp.oauth import AuthorizationServer
from tracjo.mcp.tokens import create_personal_token
from tracjo.perm.api import PermissionSystem

from .helpers import McpClient, make_user, set_config

VERIFIER = "v" * 50
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .rstrip(b"=")
    .decode()
)
CALLBACK = "http://localhost:1234/callback"


class Flow:
    """Plays an application and the browser of its user."""

    def __init__(self, client):
        self.client = client
        self.client_id = self.register().json()["client_id"]

    def register(self, **metadata):
        metadata = {"client_name": "App", "redirect_uris": [CALLBACK], **metadata}
        return self.client.post(
            "/mcp/register", metadata, content_type="application/json"
        )

    def params(self, **params):
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": CALLBACK,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "xyz",
            "scope": "read write",
            "resource": "http://testserver/mcp",
            **params,
        }
        return {name: value for name, value in params.items() if value is not None}

    def ask(self, **params):
        return self.client.get("/mcp/authorize", self.params(**params))

    def answer(self, granted_scope="write", approve="1", **params):
        data = self.params(**params)
        if granted_scope:
            data["granted_scope"] = granted_scope
        if approve:
            data["approve"] = approve
        return self.client.post("/mcp/authorize", data)

    def code(self, **kwargs):
        return result_of(self.answer(**kwargs))["code"]

    def exchange(self, code, **params):
        params = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self.client_id,
            "redirect_uri": CALLBACK,
            "code_verifier": VERIFIER,
            "resource": "http://testserver/mcp",
            **params,
        }
        return self.client.post(
            "/mcp/token", {k: v for k, v in params.items() if v is not None}
        )

    def refresh(self, token, **params):
        params = {
            "grant_type": "refresh_token",
            "refresh_token": token,
            "client_id": self.client_id,
            **params,
        }
        return self.client.post("/mcp/token", params)


def result_of(response):
    """The parameters that a redirect gives to the application."""
    assert response.status_code == 302
    url = urlsplit(response["Location"])
    return {name: values[0] for name, values in parse_qs(url.query).items()}


def is_valid(client, token):
    return McpClient(client, token).request("tools/list").status_code == 200


@pytest.fixture
def flow(client):
    client.force_login(make_user("joe", "MCP_ACCESS"))
    return Flow(client)


# -- the normal course


def test_metadata(client):
    for path in ("", "/mcp"):
        data = client.get(f"/.well-known/oauth-protected-resource{path}").json()
        assert data["resource"] == "http://testserver/mcp"
        assert data["authorization_servers"] == ["http://testserver"]
    for name in ("oauth-authorization-server", "openid-configuration"):
        data = client.get(f"/.well-known/{name}").json()
        assert data["issuer"] == "http://testserver"
        assert data["token_endpoint"] == "http://testserver/mcp/token"
        assert data["code_challenge_methods_supported"] == ["S256"]


def test_metadata_below_a_path(client):
    """The issuer is the URL of the site, wherever it is."""
    set_script_prefix("/trac/")  # as Django's handlers do
    data = client.get("/.well-known/openid-configuration").json()
    assert data["issuer"] == "http://testserver/trac"
    assert data["authorization_endpoint"] == "http://testserver/trac/mcp/authorize"
    response = client.post("/mcp")
    assert (
        'resource_metadata="http://testserver/trac/.well-known/'
        'oauth-protected-resource"' in response["WWW-Authenticate"]
    )


def test_flow(client, flow):
    response = flow.ask()
    assert response.status_code == 200
    page = response.text
    assert "Connect App to My Project?" in page
    assert "your own computer" in page
    assert 'value="write" checked="checked"' in page
    assert 'value="admin"' not in page
    assert response["X-Frame-Options"] == "DENY"

    response = flow.answer()
    assert response["Location"].startswith(CALLBACK + "?")
    result = result_of(response)
    assert (result["state"], result["iss"]) == ("xyz", "http://testserver")
    response = flow.exchange(result["code"])
    assert response["Cache-Control"] == "no-store"
    tokens = response.json()
    assert (tokens["token_type"], tokens["expires_in"]) == ("Bearer", 3600)
    assert tokens["scope"] == "read write"
    mcp = McpClient(client, tokens["access_token"])
    assert mcp.tool("get_project_info")["user"] == "joe"
    assert not is_valid(client, tokens["refresh_token"])
    secrets = {tokens["access_token"], tokens["refresh_token"], result["code"]}
    stored = set(Token.objects.values_list("digest", flat=True))
    stored |= set(AuthorizationCode.objects.values_list("digest", flat=True))
    assert not secrets & stored


def test_login_first(client):
    make_user("joe", "MCP_ACCESS")
    response = Flow(client).ask()
    assert response.status_code == 302
    url = urlsplit(response["Location"])
    assert url.path == "/login"
    assert parse_qs(url.query)["next"][0].startswith("/mcp/authorize?response_type=")


def test_access_is_required(client, flow):
    PermissionSystem().revoke_permission("joe", "MCP_ACCESS")
    assert flow.ask().status_code == 403
    assert flow.answer().status_code == 403


def test_refusal(flow):
    result = result_of(flow.answer(approve=None))
    assert result["error"] == "access_denied"
    assert (result["state"], result["iss"]) == ("xyz", "http://testserver")
    assert not AuthorizationCode.objects.exists()


def test_csrf(flow):
    flow.client.handler.enforce_csrf_checks = True
    assert flow.answer().status_code == 403
    assert not AuthorizationCode.objects.exists()


# -- scopes


def test_user_can_grant_less(client, flow):
    tokens = flow.exchange(flow.code(granted_scope="read")).json()
    assert tokens["scope"] == "read"
    mcp = McpClient(client, tokens["access_token"])
    # The tool is shown, as the application can ask for more.
    assert "create_ticket" in mcp.tool_names()
    params = {"name": "create_ticket", "arguments": {"summary": "x"}}
    response = mcp.request("tools/call", params)
    assert response.status_code == 403
    challenge = response["WWW-Authenticate"]
    assert 'error="insufficient_scope"' in challenge
    assert 'scope="write"' in challenge
    assert response.json()["error"]["message"].endswith("scope 'write'.")


@pytest.mark.parametrize("granted", ["admin", "root", ""])
def test_user_cannot_grant_more(flow, granted):
    assert flow.answer(granted_scope=granted).status_code == 400


@pytest.mark.parametrize(
    ("scope", "expected"),
    [(None, "write"), ("read", "read"), ("admin", "admin"), ("x read", "read")],
)
def test_requested_scope(flow, scope, expected):
    assert f'value="{expected}" checked="checked"' in flow.ask(scope=scope).text


# -- errors shown to the user: never redirect to where they come from


@pytest.mark.parametrize(
    "params",
    [
        {"client_id": "nope"},
        {"client_id": None},
        {"redirect_uri": "https://evil.example/"},
        {"redirect_uri": CALLBACK + "/more"},
        {"redirect_uri": CALLBACK + "?x=y"},
        {"redirect_uri": "http://localhost.evil.example:1234/callback"},
        {"redirect_uri": "http://localhost:1234@evil.example/callback"},
        {"redirect_uri": "http://127.0.0.1:1234/callback"},
        {"redirect_uri": "javascript:alert(1)"},
        {"redirect_uri": [CALLBACK, CALLBACK]},
        {"state": ["a", "b"]},
    ],
)
def test_untrusted_request(flow, params):
    assert flow.ask(**params).status_code == 400
    assert flow.answer(**params).status_code == 400


def test_any_local_port(flow):
    uri = "http://localhost:9999/callback"
    code = result_of(flow.answer(redirect_uri=uri))["code"]
    assert flow.exchange(code, redirect_uri=uri).status_code == 200


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"scope": "nope"}, "invalid_scope"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"),
        ({"resource": "http://[/"}, "invalid_target"),
    ],
)
def test_bad_request(flow, params, error):
    for response in (flow.ask(**params), flow.answer(**params)):
        assert response["Location"].startswith(CALLBACK + "?")
        assert result_of(response)["error"] == error
    assert not AuthorizationCode.objects.exists()


@pytest.mark.parametrize(
    "resource",
    [None, "http://testserver/mcp/", "HTTP://TestServer/mcp", "http://testserver"],
)
def test_equivalent_resources(flow, resource):
    code = flow.code(resource=resource)
    assert flow.exchange(code, resource=resource).status_code == 200


# -- exchanging codes


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({"code_verifier": "w" * 50}, "invalid_grant"),
        ({"code_verifier": None}, "invalid_grant"),
        ({"redirect_uri": "http://localhost:1/callback"}, "invalid_grant"),
        ({"client_id": "nope"}, "invalid_client"),
        ({"client_id": None}, "invalid_client"),
        ({"resource": "https://other.example"}, "invalid_target"),
        ({"code": "nope"}, "invalid_grant"),
        ({"grant_type": "password"}, "unsupported_grant_type"),
    ],
)
def test_bad_exchange(flow, params, error):
    params = {"code": flow.code(), **params}
    response = flow.exchange(**params)
    assert response.status_code == 400
    assert response.json()["error"] == error
    assert not Token.objects.exists()


def test_code_of_another_client(flow):
    code = flow.code()
    other = flow.register().json()["client_id"]
    assert flow.exchange(code, client_id=other).json()["error"] == "invalid_grant"


def test_code_is_tried_once(flow):
    """A wrong guess of the verifier uses the code up."""
    code = flow.code()
    assert flow.exchange(code, code_verifier="w" * 50).status_code == 400
    assert flow.exchange(code).status_code == 400


def test_stolen_code(client, flow):
    """Using a code again revokes what it gave."""
    code = flow.code()
    token = flow.exchange(code).json()["access_token"]
    assert is_valid(client, token)
    assert flow.exchange(code).json()["error"] == "invalid_grant"
    assert not is_valid(client, token)


def test_expired_code(flow):
    code = flow.code()
    AuthorizationCode.objects.update(expires=timezone.now() - timedelta(seconds=1))
    assert flow.exchange(code).json()["error"] == "invalid_grant"


def test_access_lost_before_the_exchange(flow):
    code = flow.code()
    PermissionSystem().revoke_permission("joe", "MCP_ACCESS")
    assert flow.exchange(code).json()["error"] == "invalid_grant"


# -- refreshing and revoking


def test_refresh(client, flow):
    tokens = flow.exchange(flow.code()).json()
    new = flow.refresh(tokens["refresh_token"]).json()
    assert new["scope"] == "read write"
    assert is_valid(client, new["access_token"])
    assert is_valid(client, tokens["access_token"])  # until it expires
    assert new["refresh_token"] != tokens["refresh_token"]
    other = flow.register().json()["client_id"]
    assert flow.refresh(new["refresh_token"], client_id=other).status_code == 400
    assert flow.refresh(new["access_token"]).status_code == 400


def test_stolen_refresh_token(client, flow):
    """Using a refresh token again revokes everything."""
    tokens = flow.exchange(flow.code()).json()
    new = flow.refresh(tokens["refresh_token"]).json()
    assert flow.refresh(tokens["refresh_token"]).json()["error"] == "invalid_grant"
    assert not is_valid(client, new["access_token"])
    assert flow.refresh(new["refresh_token"]).status_code == 400
    assert not Grant.objects.exists()


def test_expiry(client, flow):
    tokens = flow.exchange(flow.code()).json()
    Token.objects.update(expires=timezone.now())
    assert not is_valid(client, tokens["access_token"])
    assert flow.refresh(tokens["refresh_token"]).status_code == 400
    flow.code()  # cleans up
    assert not Grant.objects.exists()


def test_inactive_user(client, flow):
    tokens = flow.exchange(flow.code()).json()
    user = make_user("joe")
    user.is_active = False
    user.save()
    assert not is_valid(client, tokens["access_token"])
    assert flow.refresh(tokens["refresh_token"]).status_code == 400


def test_revoke(client, flow):
    tokens = flow.exchange(flow.code()).json()
    other = flow.register().json()["client_id"]
    for client_id, valid in ((other, True), (flow.client_id, False)):
        data = {"token": tokens["refresh_token"], "client_id": client_id}
        assert client.post("/mcp/revoke", data).status_code == 200
        assert is_valid(client, tokens["access_token"]) is valid


def test_only_post(client):
    for path in ("token", "register", "revoke"):
        assert client.get(f"/mcp/{path}").status_code == 405


# -- registration


def test_register(flow):
    response = flow.register(
        client_name="My\n App",
        redirect_uris=["cursor://callback", "https://app.example/cb", CALLBACK],
        token_endpoint_auth_method="client_secret_basic",
    )
    assert response.status_code == 201
    data = response.json()
    assert data["client_name"] == "My App"
    assert data["redirect_uris"] == ["https://app.example/cb", CALLBACK]
    assert data["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in data


@pytest.mark.parametrize(
    "uris",
    [
        None,
        [],
        "https://app.example/cb",
        [1],
        ["http://app.example/cb"],
        ["https:///cb"],
        ["https://app.example/cb#x"],
        ["https://app.example/a b"],
        ["https://app.example\\@evil.example/"],
        ["javascript:alert(1)"],
        ["data:text/html,x"],
    ],
)
def test_register_refuses_uris(flow, uris):
    response = flow.register(redirect_uris=uris)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


def test_register_limits(client, flow):
    for body in ("", "[]", "{"):
        response = client.post("/mcp/register", body, content_type="application/json")
        assert response.status_code == 400
    statuses = [flow.register().status_code for _ in range(20)]
    assert statuses[-1] == 429


def test_unused_clients_are_forgotten(flow):
    used = flow.client_id
    flow.code()
    unused = flow.register().json()["client_id"]
    Client.objects.update(created=timezone.now() - timedelta(days=2))
    flow.register()
    assert Client.objects.filter(client_id=used).exists()
    assert not Client.objects.filter(client_id=unused).exists()


def test_registration_disabled(client, flow):
    set_config("mcp", "dynamic_registration", "disabled")
    assert flow.register().status_code == 404
    data = client.get("/.well-known/oauth-authorization-server").json()
    assert "registration_endpoint" not in data


def test_server_disabled(client, flow):
    from tracjo.core.components import registry

    registry.disable_component(AuthorizationServer)
    assert flow.ask().status_code == 404
    assert flow.exchange("x").status_code == 404
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    assert client.get("/.well-known/oauth-protected-resource").status_code == 404
    # Personal tokens still work.
    response = client.post("/mcp")
    assert response["WWW-Authenticate"] == 'Bearer scope="read write"'
    _grant, token = create_personal_token(make_user("joe"), "x", "read")
    assert is_valid(client, token)


# -- client ID metadata documents

DOCUMENT_URL = "https://app.example/oauth/client.json"


@pytest.fixture
def document(monkeypatch):
    """The metadata document that the site finds; `fetched` counts."""
    document = {
        "client_id": DOCUMENT_URL,
        "client_name": "Documented",
        "redirect_uris": [CALLBACK],
    }
    fetched = []

    def fetch(url):
        fetched.append(url)
        return document, timedelta(hours=1)

    monkeypatch.setattr(clients, "fetch_metadata", fetch)
    return document, fetched


def test_metadata_document(client, flow, document):
    _document, fetched = document
    page = flow.ask(client_id=DOCUMENT_URL).text
    assert "Connect Documented" in page
    assert "app.example" in page
    code = flow.code(client_id=DOCUMENT_URL)
    tokens = flow.exchange(code, client_id=DOCUMENT_URL).json()
    assert is_valid(client, tokens["access_token"])
    assert fetched == [DOCUMENT_URL]
    Client.objects.update(metadata_expires=timezone.now())
    flow.ask(client_id=DOCUMENT_URL)
    assert len(fetched) == 2


def test_document_is_not_fetched_for_strangers(client, document):
    _document, fetched = document
    Flow(client).ask(client_id=DOCUMENT_URL)
    assert fetched == []


def test_document_about_something_else(flow, document):
    document[0]["client_id"] = "https://app.example/other.json"
    assert flow.ask(client_id=DOCUMENT_URL).status_code == 400


def test_documents_disabled(client, flow, document):
    set_config("mcp", "client_metadata_documents", "disabled")
    assert flow.ask(client_id=DOCUMENT_URL).status_code == 400
    assert document[1] == []
    data = client.get("/.well-known/oauth-authorization-server").json()
    assert data["client_id_metadata_document_supported"] is False
