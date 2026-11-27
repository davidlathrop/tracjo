"""Manage the components of the ticket system (``component`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import ComponentAdminPanel


class Command(TracAdminCommand):
    help = "Manage the components of the ticket system."
    provider = ComponentAdminPanel
