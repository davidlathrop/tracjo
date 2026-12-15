"""A small MCP client for the tests, on Django's test client."""

import json

from django.contrib.auth import get_user_model

from tracjo.core.config import config
from tracjo.mcp.tokens import create_personal_token
from tracjo.perm.api import PermissionSystem

VERSION = "2026-07-28"
META = "io.modelcontextprotocol/"


def meta(version=VERSION, capabilities=None):
    return {
        META + "protocolVersion": version,
        META + "clientCapabilities": capabilities or {},
        META + "clientInfo": {"name": "tests", "version": "1"},
    }


def make_user(username, *actions):
    """Create an account with permissions."""
    user, _created = get_user_model().objects.get_or_create(username=username)
    for action in actions:
        PermissionSystem().grant_permission(username, action)
    return user


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


class ToolError(Exception):
    """A tool reported an error."""


class McpClient:
    """Sends MCP requests to the site as an application would.

    :param token: the token to send, or `None`
    :param capabilities: the capabilities to declare
    """

    def __init__(self, client, token=None, capabilities=None):
        self.client = client
        self.token = token
        self.capabilities = capabilities or {}

    def headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def post(self, message, headers=None, **kwargs):
        """Post a message as it is; return the HTTP response."""
        body = message if isinstance(message, (str, bytes)) else json.dumps(message)
        kwargs.setdefault("content_type", "application/json")
        return self.client.post(
            "/mcp", body, headers={**self.headers(), **(headers or {})}, **kwargs
        )

    def message(self, method, params=None, message_id=1):
        params = {**(params or {}), "_meta": meta(capabilities=self.capabilities)}
        return {"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}

    def request(self, method, params=None, headers=None):
        """Make a well-formed request; return the HTTP response."""
        all_headers = {"MCP-Protocol-Version": VERSION, "Mcp-Method": method}
        name = (params or {}).get("name") or (params or {}).get("uri")
        if method in ("tools/call", "prompts/get", "resources/read"):
            all_headers["Mcp-Name"] = name
        return self.post(
            self.message(method, params), {**all_headers, **(headers or {})}
        )

    def call(self, method, **params):
        """Make a request and return its result."""
        response = self.request(method, params)
        data = response.json()
        assert "result" in data, data
        return data["result"]

    def error(self, method, **params):
        """Make a request that fails and return the JSON-RPC error."""
        return self.request(method, params).json()["error"]

    def tool(self, name, /, **arguments):
        """Call a tool and return its data; raises `ToolError`."""
        result = self.call("tools/call", name=name, arguments=arguments)
        if result["isError"]:
            raise ToolError(result["content"][0]["text"])
        return result["structuredContent"]

    def tool_names(self):
        return {tool["name"] for tool in self.call("tools/list")["tools"]}


def connect(client, username, *actions, scope="admin", **kwargs):
    """Return an `McpClient` with a token of a user who has MCP_ACCESS and
    the given permissions."""
    user = make_user(username)
    granted = PermissionSystem().get_user_permissions(username)
    make_user(username, *{"MCP_ACCESS", *actions} - set(granted))
    _grant, token = create_personal_token(user, "tests", scope)
    return McpClient(client, token, **kwargs)
