"""Manage the milestones (``milestone`` in ``trac-admin``)."""

from tracjo.tickets.admin import MilestoneAdminPanel, TicketAdminCommand


class Command(TicketAdminCommand):
    help = "Manage the milestones."
    provider = MilestoneAdminPanel
