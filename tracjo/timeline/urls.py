from django.urls import path

from . import web_ui

urlpatterns = [
    path("timeline", web_ui.timeline, name="timeline"),
]
