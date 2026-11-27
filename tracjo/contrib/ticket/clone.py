"""The *Clone* buttons of the ticket page (ported from
``tracopt.ticket.clone``).

The buttons are made by ``ticketopt/ticketclone.js``, in
``tracjo/contrib/static/``: they post the fields of the ticket to the new
ticket form, with Django's CSRF token where Trac's script sends its form
token.
"""

from tracjo.core.components import Component
from tracjo.web.api import IRequestFilter
from tracjo.web.chrome import add_script, add_script_data

__all__ = ["TicketCloneButton"]


class TicketCloneButton(Component, IRequestFilter):
    """Add a ''Clone'' button in the ticket box and in ticket comments.

    This button is located next to the 'Reply' to description button,
    and pressing it will send a request for creating a new ticket
    which will be based on the cloned one.
    """

    # IRequestFilter methods

    def pre_process_request(self, req, handler):
        return handler

    def post_process_request(self, req, template, data, metadata=None):
        if template == "ticket.html":
            ticket = data.get("ticket")
            if ticket and ticket.exists:
                add_script(req, "ticketopt/ticketclone.js")
                add_script_data(
                    req,
                    newticket_href=req.href("newticket"),
                    ui={"use_symbols": req.prefs.get("ui.use_symbols")},
                )
        return template, data, metadata

    # ITemplateProvider methods: the static files are those of the
    # ``tracjo.contrib`` app, ``static/ticketopt/``.
