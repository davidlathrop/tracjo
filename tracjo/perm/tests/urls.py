from django.http import HttpResponse
from django.urls import include, path
from django.views import View

from tracjo.perm.decorators import PermissionRequiredMixin, permission_required


def whoami(request):
    return HttpResponse(f"{request.authname}:{'TEST_CREATE' in request.perm}")


@permission_required("TEST_MODIFY")
def protected(request):
    return HttpResponse("ok")


@permission_required("TEST_MODIFY", realm="wiki")
def protected_realm(request):
    return HttpResponse("ok")


class ProtectedView(PermissionRequiredMixin, View):
    required_action = "TEST_DELETE"
    required_realm = "ticket"

    def get(self, request):
        return HttpResponse("ok")


# Django looks for the error handlers in the root URLconf only.
from tracjo.conf.urls import (  # noqa: E402, F401
    handler400,
    handler403,
    handler404,
    handler500,
)

urlpatterns = [
    path("whoami", whoami),
    path("protected", protected),
    path("protected-realm", protected_realm),
    path("protected-view", ProtectedView.as_view()),
    path("", include("tracjo.conf.urls")),
]
