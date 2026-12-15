"""The resources that the site offers to MCP clients: what Trac calls
resources too, under ``trac:`` URIs that follow the URLs of the pages::

    trac://project                          the project
    trac://wiki/Dev/Setup?version=3         a wiki page
    trac://ticket/42                        a ticket
    trac://milestone/1.0                    a milestone
    trac://report/1                         a report
    trac://changeset/1234?path=repository   a changeset
    trac://source/trunk/README?rev=1234     a file or directory
    trac://attachment/wiki/Dev/Setup/a.png  an attachment

Wiki pages, files and attachments are given as they are, the rest in JSON.
"""

import json
from urllib.parse import parse_qs, quote, unquote, urlsplit

from django.db.models import Max

from tracjo.core.components import Component
from tracjo.core.project import project
from tracjo.core.resource import ResourceNotFound
from tracjo.tickets.models import Ticket
from tracjo.tickets.report import ReportModule
from tracjo.tickets.roadmap import MilestoneModule
from tracjo.tickets.web_ui import TicketModule
from tracjo.versioncontrol.web_ui.browser import BrowserModule
from tracjo.versioncontrol.web_ui.changeset import ChangesetModule
from tracjo.wiki.web_ui import WikiModule

from .api import IMcpResourceProvider, is_component_enabled
from .tools.attachments import fetch_attachment, file_contents, read_attachment
from .tools.reports import report_data, viewable_report, viewable_reports
from .tools.roadmap import milestone_data, viewable_milestone, viewable_milestones
from .tools.site import project_data
from .tools.source import (
    changeset_data,
    find_node,
    find_repository,
    node_content,
    repository_list,
)
from .tools.tickets import ticket_data, viewable_ticket
from .tools.wiki import fetch_page, guide_pages, viewable_pages

__all__ = ["TracResources", "attachment_uri", "changeset_uri", "resource_uri"]

WIKI_TYPE = "text/x-trac-wiki"
JSON_TYPE = "application/json"
DIRECTORY_TYPE = "inode/directory"


def resource_uri(realm, id=""):
    """Return the URI of a resource."""
    return f"trac://{realm}/{quote(str(id), safe='/')}" if id else f"trac://{realm}"


def attachment_uri(realm, parent, filename):
    # Slashes are escaped in file names, as they separate them from the page.
    return f"{resource_uri('attachment', f'{realm}/{parent}')}/{quote(filename, '')}"


def changeset_uri(revision, repository=""):
    uri = resource_uri("changeset", revision)
    return f"{uri}?path={quote(repository)}" if repository else uri


class TracResources(Component, IMcpResourceProvider):
    """MCP resources for the wiki pages, tickets, milestones, reports,
    attachments and source code of the site."""

    #: The components without which there are no resources of a realm.
    _modules = {
        "wiki": WikiModule,
        "ticket": TicketModule,
        "milestone": MilestoneModule,
        "report": ReportModule,
        "source": BrowserModule,
        "changeset": ChangesetModule,
    }

    _templates = (
        ("wiki", "{+name}", "Wiki page", WIKI_TYPE),
        ("ticket", "{number}", "Ticket, with its comments and changes", JSON_TYPE),
        (
            "milestone",
            "{name}",
            "Milestone, with the progress of its tickets",
            JSON_TYPE,
        ),
        ("report", "{number}", "Definition of a report", JSON_TYPE),
        ("source", "{+path}{?rev}", "File or directory of a repository", None),
        ("changeset", "{revision}{?path}", "Changeset of a repository", JSON_TYPE),
        ("attachment", "{realm}/{+parent}/{filename}", "Attached file", None),
    )

    def _is_enabled(self, realm):
        return is_component_enabled(self._modules.get(realm))

    def _parse(self, uri):
        """Return the realm, the id and the parameters that a URI gives, or
        `None` if it is not one of ours."""
        try:
            parts = urlsplit(uri)
        except ValueError:
            return None
        if parts.scheme != "trac" or not self._is_enabled(parts.netloc):
            return None
        params = {name: values[0] for name, values in parse_qs(parts.query).items()}
        path = parts.path.removeprefix("/")
        if parts.netloc != "attachment":  # see `attachment_uri`
            path = unquote(path)
        return parts.netloc, path, params

    # IMcpResourceProvider methods

    def list_resources(self, ctx):
        yield {
            "uri": resource_uri("project"),
            "name": "project",
            "title": project.name,
            "description": "The project, its ticket fields and its repositories",
            "mimeType": JSON_TYPE,
            "annotations": {"priority": 1.0},
        }
        if self._is_enabled("wiki"):
            guide = guide_pages()
            for name in viewable_pages(ctx):
                yield {
                    "uri": resource_uri("wiki", name),
                    "name": name,
                    "title": f"Wiki page {name}",
                    "mimeType": WIKI_TYPE,
                    "annotations": {"priority": 0.1 if name in guide else 0.6},
                }
        if self._is_enabled("milestone"):
            for milestone in viewable_milestones(ctx, include_completed=False):
                yield {
                    "uri": resource_uri("milestone", milestone.name),
                    "name": milestone.name,
                    "title": f"Milestone {milestone.name}",
                    "mimeType": JSON_TYPE,
                }
        if self._is_enabled("report"):
            for report in viewable_reports(ctx):
                yield {
                    "uri": resource_uri("report", report.id),
                    "name": f"report:{report.id}",
                    "title": f"Report {report.id}: {report.title}",
                    "mimeType": JSON_TYPE,
                }
        if self._is_enabled("source"):
            for repository in repository_list(ctx):
                yield {
                    "uri": resource_uri("source", repository["path"]),
                    "name": repository["name"],
                    "title": f"Repository {repository['name']}",
                    "description": repository["description"],
                    "mimeType": DIRECTORY_TYPE,
                }

    def list_resource_templates(self, ctx):
        for realm, template, title, mimetype in self._templates:
            if self._is_enabled(realm):
                data = {
                    "uriTemplate": f"trac://{realm}/{template}",
                    "name": realm,
                    "title": title,
                }
                if mimetype:
                    data["mimeType"] = mimetype
                yield data

    def read_resource(self, ctx, uri):
        parsed = self._parse(uri)
        if parsed is None:
            return None
        realm, id, params = parsed
        read = getattr(self, f"_read_{realm}", None)
        if read is None or (not id and realm not in ("project", "source")):
            return None
        content = read(ctx, uri, id, params)
        if content is None or isinstance(content, list):
            return content
        text = json.dumps(content, default=str, ensure_ascii=False, indent=1)
        return [{"uri": uri, "mimeType": JSON_TYPE, "text": text}]

    def get_resource_state(self, ctx, uri):
        realm, id, params = self._parse(uri) or ("", "", {})
        if params:
            return None
        if realm == "wiki":
            page = fetch_page(ctx, id)
            return page.version, page.text, page.readonly
        if realm == "ticket":
            # Edited comments leave the date of the ticket alone.
            ticket = viewable_ticket(ctx, id)
            edited = ticket.changes.aggregate(last=Max("pk"))["last"]
            return ticket["changetime"], edited
        if realm == "milestone":
            return milestone_data(ctx, viewable_milestone(ctx, id))
        if realm == "report":
            return report_data(ctx, viewable_report(ctx, id))
        return None

    def complete_resource(self, ctx, template, argument, value):
        for realm, pattern, _title, _type in self._templates:
            if template == f"trac://{realm}/{pattern}":
                break
        else:
            return None
        complete = {
            ("wiki", "name"): complete_page,
            ("ticket", "number"): complete_ticket,
            ("milestone", "name"): complete_milestone,
            ("report", "number"): complete_report,
            ("source", "path"): complete_repository,
            ("changeset", "path"): complete_repository,
            ("attachment", "realm"): lambda ctx, value: [
                realm
                for realm in ("milestone", "ticket", "wiki")
                if realm.startswith(value)
            ],
        }.get((realm, argument))
        return complete(ctx, value) if complete else []

    # Contents

    def _read_project(self, ctx, uri, id, params):
        return project_data(ctx)

    def _read_wiki(self, ctx, uri, id, params):
        version = params.get("version")
        if version is not None and not version.isdecimal():
            raise ResourceNotFound(f"Invalid version: {version}")
        page = fetch_page(ctx, id, version)
        return [{"uri": uri, "mimeType": WIKI_TYPE, "text": page.text or ""}]

    def _read_ticket(self, ctx, uri, id, params):
        return ticket_data(ctx, viewable_ticket(ctx, id))

    def _read_milestone(self, ctx, uri, id, params):
        return milestone_data(ctx, viewable_milestone(ctx, id))

    def _read_report(self, ctx, uri, id, params):
        return report_data(ctx, viewable_report(ctx, id))

    def _read_changeset(self, ctx, uri, id, params):
        repos, _path = find_repository(params.get("path"))
        return changeset_data(ctx, repos, id)

    def _read_source(self, ctx, uri, id, params):
        _repos, node = find_node(ctx, id, params.get("rev"))
        if node.isdir:
            names = sorted(
                f"{entry.name}/" if entry.isdir else entry.name
                for entry in node.get_entries()
                if entry.is_viewable(ctx.perm)
            )
            text = "\n".join(names)
            return [{"uri": uri, "mimeType": DIRECTORY_TYPE, "text": text}]
        return [file_contents(uri, node.name, node_content(node), node.content_type)]

    def _read_attachment(self, ctx, uri, id, params):
        parent, _, filename = id.rpartition("/")
        realm, _, parent = unquote(parent).partition("/")
        if not parent or not filename:
            return None
        filename = unquote(filename)
        attachment = fetch_attachment(ctx, realm, parent, filename)
        return [file_contents(uri, filename, read_attachment(attachment))]


# -- completion of arguments, for the resources and the prompts


def complete_page(ctx, value):
    return viewable_pages(ctx, value)


def complete_milestone(ctx, value):
    names = (milestone.name for milestone in viewable_milestones(ctx))
    return [name for name in names if name.lower().startswith(value.lower())]


def complete_ticket(ctx, value):
    """The most recent tickets whose number starts with `value`."""
    if value and not value.isdecimal():
        return []
    numbers = Ticket.objects.order_by("-id").values_list("id", flat=True)[:1000]
    found = []
    for number in numbers:
        if len(found) == 100:
            break
        if str(number).startswith(value) and "TICKET_VIEW" in ctx.perm(
            "ticket", number
        ):
            found.append(str(number))
    return found


def complete_report(ctx, value):
    numbers = (str(report.id) for report in viewable_reports(ctx))
    return [number for number in numbers if number.startswith(value)]


def complete_repository(ctx, value):
    paths = (repository["path"] for repository in repository_list(ctx))
    return [path for path in paths if path and path.startswith(value)]
