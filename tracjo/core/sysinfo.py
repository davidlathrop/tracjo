"""Version information about Tracjo and the packages it runs on (shown on
the About page and in error reports)."""

import sys
from abc import abstractmethod

import django
from django.db import connection

import tracjo

from .components import Component, ExtensionPoint, Interface

__all__ = ["ISystemInfoProvider", "SystemInfo", "get_system_info"]


class ISystemInfoProvider(Interface):
    """Provider of system information, displayed in the "About Trac" page
    and in internal error reports."""

    @abstractmethod
    def get_system_info(self):
        """Yield `(name, version)` tuples describing the name and version
        of external packages used by a component."""


class SystemInfo(Component, ISystemInfoProvider):
    """Collects system information from all providers."""

    required = True

    providers = ExtensionPoint(ISystemInfoProvider)

    def get_system_info(self):
        yield "Tracjo", tracjo.__version__
        yield "Python", sys.version
        yield "Django", django.get_version()
        yield from self._database_info()

    @staticmethod
    def _database_info():
        try:
            if connection.vendor == "sqlite":
                import sqlite3

                yield "SQLite", sqlite3.sqlite_version
            elif connection.vendor == "postgresql":
                connection.ensure_connection()
                yield "PostgreSQL", ".".join(map(str, connection.pg_version_tuple))
            elif connection.vendor == "mysql":
                connection.ensure_connection()
                yield "MySQL", ".".join(map(str, connection.mysql_version))
        except Exception:  # the About page must not fail on this
            yield connection.vendor, ""

    def collect(self):
        """Return a sorted list of `(name, version)` tuples, Tracjo
        first."""
        info = []
        for provider in self.providers:
            info.extend(provider.get_system_info() or [])
        return sorted(
            set(info), key=lambda args: (args[0] != "Tracjo", args[0].lower())
        )


def get_system_info():
    """Return the name and version of Tracjo and the packages it uses."""
    return SystemInfo().collect()
