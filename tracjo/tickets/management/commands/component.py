"""Manage the components of the ticket system (``component`` in ``trac-admin``)."""

from tracjo.tickets.admin import ComponentAdminPanel, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Manage the components of the ticket system."
    provider = ComponentAdminPanel
