import pytest

from tracjo.core.config import config
from tracjo.tickets.default_workflow import load_workflow_config_snippet


@pytest.fixture(autouse=True)
def basic_workflow(db):
    """Configure the basic workflow, which a new environment starts with
    and which Trac's ``EnvironmentStub`` has in every test."""
    load_workflow_config_snippet(config, "basic-workflow.ini")
