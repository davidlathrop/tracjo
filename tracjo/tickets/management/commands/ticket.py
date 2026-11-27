"""Remove tickets and ticket comments (``ticket`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import TicketAdmin


class Command(TracAdminCommand):
    help = "Remove tickets and ticket comments."
    provider = TicketAdmin
