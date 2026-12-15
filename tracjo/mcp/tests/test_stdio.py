"""The stdio transport and the ``mcp`` command."""

import io
import json
import sys
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from tracjo.core.cache import CacheManager, key_to_id
from tracjo.core.management.base import AdminCommandError
from tracjo.mcp.api import Principal
from tracjo.mcp.models import Grant, Token
from tracjo.mcp.server import request_scope
from tracjo.mcp.stdio import StdioServer
from tracjo.perm.api import DefaultPermissionPolicy
from tracjo.perm.models import PermissionRule
from tracjo.tickets.models import Ticket

from .helpers import McpClient, make_user, meta, set_config


def request(method, message_id=1, **params):
    params["_meta"] = meta()
    return {"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}


def serve(*messages, user="joe", scope="write"):
    """Return what the server answers to messages."""
    lines = [
        (message if isinstance(message, str) else json.dumps(message)) + "\n"
        for message in messages
    ]
    stdout = io.StringIO()
    StdioServer(Principal(make_user(user), scope), lines, stdout).run()
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def serve_in_turns(*steps):
    """Drive the server by hand: give it the messages, call the functions,
    and have it look for changes after each of these."""
    stdout = io.StringIO()
    server = StdioServer(Principal(make_user("joe"), "write"), [], stdout)
    for step in steps:
        with request_scope():
            if callable(step):
                step()
                server.poll()
            else:
                server.receive(json.dumps(step))
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def test_requests():
    """The user needs no MCP_ACCESS: whoever runs the command has access to
    everything already."""
    discover, info, ticket = serve(
        request("server/discover", 1),
        "",
        request("tools/call", "b", name="get_project_info", arguments={}),
        request("tools/call", 3, name="create_ticket", arguments={"summary": "é\n"}),
    )
    assert discover["result"]["capabilities"]["resources"]["subscribe"] is True
    assert info["id"] == "b"
    assert info["result"]["structuredContent"]["user"] == "joe"
    number = ticket["result"]["structuredContent"]["id"]
    assert Ticket.fetch(number)["reporter"] == "joe"


def test_base_url():
    set_config("trac", "base_url", "https://example.org/trac")
    (info,) = serve(request("tools/call", name="get_project_info", arguments={}))
    url = info["result"]["structuredContent"]["url"]
    assert url == "https://example.org/trac"


def test_scope():
    (listed,) = serve(request("tools/list"), scope="read")
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert "get_ticket" in names
    assert "create_ticket" not in names


def test_legacy():
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
    }
    before, initialized, listed, listen = serve(
        {"jsonrpc": "2.0", "id": 0, "method": "ping"},
        initialize,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "subscriptions/listen"},
    )
    assert before["result"] == {}
    assert initialized["result"]["protocolVersion"] == "2024-11-05"
    assert set(listed["result"]) == {"tools"}
    assert listen["error"]["code"] == -32601


def test_errors():
    responses = serve(
        "{",
        {"jsonrpc": "2.0"},
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        request("nope", 2),
        {**request("tools/list", 3), "params": {"_meta": meta("2199-01-01")}},
        request("subscriptions/listen", 4, notifications=[]),
        request("tools/list", 5),
    )
    codes = [response.get("error", {}).get("code") for response in responses]
    assert codes == [-32700, -32600, -32602, -32601, -32022, -32602, None]
    assert [response["id"] for response in responses] == [None, None, 1, 2, 3, 4, 5]


def test_changes_made_elsewhere_are_seen(monkeypatch):
    """The process lives long: it must not keep the permissions it read."""
    monkeypatch.setattr(DefaultPermissionPolicy, "CACHE_EXPIRY", -1)

    def names(response):
        return {tool["name"] for tool in response["result"]["tools"]}

    def revoke():
        """Do what another process does: this one is not told."""
        rules = PermissionRule.objects.filter(action="TICKET_CREATE")
        rules._raw_delete(rules.db)
        key = "tracjo.perm.api.DefaultPermissionStore._all_permissions"
        CacheManager().invalidate(key_to_id(key))

    before, after = serve_in_turns(request("tools/list"), revoke, request("tools/list"))
    assert "create_ticket" in names(before)
    assert "create_ticket" not in names(after)


def test_input_that_cannot_be_read():
    def lines():
        yield json.dumps(request("tools/list")) + "\n"
        raise OSError("gone")

    stdout = io.StringIO()
    StdioServer(Principal(make_user("joe"), "read"), lines(), stdout).run()
    assert json.loads(stdout.getvalue())["id"] == 1


def test_subscription():
    ticket = Ticket()
    ticket.populate({"summary": "x"})
    ticket.insert()
    uri = f"trac://ticket/{ticket.id}"

    def change():
        Ticket.fetch(ticket.id).save_changes("bob", "a comment")

    def nothing():
        pass

    uris = [uri, "trac://ticket/999", "trac://project"]
    listen = request(
        "subscriptions/listen", "s", notifications={"resourceSubscriptions": uris}
    )
    cancel = {
        "jsonrpc": "2.0",
        "method": "notifications/cancelled",
        "params": {"requestId": "s"},
    }
    acknowledged, *rest = serve_in_turns(listen, nothing, change, cancel, change)
    subscription = {"io.modelcontextprotocol/subscriptionId": "s"}
    assert acknowledged["params"] == {
        "notifications": {"resourceSubscriptions": [uri]},
        "_meta": subscription,
    }
    assert rest == [
        {
            "jsonrpc": "2.0",
            "method": "notifications/resources/updated",
            "params": {"uri": uri, "_meta": subscription},
        }
    ]


def test_nothing_to_subscribe_to():
    listen = request("subscriptions/listen", 7, notifications={})
    acknowledged, closed = serve(listen)
    assert acknowledged["params"]["notifications"] == {}
    assert closed["id"] == 7
    assert closed["result"]["resultType"] == "complete"


# -- the command


def test_serve_command(monkeypatch):
    make_user("joe")
    stdin = io.TextIOWrapper(
        io.BytesIO(
            json.dumps(
                request("tools/call", name="get_project_info", arguments={})
            ).encode()
        )
    )
    output = io.BytesIO()
    stdout = io.TextIOWrapper(output)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    call_command("mcp", "serve", "--user", "joe")
    assert sys.stdout is stdout
    response = json.loads(output.getvalue())
    assert response["result"]["structuredContent"]["user"] == "joe"
    with pytest.raises(AdminCommandError, match="no active user 'nobody'"):
        call_command("mcp", "serve", "--user", "nobody")


def test_token_commands(client):
    make_user("joe", "MCP_ACCESS")

    def run(*args):
        out = io.StringIO()
        call_command("mcp", *args, stdout=out)
        return out.getvalue()

    token = run("add_token", "joe", "cron", "--scope", "write", "--days", "7").strip()
    assert "create_ticket" in McpClient(client, token).tool_names()
    assert Token.objects.get().expires < timezone.now() + timedelta(days=7)
    run("add_token", "joe", "forever", "--days", "0")
    assert Token.objects.latest("pk").expires is None
    listing = run("list")
    assert "cron" in listing
    assert token not in listing
    make_user("bob")
    assert "cron" not in run("list", "bob")
    run("revoke", str(Grant.objects.get(name="cron").pk))
    assert [grant.name for grant in Grant.objects.all()] == ["forever"]
    for args in (("revoke", "999"), ("add_token", "nobody", "x"), ("list", "nobody")):
        with pytest.raises(AdminCommandError):
            run(*args)
