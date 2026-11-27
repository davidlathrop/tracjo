"""The middleware doing what Trac's request dispatcher does around the
handler: preparing the request, applying the request filters and turning
Trac's exceptions into error pages."""

import logging
from pprint import pformat
from zoneinfo import ZoneInfo

from django.http import Http404, HttpResponse, HttpResponsePermanentRedirect
from django.urls import Resolver404, get_script_prefix, resolve
from django.utils import timezone, translation
from django.utils.functional import SimpleLazyObject

from tracjo.core.components import registry
from tracjo.core.exceptions import TracError
from tracjo.core.href import Href
from tracjo.core.project import project
from tracjo.utils.text import unicode_quote

from .api import HTTPNotFound, RequestArgs, TracNotImplementedError, handler_of
from .chrome import Chrome
from .main import RequestDispatcher

__all__ = ["TracRequestMiddleware"]

log = logging.getLogger(__name__)


class _TextResponse(HttpResponse):
    """A response replacing a template response in template response
    middleware, which Django then renders."""

    def render(self):
        return self


class TracRequestMiddleware:
    """Gives every request the attributes Trac code expects, and wraps the
    view in Trac's request processing.

    Attributes added to the request:

    ``href``, ``abs_href``
        URL builders for site-relative and absolute URLs
    ``args``
        the request parameters, query string and form data together
    ``locale``, ``lc_time``, ``tz``
        the language, date format and time zone of the user
    ``chrome``
        what views contribute to the page around their content
    ``handler``
        the component the view belongs to, once the view is known

    Must come after ``AccountMiddleware``, ``PermissionMiddleware`` and
    Django's ``MessageMiddleware``.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from .views import error_response

        dispatcher = RequestDispatcher()
        try:
            self.prepare(request, dispatcher)
        except TracError as e:  # typically an invalid configuration value
            return error_response(request, e, status=500)

        response = self.get_response(request)

        if response.status_code == 404:
            redirect = self.redirect_trailing_slash(request)
            if redirect:
                return redirect

        etag = getattr(request, "trac_etag", None)
        if etag and response.status_code == 200 and "ETag" not in response:
            response["ETag"] = etag
        for name, value in dispatcher.headers:
            response.setdefault(name, value)
        return response

    # -- request preparation

    @staticmethod
    def prepare(request, dispatcher):
        prefix = get_script_prefix()
        request.href = Href(prefix)
        base_url = project.base_url if project.base_url_for_redirect else ""
        request.abs_href = Href(base_url or request.build_absolute_uri(prefix))
        request.base_path = prefix.rstrip("/")
        request.args = SimpleLazyObject(lambda: RequestArgs.from_request(request))
        request.handler = None

        locale = dispatcher.get_locale(request)
        translation.activate(locale)
        request.LANGUAGE_CODE = request.locale = translation.get_language()
        request.lc_time = dispatcher.get_lc_time(request, request.locale)

        request.tz = dispatcher.get_timezone(request)
        if isinstance(request.tz, ZoneInfo):
            timezone.activate(request.tz)
        else:
            # Fixed offsets such as Trac's "GMT +2:00" are fine for Trac's
            # own date functions but not for Django's current time zone.
            timezone.deactivate()

        Chrome().prepare_request(request)

    # -- view processing

    def process_view(self, request, view, view_args, view_kwargs):
        """Find the handler component of the view and apply the request
        filters to it."""
        from .views import error_response

        try:
            return self._select_handler(request, view)
        except TracError as e:
            if isinstance(e, Http404):
                raise
            return error_response(request, e, status=500)

    @staticmethod
    def _select_handler(request, view):
        dispatcher = RequestDispatcher()
        handler = None
        handler_class = handler_of(view)
        if handler_class is not None:
            handler = registry[handler_class]
            if handler is None:
                # The component is disabled: its URLs don't exist.
                raise HTTPNotFound(
                    "No handler matched request to %s", request.path_info
                )
        elif getattr(view, "is_default_handler", False):
            handler = dispatcher.get_valid_default_handler(request)
        chosen = dispatcher.pre_process_request(request, handler)
        if handler is not None and chosen is None:
            raise HTTPNotFound("No handler matched request to %s", request.path_info)
        request.handler = chosen
        if chosen is not None and getattr(chosen, "jquery_noconflict", False):
            from .chrome import add_script

            add_script(request, "common/js/noconflict.js")
        if handler_class is not None and chosen is not None and chosen is not handler:
            # A request filter handed the request to another component
            # (the ticket deleter takes over ``/ticket/1?action=delete``):
            # as in Trac, that component serves it instead of the view.
            return chosen.process_request(request)
        return None

    def process_template_response(self, request, response):
        """Let the request filters adjust the template and its data.

        With ``?hdfdump=1``, administrators get the template data as text
        instead of the page (Trac's debugging helper).
        """
        dispatcher = RequestDispatcher()
        metadata = {"content_type": response.headers.get("Content-Type")}
        if dispatcher.filters:
            template, data, metadata = dispatcher.post_process_request(
                request, response.template_name, response.context_data, metadata
            )
            response.template_name = template
            response.context_data = data
        if "hdfdump" in request.args:
            request.perm.require("TRAC_ADMIN")
            dump = {
                "template": response.template_name,
                "metadata": metadata,
                "data": response.context_data,
            }
            return _TextResponse(pformat(dump), content_type="text/plain;charset=utf-8")
        return response

    def process_exception(self, request, exception):
        """Give the request filters a chance to clean up, then show Trac's
        error page for the errors meant for the user."""
        from .views import error_response

        try:
            RequestDispatcher().post_process_request(request)
        except Exception:
            log.exception("Exception caught while post-processing request")

        if isinstance(exception, NotImplementedError) and not isinstance(
            exception, TracError
        ):
            log.warning("NotImplementedError caught: %s", exception or "(no message)")
            exception = TracNotImplementedError(str(exception))
        if isinstance(exception, TracError) and not isinstance(exception, Http404):
            return error_response(request, exception, status=500)
        return None

    # -- trailing slashes

    @staticmethod
    def redirect_trailing_slash(request):
        """Trac's URLs have no trailing slash: as Trac does, redirect a URL
        ending with a slash that no page serves to the URL without it
        (``/wiki/`` to ``/wiki``). A 404 of a page that does serve the URL
        (a missing file of the repository browser) is left alone."""
        path = request.path_info
        if not path.endswith("/") or path == "/":
            return None
        try:
            resolve(path)
        except Resolver404:
            pass
        else:
            return None
        # The path quoted again, as Trac does (unicode_quote).
        url = request.href.base + unicode_quote(path.rstrip("/"))
        query = request.META.get("QUERY_STRING")
        if query:
            url += "?" + query
        return HttpResponsePermanentRedirect(url)
