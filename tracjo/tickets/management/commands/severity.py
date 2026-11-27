"""Manage the ticket severities (``severity`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import SeverityAdminPanel


class Command(TracAdminCommand):
    help = "Manage the ticket severities."
    provider = SeverityAdminPanel
