"""Root URL configuration.

The URL layout is Trac's (``/wiki/...``, ``/ticket/42``, ``/login``), which
wiki links, InterTrac links and notification e-mails depend on. Django's
own admin site is mounted under ``/django-admin/`` because ``/admin`` is
Trac's administration area.
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("", include("tracjo.accounts.urls")),
    path("", include("tracjo.web.urls")),
    path("", include("tracjo.mimeview.urls")),
    path("", include("tracjo.attachments.urls")),
    path("", include("tracjo.wiki.urls")),
    path("", include("tracjo.prefs.urls")),
    path("", include("tracjo.admin.urls")),
    path("", include("tracjo.tickets.urls")),
    path("", include("tracjo.timeline.urls")),
    path("", include("tracjo.search.urls")),
    path("", include("tracjo.versioncontrol.urls")),
    path("", include("tracjo.mcp.urls")),
]

handler400 = "tracjo.web.views.bad_request"
handler403 = "tracjo.web.views.permission_denied"
handler404 = "tracjo.web.views.page_not_found"
handler500 = "tracjo.web.views.server_error"
