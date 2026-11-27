"""URL of the ticket batch modification (`tracjo.tickets.batch`)."""

from django.urls import re_path

from . import batch

urlpatterns = [
    re_path(r"^batchmodify$", batch.batchmodify, name="batchmodify"),
]
