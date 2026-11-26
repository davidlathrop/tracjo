"""Django authentication backend exposing Trac permissions."""

from django.contrib.auth.backends import BaseBackend

from tracjo.core.resource import Resource

from .api import PermissionCache, PermissionSystem

__all__ = ["TracPermissionBackend", "authname_of", "resource_of"]


def authname_of(user):
    """Return the Trac user name of a Django user: its username, or
    ``'anonymous'`` for anonymous and inactive users."""
    if user is None or not user.is_authenticated or not user.is_active:
        return "anonymous"
    return user.get_username()


def resource_of(obj):
    """Return the `Resource` designated by `obj`: a `Resource`, an object
    with a ``resource`` attribute (as the models have), or `None`."""
    if obj is None or isinstance(obj, Resource):
        return obj
    return getattr(obj, "resource", None)


class TracPermissionBackend(BaseBackend):
    """Answers ``user.has_perm('WIKI_MODIFY')`` and
    ``user.has_perm('WIKI_MODIFY', resource)`` with Trac's permission
    system, for authenticated and anonymous users alike.

    Only Trac actions are handled; Django's own ``app_label.codename``
    permissions are left to the other backends. Superusers never get
    here: Django grants them everything, which matches ``TRAC_ADMIN``.
    """

    def has_perm(self, user_obj, perm, obj=None):
        if "." in perm:
            return False
        resource = resource_of(obj)
        if obj is not None and resource is None:
            return False
        return PermissionCache(authname_of(user_obj), resource).has_permission(perm)

    def get_all_permissions(self, user_obj, obj=None):
        resource = resource_of(obj)
        if obj is not None and resource is None:
            return set()
        if resource is None:
            return set(PermissionSystem().get_user_permissions(authname_of(user_obj)))
        perm = PermissionCache(authname_of(user_obj), resource)
        return {
            action
            for action in PermissionSystem().get_actions()
            if perm.has_permission(action)
        }
