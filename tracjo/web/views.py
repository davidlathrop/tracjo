"""Views that belong to the site as a whole: the start page, static
resources and the error pages."""

import logging
import sys
import traceback
from pprint import pformat

from django.conf import settings
from django.contrib.staticfiles.views import serve as serve_static
from django.http import Http404, HttpResponse
from django.template import loader
from django.views.decorators.csrf import requires_csrf_token

from tracjo.core.exceptions import TracBaseError
from tracjo.core.loader import get_plugin_info
from tracjo.core.sysinfo import get_system_info
from tracjo.utils.html import find_element, tag
from tracjo.utils.translation import _, tag_

from .chrome import Chrome, add_notice, add_stylesheet

__all__ = [
    "bad_request",
    "chrome",
    "default_handler",
    "error_response",
    "error_title",
    "page_not_found",
    "permission_denied",
    "server_error",
]

log = logging.getLogger(__name__)


def default_handler(request):
    """Serve the base URL with the default handler component, which the
    middleware has resolved from the ``default_handler`` preference and
    option."""
    return request.handler.process_request(request)


#: Tells the middleware that this view is served by the default handler.
default_handler.is_default_handler = True


def chrome(request, path):
    """Serve a static resource (``/chrome/common/css/trac.css``).

    This is Trac's convenience of serving its own static files. For
    production, run ``collectstatic``, let the web server serve
    ``STATIC_ROOT`` under ``/chrome/`` and set ``TRACJO_SERVE_STATIC`` to
    false.
    """
    return serve_static(request, path, insecure=True)


# -- error pages


def error_title(reason):
    """Return the title of an error page: "Error: <reason>", unless the
    reason already says it is an error ("Trac Error")."""
    title = _("Error")
    if not reason:
        return title
    reason = str(reason)
    if title.lower() in reason.lower():
        return reason
    return _("Error: %(message)s", message=reason)


def error_response(request, exception, status):
    """Render Trac's error page for an exception meant for the user."""
    title = error_title(getattr(exception, "title", None))
    message = getattr(exception, "message", None) or str(exception)
    log.warning(
        "[%s] %s: %s, %r, referrer %r",
        request.META.get("REMOTE_ADDR"),
        status,
        message,
        request.path,
        request.headers.get("referer"),
    )
    if (
        status == 403
        and hasattr(request, "user")
        and not request.user.is_authenticated
        and hasattr(request, "chrome")
    ):
        # TRANSLATOR: ... not logged in, you may want to 'do so' now (link)
        do_so = tag.a(_("do so"), href=request.href.login())
        add_notice(
            request,
            tag_(
                "You are currently not logged in. You may want to %(do_so)s now.",
                do_so=do_so,
            ),
        )
    data = {
        "title": title,
        "type": "TracError",
        "message": message,
        "message_is_block": bool(
            find_element(message, tag="p") or find_element(message, tag="div")
        ),
    }
    return _render_error(request, data, status)


def _render_error(request, data, status):
    if hasattr(request, "chrome"):
        Chrome().reset_chrome_data(request)
        # As Trac's _send_error: the styles of the traceback and of wiki
        # text in error messages.
        add_stylesheet(request, "common/css/code.css")
        try:
            content = loader.render_to_string("error.html", data, request)
            return HttpResponse(content, status=status)
        except Exception:
            log.exception("Error while rendering the error page")
    # The site chrome is not available: fall back to a bare page.
    content = loader.render_to_string("error_minimal.html", data)
    return HttpResponse(content, status=status)


@requires_csrf_token
def bad_request(request, exception):
    return error_response(request, _with_title(exception, _("Bad Request")), 400)


@requires_csrf_token
def permission_denied(request, exception):
    return error_response(request, _with_title(exception, _("Forbidden")), 403)


@requires_csrf_token
def page_not_found(request, exception):
    if not isinstance(exception, TracBaseError):
        # Django's own 404 (no URL pattern matched) describes the resolver.
        exception = Http404(
            _("No handler matched request to %(path)s") % {"path": request.path_info}
        )
    return error_response(request, _with_title(exception, _("Not Found")), 404)


def _with_title(exception, title):
    if not getattr(exception, "title", None) or not isinstance(
        exception, TracBaseError
    ):
        exception.title = title
    if not str(exception):
        exception.message = title
    return exception


@requires_csrf_token
def server_error(request):
    """Show the "Oops..." page for an unexpected exception.

    Administrators (``TRAC_ADMIN``) get the traceback and the system
    information; everybody else is asked to notify the administrator.
    """
    exc_type, exc, tb = sys.exc_info()
    message = str(exc) if exc else _("Internal Server Error")
    if exc_type is not None and not message:
        message = exc_type.__name__
    data = {"title": _("Internal Error"), "type": "internal", "message": message}
    try:
        has_admin = "TRAC_ADMIN" in request.perm
    except Exception:
        has_admin = False
    data["has_admin"] = has_admin
    if has_admin and exc is not None and not isinstance(exc, MemoryError):
        data["traceback"] = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            data["system_info"] = get_system_info()
            data["interface"] = Chrome().get_interface_customization_files()
            plugins = [
                p
                for p in get_plugin_info()
                if any(
                    c["enabled"]
                    for m in p["modules"].values()
                    for c in m["components"].values()
                )
            ]
            # The report of the error for the admin Trac, with what
            # administrators see (Trac's description for them).
            data["description"] = _admin_error_description(
                request,
                data["traceback"],
                data["system_info"],
                plugins,
                data["interface"],
            )
        except Exception:
            log.exception("Error while collecting the system information")
    elif exc is not None:
        data["description"] = _error_description(request, exc_type, exc, tb)
    return _render_error(request, data, 500)


def _request_args_text(request):
    try:
        return pformat(dict(request.args))
    except Exception:
        return ""


def _admin_error_description(request, tb_text, system_info, plugins, interface):
    """Return the text of a ticket reporting the error, with the system
    information that administrators see, as Trac writes it."""
    na = _("N/A")
    bold_code = "|| '''`%s`''' || `%s` ||\n"
    sys_info = "".join(
        bold_code % (name, value.replace("\n", "` [[br]] `") if value else na)
        for name, value in system_info
    )
    enabled_plugins = "".join(
        bold_code % (p["name"], p["version"] or na) for p in plugins
    )
    interface_files = "".join(
        "|| **{}** || {} ||\n".format(kind, ", ".join(f"`{f}`" for f in files))
        for kind, files in sorted(interface.items())
    )
    return _(
        "==== How to Reproduce\n"
        "\n"
        "While doing a %(method)s operation on `%(path_info)s`, "
        "Trac issued an internal error.\n"
        "\n"
        "''(please provide additional details here)''\n"
        "\n"
        "Request parameters:\n"
        "{{{\n"
        "%(req_args)s\n"
        "}}}\n"
        "\n"
        "User agent: `#USER_AGENT#`\n"
        "\n"
        "==== System Information\n"
        "%(sys_info)s\n"
        "==== Enabled Plugins\n"
        "%(enabled_plugins)s\n"
        "==== Interface Customization\n"
        "%(interface_customization)s\n"
        "==== Python Traceback\n"
        "{{{\n"
        "%(traceback)s}}}"
    ) % {
        "method": request.method,
        "path_info": request.path_info,
        "req_args": _request_args_text(request),
        "sys_info": sys_info,
        "enabled_plugins": enabled_plugins,
        "interface_customization": interface_files,
        "traceback": tb_text,
    }


def _error_description(request, exc_type, exc, tb):
    """Return the text of a ticket reporting the error to the administrators."""
    args = _request_args_text(request)
    return _(
        "==== How to Reproduce\n"
        "\n"
        "While doing a %(method)s operation on `%(path_info)s`, "
        "Trac issued an internal error.\n"
        "\n"
        "''(please provide additional details here)''\n"
        "\n"
        "Request parameters:\n"
        "{{{\n"
        "%(req_args)s\n"
        "}}}\n"
        "\n"
        "User agent: `#USER_AGENT#`\n"
        "\n"
        "==== Python Traceback\n"
        "{{{\n"
        "%(traceback)s}}}"
    ) % {
        "method": request.method,
        "path_info": request.path_info,
        "req_args": args,
        "traceback": "".join(traceback.format_exception_only(exc_type, exc)),
    }


def serve_static_enabled():
    return getattr(settings, "TRACJO_SERVE_STATIC", True)
