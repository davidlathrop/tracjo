"""The "About Trac" page (ported from ``trac.about``)."""

from django.template.response import TemplateResponse
from django.utils.translation import gettext as _

from tracjo.core.components import Component
from tracjo.core.config import get_configinfo
from tracjo.core.sysinfo import get_system_info
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils.html import tag

from .api import INavigationContributor, IRequestHandler, handled_by
from .chrome import Chrome, accesskey

__all__ = ["AboutModule", "about"]


class AboutModule(
    Component, INavigationContributor, IPermissionRequestor, IRequestHandler
):
    """ "About Trac" page provider, showing version information from
    third-party packages, as well as configuration information."""

    required = True

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "about"

    def get_navigation_items(self, request):
        yield (
            "metanav",
            "about",
            tag.a(
                _("About Trac"),
                href=request.href.about(),
                accesskey=accesskey(request, 9),
            ),
        )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return ["CONFIG_VIEW"]

    # IRequestHandler methods

    def process_request(self, request):
        return about(request)


@handled_by(AboutModule)
def about(request):
    data = {"system_info": None, "plugins": None, "config": None, "interface": None}

    if "CONFIG_VIEW" in request.perm("config", "systeminfo"):
        # Collect system information
        data["system_info"] = get_system_info()
        Chrome().add_jquery_ui(request)

    # TODO: plugin information, with the plugin administration (chunk 9).

    if "CONFIG_VIEW" in request.perm("config", "interface"):
        data["interface"] = Chrome().get_interface_customization_files()

    if "CONFIG_VIEW" in request.perm("config", "ini"):
        # Collect config information
        data["config"] = get_configinfo()

    return TemplateResponse(request, "about.html", data)
