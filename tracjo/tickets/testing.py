"""Helpers for tests that need tickets (ported from ``trac.ticket.test``)."""

from .models import Ticket

__all__ = ["insert_ticket"]


def insert_ticket(**props):
    """Insert a ticket to the database with properties specified in the
    keyword arguments. The creation time can be specified as a timestamp
    in the `when` argument.
    """
    when = props.pop("when", None)
    ticket = Ticket()
    ticket["status"] = "new"
    ticket["summary"] = "the summary"
    for k, v in props.items():
        ticket[k] = v
    ticket.insert(when)
    return ticket
