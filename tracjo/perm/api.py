"""Permission system (ported from ``trac.perm``).

Permissions are *actions* such as ``WIKI_VIEW`` or ``TICKET_MODIFY``,
declared by components implementing `IPermissionRequestor`. Actions are
granted to *subjects*: user names or groups, including the built-in groups
``anonymous`` and ``authenticated``. Whether a user may perform an action,
possibly on one particular resource, is decided by a chain of
`IPermissionPolicy` components.

The usual way to check permissions is the `PermissionCache` attached to
every request::

    if 'WIKI_MODIFY' in request.perm:                       # coarse
    if 'WIKI_MODIFY' in request.perm('wiki', 'WikiStart'):  # fine-grained
    request.perm(page.resource).require('WIKI_MODIFY')      # or raise

The same checks are available through Django's API, since
`tracjo.perm.backends.TracPermissionBackend` is an authentication
backend: ``request.user.has_perm('WIKI_MODIFY', page.resource)``.
"""

import time
from abc import abstractmethod
from functools import cached_property
from itertools import groupby

from django.contrib.auth import get_user_model
from django.core import exceptions as django_exceptions
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from tracjo.core.cache import cached
from tracjo.core.components import Component, ExtensionPoint, Interface
from tracjo.core.config import ExtensionOption, OrderedExtensionsOption
from tracjo.core.exceptions import TracBaseError, TracError
from tracjo.core.resource import Resource, get_resource_name

__all__ = [
    "DefaultPermissionGroupProvider",
    "DefaultPermissionPolicy",
    "DefaultPermissionStore",
    "IPermissionGroupProvider",
    "IPermissionPolicy",
    "IPermissionRequestor",
    "IPermissionStore",
    "PermissionCache",
    "PermissionDenied",
    "PermissionExistsError",
    "PermissionSystem",
]


class PermissionDenied(TracBaseError, django_exceptions.PermissionDenied):
    """Insufficient permissions to perform the operation (Trac's
    ``PermissionError``).

    Being a Django `PermissionDenied`, it becomes a "403 Forbidden"
    response when it reaches Django's request handling.
    """

    title = gettext_lazy("Forbidden")

    def __init__(self, action=None, resource=None, msg=None):
        self.action = action
        self.resource = resource
        if action:
            if resource and resource.id:
                msg = _(
                    "%(perm)s privileges are required to perform "
                    "this operation on %(resource)s. You don't have the "
                    "required permissions."
                ) % {"perm": action, "resource": get_resource_name(resource)}
            else:
                msg = _(
                    "%(perm)s privileges are required to perform this "
                    "operation. You don't have the required permissions."
                ) % {"perm": action}
        elif msg is None:
            msg = _("Insufficient privileges to perform this operation.")
        super().__init__(msg)

    @property
    def message(self):
        return self.args[0]


class PermissionExistsError(TracError):
    """Raised when a subject already has the permission being granted."""


class IPermissionRequestor(Interface):
    """Extension point interface for components that define actions."""

    @abstractmethod
    def get_permission_actions(self):
        """Return a list of actions defined by this component.

        The items in the list may either be simple strings, or
        `(string, sequence)` tuples. The latter are considered to be "meta
        permissions" that group several simple actions under one name for
        convenience, adding to it if another component already defined that
        name.
        """


class IPermissionStore(Interface):
    """Extension point interface for components that provide storage and
    management of permissions."""

    @abstractmethod
    def get_user_permissions(self, username):
        """Return a list of permissions for the specified user."""

    @abstractmethod
    def get_users_with_permissions(self, permissions):
        """Return a list of users that have any of the specified
        permissions."""

    @abstractmethod
    def get_all_permissions(self):
        """Return all permissions for all users, as a list of
        `(subject, action)` tuples."""

    @abstractmethod
    def grant_permission(self, username, action):
        """Grant a user permission to perform an action."""

    @abstractmethod
    def revoke_permission(self, username, action):
        """Revoke the permission of the given user to perform an action."""


class IPermissionGroupProvider(Interface):
    """Extension point interface for components that provide information
    about user groups."""

    @abstractmethod
    def get_permission_groups(self, username):
        """Return a list of names of the groups that the user with the
        specified name is a member of."""


class IPermissionPolicy(Interface):
    """A security policy provider used for fine grained permission checks."""

    @abstractmethod
    def check_permission(self, action, username, resource, perm):
        """Check that the action can be performed by username on the resource

        :param action: the name of the permission
        :param username: the username string or 'anonymous' if there's no
                         authenticated user
        :param resource: the resource on which the check applies.
                         Will be `None`, if the check is a global one and
                         not made on a resource in particular
        :param perm: the permission cache for that username and resource,
                     which can be used for doing secondary checks on other
                     permissions. Care must be taken to avoid recursion.

        :return: `True` if action is allowed, `False` if action is denied,
                 or `None` if indifferent. If `None` is returned, the next
                 policy in the chain will be consulted.

        Note that when checking a permission on a realm resource (i.e. when
        `.id` is `None`), this usually corresponds to some preliminary check
        done before making a fine-grained check on some resource.
        Therefore the `IPermissionPolicy` should be conservative and return:

         * `True` if the action *can* be allowed for some resources in
           that realm. Later, for specific resource, the policy will be able
           to return `True` (allow), `False` (deny) or `None` (don't decide).
         * `None` if the action *can not* be performed for *some* resources.
           This corresponds to situation where the policy is only interested
           in returning `False` or `None` on specific resources.
         * `False` if the action *can not* be performed for *any* resource
           in that realm (that's a very strong decision as that will usually
           prevent any fine-grained check to even happen).
        """


class DefaultPermissionStore(Component, IPermissionGroupProvider, IPermissionStore):
    """Default implementation of permission storage and group management.

    This component uses the `permission` table in the database to store both
    permissions and groups.
    """

    group_providers = ExtensionPoint(IPermissionGroupProvider)

    # IPermissionGroupProvider methods

    def get_permission_groups(self, username):
        return sorted(self._get_actions_and_groups({username})[1])

    # IPermissionStore methods

    def get_user_permissions(self, username):
        """Retrieve a list of permissions for the given user.

        The permissions are stored in the database as (username, action)
        records. There's simple support for groups by using lowercase
        names for the action column: such a record represents a group and
        not an actual permission, and declares that the user is part of
        that group.
        """
        subjects = {username}
        for provider in self.group_providers:
            if provider is not self:
                subjects.update(provider.get_permission_groups(username) or [])
        return sorted(self._get_actions_and_groups(subjects)[0])

    def get_users_with_permissions(self, permissions):
        """Retrieve the names of the known users that have any of the
        specified permissions."""
        # get_user_permissions() takes care of the magic 'authenticated'
        # group, which an optimized query would not.
        result = set()
        usernames = get_user_model().objects.filter(is_active=True)
        for user in usernames.values_list("username", flat=True):
            user_perms = self.get_user_permissions(user)
            if any(perm in user_perms for perm in permissions):
                result.add(user)
        return sorted(result)

    def get_all_permissions(self):
        return self._all_permissions

    def grant_permission(self, username, action):
        from .models import PermissionRule

        # A savepoint keeps an enclosing transaction usable if the rule
        # already exists.
        with transaction.atomic():
            PermissionRule.objects.create(username=username, action=action)
        self.log.info("Granted permission for %s to %s", action, username)

    def revoke_permission(self, username, action):
        from .models import PermissionRule

        PermissionRule.objects.filter(username=username, action=action).delete()
        self.log.info("Revoked permission for %s to %s", action, username)

    @cached
    def _all_permissions(self):
        # Invalidated whenever a `PermissionRule` is saved or deleted (see
        # `tracjo.perm.apps`), whichever way the change is made.
        from .models import PermissionRule

        return sorted(PermissionRule.objects.values_list("username", "action"))

    def invalidate(self):
        """Reload the rules; needed after bulk changes to `PermissionRule`,
        which send no signals."""
        del self._all_permissions

    def _get_actions_and_groups(self, subjects):
        """Get actions and groups for `subjects`, an iterable of username
        and groups that username is a member of."""
        actions = set()
        groups = set()
        perms = self._all_permissions
        while True:
            num_users = len(subjects)
            num_actions = len(actions)
            for user, action in perms:
                if user in subjects:
                    if action.isupper():
                        actions.add(action)
                    else:  # permission group
                        subjects.add(action)
                        groups.add(action)
            if num_users == len(subjects) and num_actions == len(actions):
                break
        return actions, groups


class DefaultPermissionGroupProvider(Component, IPermissionGroupProvider):
    """Permission group provider providing the basic builtin permission
    groups 'anonymous' and 'authenticated'."""

    required = True

    def get_permission_groups(self, username):
        groups = ["anonymous"]
        if username and username != "anonymous":
            groups.append("authenticated")
        return groups


class DefaultPermissionPolicy(Component, IPermissionPolicy):
    """Default permission policy using the IPermissionStore system."""

    # Number of seconds a cached user permission set is valid for.
    CACHE_EXPIRY = 5
    # How frequently to clear the entire permission cache
    CACHE_REAP_TIME = 60

    def __init__(self):
        self.permission_cache = {}
        self.last_reap = time.monotonic()

    def clear_cache(self):
        self.permission_cache = {}

    def check_permission(self, action, username, resource, perm):
        now = time.monotonic()

        if now - self.last_reap > self.CACHE_REAP_TIME:
            self.permission_cache = {}
            self.last_reap = now

        timestamp, permissions = self.permission_cache.get(username, (None, None))

        if timestamp is None or now - timestamp > self.CACHE_EXPIRY:
            permissions = PermissionSystem().get_user_permissions(username)
            self.permission_cache[username] = (now, permissions)

        return action in permissions or None


class PermissionSystem(Component, IPermissionRequestor):
    """Permission management sub-system."""

    required = True

    requestors = ExtensionPoint(IPermissionRequestor)
    group_providers = ExtensionPoint(IPermissionGroupProvider)

    store = ExtensionOption(
        "trac",
        "permission_store",
        IPermissionStore,
        "DefaultPermissionStore",
        """Name of the component implementing `IPermissionStore`, which is
        used for managing user and group permissions.""",
    )

    # TODO: Trac's default has DefaultTicketPolicy after DefaultWikiPolicy;
    # add it with the ticket pages (chunk 6), which define it. Naming a
    # component that does not exist is a configuration error.
    policies = OrderedExtensionsOption(
        "trac",
        "permission_policies",
        IPermissionPolicy,
        "DefaultWikiPolicy, DefaultPermissionPolicy, LegacyAttachmentPolicy",
        False,
        """List of components implementing `IPermissionPolicy`, in the order
        in which they will be applied. These components manage fine-grained
        access control to Trac resources.""",
    )

    # Number of seconds a cached user permission set is valid for.
    CACHE_EXPIRY = 5
    # How frequently to clear the entire permission cache
    CACHE_REAP_TIME = 60

    def __init__(self):
        self.permission_cache = {}
        self.last_reap = time.monotonic()

    # Public API

    def grant_permission(self, username, action):
        """Grant the user with the given name permission to perform to
        specified action.

        :raises PermissionExistsError: if user already has the permission
                                       or is a member of the group.
        """
        if action.isupper() and action not in self.get_actions():
            raise TracError(_("%(name)s is not a valid action.") % {"name": action})
        if not action.isupper() and action.upper() in self.get_actions():
            raise TracError(
                _(
                    "Permission %(name)s differs from a defined "
                    "action by casing only, which is not allowed."
                )
                % {"name": action}
            )

        try:
            self.store.grant_permission(username, action)
        except IntegrityError:
            if action in self.get_actions():
                raise PermissionExistsError(
                    _("The user %(user)s already has permission %(action)s.")
                    % {"user": username, "action": action}
                ) from None
            raise PermissionExistsError(
                _("The user %(user)s is already in the group %(group)s.")
                % {"user": username, "group": action}
            ) from None
        self._clear_caches()

    def revoke_permission(self, username, action):
        """Revokes the permission of the specified user to perform an
        action."""
        self.store.revoke_permission(username, action)
        self._clear_caches()

    def get_actions_dict(self, skip=None):
        """Get all actions from permission requestors as a `dict`.

        The keys are the action names. The values are the additional actions
        granted by each action. For simple actions, this is an empty list.
        For meta actions, this is the list of actions covered by the action.
        """
        actions = {}
        for requestor in self.requestors:
            if requestor is skip:
                continue
            for action in requestor.get_permission_actions() or []:
                if isinstance(action, tuple):
                    actions.setdefault(action[0], []).extend(action[1])
                else:
                    actions.setdefault(action, [])
        return actions

    @cached_property
    def actions(self):
        return self.get_actions()

    def get_actions(self, skip=None):
        """Get a list of all actions defined by permission requestors."""
        actions = set()
        for requestor in self.requestors:
            if requestor is skip:
                continue
            for action in requestor.get_permission_actions() or []:
                if isinstance(action, tuple):
                    actions.add(action[0])
                else:
                    actions.add(action)
        return sorted(actions)

    def get_groups_dict(self):
        """Get all groups as a `dict`.

        The keys are the group names. The values are the group members.
        """
        groups = sorted(
            (p for p in self.get_all_permissions() if not p[1].isupper()),
            key=lambda p: p[1],
        )
        return {
            k: sorted(i[0] for i in g) for k, g in groupby(groups, key=lambda p: p[1])
        }

    def get_users_dict(self):
        """Get all users as a `dict`.

        The keys are the user names. The values are the actions possessed
        by the user.
        """
        perms = sorted(
            (p for p in self.get_all_permissions() if p[1].isupper()),
            key=lambda p: p[0],
        )
        return {
            k: sorted(i[1] for i in g) for k, g in groupby(perms, key=lambda p: p[0])
        }

    def get_user_permissions(self, username=None, undefined=False, expand_meta=True):
        """Return the permissions of the specified user.

        The return value is a dictionary containing all the actions
        granted to the user mapped to `True`.

        Superusers (Django's ``is_superuser`` flag) hold ``TRAC_ADMIN``.

        :param undefined: if `True`, include actions that are not defined
            in any of the `IPermissionRequestor` implementations.
        :param expand_meta: if `True`, expand meta permissions.
        """
        if not username:
            # Return all permissions available in the system
            return dict.fromkeys(self.get_actions(), True)

        # Return all permissions that the given user has
        actions = self.get_actions_dict()
        user_permissions = list(self.store.get_user_permissions(username) or [])
        if username in self._superusers and "TRAC_ADMIN" not in user_permissions:
            user_permissions.append("TRAC_ADMIN")
        if expand_meta:
            user_permissions = self.expand_actions(user_permissions)
        return {p: True for p in user_permissions if undefined or p in actions}

    def get_permission_groups(self, username):
        """Return a sorted list of groups that `username` belongs to.

        Groups are recursively expanded such that if `username` is a
        member of `group1` and `group1` is a member of `group2`, both
        `group1` and `group2` will be returned.
        """
        user_groups = set()
        for provider in self.group_providers:
            user_groups.update(provider.get_permission_groups(username) or [])
        return sorted(user_groups)

    def get_all_permissions(self):
        """Return all permissions for all users.

        The permissions are returned as a list of (subject, action)
        formatted tuples.
        """
        return self.store.get_all_permissions() or []

    def get_users_with_permission(self, permission):
        """Return all users that have the specified permission.

        Users are returned as a list of user names.
        """
        now = time.monotonic()
        if now - self.last_reap > self.CACHE_REAP_TIME:
            self.permission_cache = {}
            self.last_reap = now
        timestamp, permissions = self.permission_cache.get(permission, (None, None))
        if timestamp is not None and now - timestamp <= self.CACHE_EXPIRY:
            return permissions

        parent_map = {}
        for parent, children in self.get_actions_dict().items():
            for child in children:
                parent_map.setdefault(child, set()).add(parent)

        satisfying_perms = set()

        def append_with_parents(action):
            if action not in satisfying_perms:
                satisfying_perms.add(action)
                for parent in parent_map.get(action, ()):
                    append_with_parents(parent)

        append_with_parents(permission)

        perms = set(self.store.get_users_with_permissions(satisfying_perms) or [])
        perms.update(self._superusers)
        perms = sorted(perms)
        self.permission_cache[permission] = (now, perms)
        return perms

    def expand_actions(self, actions):
        """Helper method for expanding all meta actions."""
        all_actions = self.get_actions_dict()
        expanded_actions = set()

        def expand_action(action):
            if action not in expanded_actions:
                expanded_actions.add(action)
                for a in all_actions.get(action, ()):
                    expand_action(a)

        for a in actions:
            expand_action(a)
        return sorted(expanded_actions)

    def check_permission(self, action, username=None, resource=None, perm=None):
        """Return True if permission to perform action for the given
        resource is allowed."""
        if username is None:
            username = "anonymous"
        if resource and resource.realm is None:
            resource = None
        for policy in self.policies:
            decision = policy.check_permission(action, username, resource, perm)
            if decision is not None:
                self.log.debug(
                    "%s %s %s performing %s on %r",
                    type(policy).__name__,
                    "allows" if decision else "denies",
                    username,
                    action,
                    resource,
                )
                return decision
        self.log.debug(
            "No policy allowed %s performing %s on %r", username, action, resource
        )
        return False

    # IPermissionRequestor methods

    def get_permission_actions(self):
        """Implement the global `TRAC_ADMIN` meta permission."""
        actions = self.get_actions(skip=self)
        return [("TRAC_ADMIN", actions)]

    # Internal methods

    @cached
    def _superusers(self):
        """The names of the active superusers."""
        users = get_user_model().objects.filter(is_superuser=True, is_active=True)
        return frozenset(users.values_list("username", flat=True))

    def invalidate_superusers(self):
        del self._superusers
        self._clear_caches()

    def _clear_caches(self):
        """Make a change of permissions visible at once in this process;
        other processes catch up when their short-lived caches expire."""
        self.permission_cache = {}
        for policy in ExtensionPoint(IPermissionPolicy):
            clear_cache = getattr(policy, "clear_cache", None)
            if clear_cache:
                clear_cache()


class PermissionCache:
    """Cache that maintains the permissions of a single user.

    Permissions are usually checked using the following syntax:

        'WIKI_MODIFY' in perm

    One can also apply more fine grained permission checks and
    specify a specific resource for which the permission should be available:

        'WIKI_MODIFY' in perm('wiki', 'WikiStart')

    If there's already a `page` object available, the check is simply:

        'WIKI_MODIFY' in perm(page.resource)

    If instead of a check, one wants to assert that a given permission is
    available, the following form should be used:

        perm.require('WIKI_MODIFY')

        or

        perm('wiki', 'WikiStart').require('WIKI_MODIFY')

        or

        perm(page.resource).require('WIKI_MODIFY')

    When using `require`, a `PermissionDenied` exception is raised if the
    permission is missing.
    """

    __slots__ = ("_cache", "_resource", "username")

    #: Django templates call callable variables; this object is one, but
    #: must be used as is.
    do_not_call_in_templates = True

    def __init__(self, username=None, resource=None, cache=None):
        self.username = username or "anonymous"
        self._resource = resource
        if cache is None:
            cache = {}
        self._cache = cache

    def _normalize_resource(self, realm_or_resource, id, version):
        if realm_or_resource:
            return Resource(realm_or_resource, id, version)
        return self._resource

    def __call__(self, realm_or_resource, id=False, version=False):
        """Convenience function for using thus:
            'WIKI_VIEW' in perm(context)
        or
            'WIKI_VIEW' in perm(realm, id, version)
        or
            'WIKI_VIEW' in perm(resource)
        """
        resource = (
            Resource(realm_or_resource, id, version) if realm_or_resource else None
        )
        if resource and self._resource and resource == self._resource:
            return self
        return PermissionCache(self.username, resource, self._cache)

    def has_permission(self, action, realm_or_resource=None, id=False, version=False):
        resource = self._normalize_resource(realm_or_resource, id, version)
        return self._has_permission(action, resource)

    def _has_permission(self, action, resource):
        key = (self.username, hash(resource), action)
        cached = self._cache.get(key)
        if cached:
            cache_decision, cache_resource = cached
            if resource == cache_resource:
                return cache_decision
        # Avoid recursion in policies that call has_permission.
        self._cache[key] = (False, resource)
        perm = self
        if resource is not self._resource:
            perm = PermissionCache(self.username, resource, self._cache)
        decision = PermissionSystem().check_permission(
            action, perm.username, resource, perm
        )
        self._cache[key] = (decision, resource)
        return decision

    __contains__ = has_permission

    def require(
        self, action, realm_or_resource=None, id=False, version=False, message=None
    ):
        resource = self._normalize_resource(realm_or_resource, id, version)
        if not self._has_permission(action, resource):
            if message is None:
                raise PermissionDenied(action, resource)
            raise PermissionDenied(msg=message)

    assert_permission = require
