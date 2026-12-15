"""The server as the official SDK sees it: its client checks every message
against the types of the protocol."""

import asyncio
import html
import os
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

from tracjo.mcp.tokens import create_personal_token

from .helpers import make_user

httpx = pytest.importorskip("httpx2")
mcp = pytest.importorskip("mcp")

from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.shared.auth import OAuthClientMetadata  # noqa: E402

MODES = pytest.mark.parametrize(
    ("mode", "version"), [("auto", "2026-07-28"), ("legacy", "2025-11-25")]
)


async def tour(client):
    """Use each part of the protocol."""
    assert client.server_info.name == "tracjo"
    tools = (await client.list_tools()).tools
    assert "create_ticket" in {tool.name for tool in tools}
    result = await client.call_tool("create_ticket", {"summary": "Café"})
    assert not result.is_error
    number = result.structured_content["id"]
    assert (await client.call_tool("get_ticket", {"ticket": 999})).is_error
    for resource in (await client.list_resources()).resources[:3]:
        assert (await client.read_resource(resource.uri)).contents
    assert (await client.list_resource_templates()).resource_templates
    (content,) = (await client.read_resource(f"trac://ticket/{number}")).contents
    assert "Café" in content.text
    with pytest.raises(mcp.MCPError, match="Resource not found"):
        await client.read_resource("trac://wiki/Nope")
    assert len((await client.list_prompts()).prompts) == 4
    prompt = await client.get_prompt("triage_ticket", {"ticket": str(number)})
    assert len(prompt.messages) == 2


@MODES
def test_http(live_server, mode, version):
    _grant, token = create_personal_token(make_user("joe", "MCP_ACCESS"), "x", "write")

    async def run():
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(headers=headers, timeout=30) as http_client:
            transport = streamable_http_client(
                f"{live_server.url}/mcp", http_client=http_client
            )
            async with mcp.Client(transport, mode=mode) as client:
                assert client.protocol_version == version
                await tour(client)

    asyncio.run(run())


def test_oauth(live_server):
    """From the address of the endpoint alone to a tool that needs a wider
    scope than the first one granted."""
    user = make_user("joe", "MCP_ACCESS", "WIKI_ADMIN")
    user.set_password("secret")
    user.save()
    consents = []
    answer = {}

    class Storage:
        tokens = info = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens):
            self.tokens = tokens

        async def get_client_info(self):
            return self.info

        async def set_client_info(self, info):
            self.info = info

    async def run():
        async with httpx.AsyncClient(timeout=30) as browser:

            def form(page):
                fields = re.findall(
                    r'<input type="hidden" name="([^"]*)" value="([^"]*)"', page
                )
                return {name: html.unescape(value) for name, value in fields}

            async def open_browser(url):
                response = await browser.get(url)
                if response.status_code == 302:
                    login = live_server.url + response.headers["location"]
                    page = (await browser.get(login)).text
                    data = form(page.partition('id="trac-login"')[2])
                    data.update(username="joe", password="secret")
                    response = await browser.post(f"{live_server.url}/login", data=data)
                    back = live_server.url + response.headers["location"]
                    response = await browser.get(back)
                page = response.text.partition('id="mcp-authorize"')[2]
                (scope,) = re.findall(r'value="(\w+)" checked', page)
                consents.append(scope)
                data = {**form(page), "granted_scope": scope, "approve": "1"}
                url = f"{live_server.url}/mcp/authorize"
                response = await browser.post(url, data=data)
                query = parse_qs(urlsplit(response.headers["location"]).query)
                answer.update((name, query[name][0]) for name in query)

            async def wait_for_answer():
                return AuthorizationCodeResult(**answer)

            auth = OAuthClientProvider(
                f"{live_server.url}/mcp",
                OAuthClientMetadata(
                    client_name="SDK", redirect_uris=["http://localhost:9/callback"]
                ),
                Storage(),
                open_browser,
                wait_for_answer,
            )
            async with httpx.AsyncClient(auth=auth, timeout=30) as http_client:
                transport = streamable_http_client(
                    f"{live_server.url}/mcp", http_client=http_client
                )
                async with mcp.Client(transport) as client:
                    await tour(client)
                    page = {"name": "Page", "text": "x"}
                    await client.call_tool("write_wiki_page", page)
                    assert consents == ["write"]
                    result = await client.call_tool(
                        "delete_wiki_page", {"name": "Page"}
                    )
                    assert not result.is_error
                    assert consents == ["write", "admin"]

    asyncio.run(run())


@MODES
def test_stdio(tmp_path, mode, version):
    """The command, run by the client."""
    env = {
        **os.environ,
        "TRACJO_ENV_DIR": str(tmp_path / "env"),
        "TRACJO_DATABASE": "sqlite:db/tracjo.db",
        "DJANGO_SETTINGS_MODULE": "tracjo.conf.settings",
    }
    command = [sys.executable, "-m", "tracjo.console"]
    setup = ["initenv", "Test"], ["permission", "add", "anonymous", "TICKET_CREATE"]
    for args in setup:
        subprocess.run([*command, *args], env=env, check=True, capture_output=True)

    async def run():
        server = mcp.StdioServerParameters(
            command=command[0], args=[*command[1:], "mcp", "serve"], env=env
        )
        async with mcp.Client(server, mode=mode) as client:
            assert client.protocol_version == version
            await tour(client)

    asyncio.run(run())
