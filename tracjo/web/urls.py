from django.conf import settings
from django.urls import path, re_path

from . import about, views

urlpatterns = [
    path("", views.default_handler, name="home"),
    re_path(r"^about(?:_trac)?$", about.about, name="about"),
]

if getattr(settings, "TRACJO_SERVE_STATIC", True):
    # Trac serves its static resources itself; see `views.chrome`.
    prefix = settings.STATIC_URL.strip("/")
    urlpatterns.append(
        re_path(rf"^{prefix}/(?P<path>.+)$", views.chrome, name="chrome")
    )
