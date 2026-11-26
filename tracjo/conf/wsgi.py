"""WSGI entry point: ``gunicorn tracjo.conf.wsgi``."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tracjo.conf.settings")

application = get_wsgi_application()
