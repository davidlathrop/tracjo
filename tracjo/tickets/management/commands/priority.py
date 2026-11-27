"""Manage the ticket priorities (``priority`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import PriorityAdminPanel


class Command(TracAdminCommand):
    help = "Manage the ticket priorities."
    provider = PriorityAdminPanel
