from django.urls import path

from . import web_ui

urlpatterns = [
    path("search", web_ui.search, name="search"),
    path("search/opensearch", web_ui.search, name="opensearch"),
]
