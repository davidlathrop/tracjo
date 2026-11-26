from .api import PermissionCache
from .backends import authname_of

__all__ = ["PermissionMiddleware"]


class PermissionMiddleware:
    """Adds to every request the two attributes Trac code relies on:

    ``request.authname``
        the name of the logged-in user, or ``'anonymous'``;
    ``request.perm``
        a `PermissionCache` for that user.

    Must come after Django's ``AuthenticationMiddleware``.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.authname = authname_of(request.user)
        request.perm = PermissionCache(request.authname)
        return self.get_response(request)
