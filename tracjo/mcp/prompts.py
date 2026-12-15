"""The prompts that the site offers to MCP clients."""

import json

from tracjo.core.components import Component
from tracjo.tickets.roadmap import MilestoneModule
from tracjo.tickets.web_ui import TicketModule
from tracjo.versioncontrol.web_ui.changeset import ChangesetModule

from .api import IMcpPromptProvider, Prompt
from .resources import (
    JSON_TYPE,
    changeset_uri,
    complete_milestone,
    complete_repository,
    complete_ticket,
    resource_uri,
)
from .tools.roadmap import milestone_data, viewable_milestone
from .tools.source import changeset_data, find_repository
from .tools.tickets import ticket_data, viewable_ticket

__all__ = ["TracPrompts"]


def _blocks(text, uri, data):
    """Return the content of a message: what to do, and the data to do it
    with, as a resource."""
    content = json.dumps(data, default=str, ensure_ascii=False, indent=1)
    return [
        {"type": "text", "text": text},
        {
            "type": "resource",
            "resource": {"uri": uri, "mimeType": JSON_TYPE, "text": content},
        },
    ]


def _completer(**functions):
    def complete(ctx, argument, value):
        function = functions.get(argument)
        return function(ctx, value) if function else []

    return complete


class TracPrompts(Component, IMcpPromptProvider):
    """MCP prompts for common tasks on tickets, milestones and
    changesets."""

    def get_mcp_prompts(self):
        yield Prompt(
            name="triage_ticket",
            title="Triage a ticket",
            description="Look for duplicates of a ticket, and propose its "
            "component, priority, milestone and next step.",
            arguments=(("ticket", "Number of the ticket", True),),
            function=self._triage_ticket,
            module=TicketModule,
            requires="TICKET_VIEW",
            realm="ticket",
            complete=_completer(ticket=complete_ticket),
        )
        yield Prompt(
            name="milestone_status",
            title="Milestone status",
            description="Report on the progress of a milestone and what is at risk.",
            arguments=(("milestone", "Name of the milestone", True),),
            function=self._milestone_status,
            module=MilestoneModule,
            requires="MILESTONE_VIEW",
            realm="milestone",
            complete=_completer(milestone=complete_milestone),
        )
        yield Prompt(
            name="release_notes",
            title="Release notes",
            description="Write the release notes of a milestone from its closed "
            "tickets.",
            arguments=(
                ("milestone", "Name of the milestone", True),
                ("audience", "Who the notes are for, users by default", False),
            ),
            function=self._release_notes,
            module=MilestoneModule,
            requires="MILESTONE_VIEW",
            realm="milestone",
            complete=_completer(milestone=complete_milestone),
        )
        yield Prompt(
            name="review_changeset",
            title="Review a changeset",
            description="Review the changes of a changeset.",
            arguments=(
                ("revision", "The revision", True),
                ("repository", "Name of the repository, if not the default", False),
            ),
            function=self._review_changeset,
            module=ChangesetModule,
            requires="CHANGESET_VIEW",
            complete=_completer(repository=complete_repository),
        )

    def _triage_ticket(self, ctx, ticket):
        data = ticket_data(ctx, viewable_ticket(ctx, ticket.strip().lstrip("#")))
        return _blocks(
            f"Triage ticket #{data['id']}. Search the site for tickets about the "
            "same thing, open or closed, and for wiki pages that help. Then tell "
            "me: whether it is a duplicate, and of what; whether it has what is "
            "needed to work on it, or which questions to ask the reporter; the "
            "type, component, priority and milestone you propose, and why. Do not "
            "change the ticket before I agree.",
            resource_uri("ticket", data["id"]),
            data,
        )

    def _milestone_status(self, ctx, milestone):
        data = milestone_data(ctx, viewable_milestone(ctx, milestone))
        return _blocks(
            f'Report on the status of the milestone "{data["name"]}". Query its '
            "open tickets, and look at the timeline for what happened lately. "
            "Tell me: whether the due date is realistic; what is blocked, stale or "
            "without an owner; which tickets could be moved to a later milestone. "
            "Refer to tickets by number.",
            resource_uri("milestone", data["name"]),
            data,
        )

    def _release_notes(self, ctx, milestone, audience="users"):
        data = milestone_data(ctx, viewable_milestone(ctx, milestone))
        return _blocks(
            f'Write the release notes of "{data["name"]}" for {audience}. Query '
            "the closed tickets of the milestone, leave out those that were not "
            "fixed (invalid, duplicate, wontfix, worksforme), and read those whose "
            "summary is not clear. Group the changes by kind, say what each one "
            "means for the reader, and refer to the tickets by number. Write in "
            "Trac wiki markup, so that the notes can be saved as a wiki page.",
            resource_uri("milestone", data["name"]),
            data,
        )

    def _review_changeset(self, ctx, revision, repository=""):
        repos, _path = find_repository(repository)
        data = changeset_data(ctx, repos, revision)
        return _blocks(
            f"Review changeset {data['revision']}. Get its diff, and read the files "
            "around it and the tickets that its message refers to where needed. "
            "Report the defects first, each with the file, the line and what goes "
            "wrong; then what could be simpler. Say so if there is nothing to fix.",
            changeset_uri(data["revision"], repos.reponame),
            data,
        )
