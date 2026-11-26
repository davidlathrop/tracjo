"""Permission checks for views."""

from functools import wraps

__all__ = ["PermissionRequiredMixin", "permission_required"]


def permission_required(action, realm=None):
    """Decorator for views that require the user to hold `action`.

    The check is a coarse one, on the realm as a whole if `realm` is
    given; views do their fine-grained checks themselves once they know
    the resource: ``request.perm(page.resource).require('WIKI_VIEW')``.

    A `PermissionDenied` is raised if the check fails.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            perm = request.perm(realm) if realm else request.perm
            perm.require(action)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


class PermissionRequiredMixin:
    """Class-based view mixin doing the same as `permission_required`.

    Set `required_action`, and optionally `required_realm`.
    """

    required_action = None
    required_realm = None

    def dispatch(self, request, *args, **kwargs):
        if self.required_action:
            perm = request.perm
            if self.required_realm:
                perm = perm(self.required_realm)
            perm.require(self.required_action)
        return super().dispatch(request, *args, **kwargs)
