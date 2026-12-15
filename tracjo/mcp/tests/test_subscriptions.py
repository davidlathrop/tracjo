"""The streams of change notifications over HTTP."""

import asyncio
import functools
import json

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.test import AsyncClient

from tracjo.mcp.models import Grant
from tracjo.mcp.server import Subscription
from tracjo.mcp.tokens import create_personal_token
from tracjo.perm.api import PermissionSystem
from tracjo.wiki.models import WikiPage

from .helpers import VERSION, McpClient, make_user, set_config


def run(test):
    """Run an asynchronous test. What it does with the database is done in
    this thread, hence in the transaction of the test."""

    @functools.wraps(test)
    def wrapper(*args, **kwargs):
        async_to_sync(test)(*args, **kwargs)

    return wrapper


def save_page(name, text):
    page = WikiPage.fetch(name)
    page.text = text
    page.save_changes("bob", "")


def grant(action):
    PermissionSystem().grant_permission("joe", action)


def revoke(username, action):
    PermissionSystem().revoke_permission(username, action)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(Subscription, "INTERVAL", 0.02)


@pytest.fixture
def token(site):
    return create_personal_token(make_user("joe", "MCP_ACCESS"), "x", "write")[1]


class Stream:
    """Opens a subscription and reads its messages."""

    def __init__(self, token, **notifications):
        self.mcp = McpClient(None, token)
        self.notifications = notifications

    async def __aenter__(self):
        message = self.mcp.message(
            "subscriptions/listen", {"notifications": self.notifications}, "listen-1"
        )
        headers = {
            **self.mcp.headers(),
            "MCP-Protocol-Version": VERSION,
            "Mcp-Method": "subscriptions/listen",
        }
        self.response = await AsyncClient().post(
            "/mcp",
            json.dumps(message),
            content_type="application/json",
            headers=headers,
        )
        assert self.response.status_code == 200
        assert self.response["Content-Type"] == "text/event-stream"
        assert self.response["X-Accel-Buffering"] == "no"
        self.events = aiter(self.response.streaming_content)
        return self

    async def __aexit__(self, *exc_info):
        await self.events.aclose()

    async def next(self):
        """Return the next message, or `None` at the end."""
        async with asyncio.timeout(5):
            while True:
                try:
                    event = (await anext(self.events)).decode()
                except StopAsyncIteration:
                    return None
                if not event.startswith(":"):
                    break
        _event, data, _, _ = event.split("\n")
        message = json.loads(data.removeprefix("data: "))
        meta = message.get("params", message.get("result"))["_meta"]
        assert meta == {"io.modelcontextprotocol/subscriptionId": "listen-1"}
        return message


@run
async def test_changes(token):
    await sync_to_async(save_page)("Page", "one")
    uri = "trac://wiki/Page"
    async with Stream(
        token,
        resourceSubscriptions=[uri, "trac://wiki/Nope", uri],
        resourcesListChanged=True,
        toolsListChanged=True,
    ) as stream:
        message = await stream.next()
        assert message["method"] == "notifications/subscriptions/acknowledged"
        assert message["params"]["notifications"] == {
            "toolsListChanged": True,
            "resourcesListChanged": True,
            "resourceSubscriptions": [uri],
        }
        await sync_to_async(save_page)("Page", "two")
        message = await stream.next()
        assert message["method"] == "notifications/resources/updated"
        assert message["params"]["uri"] == uri
        await sync_to_async(save_page)("Other", "x")
        message = await stream.next()
        assert message["method"] == "notifications/resources/list_changed"
        await sync_to_async(grant)("WIKI_ADMIN")
        message = await stream.next()
        assert message["method"] == "notifications/tools/list_changed"


@run
async def test_only_what_was_asked_for(token):
    await sync_to_async(save_page)("Page", "one")
    async with Stream(token, toolsListChanged=True) as stream:
        await stream.next()
        await sync_to_async(save_page)("Page", "two")
        await sync_to_async(grant)("WIKI_ADMIN")
        message = await stream.next()
        assert message["method"] == "notifications/tools/list_changed"


@run
async def test_access_revoked(token):
    """A stream does not outlive the right to have it."""
    for end in (
        Grant.objects.all().delete,
        lambda: revoke("joe", "MCP_ACCESS"),
    ):
        async with Stream(token, toolsListChanged=True) as stream:
            await stream.next()
            await sync_to_async(end)()
            message = await stream.next()
            assert message["result"]["resultType"] == "complete"
            assert message["id"] == "listen-1"
            assert await stream.next() is None
        user = await sync_to_async(make_user)("joe")
        _grant, token = await sync_to_async(create_personal_token)(user, "x", "read")


@run
async def test_page_no_longer_viewable(token):
    await sync_to_async(save_page)("Page", "one")
    async with Stream(token, resourceSubscriptions=["trac://wiki/Page"]) as stream:
        await stream.next()
        await sync_to_async(revoke)("anonymous", "WIKI_VIEW")
        message = await stream.next()
        assert message["method"] == "notifications/resources/updated"


def test_wsgi(client, joe):
    """A stream would hold a thread there: nothing is agreed on."""
    save_page("Page", "one")
    capabilities = joe.call("server/discover")["capabilities"]
    assert capabilities["tools"] == {}
    assert capabilities["resources"] == {}
    notifications = {"resourceSubscriptions": ["trac://wiki/Page"]}
    response = joe.request("subscriptions/listen", {"notifications": notifications})
    assert response["Content-Type"] == "text/event-stream"
    acknowledged, closed = response.content.decode().strip().split("\n\n")
    assert '"notifications":{}' in acknowledged
    assert '"resultType":"complete"' in closed


def test_invalid_subscription(joe):
    for notifications in (
        [],
        {"resourceSubscriptions": "x"},
        {"resourceSubscriptions": [1]},
    ):
        error = joe.error("subscriptions/listen", notifications=notifications)
        assert error["code"] == -32602


@run
async def test_keep_alive(token, monkeypatch):
    monkeypatch.setattr("tracjo.mcp.web_ui.KEEP_ALIVE", 0.05)
    async with Stream(token, toolsListChanged=True) as stream:
        await stream.next()
        async with asyncio.timeout(5):
            assert (await anext(stream.events)).startswith(b":")


@run
async def test_configuration_changes_are_seen(token):
    async with Stream(token, toolsListChanged=True) as stream:
        await stream.next()
        await sync_to_async(set_config)(
            "components", "tracjo.mcp.tools.wiki.*", "disabled"
        )
        assert (await stream.next())["method"] == "notifications/tools/list_changed"
