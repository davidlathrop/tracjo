"""URLs of the roadmap and of the milestones (`tracjo.tickets.roadmap`)."""

from django.urls import re_path

from . import roadmap

urlpatterns = [
    re_path(r"^roadmap$", roadmap.roadmap, name="roadmap"),
    # Trac's URLs have no trailing slash: ``/milestone`` redirects to the
    # roadmap, ``/milestone/<name>`` is a milestone, whose name may hold
    # slashes.
    re_path(r"^milestone(?:/(?P<id>.+))?$", roadmap.milestone, name="milestone"),
]
