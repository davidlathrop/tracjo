"""Manage the ticket priorities (``priority`` in ``trac-admin``)."""

from tracjo.tickets.admin import PriorityAdminPanel, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Manage the ticket priorities."
    provider = PriorityAdminPanel
