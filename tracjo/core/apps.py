from django.apps import AppConfig
from django.core.signals import request_finished, request_started
from django.db.models.signals import post_delete, post_save


def _reset_request_state(**kwargs):
    """Start every request with a fresh view of the cached data and without
    unsaved configuration changes left over by a previous request."""
    from .cache import cache_manager
    from .config import config

    cache_manager.reset_metadata()
    config.discard()


def _config_option_changed(**kwargs):
    """Reload the configuration when a `ConfigOption` is changed outside
    of `Configuration.save`, for example in the Django admin."""
    from .config import config

    config.invalidate()


class CoreConfig(AppConfig):
    name = "tracjo.core"
    label = "core"
    verbose_name = "Tracjo core"

    def ready(self):
        from django.db.models import Field

        # Importing these modules registers the core components.
        from . import env, project, resource, sysinfo  # noqa: F401
        from .loader import load_components
        from .lookups import StartsWith
        from .models import ConfigOption

        # Trac's prefix matching is case-sensitive, on SQLite too.
        Field.register_lookup(StartsWith)

        for signal in (post_save, post_delete):
            signal.connect(
                _config_option_changed,
                sender=ConfigOption,
                dispatch_uid=f"tracjo.core.config_changed.{id(signal)}",
            )
        request_started.connect(
            _reset_request_state, dispatch_uid="tracjo.core.reset.started"
        )
        request_finished.connect(
            _reset_request_state, dispatch_uid="tracjo.core.reset.finished"
        )
        load_components()
