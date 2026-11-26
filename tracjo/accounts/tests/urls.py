from django.http import HttpResponse, JsonResponse
from django.urls import include, path


def prefs(request):
    """Set the preferences given in the query string, then report them."""
    for key, value in request.GET.items():
        if value:
            request.prefs[key] = value
        else:
            request.prefs.pop(key, None)
    return JsonResponse(
        {
            "prefs": dict(request.prefs),
            "sid": request.prefs.sid,
            "authenticated": request.prefs.authenticated,
            "authname": request.authname,
        }
    )


def untouched(request):
    return HttpResponse("ok")


def failing(request):
    request.prefs["tz"] = "UTC"
    return HttpResponse("error", status=500)


# Django looks for the error handlers in the root URLconf only.
from tracjo.conf.urls import (  # noqa: E402, F401
    handler400,
    handler403,
    handler404,
    handler500,
)

urlpatterns = [
    path("prefs", prefs),
    path("untouched", untouched),
    path("failing", failing),
    path("", include("tracjo.conf.urls")),
]
