"""Helpers shared by the tests of the version control app."""

import inspect
import types

from django.db import connection

from tracjo.core.config import config

__all__ = ["Mock", "db_query", "set_config"]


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
