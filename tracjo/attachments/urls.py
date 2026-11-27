from django.urls import re_path

from . import web_ui

urlpatterns = [
    # /attachment/<realm>/<path>, /raw-attachment/... and /zip-attachment/...
    # The path is the id of the parent resource, then the file name.
    re_path(
        r"^(?P<format>raw-|zip-)?attachment/(?P<realm>[^/]+)(?:/(?P<path>.*))?$",
        web_ui.attachment,
        name="attachment",
    ),
]
