"""The tools of the roadmap."""

from typing import Annotated

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.tickets.models import Milestone, simplify_whitespace
from tracjo.tickets.roadmap import (
    MilestoneModule,
    apply_ticket_permissions,
    get_ticket_stats,
    get_tickets_for_milestone,
)
from tracjo.utils.datefmt import format_datetime

from ..api import IMcpToolProvider, iso, mcp_tool
from .attachments import attachment_list

__all__ = [
    "RoadmapTools",
    "milestone_data",
    "viewable_milestone",
    "viewable_milestones",
]

Name = Annotated[str, "Name of the milestone.", {"minLength": 1}]
Description = Annotated[str | None, "The description, in Trac wiki markup."]
Due = Annotated[
    str | None,
    "Date it is due, such as 2026-05-31 or 2026-05-31T18:00:00Z. '' for none.",
]
Retarget = Annotated[
    str | None, "Milestone to move the tickets to. They are left without if omitted."
]


def viewable_milestones(ctx, include_completed=True):
    return [
        milestone
        for milestone in Milestone.select(include_completed)
        if "MILESTONE_VIEW" in ctx.perm(milestone.resource)
    ]


def viewable_milestone(ctx, name):
    ctx.perm("milestone", name).require("MILESTONE_VIEW")
    return Milestone.fetch(name)


def milestone_data(ctx, milestone, details=True):
    tickets = apply_ticket_permissions(
        ctx.request, get_tickets_for_milestone(milestone.name)
    )
    stats = get_ticket_stats(MilestoneModule().stats_provider, tickets)
    data = {
        "name": milestone.name,
        "url": ctx.request.abs_href.milestone(milestone.name),
        "due": iso(milestone.due),
        "completed": iso(milestone.completed),
        "tickets": {
            "total": stats.count,
            "done_percent": stats.done_percent,
            "groups": {i["title"]: i["count"] for i in stats.intervals},
        },
    }
    if details:
        data["description"] = milestone.description or ""
        data["attachments"] = attachment_list(ctx, "milestone", milestone.name)
        data["ticket_numbers"] = sorted(ticket["id"] for ticket in tickets)
    return data


class RoadmapTools(Component, IMcpToolProvider):
    """MCP tools to follow and plan milestones."""

    mcp_module = MilestoneModule
    mcp_realm = "milestone"

    def _save(self, ctx, milestone, **args):
        """Submit the form editing a milestone, which has all its
        properties: those not in `args` keep their values."""

        def date_args(check_box, field, date):
            if not date:
                return {}
            if not isinstance(date, str):
                date = format_datetime(date, "iso8601", ctx.request.tz)
            return {check_box: "on", field: date}

        due = args.pop("due")
        completed = args.pop("completed")
        ctx.submit(
            MilestoneModule().process_request,
            action="edit",
            # The module takes the name of a milestone to create from there.
            id=milestone.name if milestone.exists else args["name"],
            **date_args("due", "duedate", milestone.due if due is None else due),
            **date_args(
                "completed",
                "completeddate",
                milestone.completed if completed is None else completed,
            ),
            **args,
        )
        result = milestone_data(ctx, Milestone.fetch(simplify_whitespace(args["name"])))
        if ctx.warnings:
            result["warnings"] = ctx.warnings
        return result

    @mcp_tool("List milestones", requires="MILESTONE_VIEW")
    def list_milestones(
        self,
        ctx,
        include_completed: Annotated[bool, "Include the completed milestones."] = False,
    ):
        """List the milestones of the roadmap, with their dates and the
        progress of their tickets."""
        return {
            "milestones": [
                milestone_data(ctx, milestone, details=False)
                for milestone in viewable_milestones(ctx, include_completed)
            ]
        }

    @mcp_tool("Read a milestone", requires="MILESTONE_VIEW")
    def get_milestone(self, ctx, name: Name):
        """Get a milestone: its description, its dates, the progress and the
        numbers of its tickets."""
        return milestone_data(ctx, viewable_milestone(ctx, name))

    @mcp_tool("Create a milestone", scope="write", requires="MILESTONE_CREATE")
    def create_milestone(
        self, ctx, name: Name, description: Description = None, due: Due = None
    ):
        """Add a milestone to the roadmap."""
        ctx.perm("milestone", name).require("MILESTONE_CREATE")
        if any(m.name == simplify_whitespace(name) for m in Milestone.select()):
            # The form would change it.
            raise TracError(f'The milestone "{name}" already exists.')
        return self._save(
            ctx,
            Milestone(),
            name=name,
            description=description or "",
            due=due,
            completed=None,
        )

    @mcp_tool("Change a milestone", scope="write", requires="MILESTONE_MODIFY")
    def update_milestone(
        self,
        ctx,
        name: Name,
        new_name: Annotated[str | None, "Another name."] = None,
        description: Description = None,
        due: Due = None,
        completed: Annotated[
            str | None,
            "Date it was completed, such as 'now' or 2026-05-31. '' to open it again.",
        ] = None,
        retarget_open_tickets: Annotated[
            bool, "When completing it, move its open tickets: see retarget_to."
        ] = False,
        retarget_to: Retarget = None,
    ):
        """Rename a milestone, change its description or its dates, or
        complete it. What is omitted is left as it is."""
        milestone = viewable_milestone(ctx, name)
        ctx.perm(milestone.resource).require("MILESTONE_MODIFY")
        if description is None:
            description = milestone.description
        return self._save(
            ctx,
            milestone,
            name=new_name or name,
            description=description,
            due=due,
            completed=completed,
            retarget="on" if retarget_open_tickets else None,
            target=retarget_to,
        )

    @mcp_tool(
        "Delete a milestone",
        scope="admin",
        requires="MILESTONE_DELETE",
        destructive=True,
    )
    def delete_milestone(self, ctx, name: Name, retarget_to: Retarget = None):
        """Delete a milestone. This cannot be undone. Its tickets stay."""
        milestone = viewable_milestone(ctx, name)
        ctx.perm(milestone.resource).require("MILESTONE_DELETE")
        ctx.confirm(f'Delete the milestone "{name}" permanently?')
        ctx.submit(
            MilestoneModule().process_request,
            action="delete",
            id=name,
            target=retarget_to,
        )
        return {"deleted": name}
