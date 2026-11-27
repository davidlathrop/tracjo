"""Manage the ticket resolutions (``resolution`` in ``trac-admin``)."""

from tracjo.tickets.admin import ResolutionAdminPanel, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Manage the ticket resolutions."
    provider = ResolutionAdminPanel
