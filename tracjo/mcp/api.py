"""The Model Context Protocol (MCP) interface of the site, for plugins.

MCP lets AI applications use the site on behalf of a user: they call
*tools*, read *resources* and offer *prompts*. Each comes from components
implementing the interfaces of this module, so that plugins can add theirs::

    class VoteTools(Component, IMcpToolProvider):

        @mcp_tool(title="Vote for a ticket", scope="write", requires="VOTE")
        def vote(self, ctx, ticket: Annotated[int, "Number of the ticket."]):
            '''Vote for a ticket on behalf of the user.'''
            ctx.perm("ticket", ticket).require("VOTE")
            ...
            return {"ticket": ticket, "votes": votes}

The name, the description and the arguments of the tool are those of the
method. What it returns is sent as JSON. `TracError` and the errors deriving
from it (`ResourceNotFound`, `PermissionDenied`...) are reported to the
application, for the model to correct its call.

`McpContext` is what tools, resources and prompts know of the request. Its
`request` has the attributes that Trac code expects (``perm``, ``authname``,
``href``, ``args``...), so that components written for the web pages can be
used as they are.
"""

import dataclasses
import inspect
from collections.abc import Callable
from typing import Any

from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import get_script_prefix
from django.utils.datastructures import MultiValueDict
from django.utils.module_loading import import_string

from tracjo.accounts.prefs import RequestPreferences
from tracjo.core.components import Interface, registry
from tracjo.core.exceptions import TracError
from tracjo.perm.api import PermissionCache
from tracjo.perm.backends import authname_of
from tracjo.utils.datefmt import utc
from tracjo.utils.html import plaintext, to_fragment
from tracjo.utils.text import obfuscate_email_address
from tracjo.web.api import RequestArgs
from tracjo.web.chrome import Chrome
from tracjo.web.main import RequestDispatcher
from tracjo.web.middleware import TracRequestMiddleware

from .schema import signature_schema

__all__ = [
    "SCOPES",
    "IMcpPromptProvider",
    "IMcpResourceProvider",
    "IMcpToolProvider",
    "InputRequired",
    "McpContext",
    "McpRequest",
    "Principal",
    "Prompt",
    "Tool",
    "ToolResult",
    "iso",
    "mcp_tool",
    "message_text",
    "scope_includes",
]

#: What a token allows, each scope including those before it: to read, to
#: create and change, to delete for good. The permissions of the user apply
#: in any case.
SCOPES = ("read", "write", "admin")


def scope_includes(scope, required):
    """Whether a token of that `scope` allows what requires `required`."""
    return SCOPES.index(scope) >= SCOPES.index(required)


def iso(date):
    """Return a date as MCP results give them: ISO 8601, in UTC."""
    return date.astimezone(utc).isoformat().replace("+00:00", "Z") if date else None


def message_text(message):
    """Return the text of an error message, which may be markup."""
    return plaintext(str(to_fragment(message)), keeplinebreaks=False).strip()


class InputRequired(Exception):
    """The user must be asked something before the call can be carried
    out. `requests` maps names to MCP requests (``elicitation/create``)."""

    def __init__(self, requests):
        super().__init__()
        self.requests = requests


@dataclasses.dataclass
class Principal:
    """Whom a request is made for, and what its token allows."""

    user: Any
    scope: str
    #: Whether the application can obtain a wider scope from the user.
    extensible: bool = False


class McpRequest(HttpRequest):
    """A request of `user` as the middleware prepares them for Trac's code,
    carrying nothing of the HTTP request it may come from: no cookie, no
    form data."""

    def __init__(self, user, scheme="http", host="localhost", remote_addr=""):
        super().__init__()
        self._mcp_scheme = scheme
        self._mcp_host = host
        self.method = "POST"
        self.path_info = "/mcp"
        self.path = get_script_prefix().rstrip("/") + self.path_info
        self.META["REMOTE_ADDR"] = remote_addr
        self.session = SessionStore()  # kept in memory, never sent
        self.user = user
        self.authname = authname_of(user)
        self.perm = PermissionCache(self.authname)
        self.prefs = RequestPreferences(self)
        TracRequestMiddleware.prepare(self, RequestDispatcher())

    def _get_scheme(self):
        return self._mcp_scheme

    def get_host(self):
        return self._mcp_host


@dataclasses.dataclass
class McpContext:
    """What is known of the MCP request being processed."""

    request: HttpRequest
    principal: Principal
    #: The version of the protocol the application speaks.
    version: str
    #: The capabilities of the application.
    capabilities: dict = dataclasses.field(default_factory=dict)
    #: The answers of the user to what `InputRequired` asked.
    responses: dict = dataclasses.field(default_factory=dict)
    #: Whether the transport can notify the application of changes.
    can_subscribe: bool = False

    @property
    def perm(self):
        return self.request.perm

    def _play(self, process_request, method, files, args):
        request = self.request
        request.method = method
        request.args = RequestArgs(
            (name, value if isinstance(value, list) else str(value))
            for name, value in args.items()
            if value is not None
        )
        request.FILES = MultiValueDict({k: [v] for k, v in (files or {}).items()})
        for messages in (request.chrome["warnings"], request.chrome["notices"]):
            messages.clear()
        return process_request(request)

    def visit(self, process_request, **args):
        """Have a module of the site prepare a page: call `process_request`
        with `args` as the request arguments (those that are `None` left
        out), and return its response, whose ``context_data`` has what the
        page would show."""
        return self._play(process_request, "GET", None, args)

    def submit(self, process_request, files=None, **args):
        """Submit a form to a module of the site, and return the redirect
        that says it succeeded.

        This is how tools change things, so that they follow the rules of
        the web pages whatever the configuration and the plugins are.

        :raises TracError: if the form is not accepted, with the warnings
            that the page would show
        """
        response = self._play(process_request, "POST", files, args)
        if not isinstance(response, HttpResponseRedirect):
            raise TracError(
                " ".join(self.warnings) or "The site did not accept the change."
            )
        return response

    @property
    def warnings(self):
        """The warnings that the last page or form added, as text."""
        return [message_text(text) for text in self.request.chrome["warnings"]]

    def author(self, name, resource=None):
        """Return the name of a user, or a list of them, with the e-mail
        addresses hidden from those who may not see them."""
        chrome = Chrome()
        if not name or chrome.show_email_addresses:
            return name or None
        if "EMAIL_VIEW" in (self.perm(resource) if resource else self.perm):
            return name
        return ", ".join(map(obfuscate_email_address, chrome.cc_list(name)))

    def confirm(self, question):
        """Have the user confirm an operation that cannot be undone.

        Returns if they do. Applications that cannot ask the user on behalf
        of the site are trusted to have the calls of destructive tools
        approved, as the protocol recommends.
        """
        elicitation = self.capabilities.get("elicitation")
        if elicitation is None or (elicitation and "form" not in elicitation):
            return
        answer = self.responses.get("confirm")
        if not isinstance(answer, dict):
            raise InputRequired(
                {
                    "confirm": {
                        "method": "elicitation/create",
                        "params": {
                            "mode": "form",
                            "message": question,
                            "requestedSchema": {"type": "object", "properties": {}},
                        },
                    }
                }
            )
        if answer.get("action") != "accept":
            raise TracError("The user did not confirm. Nothing was changed.")


# -- tools


@dataclasses.dataclass
class ToolResult:
    """The result of a tool that returns more than data: `content` is a
    list of MCP content blocks (text, image, embedded resource)."""

    content: list
    data: dict | None = None


@dataclasses.dataclass(frozen=True)
class Tool:
    """A function that applications can call."""

    name: str
    title: str
    description: str
    #: Called with the context and the arguments.
    function: Callable
    #: The JSON Schema of the arguments.
    schema: dict
    #: The scope that tokens need.
    scope: str = "read"
    #: The action that users need, or several of which they need one: the
    #: tool is not offered to the others. This does not replace the checks on
    #: what the tool accesses, which it does itself.
    requires: str | tuple = ()
    #: The realm of the resources for which the user needs that action.
    realm: str | None = None
    #: Whether calling the tool again with the same arguments does nothing
    #: more.
    idempotent: bool = False
    #: Whether the tool may remove or replace things, not only add some.
    destructive: bool = False
    #: The component, or its dotted name, without which the tool is not
    #: offered.
    module: Any = None

    def definition(self):
        """Return the tool as ``tools/list`` describes it."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.scope == "read",
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent or self.scope == "read",
                "openWorldHint": False,
            },
        }

    def is_available(self, ctx):
        """Whether the tool can be of use to the user."""
        if not is_component_enabled(self.module):
            return False
        perm = ctx.perm(self.realm) if self.realm else ctx.perm
        actions = (self.requires,) if isinstance(self.requires, str) else self.requires
        return not actions or any(action in perm for action in actions)


def is_component_enabled(component):
    """Whether a component, given as a class or by its dotted name, can be
    imported and is enabled. `None` stands for what needs no component."""
    if isinstance(component, str):
        try:
            component = import_string(component)
        except ImportError:  # an optional component lacking its library
            return False
    return component is None or registry.is_enabled(component)


def mcp_tool(title, **options):
    """Make a method of an `IMcpToolProvider` a tool. `options` are the
    attributes of `Tool`: ``scope``, ``requires``, ``realm``,
    ``idempotent``, ``destructive`` and ``module``."""

    def decorator(method):
        method.mcp_tool = {
            "name": method.__name__,
            "title": title,
            "description": inspect.getdoc(method),
            "schema": signature_schema(method),
            **options,
        }
        return method

    return decorator


class IMcpToolProvider(Interface):
    """Extension point interface for components that provide tools."""

    #: The component whose features the tools give access to, if any: they
    #: are only offered when it is enabled.
    mcp_module = None

    #: The realm of the resources the tools are about, if any.
    mcp_realm = None

    def get_mcp_tools(self):
        """Return the tools, as `Tool` objects in a stable order.

        By default, they are the methods marked with `mcp_tool`.
        """
        for name in vars(type(self)):
            method = getattr(self, name)
            options = getattr(method, "mcp_tool", None)
            if options is not None:
                defaults = {"module": self.mcp_module, "realm": self.mcp_realm}
                yield Tool(function=method, **{**defaults, **options})


# -- resources


class IMcpResourceProvider(Interface):
    """Extension point interface for components that provide resources:
    documents named by a URI, that applications read as context."""

    def list_resources(self, ctx):
        """Yield the resources worth listing that the user may view, in a
        stable order, as ``resources/list`` describes them: dicts with at
        least ``uri`` and ``name``."""
        return ()

    def list_resource_templates(self, ctx):
        """Yield the templates of the URIs of the resources, as
        ``resources/templates/list`` describes them."""
        return ()

    def read_resource(self, ctx, uri):
        """Return the contents of a resource, a list of dicts with ``uri``,
        ``mimeType`` and ``text`` or ``blob``, or `None` if the URI is not
        one of this provider.

        :raises ResourceNotFound: if there is no such resource
        :raises PermissionDenied: if the user may not view it
        """
        return None

    def get_resource_state(self, ctx, uri):
        """Return a value that is different once the resource has changed,
        or `None` if its changes cannot be followed. It is called every
        few seconds for the resources that applications subscribe to."""
        return None

    def complete_resource(self, ctx, template, argument, value):
        """Return the values starting with `value` that an argument of a
        URI template can take, or `None` if the template is not one of
        this provider."""
        return None


# -- prompts


@dataclasses.dataclass(frozen=True)
class Prompt:
    """A template of messages that users can send to a model."""

    name: str
    title: str
    description: str
    #: ``(name, description, required)`` for each argument.
    arguments: tuple
    #: Called with the context and the arguments, which are strings; returns
    #: the list of MCP content blocks of the message.
    function: Callable
    #: The component without which the prompt is not offered.
    module: Any = None
    #: As for `Tool`.
    requires: str | tuple = ()
    realm: str | None = None
    #: Called with the context, the name of an argument and the beginning
    #: of its value; returns the possible values.
    complete: Callable | None = None

    def definition(self):
        """Return the prompt as ``prompts/list`` describes it."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "arguments": [
                {"name": name, "description": description, "required": required}
                for name, description, required in self.arguments
            ],
        }

    is_available = Tool.is_available


class IMcpPromptProvider(Interface):
    """Extension point interface for components that provide prompts."""

    def get_mcp_prompts(self):
        """Return the prompts, as `Prompt` objects in a stable order."""
        return ()
