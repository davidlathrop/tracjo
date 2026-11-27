"""Helpers for tests of Tracjo and of its plugins."""

from contextlib import contextmanager

from django.urls import clear_script_prefix
from django.utils import timezone, translation

from .cache import cache_manager
from .components import registry
from .config import config
from .log import reset_log

__all__ = ["isolated_state", "reset_state", "reset_static_storage"]


def reset_static_storage():
    """Forget the static files URL computed for the current URL prefix.

    With a relative ``STATIC_URL`` (Tracjo's is ``chrome/``), Django
    prefixes it with the URL prefix of the first request, then caches the
    result in the settings object and in the static files storage (an
    instance kept by Django's storage registry). A site has one prefix, so
    that is right in production; tests change the prefix, and must drop
    these caches when they do.
    """
    from django.conf import settings
    from django.contrib.staticfiles.storage import staticfiles_storage
    from django.core.files.storage import storages
    from django.utils.functional import empty

    settings.__dict__.pop("STATIC_URL", None)
    settings.__dict__.pop("MEDIA_URL", None)
    storages._storages.clear()
    staticfiles_storage._wrapped = empty


def reset_state():
    """Drop everything Tracjo keeps in the process or thread: cached values,
    unsaved configuration changes, component instances, the URL prefix,
    language and time zone of the last request, and the log handlers set up
    from the ``[logging]`` options."""
    cache_manager.clear()
    config.discard()
    registry.reset()
    clear_script_prefix()
    reset_static_storage()
    translation.deactivate()
    timezone.deactivate()
    reset_log()


@contextmanager
def isolated_state():
    """Run a block of code, then undo its effects on process-level state.

    Component classes defined inside the block are deregistered, forced
    enabling/disabling of components is reverted and caches are emptied.
    The test suite wraps every test in this (see ``conftest.py``), which
    together with the per-test database rollback keeps tests independent.
    """
    snapshot = registry.snapshot()
    reset_state()
    try:
        yield
    finally:
        registry.restore(snapshot)
        reset_state()
