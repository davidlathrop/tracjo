from django.urls import re_path

from . import web_ui

urlpatterns = [
    re_path(
        r"^admin(?:/(?P<cat_id>[^/]+)(?:/(?P<panel_id>[^/]+)(?:/(?P<path_info>.+))?)?)?$",
        web_ui.admin,
        name="admin",
    ),
]
