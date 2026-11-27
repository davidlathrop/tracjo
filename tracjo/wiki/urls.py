from django.urls import path, re_path

from . import intertrac, web_api, web_ui

urlpatterns = [
    path("wiki_render", web_api.wiki_render, name="wiki_render"),
    re_path(r"^intertrac/(?P<link>.*)$", intertrac.intertrac, name="intertrac"),
    # Trac's URLs have no trailing slash: ``/wiki`` is the start page.
    re_path(r"^wiki(?:/(?P<page>.+))?$", web_ui.wiki, name="wiki"),
]
