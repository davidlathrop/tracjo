"""Manage the versions (``version`` in ``trac-admin``).

Django answers ``django-admin version`` with its own version: ``tracjo-admin``
(`tracjo.console`) passes ``version`` to this command instead."""

from tracjo.tickets.admin import TicketAdminCommand, VersionAdminPanel


class Command(TicketAdminCommand):
    help = "Manage the versions of the project."
    provider = VersionAdminPanel
