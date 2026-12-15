"""The tools of the issue tracker."""

import re
from html.parser import HTMLParser
from typing import Annotated
from urllib.parse import urlsplit

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.batch import BatchModifyModule
from tracjo.tickets.models import Ticket
from tracjo.tickets.query import Query, QueryModule
from tracjo.tickets.web_ui import TicketModule
from tracjo.utils import as_bool
from tracjo.utils.datefmt import to_utimestamp
from tracjo.utils.text import is_obfuscated
from tracjo.web.api import arg_list_to_args, parse_arg_list
from tracjo.web.chrome import Chrome

from ..api import IMcpToolProvider, iso, mcp_tool, message_text
from .attachments import attachment_list

__all__ = ["TicketTools", "field_list", "run_query", "ticket_data", "viewable_ticket"]

TicketDeleter = "tracjo.contrib.ticket.deleter.TicketDeleter"

TicketNumber = Annotated[int, "Number of the ticket.", {"minimum": 1}]
Fields = Annotated[
    dict[str, str | int | float | bool | None],
    "Values of other fields by name, such as type, priority, milestone, component, "
    "version, keywords, cc and the custom fields. get_project_info lists the "
    "fields of this site and the values they accept. Empty a field with ''.",
]
Action = Annotated[
    str | None,
    "The workflow action to take, which determines the status. The status is "
    "left alone if omitted.",
]
Owner = Annotated[
    str | None, "The new owner (user name), for the actions that set the owner."
]
CommentNumber = Annotated[int, "Number of the comment.", {"minimum": 1}]

#: The fields that get_ticket gives apart from the others.
_SPECIAL_FIELDS = frozenset({"summary", "description", "time", "changetime"})
_USER_FIELDS = frozenset({"reporter", "owner", "cc"})


def viewable_ticket(ctx, number):
    """Return a ticket that the user may view."""
    ctx.perm("ticket", number).require("TICKET_VIEW")
    return Ticket.fetch(number)


def field_list(ctx):
    """Describe the fields of the tickets that users can set."""
    fields = []
    for field in TicketSystem().get_ticket_fields():
        name = field["name"]
        if name in ("time", "changetime", "status", "resolution"):
            continue
        details = {"name": name, "label": str(field["label"]), "type": field["type"]}
        if "options" in field:
            details["options"] = [
                option
                for option in field["options"]
                if name != "milestone" or _can_set_milestone(ctx, option)
            ]
            details["optional"] = field.get("optional", False)
        if field.get("value"):
            details["default"] = field["value"]
        if field.get("custom"):
            details["custom"] = True
        fields.append(details)
    return fields


def _can_set_milestone(ctx, name):
    """Whether the user may schedule tickets for a milestone. The pages only
    offer those milestones."""
    return "TICKET_CHG_MILESTONE" in ctx.perm("milestone", name)


# -- workflow


class _ControlParser(HTMLParser):
    """Collects the inputs of the control of a workflow action, with the
    values that a browser would send for them."""

    def __init__(self):
        super().__init__()
        self.inputs = {}
        self._select = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name")
        if tag == "input" and name:
            self.inputs[name] = {"value": attrs.get("value") or ""}
        elif tag == "select" and name:
            self._select = self.inputs[name] = {"value": None, "options": []}
        elif tag == "option" and self._select is not None:
            value = attrs.get("value") or ""
            self._select["options"].append(value)
            if self._select["value"] is None or "selected" in attrs:
                self._select["value"] = value


def _actions(ctx, ticket):
    """Return the workflow actions that the user can take on a ticket, by
    name: the description of each, and the inputs of its control."""
    request = ctx.request
    request.args = arg_list_to_args([])
    module = TicketModule()
    actions = {}
    for name in TicketSystem().get_available_actions(request, ticket):
        parser = _ControlParser()
        label = name
        hints = []
        changes = {}
        for controller in module._get_action_controllers(request, ticket, name):
            label, control, hint = controller.render_ticket_action_control(
                request, ticket, name
            )
            parser.feed(str(control))
            hints.append(message_text(hint))
            changes.update(controller.get_ticket_changes(request, ticket, name))
        actions[name] = {
            "label": str(label),
            "hint": " ".join(hints),
            "inputs": parser.inputs,
            "changes": changes,
        }
    return actions


#: The arguments of the tools that fill in the inputs of the actions, with
#: how the names of these inputs end.
_ACTION_INPUTS = {"owner": "_reassign_owner", "resolution": "_resolve_resolution"}


def _action_list(actions):
    """Describe the actions for get_ticket."""
    result = []
    for name, action in actions.items():
        details = {"action": name, "label": action["label"], "hint": action["hint"]}
        for argument, suffix in _ACTION_INPUTS.items():
            for input_name, control in action["inputs"].items():
                if input_name.endswith(suffix):
                    details[argument] = {"default": control["value"]}
                    if "options" in control:
                        details[argument]["options"] = control["options"]
        result.append(details)
    return result


def _action_args(actions, name, **values):
    """Return the request arguments that take the action `name`, its inputs
    filled in with the arguments of the tool."""
    if name is None:
        # The action that changes nothing, or for a new ticket the one that
        # the page selects.
        unchanged = [key for key, action in actions.items() if not action["changes"]]
        name = next(iter(unchanged or actions), None)
    if name not in actions:
        raise TracError(
            f"The action '{name}' is not available. The available actions are: "
            f"{', '.join(actions) or 'none'}."
        )
    inputs = {key: control["value"] for key, control in actions[name]["inputs"].items()}
    for argument, value in values.items():
        if value is None:
            continue
        suffix = _ACTION_INPUTS[argument]
        names = [key for key in inputs if key.endswith(suffix)]
        if not names:
            suitable = [
                key
                for key, action in actions.items()
                if any(i.endswith(suffix) for i in action["inputs"])
            ]
            raise TracError(
                f"The action '{name}' does not set the {argument}. Those that "
                f"do are: {', '.join(suitable) or 'none'}."
            )
        options = actions[name]["inputs"][names[0]].get("options")
        if options is not None and value not in options:
            raise TracError(
                f"'{value}' is not a valid {argument}. The choices are: "
                f"{', '.join(options)}."
            )
        inputs[names[0]] = value
    return {"action": name, **inputs}


def _field_args(ctx, fields, prefix, ticket=None):
    """Return the request arguments that set the fields of a ticket."""
    known = TicketSystem().get_ticket_fields()
    args = {}
    for name, value in fields.items():
        field = known.by_name(name)
        if name in ("status", "resolution"):
            raise TracError(f"The {name} is set by workflow actions: give an action.")
        if field is None or name in Ticket.protected_fields:
            names = ", ".join(field["name"] for field in field_list(ctx))
            raise TracError(f"There is no field '{name}'. The fields are: {names}.")
        if isinstance(value, bool):
            value = "1" if value else "0"
        value = "" if value is None else str(value)
        unchanged = ticket is not None and value == (ticket[name] or "")
        if name in _USER_FIELDS and is_obfuscated(value):
            raise TracError(
                f"The field '{name}' has hidden e-mail addresses (@…), which "
                f"cannot be saved. You may not change this field."
            )
        if name == "milestone" and value and not unchanged:
            ctx.perm("milestone", value).require("TICKET_CHG_MILESTONE")
        if name == "cc" and not unchanged:
            _check_cc(ctx, ticket, value)
        args[prefix + name] = value
    return args


def _check_cc(ctx, ticket, value):
    """Check that the user may change the Cc list that way: like the page,
    let them add and remove themselves only, unless they have the
    permission to edit it."""
    cc_list = Chrome().cc_list
    old = cc_list(ticket["cc"]) if ticket is not None else []
    if (set(old) ^ set(cc_list(value))) - {ctx.request.authname}:
        perm = ctx.perm(ticket.resource) if ticket is not None else ctx.perm("ticket")
        perm.require("TICKET_EDIT_CC")


# -- results


def ticket_data(ctx, ticket):
    """Return everything about a ticket."""
    resource = ticket.resource
    fields = {}
    for field in ticket.fields:
        name = field["name"]
        value = ticket[name]
        if name in _SPECIAL_FIELDS or not value:
            continue
        if name in _USER_FIELDS:
            value = ctx.author(value, resource)
        elif name in ticket.time_fields:
            value = iso(value) if hasattr(value, "isoformat") else value
        elif field["type"] == "checkbox":
            value = as_bool(value)
        fields[name] = value
    return {
        "id": ticket.id,
        "url": ctx.request.abs_href.ticket(ticket.id),
        "summary": ticket["summary"] or "",
        "created": iso(ticket["time"]),
        "modified": iso(ticket["changetime"]),
        "revision": str(to_utimestamp(ticket["changetime"])),
        "fields": fields,
        "description": ticket["description"] or "",
        "attachments": attachment_list(ctx, "ticket", ticket.id),
        "changes": [
            _change_data(ctx, ticket, change)
            for change in TicketModule().grouped_changelog_entries(ticket)
            if change["permanent"]
        ],
        "actions": _action_list(_actions(ctx, ticket)),
    }


def _change_data(ctx, ticket, change):
    data = {
        "comment_number": change.get("cnum"),
        "date": iso(change["date"]),
        "author": ctx.author(change.get("author"), ticket.resource),
        "comment": change["comment"] or "",
    }
    if "replyto" in change:
        data["reply_to"] = change["replyto"]
    fields = {}
    for name, values in change["fields"].items():
        old, new = values["old"], values["new"]
        if name in _USER_FIELDS:
            old, new = (ctx.author(value, ticket.resource) for value in (old, new))
        elif name in ticket.time_fields:
            old, new = (
                iso(value) if hasattr(value, "isoformat") else value
                for value in (old, new)
            )
        fields[name] = {"old": old or "", "new": new or ""}
    if fields:
        data["fields"] = fields
    return data


def _parse_query(text, report=None, **options):
    """Return the `Query` for a text in the query language, or for the query
    string of a query page (``?status=new``), as saved queries have them."""
    text = "".join(line.strip() for line in text.splitlines())
    text = text.removeprefix("query:")
    if not text.startswith("?"):
        options = {k: v for k, v in options.items() if v is not None}
        # What the text says has precedence.
        return Query.from_string(text, report=report, **options)
    arg_list = parse_arg_list(text)
    args = arg_list_to_args(arg_list)
    return Query(
        report,
        QueryModule()._get_constraints(arg_list=arg_list),
        list(args.getlist("col")),
        args.get("order"),
        as_bool(args.get("desc")),
        args.get("group"),
        as_bool(args.get("groupdesc")),
        as_bool(args.get("verbose")),
        list(args.getlist("row")),
        options.get("page"),
        args.get("max", options.get("max")),
    )


def run_query(ctx, text, report=None, **options):
    """Run a ticket query, and return the tickets that the user may view."""
    query = _parse_query(text, report, **options)
    if not query.max:
        query.max = QueryModule().items_per_page
        query.has_more_pages = True
        query.offset = query.max * (query.page - 1)
    rows = query.execute(ctx.request)
    if 0 < query.num_items <= query.offset:
        # The pages show the only page there is, whatever the number asked.
        raise TracError(f"Page {query.page} is beyond the number of pages.")
    tickets = []
    for row in rows:
        resource = Resource("ticket", row["id"])
        if "TICKET_VIEW" not in ctx.perm(resource):
            continue
        data = {"id": row["id"], "url": ctx.request.abs_href.ticket(row["id"])}
        for name, value in row.items():
            if name in ("id", "href") or name.startswith("_"):
                continue
            if name in _USER_FIELDS:
                value = ctx.author(value, resource)
            elif hasattr(value, "isoformat"):
                value = iso(value)
            data[name] = value
        tickets.append(data)
    return {
        "total": query.num_items,
        "page": query.page,
        "page_size": query.max,
        "url": query.get_href(ctx.request.abs_href),
        "tickets": tickets,
    }


class TicketTools(Component, IMcpToolProvider):
    """MCP tools to find, read and change tickets."""

    mcp_module = TicketModule
    mcp_realm = "ticket"

    def _saved(self, ctx, number, **data):
        """The result of the tools that changed a ticket."""
        data = {"id": number, "url": ctx.request.abs_href.ticket(number), **data}
        if "TICKET_VIEW" in ctx.perm("ticket", number):
            ticket = Ticket.fetch(number)
            data["summary"] = ticket["summary"]
            for name in ("status", "resolution"):
                data[name] = ticket[name] or ""
            data["owner"] = ctx.author(ticket["owner"], ticket.resource) or ""
            data["revision"] = str(to_utimestamp(ticket["changetime"]))
        if ctx.warnings:  # about the notifications: the change is saved
            data["warnings"] = ctx.warnings
        return data

    @mcp_tool("Query tickets", requires="TICKET_VIEW", module=QueryModule)
    def query_tickets(
        self,
        ctx,
        query: Annotated[
            str,
            "A query in the Trac query language: field=value filters joined with &. "
            "Operators: = is, != is not, ~= contains, !~= does not contain, ^= starts "
            "with, $= ends with. | separates alternative values, &or& alternative "
            "groups of filters. $USER is the current user. Dates take ranges: "
            "created=2026-01-01..2026-02-01, modified=1 week ago.. . Options: "
            "order=<field>, desc=1, group=<field>, and col=<field>|<field> for the "
            "fields to return. Example: "
            "status!=closed&owner=$USER&component=ui|api&order=priority",
        ] = "status!=closed&order=priority",
        page: Annotated[int, "Page of the results.", {"minimum": 1}] = 1,
        page_size: Annotated[
            int, "Tickets per page.", {"minimum": 1, "maximum": 500}
        ] = 50,
    ):
        """Find tickets by the values of their fields. To find words in
        descriptions and comments, use search."""
        ctx.perm("ticket").require("TICKET_VIEW")
        return run_query(ctx, query, page=page, max=page_size)

    @mcp_tool("Read a ticket", requires="TICKET_VIEW")
    def get_ticket(self, ctx, ticket: TicketNumber):
        """Get a ticket: its fields, its description, its comments and
        changes, its attachments, and the workflow actions that the user can
        take with update_ticket."""
        return ticket_data(ctx, viewable_ticket(ctx, ticket))

    @mcp_tool("Create a ticket", scope="write", requires="TICKET_CREATE")
    def create_ticket(
        self,
        ctx,
        summary: Annotated[str, "The title of the ticket.", {"minLength": 1}],
        description: Annotated[str, "The description, in Trac wiki markup."] = "",
        fields: Fields | None = None,
        action: Action = None,
        owner: Owner = None,
    ):
        """Create a ticket, reported by the user. Search for existing tickets
        about the same thing first."""
        values = {"summary": summary, "description": description, **(fields or {})}
        args = _field_args(ctx, values, "field_")
        actions = _actions(ctx, Ticket())
        if action is None and owner is not None:
            # Like the page, which has the owner next to that action.
            action = next(
                (
                    name
                    for name, details in actions.items()
                    if any(i.endswith("_reassign_owner") for i in details["inputs"])
                ),
                None,
            )
        args.update(_action_args(actions, action, owner=owner))
        response = ctx.submit(TicketModule()._process_newticket_request, **args)
        match = re.search(r"/ticket/(\d+)\Z", urlsplit(response.url).path)
        if match is None:
            return {"message": "Created, but you may not view the ticket."}
        return self._saved(ctx, int(match[1]))

    @mcp_tool(
        "Comment on or change a ticket",
        scope="write",
        requires=("TICKET_APPEND", "TICKET_CHGPROP", "TICKET_EDIT_DESCRIPTION"),
    )
    def update_ticket(
        self,
        ctx,
        ticket: TicketNumber,
        comment: Annotated[str, "A comment to add, in Trac wiki markup."] = "",
        fields: Annotated[
            Fields | None, "It can also have the summary and the description."
        ] = None,
        action: Action = None,
        owner: Owner = None,
        resolution: Annotated[
            str | None, "The resolution, for the actions that set it."
        ] = None,
        reply_to: Annotated[
            int | None, "Number of the comment that the comment answers."
        ] = None,
        revision: Annotated[
            str | None,
            "The revision given by get_ticket. If the ticket has changed since, "
            "nothing is saved.",
        ] = None,
    ):
        """Add a comment to a ticket, change its fields, or take a workflow
        action (close, reopen, reassign...), all at once. To close a ticket
        with the default workflow, use action="resolve" and a resolution.
        get_ticket lists the actions that are available."""
        target = viewable_ticket(ctx, ticket)
        current = str(to_utimestamp(target["changetime"]))
        args = _field_args(ctx, fields or {}, "field_", target)
        args.update(
            _action_args(
                _actions(ctx, target), action, owner=owner, resolution=resolution
            )
        )
        ctx.submit(
            TicketModule()._process_ticket_request,
            id=ticket,
            submit="1",
            comment=comment,
            replyto=reply_to,
            start_time=revision or current,
            view_time=revision or current,
            **args,
        )
        saved = self._saved(ctx, ticket)
        if saved.get("revision") == current:
            raise TracError("Nothing to save: the ticket is already like that.")
        return saved

    @mcp_tool(
        "Change several tickets",
        scope="write",
        requires="TICKET_BATCH_MODIFY",
        module=BatchModifyModule,
    )
    def batch_update_tickets(
        self,
        ctx,
        tickets: Annotated[
            list[int], "Numbers of the tickets.", {"minItems": 1, "maxItems": 500}
        ],
        comment: Annotated[str, "A comment to add to each, in wiki markup."] = "",
        fields: Fields | None = None,
        action: Action = None,
        owner: Owner = None,
        resolution: Annotated[
            str | None, "The resolution, for the actions that set it."
        ] = None,
    ):
        """Make the same change to several tickets, with one notification for
        all of them."""
        targets = []
        for number in dict.fromkeys(tickets):
            target = viewable_ticket(ctx, number)
            ctx.perm(target.resource).require("TICKET_BATCH_MODIFY")
            targets.append(target)
        before = {target.id: target["changetime"] for target in targets}
        args = _field_args(ctx, fields or {}, "batchmod_value_")
        if "cc" in (fields or {}):  # it replaces the list of each ticket
            ctx.perm("ticket").require("TICKET_EDIT_CC")
        for name in ("summary", "description", "owner"):
            if f"batchmod_value_{name}" in args:
                raise TracError(f"The {name} cannot be changed for several tickets.")
        if action is not None or owner is not None or resolution is not None:
            action_args = {}
            for target in targets:
                # Each ticket must be in a status allowing the action.
                action_args = _action_args(
                    _actions(ctx, target), action, owner=owner, resolution=resolution
                )
            args.update(action_args)
        ctx.submit(
            BatchModifyModule().process_request,
            selected_tickets=",".join(map(str, before)),
            batchmod_value_comment=comment,
            **args,
        )
        changed = [
            number
            for number, changetime in before.items()
            if Ticket.fetch(number)["changetime"] != changetime
        ]
        if not changed:
            raise TracError(
                " ".join(ctx.warnings)
                or "Nothing to save: the tickets are already like that."
            )
        result = {"changed": changed}
        if ctx.warnings:
            result["warnings"] = ctx.warnings
        return result

    @mcp_tool("Edit a ticket comment", scope="write", requires="TICKET_APPEND")
    def edit_ticket_comment(
        self,
        ctx,
        ticket: TicketNumber,
        comment_number: CommentNumber,
        comment: Annotated[str, "The new text of the comment, in wiki markup."],
    ):
        """Change the text of a comment. Users can edit their own comments;
        the previous text stays in the history."""
        viewable_ticket(ctx, ticket)
        ctx.submit(
            TicketModule()._process_ticket_request,
            id=ticket,
            edit_comment="1",
            edited_comment=comment,
            cnum_edit=comment_number,
            view_time=to_utimestamp(Ticket.fetch(ticket)["changetime"]),
        )
        return self._saved(ctx, ticket, comment_number=comment_number)

    @mcp_tool(
        "Delete a ticket comment",
        scope="admin",
        requires="TICKET_ADMIN",
        destructive=True,
        module=TicketDeleter,
    )
    def delete_ticket_comment(
        self, ctx, ticket: TicketNumber, comment_number: CommentNumber
    ):
        """Delete a comment, and undo the changes of fields made with it.
        This cannot be undone."""
        from tracjo.contrib.ticket.deleter import TicketDeleter

        target = viewable_ticket(ctx, ticket)
        ctx.perm(target.resource).require("TICKET_ADMIN")
        change = target.get_change(comment_number)
        if not change:
            raise TracError(f"The ticket has no comment {comment_number}.")
        ctx.confirm(f"Delete comment {comment_number} of ticket #{ticket} permanently?")
        ctx.submit(
            TicketDeleter().process_request,
            action="delete-comment",
            id=ticket,
            cnum=comment_number,
            cdate=to_utimestamp(change["date"]),
        )
        return self._saved(ctx, ticket)

    @mcp_tool(
        "Delete a ticket",
        scope="admin",
        requires="TICKET_ADMIN",
        destructive=True,
        module=TicketDeleter,
    )
    def delete_ticket(self, ctx, ticket: TicketNumber):
        """Delete a ticket with its comments and attachments. This cannot be
        undone: prefer closing it, unless it is spam or a mistake."""
        from tracjo.contrib.ticket.deleter import TicketDeleter

        target = viewable_ticket(ctx, ticket)
        ctx.perm(target.resource).require("TICKET_ADMIN")
        ctx.confirm(f'Delete ticket #{ticket} "{target["summary"]}" permanently?')
        ctx.submit(TicketDeleter().process_request, action="delete", id=ticket)
        return {"deleted": ticket}
