"""Request dispatching options (ported from ``trac.web.main``).

Django routes the requests; what remains of Trac's ``RequestDispatcher``
is the configuration it owns: the default handler, the request filters and
the per-request locale, date format and time zone.
"""

from django.utils import timezone, translation
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.config import (
    BoolOption,
    ChoiceOption,
    ConfigSection,
    ConfigurationError,
    ExtensionOption,
    Option,
    OrderedExtensionsOption,
)

from .api import (
    IRequestFilter,
    IRequestHandler,
    is_valid_default_handler,
    is_valid_header,
)

__all__ = ["RequestDispatcher"]


class RequestDispatcher(Component):
    """Web request dispatcher.

    Holds the options that govern how requests are processed and applies
    the request filters.
    """

    required = True

    handlers = ExtensionPoint(IRequestHandler)

    filters = OrderedExtensionsOption(
        "trac",
        "request_filters",
        IRequestFilter,
        doc="""Ordered list of filters to apply to all requests.""",
    )

    default_handler = ExtensionOption(
        "trac",
        "default_handler",
        IRequestHandler,
        "WikiModule",
        """Name of the component that handles requests to the base
        URL.

        Options include `TimelineModule`, `RoadmapModule`,
        `BrowserModule`, `QueryModule`, `ReportModule`, `TicketModule`
        and `WikiModule`.

        The [/prefs/userinterface session preference] for default handler
        take precedence, when set.
        """,
    )

    default_timezone = Option(
        "trac", "default_timezone", "", """The default timezone to use"""
    )

    default_language = Option(
        "trac",
        "default_language",
        "",
        """The preferred language to use if no user preference has been set.
        """,
    )

    default_date_format = ChoiceOption(
        "trac",
        "default_date_format",
        ("", "iso8601"),
        """The date format. Valid options are 'iso8601' for selecting
        ISO 8601 format, or leave it empty which means the default
        date format will be inferred from the browser's default
        language.
        """,
    )

    use_xsendfile = BoolOption(
        "trac",
        "use_xsendfile",
        "false",
        """When true, send a `X-Sendfile` header and no content when sending
        files from the filesystem, so that the web server handles the content.
        This requires a web server that knows how to handle such a header,
        like Apache with `mod_xsendfile` or lighttpd.
        """,
    )

    xsendfile_header = Option(
        "trac",
        "xsendfile_header",
        "X-Sendfile",
        """The header to use if `use_xsendfile` is enabled. If Nginx is used,
        set `X-Accel-Redirect`.""",
    )

    configurable_headers = ConfigSection(
        "http-headers",
        """
        Headers to be added to the HTTP request.

        The header name must conform to
        [https://tools.ietf.org/html/rfc7230 RFC7230] and the following
        reserved names are not allowed: content-type, content-length,
        location, etag, pragma, cache-control, expires.
        """,
    )

    def __init__(self):
        self._warned_xsendfile_header = False
        self._headers = None

    # -- handlers

    @property
    def request_handlers(self):
        """The enabled request handlers, by class name."""
        return {type(handler).__name__: handler for handler in self.handlers}

    def get_valid_default_handler(self, request):
        """Return the component serving the base URL for this request: the
        user's preference if it is valid, the configured default otherwise."""
        name = request.prefs.get("default_handler")
        handler = self.request_handlers.get(name)
        if handler and not is_valid_default_handler(handler):
            handler = None
        if not handler:
            handler = self.default_handler
            if not is_valid_default_handler(handler):
                raise ConfigurationError(
                    format_html(
                        _(
                            "{handler} is not a valid default handler. Please "
                            "update {option} through the {page} page or with "
                            "the config command."
                        ),
                        handler=format_html("<code>{}</code>", type(handler).__name__),
                        option=mark_safe("<code>[trac] default_handler</code>"),
                        page=format_html(
                            '<a href="{}">{}</a>',
                            request.href.admin("general/basics"),
                            _("Basic Settings"),
                        ),
                    )
                )
        return handler

    # -- filters

    def pre_process_request(self, request, handler):
        for filter_ in self.filters:
            handler = filter_.pre_process_request(request, handler)
        return handler

    def post_process_request(self, request, *args):
        """Apply the filters to ``(template, data[, metadata])`` in `args`,
        or, without `args` (the view failed), to ``(None, None, None)``.

        Filters may return ``(template, data)``; the metadata passed in
        (an empty dict if none was) is then kept.
        """
        metadata = {}
        resp = args
        if len(args) == 3:
            metadata = args[2]
        elif len(args) == 2:
            resp += (metadata,)
        elif len(args) == 0:
            resp = (None,) * 3
        for filter_ in reversed(self.filters):
            resp = tuple(filter_.post_process_request(request, *resp))
            if len(resp) == 2:
                resp += (metadata,)
        return resp

    # -- response headers

    @property
    def valid_xsendfile_header(self):
        header = self.xsendfile_header.strip()
        if is_valid_header(header):
            return header
        if not self._warned_xsendfile_header:
            self._warned_xsendfile_header = True
            self.log.warning("[trac] xsendfile_header is invalid: '%s'", header)
        return None

    @property
    def headers(self):
        """The valid headers of the ``[http-headers]`` section."""
        if self._headers is None:
            headers = []
            invalids = []
            for name, value in self.configurable_headers.options():
                if is_valid_header(name, value):
                    headers.append((name, value))
                else:
                    invalids.append((name, value))
            if invalids:
                self.log.warning(
                    "[http-headers] invalid headers are ignored: %s",
                    ", ".join(f"{name!r}: {value!r}" for name, value in invalids),
                )
            self._headers = tuple(headers)
        return self._headers

    # -- locale, date format and time zone of a request

    def get_locale(self, request):
        """Return the language to use for the request: the user's
        preference, the ``[trac] default_language`` option, or what the
        browser asks for."""
        for candidate in (request.prefs.get("language"), self.default_language):
            if candidate:
                code = translation.to_language(candidate)
                try:
                    return translation.get_supported_language_variant(code)
                except LookupError:
                    continue
        return translation.get_language_from_request(request)

    def get_lc_time(self, request, locale):
        """Return the date format to use for the request: ``'iso8601'`` or
        the language whose conventions apply."""
        lc_time = request.prefs.get("lc_time")
        if not lc_time:
            lc_time = self.default_date_format
        if lc_time == "iso8601":
            return "iso8601"
        return locale

    def get_timezone(self, request):
        """Return the time zone to use for the request: the user's
        preference, the ``[trac] default_timezone`` option, or the
        ``TIME_ZONE`` setting."""
        from tracjo.utils.datefmt import get_timezone

        name = request.prefs.get("tz") or self.default_timezone
        if name:
            tz = get_timezone(name)
            if tz is not None:
                return tz
        return timezone.get_default_timezone()
