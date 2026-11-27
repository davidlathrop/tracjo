import pytest
from django.contrib.auth import get_user_model

from tracjo.core.config import config
from tracjo.perm.apps import insert_default_permissions
from tracjo.tickets.apps import insert_default_data
from tracjo.tickets.default_workflow import load_workflow_config_snippet


@pytest.fixture(autouse=True)
def basic_workflow(db):
    """Configure the basic workflow, which a new environment starts with
    and which Trac's ``EnvironmentStub`` has in every test."""
    load_workflow_config_snippet(config, "basic-workflow.ini")


@pytest.fixture
def default_data(db):
    """The ticket data and the permissions of a new environment: Trac's
    ``EnvironmentStub(default_data=True)``."""
    insert_default_data()
    insert_default_permissions()


@pytest.fixture
def insert_users(db):
    """Return a function creating accounts, given as ``(username, name,
    email)`` tuples (Trac's ``env.insert_users``).

    An account that exists already, such as the one `MockRequest` creates
    for its user, gets the name and the e-mail address given."""

    def insert_users(users):
        for username, name, email, *_ in users:
            get_user_model().objects.update_or_create(
                username=username, defaults={"name": name or "", "email": email or ""}
            )

    return insert_users
