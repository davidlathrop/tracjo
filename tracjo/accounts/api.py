"""Users known to the site and the options governing authentication
(ported from ``trac.web.auth`` and parts of ``trac.env``)."""

from django.contrib.auth import get_user_model
from django.middleware.csrf import get_token

from tracjo.core.cache import cached
from tracjo.core.components import Component
from tracjo.core.config import BoolOption
from tracjo.web.api import INavigationContributor, IRequestHandler

from .prefs import UserPreferences

__all__ = [
    "LoginModule",
    "get_known_users",
    "get_user_attribute",
    "invalidate_known_users_cache",
]


class LoginModule(Component, INavigationContributor, IRequestHandler):
    """User authentication manager.

    Users log in through the form at ``/login``, which checks the
    password stored for their account. With ``TRACJO_REMOTE_USER`` set,
    the user name established by the web server (HTTP authentication) is
    trusted as well, which is how Trac itself authenticates.

    Trac's ``auth_cookie_lifetime``, ``auth_cookie_path`` and
    ``auth_cookie_domain`` options correspond to Django's
    ``SESSION_COOKIE_AGE``, ``SESSION_COOKIE_PATH`` and
    ``SESSION_COOKIE_DOMAIN`` settings, and ``secure_cookies`` to
    ``SESSION_COOKIE_SECURE`` and ``CSRF_COOKIE_SECURE``.
    """

    check_ip = BoolOption(
        "trac",
        "check_auth_ip",
        "false",
        """Whether the IP address of the user should be checked for
         authentication.""",
    )

    ignore_case = BoolOption(
        "trac",
        "ignore_auth_case",
        "false",
        """Whether login names should be converted to lower case.""",
    )

    is_valid_default_handler = False

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "login"

    def get_navigation_items(self, request):
        from tracjo.utils.html import tag
        from tracjo.utils.translation import _, tag_
        from tracjo.web.chrome import Chrome

        if request.user.is_authenticated:
            yield (
                "metanav",
                "login",
                tag_(
                    "logged in as %(user)s",
                    user=Chrome().authorinfo(request, request.authname),
                ),
            )
            yield (
                "metanav",
                "logout",
                tag.form(
                    tag.div(
                        tag.button(_("Logout"), name="logout", type="submit"),
                        tag.input(
                            type="hidden",
                            name="csrfmiddlewaretoken",
                            value=get_token(request),
                        ),
                    ),
                    action=request.href.logout(),
                    method="post",
                    id="logout",
                    class_="trac-logout",
                ),
            )
        else:
            yield ("metanav", "login", tag.a(_("Login"), href=request.href.login()))

    # Known users

    @cached
    def _known_users(self):
        users = get_user_model().objects.filter(is_active=True).order_by("username")
        return [
            (username, name or None, email or None)
            for username, name, email in users.values_list("username", "name", "email")
        ]

    @cached
    def _known_users_dict(self):
        return {user[0]: (user[1], user[2]) for user in self._known_users}


def get_known_users(as_dict=False):
    """Return information about all known users, i.e. the active accounts.

    By default this returns an iterator of `(username, name, email)`
    tuples ordered by username. With `as_dict`, it returns a dictionary
    mapping the username to a `(name, email)` tuple. Missing names and
    e-mail addresses are `None`.
    """
    module = LoginModule()
    return module._known_users_dict if as_dict else iter(module._known_users)


def invalidate_known_users_cache():
    """Clear the known users cache."""
    module = LoginModule()
    del module._known_users
    del module._known_users_dict


def get_user_attribute(username, name, default=None):
    """Return one attribute of a user (``name``, ``email`` or a
    preference), or `default` if it is not set (Trac's
    ``get_session_attribute``)."""
    return UserPreferences(username).get(name, default)
