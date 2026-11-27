"""Manage the versions (``version`` in ``trac-admin``).

Django answers ``django-admin version`` with its own version: ``tracjo-admin``
(`tracjo.console`) passes ``version`` to this command instead."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import VersionAdminPanel


class Command(TracAdminCommand):
    help = "Manage the versions of the project."
    provider = VersionAdminPanel
