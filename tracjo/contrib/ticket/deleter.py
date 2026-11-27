"""Deletion of tickets and ticket comments (ported from
``tracopt.ticket.deleter``).

As in Trac, the component has no URL of its own: its request filter takes
over the requests of the ticket page that ask for ``action=delete`` or
``action=delete-comment`` (the buttons that ``ticketopt/ticketdeleter.js``
adds to the page), by returning itself as the handler; the ticket page
then has `TicketDeleter.process_request` serve them. Its template is
``ticket_delete.html``, in ``tracjo/contrib/templates/``.
"""

from django.shortcuts import redirect
from django.template.response import TemplateResponse

from tracjo.attachments.models import Attachment
from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.tickets.models import Ticket
from tracjo.tickets.web_ui import TicketModule
from tracjo.utils import get_reporter_id
from tracjo.utils.datefmt import from_utimestamp
from tracjo.utils.translation import _
from tracjo.web.api import IRequestFilter, IRequestHandler
from tracjo.web.chrome import add_notice, add_script, add_script_data, add_stylesheet

__all__ = ["TicketDeleter"]


class TicketDeleter(Component, IRequestFilter, IRequestHandler):
    """Ticket and ticket comment deleter.

    This component allows deleting ticket comments and complete tickets. For
    users having `TICKET_ADMIN` permission, it adds a "Delete" button next to
    each "Reply" button on the page. The button in the ticket description
    requests deletion of the complete ticket, and the buttons in the change
    history request deletion of a single comment.

    '''Comment and ticket deletion are irreversible (and therefore
    ''dangerous'') operations.''' For that reason, a confirmation step is
    requested. The confirmation page shows the ticket box (in the case of a
    ticket deletion) or the ticket change (in the case of a comment deletion).
    """

    # ITemplateProvider methods: the template and the static files are those
    # of the ``tracjo.contrib`` app (``templates/ticket_delete.html``,
    # ``static/ticketopt/``).

    # IRequestFilter methods

    def pre_process_request(self, req, handler):
        if handler is not TicketModule():
            return handler
        action = req.args.get("action")
        if action in ("delete", "delete-comment"):
            return self
        else:
            return handler

    def post_process_request(self, req, template, data, metadata=None):
        if template in ("ticket.html", "ticket_preview.html"):
            ticket = data.get("ticket")
            if ticket and ticket.exists and "TICKET_ADMIN" in req.perm(ticket.resource):
                add_script(req, "ticketopt/ticketdeleter.js")
                add_script_data(
                    req, ui={"use_symbols": req.prefs.get("ui.use_symbols")}
                )
        return template, data, metadata

    # IRequestHandler methods (Trac's ``match_request`` returns `False`:
    # there is no URL)

    def process_request(self, req):
        if "id" not in req.args:
            # The view of the ticket page sets the ``id`` argument from the
            # URL, as Trac's `TicketModule.match_request` does; it is still
            # in the URL when the request is taken over before the view.
            match = getattr(req, "resolver_match", None)
            if match and "id" in match.kwargs:
                req.args["id"] = str(match.kwargs["id"])
        id = req.args.getint("id")
        req.perm("ticket", id).require("TICKET_ADMIN")
        ticket = Ticket.fetch(id)
        # Trac reads ``req.args['action']``; ``request.args`` also holds the
        # query string of a POST (``?action=delete``), which makes a list.
        action = req.args.get("action")
        cnum = req.args.get("cnum")
        if req.method == "POST":
            if "cancel" in req.args:
                href = req.href.ticket(id)
                if action == "delete-comment":
                    href += f"#comment:{cnum}"
                return redirect(href)

            if action == "delete":
                ticket.delete()
                add_notice(
                    req,
                    _(
                        "Ticket #%(num)s and all associated data removed.",
                        num=ticket.id,
                    ),
                )
                redirect_to = req.href.query()
                if "query_tickets" in req.prefs:
                    tickets = req.prefs["query_tickets"].split()
                    if str(ticket.id) in tickets:
                        redirect_to = req.prefs["query_href"]
                return redirect(redirect_to)

            elif action == "delete-comment":
                cdate = from_utimestamp(int(req.args.get("cdate")))
                ticket.delete_change(cdate=cdate)
                add_notice(
                    req,
                    _(
                        "The ticket comment %(num)s on ticket "
                        "#%(id)s has been deleted.",
                        num=cnum,
                        id=ticket.id,
                    ),
                )
                return redirect(req.href.ticket(id))

        tm = TicketModule()
        data = tm._prepare_data(req, ticket)
        tm._insert_ticket_data(req, ticket, data, get_reporter_id(req, "author"), {})
        data.update(action=action, cdate=None)

        if action == "delete-comment":
            data["cdate"] = req.args.get("cdate")
            cdate = from_utimestamp(int(data["cdate"]))
            for change in data["changes"]:
                if change.get("date") == cdate:
                    data["change"] = change
                    data["cnum"] = change.get("cnum")
                    break
            else:
                raise TracError(_("Comment %(num)s not found", num=cnum))
        elif action == "delete":
            attachments = Attachment.select(ticket.realm, ticket.id)
            data.update(attachments=list(attachments))
            # What Trac's template counts with ``changes|selectattr('cnum')``
            # and ``changes|rejectattr('cnum')``.
            data.update(
                num_comments=sum(1 for c in data["changes"] if c.get("cnum")),
                num_attachments=sum(1 for c in data["changes"] if not c.get("cnum")),
            )

        add_stylesheet(req, "common/css/ticket.css")
        return TemplateResponse(req, "ticket_delete.html", data)
