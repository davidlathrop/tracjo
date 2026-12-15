import pytest
from django.core.cache import cache

from tracjo.perm.apps import insert_default_permissions
from tracjo.tickets.apps import insert_default_data
from tracjo.versioncontrol.tests.conftest import (  # noqa: F401
    git_environment,
    repository,
)

from ...core.config import config
from ...tickets.default_workflow import load_workflow_config_snippet
from .helpers import connect


@pytest.fixture(autouse=True)
def site(db, settings, tmp_path):
    """The workflow, the ticket data and the permissions of a new
    environment, and nothing counted towards the rate limits yet."""
    settings.MEDIA_ROOT = tmp_path / "files"
    load_workflow_config_snippet(config, "basic-workflow.ini")
    config.save()
    insert_default_data()
    insert_default_permissions()
    cache.clear()


@pytest.fixture
def joe(client):
    """The MCP client of an ordinary user."""
    return connect(client, "joe")


@pytest.fixture
def admin(client):
    """The MCP client of an administrator."""
    return connect(client, "admin", "TRAC_ADMIN")
