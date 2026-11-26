import sys

import pytest

from tracjo.core.components import Component, registry
from tracjo.core.log import reset_log
from tracjo.perm.api import IPermissionRequestor


@pytest.fixture(autouse=True)
def _django_logging():
    """Undo what the tests of the logging panel do to the ``tracjo``
    logger."""
    yield
    reset_log()


@pytest.fixture
def env_dir(settings, tmp_path):
    """An environment directory with its ``log`` and ``plugins``
    directories."""
    settings.TRACJO_ENV_DIR = tmp_path
    settings.TRACJO_PLUGINS_DIR = tmp_path / "plugins"
    (tmp_path / "log").mkdir()
    (tmp_path / "plugins").mkdir()
    return tmp_path


@pytest.fixture
def actions():
    """Permissions to grant: Trac's tests use those of the wiki and of
    the ticket system."""

    class SampleActions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return [
                "SAMPLE_VIEW",
                "SAMPLE_MODIFY",
                "REPORT_CREATE",
                ("SAMPLE_ADMIN", ["SAMPLE_VIEW", "SAMPLE_MODIFY"]),
            ]

    registry.enable_component(SampleActions)
    return SampleActions


@pytest.fixture
def plugin_modules():
    """Forget the plugin modules imported by a test."""
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        del sys.modules[name]
