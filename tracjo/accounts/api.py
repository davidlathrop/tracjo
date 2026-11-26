"""Users known to the site and the options governing authentication
(ported from ``trac.web.auth`` and parts of ``trac.env``)."""

from django.contrib.auth import get_user_model

from tracjo.core.cache import cached
from tracjo.core.components import Component
from tracjo.core.config import BoolOption

from .prefs import UserPreferences

__all__ = [
    "LoginModule",
    "get_known_users",
    "get_user_attribute",
    "invalidate_known_users_cache",
]


class LoginModule(Component):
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
