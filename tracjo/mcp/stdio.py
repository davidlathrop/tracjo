"""The stdio transport: an MCP server for one user, that an application runs
on the machine of the site and talks to through its standard streams, one
JSON message per line."""

import json
import logging
import queue
import threading
from urllib.parse import urlsplit

from django.urls import set_script_prefix

from tracjo.core.project import project
from tracjo.web.main import RequestDispatcher

from .api import McpContext, McpRequest
from .server import (
    LEGACY_VERSIONS,
    METHOD_NOT_FOUND,
    MODERN_VERSIONS,
    PARSE_ERROR,
    McpError,
    McpModule,
    Subscription,
    check_message,
    dumps,
    error_response,
    negotiate,
    request_scope,
)

__all__ = ["StdioServer"]

log = logging.getLogger(__name__)


class StdioServer:
    """Answers the messages read from `stdin` on `stdout`, text streams,
    until the former is closed.

    The messages are processed one at a time. A thread reads them, so that
    the subscriptions can be looked after while there are none.

    :param principal: whom the requests are made for
    """

    def __init__(self, principal, stdin, stdout):
        self.principal = principal
        self.stdin = stdin
        self.stdout = stdout
        self.subscriptions = {}
        # The version agreed on with `initialize`, by the applications that
        # start this way.
        self.legacy_version = None
        base = urlsplit(project.base_url or "http://localhost/")
        self.scheme, self.host = base.scheme, base.netloc
        set_script_prefix(base.path.rstrip("/") + "/")

    def run(self):
        lines = queue.Queue()

        def read():
            try:
                for line in self.stdin:
                    lines.put(line)
            except Exception:
                log.exception("Cannot read the standard input")
            finally:
                lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        while True:
            timeout = Subscription.INTERVAL if self.subscriptions else None
            try:
                line = lines.get(timeout=timeout)
            except queue.Empty:
                with request_scope():
                    self.poll()
                continue
            if line is None:
                return
            if line.strip():
                with request_scope():
                    self.receive(line)

    def send(self, message):
        self.stdout.write(dumps(message) + "\n")
        self.stdout.flush()

    def context(self, version, capabilities):
        request = McpRequest(self.principal.user, self.scheme, self.host)
        # What the middleware does before the views, such as synchronizing
        # the repositories configured so.
        RequestDispatcher().pre_process_request(request, McpModule())
        return McpContext(
            request,
            self.principal,
            version,
            capabilities,
            can_subscribe=version in MODERN_VERSIONS,
        )

    def receive(self, line):
        """Process a message."""
        try:
            message = json.loads(line)
        except ValueError, RecursionError:
            error = McpError(PARSE_ERROR, "The message is not valid JSON.")
            self.send(error_response(None, error))
            return
        try:
            check_message(message)
        except McpError as e:
            self.send(error_response(None, e))
            return
        if "id" not in message:
            if message["method"] == "notifications/cancelled":
                # Nothing else can still be in progress.
                cancelled = message.get("params", {}).get("requestId")
                if isinstance(cancelled, (str, int)):
                    self.subscriptions.pop(cancelled, None)
            return

        if message["method"] == "initialize":
            requested = message.get("params", {}).get("protocolVersion")
            self.legacy_version = (
                requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
            )
        if message["method"] == "subscriptions/listen":
            self.listen(message)
            return
        self.send(McpModule().respond(message, lambda: self.negotiated(message)))

    def negotiated(self, message):
        legacy_version = self.legacy_version
        if legacy_version is None and message["method"] == "ping":
            legacy_version = LEGACY_VERSIONS[0]  # allowed before `initialize`
        return self.context(*negotiate(message, legacy_version))

    def listen(self, message):
        try:
            ctx = self.negotiated(message)
            if not ctx.can_subscribe:
                raise McpError(
                    METHOD_NOT_FOUND, f"Method not found: {message['method']}"
                )
            subscription = Subscription(
                message, ctx, lambda: self.context(ctx.version, ctx.capabilities)
            )
        except McpError as e:
            self.send(error_response(message["id"], e))
            return
        self.send(subscription.acknowledgment())
        if subscription.is_empty:
            self.send(subscription.closure())
        else:
            self.subscriptions[subscription.id] = subscription

    def poll(self):
        for subscription in self.subscriptions.values():
            for notification in subscription.poll():
                self.send(notification)
