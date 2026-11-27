"""Manage the ticket types (``ticket_type`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import TicketTypeAdminPanel


class Command(TracAdminCommand):
    help = "Manage the ticket types."
    provider = TicketTypeAdminPanel
