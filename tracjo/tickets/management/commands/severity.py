"""Manage the ticket severities (``severity`` in ``trac-admin``)."""

from tracjo.tickets.admin import SeverityAdminPanel, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Manage the ticket severities."
    provider = SeverityAdminPanel
