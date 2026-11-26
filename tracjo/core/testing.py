"""Helpers for tests of Tracjo and of its plugins."""

from contextlib import contextmanager

from .cache import cache_manager
from .components import registry
from .config import config

__all__ = ["isolated_state", "reset_state"]


def reset_state():
    """Drop everything Tracjo caches in the process: cached values, unsaved
    configuration changes and component instances."""
    cache_manager.clear()
    config.discard()
    registry.reset()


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
