"""Remove tickets and ticket comments (``ticket`` in ``trac-admin``)."""

from tracjo.tickets.admin import TicketAdmin, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Remove tickets and ticket comments."
    provider = TicketAdmin
