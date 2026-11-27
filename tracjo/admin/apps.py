from django.apps import AppConfig
from django.core.signals import request_started


def _setup_log(**kwargs):
    """Apply the ``[logging]`` options, if they changed since the last
    request."""
    from tracjo.core.log import setup_log

    setup_log()


class AdminConfig(AppConfig):
    name = "tracjo.admin"
    # "admin" is the label of django.contrib.admin.
    label = "trac_admin"
    verbose_name = "Trac administration"

    def ready(self):
        # Importing the modules registers their components.
        from tracjo.core import log  # noqa: F401

        from . import console, web_ui  # noqa: F401

        request_started.connect(_setup_log, dispatch_uid="tracjo.admin.setup_log")
