"""Manage the ticket resolutions (``resolution`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import ResolutionAdminPanel


class Command(TracAdminCommand):
    help = "Manage the ticket resolutions."
    provider = ResolutionAdminPanel
