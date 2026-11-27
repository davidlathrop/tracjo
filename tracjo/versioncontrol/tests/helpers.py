"""Helpers shared by the tests of the version control app."""

import configparser
import inspect
import types
from fnmatch import fnmatchcase
from itertools import groupby

from django.db import connection

from tracjo.core.config import config

__all__ = ["Mock", "authz_policy_stub", "db_query", "set_config"]


def Mock(bases=(), *initargs, **kw):
    """Simple factory for dummy classes that can be used as replacement for
    the real implementation in tests (Trac's ``trac.test.Mock``).

    Abstract methods of the base classes are replaced with methods raising
    `NotImplementedError`, so that abstract classes can be instantiated.
    The keyword arguments become attributes of the instance: functions
    given that way are called without ``self``.

    >>> mock = Mock(add=lambda x, y: x + y)
    >>> mock.add(1, 1)
    2
    """
    if not isinstance(bases, tuple):
        bases = (bases,)

    attrs = {}

    def dummyfn(self, *args, **kwargs):
        raise NotImplementedError

    for base in bases:
        fn = types.MethodType(dummyfn, base)
        for name, attr in inspect.getmembers(base):
            if name in attrs:
                continue
            if getattr(attr, "__isabstractmethod__", False):
                attrs[name] = fn

    cls = type("Mock", bases, attrs)
    mock = cls(*initargs)
    for k, v in kw.items():
        setattr(mock, k, v)
    return mock


def db_query(sql, params=()):
    """Run a query written for Trac's schema and return its rows, as
    ``env.db_query`` does in Trac's tests."""
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def set_config(section, name, value):
    """Change an option and save it, as editing ``trac.ini`` does."""
    config.set(section, name, value)
    config.save()


def authz_policy_stub(authz):
    """Return a permission policy applying the rules of the authz file
    `authz` (its text) as Trac's ``AuthzPolicy`` does, which
    ``tracopt.perm.authz_policy`` provides (chunk 13). The class, named
    ``AuthzPolicyStub``, is defined by the call: call it from a fixture or
    a test, and enable it with ``registry.enable_component``.

    The resource of a permission check is written as ``realm:id@version``
    for itself and each of its parents (``repository:repos@*/source:file@1``)
    and matched against the section names, as glob patterns, in the order
    of the file; the first section naming the user (or ``*``,
    ``anonymous``, ``authenticated``) decides: an action listed with a
    ``!`` is denied, an action listed (or implied by a listed meta action)
    is granted.
    """
    from tracjo.core.components import Component
    from tracjo.perm.api import IPermissionPolicy, PermissionSystem

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string(authz)
    sections = [
        (section, [(who, value) for who, value in parser.items(section)])
        for section in parser.sections()
        if section != "groups"
    ]

    def normalise_resource(resource):
        def to_descriptor(resource):
            id = resource.id
            return "{}:{}@{}".format(
                resource.realm or "*",
                id if id is not None else "*",
                resource.version or "*",
            )

        def flatten(resource):
            if not resource:
                return ["*:*@*"]
            descriptor = to_descriptor(resource)
            if not resource.realm and resource.id is None:
                return ["*:*@*"]
            parent = resource.parent
            while parent and resource.realm == parent.realm:
                parent = parent.parent
            if parent:
                return [*flatten(parent), descriptor]
            return [descriptor]

        return "/".join(flatten(resource))

    def authz_permissions(resource_key, username):
        if username and username != "anonymous":
            valid_users = ["*", "authenticated", "anonymous", username]
        else:
            valid_users = ["*", "anonymous"]
        for section, items in sections:
            resource_glob = section
            if "@" not in resource_glob:
                resource_glob += "@*"
            if fnmatchcase(resource_key, resource_glob):
                for who, permissions in items:
                    if who in valid_users:
                        return [p.strip() for p in permissions.split(",") if p.strip()]
        return None

    class AuthzPolicyStub(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            permissions = authz_permissions(normalise_resource(resource), username)
            if permissions is None:
                return None  # no match, can't decide
            elif permissions == []:
                return False  # all actions are denied
            ps = PermissionSystem()
            for deny, group in groupby(permissions, key=lambda p: p.startswith("!")):
                perms = list(group)
                if deny and action in ps.expand_actions(p[1:] for p in perms):
                    return False  # action is explicitly denied
                elif action in ps.expand_actions(perms):
                    return True  # action is explicitly granted
            return None  # no match for action, can't decide

    return AuthzPolicyStub
