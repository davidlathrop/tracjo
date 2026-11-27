from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import HttpResponse, JsonResponse
from django.template.response import TemplateResponse
from django.urls import include, path

from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceNotFound
from tracjo.web.api import HTTPBadRequest, check_modified, handled_by
from tracjo.web.chrome import (
    add_notice,
    add_script,
    add_script_data,
    add_stylesheet,
    add_warning,
)


@handled_by("tracjo.web.tests.components.SampleModule")
def handled(request):
    return HttpResponse(type(request.handler).__name__)


def unhandled(request):
    return HttpResponse(repr(request.handler))


def info(request):
    return JsonResponse(
        {
            "args": dict(request.args),
            "locale": request.locale,
            "lc_time": request.lc_time,
            "tz": str(request.tz),
            "href": request.href("x"),
            "abs_href": request.abs_href("x"),
        }
    )


def page(request):
    add_stylesheet(request, "common/css/wiki.css")
    add_script(request, "common/js/wiki.js")
    if "warn" in request.args:
        add_warning(request, "Careful <now>")
    if "notice" in request.args:
        add_notice(request, "All good")

    def late_addition():
        # Called while the template renders, after the page head.
        if "late" in request.args:
            add_stylesheet(request, "common/css/late.css")
            add_script(request, "common/js/late.js")
            add_script_data(request, late_value=[1, "<two>"])
        return ""

    data = {"value": "original", "late_addition": late_addition}
    return TemplateResponse(request, "test_page.html", data)


def redirecting(request):
    from django.shortcuts import redirect

    add_notice(request, "Saved.")
    return redirect("/page")


def conditional(request):
    from datetime import UTC, datetime

    response = check_modified(request, datetime(2020, 1, 1, tzinfo=UTC), "v1")
    return response or HttpResponse("content")


def trac_error(request):
    raise TracError("Something <b>went</b> wrong", "Custom Title")


def not_found(request):
    raise ResourceNotFound("Page Missing does not exist.", "Invalid page")


def forbidden(request):
    request.perm.require("TEST_NOPE")
    return HttpResponse("never")


def plain_forbidden(request):
    raise PermissionDenied


def bad_request(request):
    raise HTTPBadRequest("Missing or invalid %s", "argument")


def suspicious(request):
    raise SuspiciousOperation("fishy")


def not_implemented(request):
    raise NotImplementedError("later")


def crash(request):
    raise RuntimeError("boom")


# Django looks for the error handlers in the root URLconf only.
from tracjo.conf.urls import (  # noqa: E402, F401
    handler400,
    handler403,
    handler404,
    handler500,
)

urlpatterns = [
    path("handled", handled),
    path("unhandled", unhandled),
    path("info", info),
    path("page", page),
    path("redirecting", redirecting),
    path("conditional", conditional),
    path("trac-error", trac_error),
    path("not-found", not_found),
    path("not-found/", not_found),
    path("forbidden", forbidden),
    path("plain-forbidden", plain_forbidden),
    path("bad-request", bad_request),
    path("suspicious", suspicious),
    path("not-implemented", not_implemented),
    path("crash", crash),
    path("", include("tracjo.conf.urls")),
]
