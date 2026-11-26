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
]
