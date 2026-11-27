"""URLs of the ticket pages (Trac's ``TicketModule.match_request``)."""

from django.urls import re_path

from . import web_ui

urlpatterns = [
    re_path(r"^newticket$", web_ui.newticket, name="newticket"),
    re_path(r"^ticket/(?P<id>[0-9]+)$", web_ui.ticket, name="ticket"),
]
