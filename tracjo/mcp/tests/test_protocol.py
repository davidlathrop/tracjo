"""The HTTP transport and the protocol itself."""

import base64
from typing import Annotated

import pytest
from django.http import HttpResponse

from tracjo.core.components import Component, registry
from tracjo.mcp.api import (
    IMcpPromptProvider,
    IMcpResourceProvider,
    IMcpToolProvider,
    Prompt,
    mcp_tool,
)
from tracjo.mcp.models import Grant
from tracjo.mcp.server import McpModule
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.models import Ticket

from .helpers import META, VERSION, McpClient, connect, make_user, meta, set_config


def legacy(method, params=None, message_id=1):
    message = {"jsonrpc": "2.0", "id": message_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


# -- who may connect


def test_anonymous_is_asked_for_a_token(client):
    response = McpClient(client).request("tools/list")
    assert response.status_code == 401
    assert response["WWW-Authenticate"] == (
        'Bearer scope="read write", resource_metadata='
        '"http://testserver/.well-known/oauth-protected-resource"'
    )


def test_anonymous_with_permission(client):
    PermissionSystem().grant_permission("anonymous", "MCP_ACCESS")
    mcp = McpClient(client)
    assert mcp.tool("get_project_info")["user"] == "anonymous"
    # Anonymous visitors cannot create tickets by default.
    assert "create_ticket" not in mcp.tool_names()


@pytest.mark.parametrize("header", ["Bearer nope", "Bearer", "bearer  "])
def test_invalid_token(client, header):
    response = McpClient(client).request(
        "tools/list", headers={"Authorization": header}
    )
    assert response.status_code == 401
    assert 'error="invalid_token"' in response["WWW-Authenticate"]


def test_permission_is_required(client, joe):
    PermissionSystem().revoke_permission("joe", "MCP_ACCESS")
    response = joe.request("tools/list")
    assert response.status_code == 403
    assert "MCP_ACCESS" in response.json()["error"]["message"]


def test_inactive_user(joe):
    user = make_user("joe")
    user.is_active = False
    user.save()
    assert joe.request("tools/list").status_code == 401


def test_cookies_are_ignored(client, joe):
    """A logged in browser is nobody for the endpoint, or any page could
    send requests through it."""
    client.force_login(make_user("joe"))
    assert McpClient(client).request("tools/list").status_code == 401
    make_user("bob", "MCP_ACCESS")
    assert connect(client, "bob").tool("get_project_info")["user"] == "bob"


def test_foreign_origin(joe):
    for origin in ("https://evil.example", "null"):
        response = joe.request("tools/list", headers={"Origin": origin})
        assert response.status_code == 403
    response = joe.request("tools/list", headers={"Origin": "http://testserver"})
    assert response.status_code == 200


def test_last_use_is_recorded(joe):
    assert Grant.objects.get().last_used is None
    joe.call("tools/list")
    assert Grant.objects.get().last_used is not None


def test_disabled(joe):
    registry.disable_component(McpModule)
    assert joe.request("tools/list").status_code == 404


def test_rate_limit(client, joe):
    set_config("mcp", "rate_limit", "2")
    assert joe.request("tools/list").status_code == 200
    assert joe.request("tools/list").status_code == 200
    response = joe.request("tools/list")
    assert response.status_code == 429
    assert response["Retry-After"] == "60"
    assert connect(client, "bob").request("tools/list").status_code == 200


# -- HTTP


@pytest.mark.parametrize("method", ["get", "delete", "put", "options"])
def test_only_post(client, joe, method):
    response = getattr(client, method)("/mcp", headers=joe.headers())
    assert response.status_code == 405
    assert response["Allow"] == "POST"


def test_content_type(joe):
    assert joe.post("{}", content_type="text/plain").status_code == 415


def test_too_large(joe, settings):
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 10
    assert joe.request("tools/list").status_code == 413


@pytest.mark.parametrize("body", ["{", "\xff", "[" * 100_000])
def test_invalid_json(joe, body):
    response = joe.post(body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32700


@pytest.mark.parametrize(
    "message",
    [
        1,
        {},
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": None, "method": "ping"},
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
        {"jsonrpc": "2.0", "id": 1, "method": 1},
        {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []},
        {"jsonrpc": "2.0", "id": 1, "result": {}},
    ],
)
def test_not_a_request(joe, message):
    response = joe.post(message)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32600


def test_notification(joe):
    response = joe.post({"jsonrpc": "2.0", "method": "notifications/cancelled"})
    assert response.status_code == 202
    assert response.content == b""


def test_missing_meta(joe):
    message = joe.message("tools/list")
    headers = {"MCP-Protocol-Version": VERSION, "Mcp-Method": "tools/list"}
    del message["params"]["_meta"][META + "clientCapabilities"]
    response = joe.post(message, headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32602
    del message["params"]["_meta"]
    response = joe.post(message, headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32602


@pytest.mark.parametrize(
    "headers",
    [
        {"MCP-Protocol-Version": "2025-11-25"},
        {"Mcp-Method": "tools/call"},
    ],
)
def test_header_mismatch(joe, headers):
    response = joe.request("tools/list", headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32020


def test_missing_headers(joe):
    response = joe.post(joe.message("tools/list"))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32020


def test_name_header(joe):
    uri = "trac://wiki/Café"
    params = {"uri": uri}
    encoded = base64.b64encode(uri.encode()).decode()
    good = joe.request("resources/read", params, {"Mcp-Name": f"=?base64?{encoded}?="})
    assert good.json()["error"]["message"] == "Resource not found"
    for value in ("trac://wiki/Other", "=?base64?!?=", "=?base64?/w==?="):
        response = joe.request("resources/read", params, {"Mcp-Name": value})
        assert response.json()["error"]["code"] == -32020


def test_unsupported_version(joe):
    message = {**joe.message("tools/list"), "params": {"_meta": meta("2199-01-01")}}
    headers = {"MCP-Protocol-Version": "2199-01-01", "Mcp-Method": "tools/list"}
    for body in (message, legacy("tools/list")):
        response = joe.post(body, headers)
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["code"] == -32022
        assert error["data"]["requested"] == "2199-01-01"
        assert error["data"]["supported"][:2] == [VERSION, "2025-11-25"]


def test_unknown_method(joe):
    response = joe.request("ping")  # gone from this version
    assert response.status_code == 404
    assert response.json()["error"]["code"] == -32601


def test_internal_error(joe, monkeypatch, caplog):
    def fail(self, ctx):
        raise RuntimeError("secret details")

    monkeypatch.setattr(McpModule, "tools", fail)
    response = joe.request("tools/list")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == -32603
    assert "secret" not in response.text
    assert "secret details" in caplog.text


# -- the current version of the protocol


def test_discover(joe):
    set_config("mcp", "instructions", "Write tickets in French.")
    set_config("project", "name", "Café")
    result = joe.call("server/discover")
    assert result["resultType"] == "complete"
    assert result["supportedVersions"][0] == VERSION
    assert set(result["capabilities"]) == {
        "tools",
        "prompts",
        "resources",
        "completions",
    }
    assert '"Café"' in result["instructions"]
    assert '"joe"' in result["instructions"]
    assert result["instructions"].endswith("Write tickets in French.")
    assert result["_meta"][META + "serverInfo"]["name"] == "tracjo"
    assert result["cacheScope"] == "private"
    assert result["ttlMs"] > 0


@pytest.mark.parametrize(
    "method",
    ["tools/list", "prompts/list", "resources/list", "resources/templates/list"],
)
def test_lists(joe, method):
    result = joe.call(method)
    assert result["resultType"] == "complete"
    assert result["cacheScope"] == "private"
    assert isinstance(result["ttlMs"], int)
    assert result == joe.call(method)  # in a stable order


def test_tool_definitions(admin):
    tools = admin.call("tools/list")["tools"]
    assert len({tool["name"] for tool in tools}) == len(tools) > 25
    for tool in tools:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"
        for schema in tool["inputSchema"]["properties"].values():
            assert schema.get("description"), tool["name"]
    tools = {tool["name"]: tool["annotations"] for tool in tools}
    assert tools["get_ticket"]["readOnlyHint"]
    assert not tools["update_ticket"]["readOnlyHint"]
    assert not tools["update_ticket"]["destructiveHint"]
    assert tools["delete_wiki_page"]["destructiveHint"]


def test_pagination(joe, monkeypatch):
    monkeypatch.setattr("tracjo.mcp.server.PAGE_SIZE", 10)
    names = []
    params = {}
    while True:
        result = joe.call("tools/list", **params)
        names += [tool["name"] for tool in result["tools"]]
        if "nextCursor" not in result:
            break
        assert len(result["tools"]) == 10
        params = {"cursor": result["nextCursor"]}
    monkeypatch.undo()
    assert names == [tool["name"] for tool in joe.call("tools/list")["tools"]]
    for cursor in ("!", "LTE=", 3):
        assert joe.error("tools/list", cursor=cursor)["code"] == -32602


def test_call_errors(joe):
    assert joe.error("tools/call")["code"] == -32602
    error = joe.error("tools/call", name="nope")
    assert error["code"] == -32602
    assert "nope" in error["message"]
    assert joe.error("tools/call", name="search", arguments=[])["code"] == -32602
    result = joe.call("tools/call", name="search", arguments={})
    assert result["isError"]
    assert result["content"][0]["text"] == "Missing argument 'query'."


# -- scopes


def test_personal_token_hides_what_it_does_not_allow(client):
    reader = connect(client, "joe", "TRAC_ADMIN", scope="read")
    names = reader.tool_names()
    assert "get_ticket" in names
    assert not names & {"create_ticket", "delete_wiki_page"}
    error = reader.error("tools/call", name="create_ticket", arguments={"summary": "x"})
    assert error["code"] == -32602
    assert not Ticket.objects.exists()
    writer = connect(client, "joe", scope="write").tool_names()
    assert "create_ticket" in writer
    assert "delete_wiki_page" not in writer


# -- the versions with a handshake


def test_initialize(joe):
    message = legacy(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "old", "version": "1"},
        },
    )
    response = joe.post(message)
    assert response.status_code == 200
    assert "Mcp-Session-Id" not in response
    result = response.json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "tracjo"
    assert "joe" in result["instructions"]
    assert "resultType" not in result
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert joe.post(notification).status_code == 202
    message["params"]["protocolVersion"] = "1999-01-01"
    result = joe.post(message).json()["result"]
    assert result["protocolVersion"] == "2025-11-25"


def test_legacy_requests(joe):
    headers = {"MCP-Protocol-Version": "2025-11-25"}
    result = joe.post(legacy("tools/list"), headers).json()["result"]
    assert set(result) == {"tools"}
    assert joe.post(legacy("ping"), headers).json()["result"] == {}
    arguments = {"name": "get_project_info"}
    result = joe.post(legacy("tools/call", arguments), headers).json()["result"]
    assert result["structuredContent"]["user"] == "joe"
    # Errors are for the JSON-RPC layer: 404 would mean the session is over.
    response = joe.post(legacy("server/discover"), headers)
    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32601
    missing = {"uri": "trac://wiki/Nope"}
    response = joe.post(legacy("resources/read", missing), headers)
    assert response.json()["error"]["code"] == -32002


def test_batch(joe):
    """Only version 2025-03-26, the one assumed without a header, has
    batches."""
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    batch = [legacy("ping", message_id=1), notification, legacy("nope", message_id="b")]
    responses = joe.post(batch).json()
    assert [response["id"] for response in responses] == [1, "b"]
    assert responses[0]["result"] == {}
    assert responses[1]["error"]["code"] == -32601
    assert joe.post([notification]).status_code == 202
    assert joe.post([]).status_code == 400
    response = joe.post(batch, {"MCP-Protocol-Version": "2025-11-25"})
    assert response.status_code == 400


# -- plugins


@pytest.fixture
def plugin():
    class VotePlugin(
        Component, IMcpToolProvider, IMcpResourceProvider, IMcpPromptProvider
    ):
        @mcp_tool("Vote", scope="write", requires="TICKET_APPEND")
        def vote(self, ctx, ticket: Annotated[int, "The ticket."]):
            """Vote for a ticket."""
            ctx.submit(self.refuse if ticket < 0 else self.accept, ticket=ticket)
            return {"ticket": ctx.request.args["ticket"], "user": ctx.request.authname}

        def accept(self, request):
            from django.shortcuts import redirect

            return redirect("/")

        def refuse(self, request):
            from tracjo.utils.html import tag
            from tracjo.web.chrome import add_warning

            add_warning(request, tag("Not ", tag.b("<that>"), " one"))
            return HttpResponse()

        def list_resources(self, ctx):
            yield {"uri": "votes://all", "name": "votes"}

        def read_resource(self, ctx, uri):
            if uri == "votes://all":
                return [{"uri": uri, "text": "42"}]

        def get_mcp_prompts(self):
            yield Prompt("vote", "Vote", "Vote for something", (), lambda ctx: [])

    registry.enable_component(VotePlugin)


def test_plugin(client, plugin):
    joe = connect(client, "joe")
    assert joe.tool("vote", ticket=3) == {"ticket": "3", "user": "joe"}
    result = joe.call("tools/call", name="vote", arguments={"ticket": -1})
    assert result["isError"]
    assert result["content"][0]["text"] == "Not <that> one"
    assert "votes://all" in {
        resource["uri"] for resource in joe.call("resources/list")["resources"]
    }
    contents = joe.call("resources/read", uri="votes://all")["contents"]
    assert contents == [{"uri": "votes://all", "text": "42"}]
    assert joe.call("prompts/get", name="vote")["messages"] == []
    PermissionSystem().grant_permission("anonymous", "MCP_ACCESS")
    assert "vote" not in McpClient(client).tool_names()
