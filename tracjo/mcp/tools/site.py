"""The tools about the site as a whole: the project, search, timeline."""

from datetime import timedelta
from typing import Annotated

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.project import project
from tracjo.search.web_ui import SearchModule
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.web_ui import TicketModule
from tracjo.timeline.web_ui import TimelineModule
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.versioncontrol.web_ui.browser import BrowserModule
from tracjo.web.chrome import web_context

from ..api import (
    IMcpToolProvider,
    is_component_enabled,
    iso,
    mcp_tool,
    message_text,
)
from .source import repository_list
from .tickets import field_list

__all__ = ["SiteTools", "project_data"]


def project_data(ctx):
    """Describe the project, as far as the user may know."""
    request = ctx.request
    data = {
        "name": project.name,
        "description": project.description,
        "url": request.abs_href(),
        "user": request.authname,
        "now": iso(datetime_now(utc)),
    }
    if is_component_enabled(TicketModule) and "TICKET_VIEW" in ctx.perm("ticket"):
        system = TicketSystem()
        data["ticket_fields"] = field_list(ctx)
        data["ticket_statuses"] = sorted(system.get_all_status())
        resolution = system.get_ticket_fields().by_name("resolution")
        data["ticket_resolutions"] = resolution["options"] if resolution else []
    if is_component_enabled(BrowserModule):
        data["repositories"] = repository_list(ctx)
    return data


class SiteTools(Component, IMcpToolProvider):
    """MCP tools to know the project, search the site and follow what
    happens there."""

    def _filters(self, ctx, providers, method):
        """Return the names of the filters that search sources and timeline
        providers offer to the user."""
        return [
            found[0]
            for provider in providers
            for found in getattr(provider, method)(ctx.request) or []
        ]

    def _check_filters(self, wanted, known):
        unknown = set(wanted) - set(known)
        if unknown:
            raise TracError(
                f"Unknown filters: {', '.join(sorted(unknown))}. The filters are: "
                f"{', '.join(known) or 'none'}."
            )

    @mcp_tool("About the project")
    def get_project_info(self, ctx):
        """Get what is needed to use the other tools: the name of the
        project and of the current user, the ticket fields with the values
        they accept, the statuses and resolutions, and the repositories."""
        return project_data(ctx)

    @mcp_tool("Search the site", requires="SEARCH_VIEW", module=SearchModule)
    def search(
        self,
        ctx,
        query: Annotated[
            str,
            "Words that must all be there. Put a phrase between double quotes.",
            {"minLength": 1},
        ],
        filters: Annotated[
            list[str] | None,
            "Where to search, for example ['ticket', 'wiki', 'milestone', "
            "'changeset']. Everywhere if omitted.",
        ] = None,
        max_results: Annotated[
            int, "Number of results.", {"minimum": 1, "maximum": 200}
        ] = 25,
    ):
        """Search the text of tickets and their comments, of wiki pages,
        milestones and changeset messages. The most recent come first."""
        ctx.perm.require("SEARCH_VIEW")
        module = SearchModule()
        sources = module.search_sources
        known = self._filters(ctx, sources, "get_search_filters")
        self._check_filters(filters or (), known)
        terms = module._parse_query(ctx.request, query)
        if not terms:
            raise TracError(" ".join(ctx.warnings))
        results = module._do_search(ctx.request, terms, filters or known)
        base = ctx.request.build_absolute_uri("/")
        return {
            "total": len(results),
            "results": [
                {
                    "title": message_text(title),
                    "url": base.rstrip("/") + href if href.startswith("/") else href,
                    "date": iso(date),
                    "author": ctx.author(author),
                    "excerpt": message_text(excerpt or ""),
                }
                for href, title, date, author, excerpt in results[:max_results]
            ],
        }

    @mcp_tool(
        "Recent activity",
        requires="TIMELINE_VIEW",
        realm="timeline",
        module=TimelineModule,
    )
    def get_timeline(
        self,
        ctx,
        until: Annotated[
            str | None, "Last day of the period, such as 2026-05-31. Today if omitted."
        ] = None,
        days: Annotated[int, "Length of the period in days.", {"minimum": 1}] = 7,
        filters: Annotated[
            list[str] | None,
            "Kinds of events, for example ['ticket', 'ticket_details', 'wiki', "
            "'milestone', 'changeset']. The default ones of the site if omitted.",
        ] = None,
        author: Annotated[str | None, "Only what this user did."] = None,
        max_events: Annotated[
            int, "Number of events, the latest first.", {"minimum": 1, "maximum": 500}
        ] = 100,
    ):
        """List what happened on the site: tickets created, changed and
        closed, wiki pages edited, changesets, milestones completed."""
        module = TimelineModule()
        known = self._filters(ctx, module.event_providers, "get_timeline_filters")
        self._check_filters(filters or (), known)
        response = ctx.visit(
            module.process_request,
            **{"from": until},
            # The module counts the days before that one.
            daysback=days - 1 or 1,
            authors=f'"{author}"' if author else "",
            max=max_events + 1,
            **dict.fromkeys(filters or (), "on"),
        )
        if ctx.warnings:
            raise TracError(" ".join(ctx.warnings))
        data = response.context_data
        context = web_context(ctx.request, absurls=True)
        context.set_hints(wiki_flavor="oneliner", shorten_lines=True)
        start = data["fromdate"] - timedelta(days=days)
        events = [event for event in data["events"] if event["datetime"] > start]
        return {
            "has_more": len(events) > max_events,
            "events": [
                {
                    "kind": event["kind"],
                    "date": iso(event["datetime"]),
                    "author": ctx.author(event["author"]),
                    "title": message_text(event["render"]("title", context)),
                    "description": message_text(
                        event["render"]("description", context) or ""
                    ),
                    "url": str(event["render"]("url", context)),
                }
                for event in events[:max_events]
            ],
        }
