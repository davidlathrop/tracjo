from django.urls import path, re_path

from . import intertrac, web_api

urlpatterns = [
    path("wiki_render", web_api.wiki_render, name="wiki_render"),
    re_path(r"^intertrac/(?P<link>.*)$", intertrac.intertrac, name="intertrac"),
]
