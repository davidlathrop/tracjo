import re
from datetime import timedelta

from django.utils import timezone

from tracjo.core.components import registry
from tracjo.mcp.models import Client, Grant, Token
from tracjo.mcp.server import McpModule
from tracjo.mcp.tokens import create_personal_token
from tracjo.perm.api import PermissionSystem

from .helpers import McpClient, make_user


def test_panel_is_for_those_who_have_access(client):
    assert "/prefs/mcp" not in client.get("/prefs").text
    client.force_login(make_user("joe"))
    assert "/prefs/mcp" not in client.get("/prefs").text
    assert client.get("/prefs/mcp").status_code == 404
    PermissionSystem().grant_permission("joe", "MCP_ACCESS")
    assert "/prefs/mcp" in client.get("/prefs").text
    page = client.get("/prefs/mcp").text
    assert '<code id="mcp-endpoint">http://testserver/mcp</code>' in page
    registry.disable_component(McpModule)
    assert client.get("/prefs/mcp").status_code == 404


def create(client, **data):
    data = {"name": "Script", "scope": "read", "lifetime": "30", "create": "1", **data}
    return client.post("/prefs/mcp", data)


def test_create_token(client):
    client.force_login(make_user("joe", "MCP_ACCESS"))
    page = create(client).text
    (token,) = re.findall(r"<code>(tracjo_[\w-]+)</code>", page)
    mcp = McpClient(client, token)
    assert mcp.tool("get_project_info")["user"] == "joe"
    assert "create_ticket" not in mcp.tool_names()
    expires = Token.objects.get().expires - timezone.now()
    assert timedelta(days=29) < expires <= timedelta(days=30)
    # It is shown only once.
    page = client.get("/prefs/mcp").text
    assert "Script" in page
    assert token not in page
    create(client, lifetime="0")
    assert Token.objects.latest("pk").expires is None


def test_create_token_errors(client):
    client.force_login(make_user("joe", "MCP_ACCESS"))
    assert create(client, scope="root").status_code == 400
    assert create(client, lifetime="5000").status_code == 400
    assert create(client, name="  ").status_code == 302
    assert "Give the token a name" in client.get("/prefs/mcp").text
    assert not Grant.objects.exists()


def test_revoke(client):
    joe, bob = make_user("joe", "MCP_ACCESS"), make_user("bob", "MCP_ACCESS")
    mine, token = create_personal_token(joe, "<Mine>", "read")
    other, _token = create_personal_token(bob, "Other", "read")
    application = Grant.objects.create(
        user=joe,
        client=Client.objects.create(client_id="x", name="App"),
        name="App",
        scope="write",
    )
    client.force_login(joe)
    page = client.get("/prefs/mcp").text
    assert "&lt;Mine&gt;" in page
    assert "App" in page
    assert "Other" not in page
    data = {"revoke": "1", "sel": [mine.pk, other.pk]}
    assert client.post("/prefs/mcp", data).status_code == 302
    assert set(Grant.objects.all()) == {other, application}
    assert McpClient(client, token).request("tools/list").status_code == 401


def test_expired_token_is_listed(client):
    joe = make_user("joe", "MCP_ACCESS")
    create_personal_token(joe, "Old", "read", timedelta(days=-1))
    client.force_login(joe)
    assert ">expired<" in client.get("/prefs/mcp").text
