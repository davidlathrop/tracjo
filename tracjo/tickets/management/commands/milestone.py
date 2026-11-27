"""Manage the milestones (``milestone`` in ``trac-admin``)."""

from tracjo.core.management.base import TracAdminCommand
from tracjo.tickets.admin import MilestoneAdminPanel


class Command(TracAdminCommand):
    help = "Manage the milestones."
    provider = MilestoneAdminPanel
