"""The preference panel where users see the applications that can act in
their name, and create personal tokens."""

from datetime import timedelta

from django.shortcuts import redirect
from django.utils import timezone

from tracjo.core.components import Component, registry
from tracjo.prefs.api import IPreferencePanelProvider
from tracjo.utils.translation import _
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import add_notice, add_warning

from .api import SCOPES
from .server import McpModule
from .tokens import create_personal_token

__all__ = ["McpPreferencePanel"]

#: The lifetimes that users can choose for a token, in days; 0 for ever.
LIFETIMES = (30, 90, 365, 0)


def scope_labels():
    return {
        "read": _("Read"),
        "write": _("Read and write"),
        "admin": _("Read, write and delete permanently"),
    }


class McpPreferencePanel(Component, IPreferencePanelProvider):
    """Lets users connect AI applications to the site through the Model
    Context Protocol (MCP), and disconnect them."""

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        if (
            request.user.is_authenticated
            and registry.is_enabled(McpModule)
            and "MCP_ACCESS" in request.perm
        ):
            yield "mcp", _("AI Applications")

    def render_preference_panel(self, request, panel):
        grants = request.user.mcp_grants
        secret = None
        if request.method == "POST":
            if "revoke" in request.args:
                revoked = grants.filter(pk__in=request.args.getlist("sel"))
                if revoked.delete()[0]:
                    add_notice(request, _("The access has been revoked."))
                return redirect(request.href.prefs(panel))
            if "create" in request.args:
                secret = self._create_token(request)
                if secret is None:
                    return redirect(request.href.prefs(panel))

        labels = scope_labels()
        now = timezone.now()
        rows = []
        for grant in grants.select_related("client").prefetch_related("tokens"):
            expires = None
            if grant.client is None:
                expires = next((token.expires for token in grant.tokens.all()), now)
            rows.append(
                {
                    "grant": grant,
                    "scope": labels[grant.scope],
                    "expires": expires,
                    "expired": expires is not None and expires <= now,
                }
            )
        data = {
            "endpoint": request.abs_href.mcp(),
            "rows": rows,
            "secret": secret,
            "scopes": [(name, labels[name]) for name in SCOPES],
            "lifetimes": LIFETIMES,
            "prefpanel_has_own_submit": True,
        }
        return "prefs_mcp.html", data

    def _create_token(self, request):
        """Create the token that the form asks for and return it, or return
        `None` after a warning."""
        name = " ".join(request.args.get("name", "").split())
        scope = request.args.get("scope")
        days = request.args.getint("lifetime", 90)
        if scope not in SCOPES or days not in LIFETIMES:
            raise HTTPBadRequest(_("Invalid request arguments."))
        if not name:
            add_warning(request, _("Give the token a name, to recognize it later."))
            return None
        lifetime = timedelta(days=days) if days else None
        return create_personal_token(request.user, name[:255], scope, lifetime)[1]
