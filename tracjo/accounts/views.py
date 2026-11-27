import re

from django.contrib.auth import views as auth_views
from django.urls import get_script_prefix
from django.utils.http import url_has_allowed_host_and_scheme

from tracjo.core.config import config
from tracjo.core.href import site_href

__all__ = ["LoginView", "LogoutView"]


def _referer_argument(view):
    """Return the page named by Trac's ``referer`` argument
    (``/login?referer=/timeline?format=rss``, the links Trac makes for
    feed readers), if it belongs to this site. Tracjo's own links name it
    ``next``, as Django does; Trac's keep working."""
    request = view.request
    url = request.POST.get("referer", request.GET.get("referer"))
    if url and url_has_allowed_host_and_scheme(
        url,
        allowed_hosts=view.get_success_url_allowed_hosts(),
        require_https=request.is_secure(),
    ):
        return url
    return None


def _referer(request):
    """Return the page the user came from, if it belongs to this site and
    is not the login or logout page itself."""
    referer = request.headers.get("referer")
    if not referer:
        return None
    if not url_has_allowed_host_and_scheme(
        referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return None
    path = referer.split("://", 1)[-1].partition("/")[2].partition("?")[0]
    prefix = get_script_prefix().strip("/")
    if prefix and path.startswith(prefix):
        path = path[len(prefix) :]
    if path.strip("/") in ("login", "logout"):
        return None  # avoid redirect loops
    return referer


class LoginView(auth_views.LoginView):
    """The login form. After logging in, users return to the page they
    came from."""

    handler = "tracjo.accounts.api.LoginModule"
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def get_redirect_url(self):
        return (
            super().get_redirect_url()
            or _referer_argument(self)
            or _referer(self.request)
            or ""
        )

    def get_default_redirect_url(self):
        return site_href()()


class LogoutView(auth_views.LogoutView):
    """Logs the user out (POST only) and returns to the page they came
    from, or to the target of the ``[metanav] logout.redirect`` option."""

    handler = "tracjo.accounts.api.LoginModule"

    def get_success_url(self):
        custom_redirect = config["metanav"].get("logout.redirect")
        if custom_redirect:
            if not re.match(r"https?:|/", custom_redirect):
                custom_redirect = site_href()(custom_redirect)
            return custom_redirect
        return super().get_success_url()

    def get_redirect_url(self):
        return (
            super().get_redirect_url()
            or _referer_argument(self)
            or _referer(self.request)
            or ""
        )

    def get_default_redirect_url(self):
        return site_href()()
