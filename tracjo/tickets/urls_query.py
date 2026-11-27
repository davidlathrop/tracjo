"""URL of the custom query (`tracjo.tickets.query`)."""

from django.urls import re_path

from . import query

urlpatterns = [
    re_path(r"^query$", query.query, name="query"),
]
