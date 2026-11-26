from django.contrib.auth import logout
from django.utils.functional import SimpleLazyObject

from .api import LoginModule
from .prefs import RequestPreferences

__all__ = ["AUTH_IP_KEY", "AccountMiddleware"]

#: Key of the Django session recording the address a user logged in from.
AUTH_IP_KEY = "tracjo.auth_ip"


class AccountMiddleware:
    """Adds ``request.prefs``, the visitor's attributes and preferences
    (see `tracjo.accounts.prefs`), and saves it once the response has
    been produced.

    With ``[trac] check_auth_ip`` enabled, it also logs a user out when
    the request comes from another address than the one used to log in.

    Must come after Django's ``AuthenticationMiddleware`` and before
    ``PermissionMiddleware``.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        self._check_ip(request)

        loaded = []

        def load():
            prefs = RequestPreferences(request)
            loaded.append(prefs)
            return prefs

        request.prefs = SimpleLazyObject(load)
        response = self.get_response(request)
        if loaded and response.status_code < 500:
            loaded[0].save()
        return response

    @staticmethod
    def _check_ip(request):
        if not request.user.is_authenticated or not LoginModule().check_ip:
            return
        login_ip = request.session.get(AUTH_IP_KEY)
        if login_ip and login_ip != request.META.get("REMOTE_ADDR"):
            logout(request)
