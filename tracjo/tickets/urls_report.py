"""URLs of the reports (`tracjo.tickets.report`)."""

from django.urls import re_path

from . import report

urlpatterns = [
    # Trac's ``match_request``: ``/report``, ``/report/<id>`` and
    # ``/report/-1``, the list of the reports.
    re_path(r"^report(?:/(?:(?P<id>[0-9]+)|-1))?$", report.report, name="report"),
]
