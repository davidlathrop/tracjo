from django.urls import re_path

from . import web_ui

urlpatterns = [
    re_path(r"^prefs(?:/(?P<panel_id>[^/]+))?$", web_ui.prefs, name="prefs"),
]
