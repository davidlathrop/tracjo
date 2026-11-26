"""Helpers for tests of Tracjo and of its plugins."""

from contextlib import contextmanager

from django.urls import clear_script_prefix
from django.utils import timezone, translation

from .cache import cache_manager
from .components import registry
from .config import config

__all__ = ["isolated_state", "reset_state"]


def reset_state():
    """Drop everything Tracjo keeps in the process or thread: cached values,
    unsaved configuration changes, component instances, and the URL prefix,
    language and time zone of the last request."""
    cache_manager.clear()
    config.discard()
    registry.reset()
    clear_script_prefix()
    translation.deactivate()
    timezone.deactivate()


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
