"""Request handling API (ported from ``trac.web.api``).

In Trac every request goes to an ``IRequestHandler`` component chosen by
``match_request``. In Tracjo requests are routed by URL patterns to views,
and a view states which component it belongs to::

    @handled_by("tracjo.wiki.web_ui.WikiModule")
    def wiki_page(request, name): ...

    class RoadmapView(TemplateView):
        handler = "tracjo.tickets.roadmap.RoadmapModule"

That link is what keeps Trac's behaviour: the URLs of a disabled component
answer "not found", the component decides which navigation item is active,
and request filters are told which handler serves the request.
"""

import os
import re
from abc import abstractmethod

from django.core import exceptions as django_exceptions
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotModified
from django.utils.module_loading import import_string
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from tracjo.core.components import Interface
from tracjo.core.exceptions import TracBaseError, TracError
from tracjo.utils import as_bool, as_int
from tracjo.utils.html import tag
from tracjo.utils.translation import tag_

__all__ = [
    "HTTPBadRequest",
    "HTTPForbidden",
    "HTTPNotFound",
    "INavigationContributor",
    "IRequestFilter",
    "IRequestHandler",
    "RequestArgs",
    "TracNotImplementedError",
    "arg_list_to_args",
    "check_modified",
    "handled_by",
    "handler_of",
    "is_valid_default_handler",
    "is_valid_header",
    "is_xhr",
    "parse_arg_list",
    "send_file",
]


class IRequestHandler(Interface):
    """Extension point interface for components that serve requests.

    The views of the component are tagged with `handled_by`. A component
    that can act as the site's start page (``[trac] default_handler``)
    implements `process_request`.
    """

    #: Whether the component can be selected as ``[trac] default_handler``.
    is_valid_default_handler = True

    #: Set to true to load jQuery in "no conflict" mode on the pages of
    #: this handler.
    jquery_noconflict = False

    def process_request(self, request):
        """Serve a request to the base URL of the site, when this
        component is the default handler. Returns an `HttpResponse`."""
        raise TracNotImplementedError(
            _("%(handler)s cannot serve the start page.")
            % {"handler": type(self).__name__}
        )


class INavigationContributor(Interface):
    """Extension point interface for components that contribute items to the
    navigation."""

    def get_active_navigation_item(self, request):
        """This method is only called for the `IRequestHandler` processing
        the request.

        It should return the name of the navigation item to be highlighted
        as active/current.
        """
        return None

    @abstractmethod
    def get_navigation_items(self, request):
        """Should return an iterable object over the list of navigation items
        to add, each being a tuple in the form (category, name, text).

        The category determines the location of the navigation item and
        can be `mainnav` or `metanav`. The name is a unique identifier that
        must match the string returned by get_active_navigation_item.
        The text is typically a link element with text that corresponds
        to the desired label for the navigation item, and an href.
        """


def is_valid_default_handler(handler):
    """Return whether `handler` can be used as ``[trac] default_handler``."""
    return handler and getattr(handler, "is_valid_default_handler", True)


class IRequestFilter(Interface):
    """Enable components to interfere with the processing done by the
    main handler, either before and/or after it enters in action.

    Filters are applied in the order given by ``[trac] request_filters``.
    General-purpose request processing belongs in Django middleware;
    this interface exists for what needs to know the handler component
    or wants to adjust template data.
    """

    def pre_process_request(self, request, handler):
        """Called after initial handler selection, and can be used to
        change the selected handler or redirect request.

        Always returns the request handler, even if unchanged. Returning
        `None` makes the request fail with "not found".
        """
        return handler

    def post_process_request(self, request, template, data, metadata=None):
        """Do any post-processing the request might need: typically adding
        values to the template `data` dictionary, or changing the
        `template`.

        Called for responses rendered lazily from a template (Django's
        `TemplateResponse`), with the template name and its context data.
        `metadata` is a dict whose ``content_type`` entry is the content
        type of the response. Always returns a ``(template, data)`` or
        ``(template, data, metadata)`` tuple, even if unchanged.

        When the view fails, the method is called with `template`, `data`
        and `metadata` set to `None`, to give filters a chance to clean up.
        """
        return template, data, metadata


# -- Linking views to their handler component

_HANDLER_ATTRIBUTE = "handler"


def handled_by(component):
    """View decorator naming the component a view belongs to.

    `component` is a component class or its dotted path; a path avoids
    import cycles between the module of the views and the module of the
    component.
    """

    def decorator(view):
        setattr(view, _HANDLER_ATTRIBUTE, component)
        return view

    return decorator


def handler_of(view):
    """Return the component class a view was tagged with, or `None`.

    Class-based views are tagged with a ``handler`` attribute on the
    view class.
    """
    component = getattr(view, _HANDLER_ATTRIBUTE, None)
    if component is None:
        view_class = getattr(view, "view_class", None)
        component = getattr(view_class, _HANDLER_ATTRIBUTE, None)
    if isinstance(component, str):
        component = import_string(component)
    return component


# -- Errors


class TracNotImplementedError(TracError, NotImplementedError):
    """Raised when a `NotImplementedError` is trapped.

    This exception is for internal use and should not be raised by
    plugins. Plugins should raise `NotImplementedError`.
    """

    title = gettext_lazy("Not Implemented Error")


def _detail(detail, args):
    if args:
        detail = detail % args
    return detail


class HTTPBadRequest(TracBaseError, django_exceptions.BadRequest):
    """The request is malformed (400)."""

    title = gettext_lazy("Bad Request")

    def __init__(self, detail, *args):
        super().__init__(_detail(detail, args))

    @property
    def message(self):
        return self.args[0]


class HTTPNotFound(TracBaseError, Http404):
    """Nothing matches the request (404)."""

    title = gettext_lazy("Not Found")

    def __init__(self, detail, *args):
        super().__init__(_detail(detail, args))

    @property
    def message(self):
        return self.args[0]


class HTTPForbidden(TracBaseError, django_exceptions.PermissionDenied):
    """The request is not allowed (403)."""

    title = gettext_lazy("Forbidden")

    def __init__(self, detail, *args):
        super().__init__(_detail(detail, args))

    @property
    def message(self):
        return self.args[0]


# -- Request arguments


def _invalid_argument(name):
    return HTTPBadRequest(
        tag_("Invalid value for request argument %(name)s.", name=tag.em(name))
    )


def _raise_if_null_bytes(value):
    if value and "\x00" in value:
        raise HTTPBadRequest(_("Invalid request arguments."))


class RequestArgs(dict):
    """The parameters of a request, from the query string and the form
    data together, as ``request.args`` (Trac's ``req.args``).

    A parameter given once maps to its value, a parameter given several
    times to the list of its values. Uploaded files are not included:
    they are in Django's ``request.FILES``.
    """

    @classmethod
    def from_request(cls, request):
        """Return the parameters of `request`.

        :raises HTTPBadRequest: if a name or a value holds a null byte, as
            in Trac (Django accepts them, databases may not)
        """
        # As in Trac, the query string of a POST request is ignored: its
        # arguments are those of the form.
        source = request.POST if request.method == "POST" else request.GET
        arg_list = []
        for name in source:
            arg_list.extend((name, value) for value in source.getlist(name))
        for name, value in arg_list:
            _raise_if_null_bytes(name)
            _raise_if_null_bytes(value)
        for name in request.FILES:
            # Django already removes them from the names of the files.
            _raise_if_null_bytes(name)
        return arg_list_to_args(arg_list)

    def get(self, name, default=None):
        """Return the first value for the specified parameter, or `default`
        if the parameter was not provided. Use `getlist` if the value is
        expected to be a list."""
        return self.getfirst(name, default)

    def as_int(self, name, default=None, min=None, max=None):
        """Return the value as an integer limited to the given bounds, or
        `default` if the parameter is missing or not an integer."""
        if name not in self:
            return default
        return as_int(self.get(name), default, min, max)

    def as_bool(self, name, default=None):
        """Return the value as a boolean, or `default` if the parameter is
        missing or cannot be converted."""
        if name not in self:
            return default
        return as_bool(self.get(name), default)

    def getbool(self, name, default=None):
        """Return the value as a boolean.

        :raises HTTPBadRequest: if the value is not a boolean
        """
        if name not in self:
            return default
        value = self[name]
        if isinstance(value, list):
            raise _invalid_argument(name)
        value = as_bool(value, None)
        if value is None:
            raise _invalid_argument(name)
        return value

    def getint(self, name, default=None, min=None, max=None):
        """Return the value as an integer limited to the given bounds.

        :raises HTTPBadRequest: if the value is not an integer
        """
        if name not in self:
            return default
        value = as_int(self[name], None, min, max)
        if value is None:
            raise _invalid_argument(name)
        return value

    def getfirst(self, name, default=None):
        """Return the first value for the specified parameter, or `default`
        if the parameter was not provided."""
        if name not in self:
            return default
        val = self[name]
        if isinstance(val, list):
            val = val[0]
        return val

    def getlist(self, name):
        """Return a list of values for the specified parameter, even if only
        one value was provided."""
        if name not in self:
            return []
        val = self[name]
        if not isinstance(val, list):
            val = [val]
        return val

    def require(self, name):
        """Raise an `HTTPBadRequest` exception if the parameter is not in
        the request."""
        if name not in self:
            raise HTTPBadRequest(
                tag_(
                    "Missing request argument. The %(name)s argument "
                    "must be included in the request.",
                    name=tag.em(name),
                )
            )


def parse_arg_list(query_string):
    """Parse a query string into a list of `(name, value)` tuples."""
    from urllib.parse import unquote_plus

    args = []
    if not query_string:
        return args
    query_string = query_string.lstrip("?")
    for arg in query_string.split("&"):
        nv = arg.split("=", 1)
        if len(nv) == 2:
            name, value = nv
        else:
            name, value = nv[0], ""
        name = unquote_plus(name)
        value = unquote_plus(value)
        if name:
            args.append((name, value))
    return args


def arg_list_to_args(arg_list):
    """Convert a list of `(name, value)` tuples into into a `RequestArgs`."""
    args = RequestArgs()
    for name, value in arg_list:
        if name in args:
            if isinstance(args[name], list):
                args[name].append(value)
            else:
                args[name] = [args[name], value]
        else:
            args[name] = value
    return args


def is_xhr(request):
    """Whether the request was made by a script (Trac's ``req.is_xhr``)."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


# -- Responses

_valid_header_re = re.compile(r"[-0-9A-Za-z!#$%&'*+.^_`|~]+\Z")
_disallowed_control_codes_re = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_reserved_headers = frozenset(
    [
        "content-type",
        "content-length",
        "location",
        "etag",
        "pragma",
        "cache-control",
        "expires",
    ]
)


def is_valid_header(name, value=None):
    """Check whether the field name, and optionally the value, make a
    valid HTTP header that a site may add to its responses."""
    valid_name = (
        name and _valid_header_re.match(name) and name.lower() not in _reserved_headers
    )
    valid_value = True
    if value:
        value = str(value)
        valid_value = not _disallowed_control_codes_re.search(value)
    return bool(valid_name and valid_value)


def check_modified(request, datetime, extra=""):
    """Check the request "If-None-Match" header against an entity tag.

    The entity tag is generated from the specified last modified time
    (`datetime`), optionally appending an `extra` string to
    indicate variants of the requested resource.

    That `extra` parameter can also be a list, in which case the MD5 sum
    of the list content will be used.

    If the generated tag matches the "If-None-Match" header of the request,
    an `HttpResponseNotModified` is returned, which the view should return
    in turn. Otherwise `None` is returned, and the entity tag is added to
    the response once the view has produced it.
    """
    from hashlib import md5

    from tracjo.utils.datefmt import http_date

    if isinstance(extra, list):
        m = md5(usedforsecurity=False)
        for elt in extra:
            m.update(repr(elt).encode("utf-8"))
        extra = m.hexdigest()
    etag = f'W/"{request.authname}/{http_date(datetime)}/{extra}"'
    inm = request.headers.get("If-None-Match")
    if inm and inm == etag:
        return HttpResponseNotModified()
    request.trac_etag = etag
    return None


def send_file(request, path, mimetype=None):
    """Return a response sending a local file to the browser.

    This honours the "If-Modified-Since" header, and delegates the
    transfer to the web server if ``[trac] use_xsendfile`` is enabled.
    """
    from email.utils import parsedate_to_datetime
    from mimetypes import guess_type

    from tracjo.utils.datefmt import http_date

    from .main import RequestDispatcher

    if not os.path.isfile(path):
        raise HTTPNotFound(_("File %(path)s not found") % {"path": path})

    stat = os.stat(path)
    mtime = http_date(stat.st_mtime)
    if_modified = request.headers.get("If-Modified-Since")
    if if_modified:
        try:
            unchanged = parsedate_to_datetime(if_modified).timestamp() >= int(
                stat.st_mtime
            )
        except TypeError, ValueError:
            unchanged = if_modified == mtime
        if unchanged:
            return HttpResponseNotModified()

    if not mimetype:
        mimetype = guess_type(path)[0] or "application/octet-stream"

    dispatcher = RequestDispatcher()
    xsendfile_header = dispatcher.valid_xsendfile_header
    if dispatcher.use_xsendfile and xsendfile_header:
        response = HttpResponse(content_type=mimetype)
        response[xsendfile_header] = os.path.abspath(path)
    else:
        response = FileResponse(open(path, "rb"), content_type=mimetype)  # noqa: SIM115
    response["Last-Modified"] = mtime
    return response
