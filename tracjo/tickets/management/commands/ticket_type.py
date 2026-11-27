"""Manage the ticket types (``ticket_type`` in ``trac-admin``)."""

from tracjo.tickets.admin import TicketAdminCommand, TicketTypeAdminPanel


class Command(TicketAdminCommand):
    help = "Manage the ticket types."
    provider = TicketTypeAdminPanel
