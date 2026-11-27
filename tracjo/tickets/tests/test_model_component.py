"""Components (``ComponentTestCase`` of ``trac/ticket/tests/model.py``)."""

import pytest

from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceExistsError, ResourceNotFound
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import Component, Ticket
from tracjo.tickets.testing import insert_ticket

from .helpers import db_query

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def components(db):
    db_query(
        "INSERT INTO component (name, owner, description) VALUES (%s, %s, %s)",
        ("component1", "the owner", "the description"),
    )
    db_query(
        "INSERT INTO component (name, owner, description) VALUES (%s, %s, %s)",
        ("component2", None, None),
    )


def _get_component_ticket_field():
    for field in TicketSystem().fields:
        if field["name"] == "component":
            return field
    return None


def test_init():
    """Initialize existing component."""
    component1 = Component.fetch("component1")
    component2 = Component.fetch("component2")

    assert component1.exists
    assert component1.name == "component1"
    assert component1._old_name == component1.name
    assert component1.owner == "the owner"
    assert component1.description == "the description"
    assert component2.exists
    assert component2.name == "component2"
    assert component2._old_name == component2.name
    assert component2.owner == ""
    assert component2.description == ""


def test_init_nonexistent_name_raises():
    """ResourceNotFound raised calling initializer with
    non-existent name.
    """
    with pytest.raises(ResourceNotFound) as excinfo:
        Component.fetch("none")

    assert str(excinfo.value) == "Component none does not exist."


def test_repr():
    """Return string representation of object."""
    assert repr(Component()) == "<Component None>"
    assert repr(Component.fetch("component1")) == "<Component 'component1'>"


def test_delete():
    """Delete existing component."""
    component1 = Component.fetch("component1")

    component1.delete()

    assert not component1.exists
    assert component1.name is None
    assert db_query("SELECT * FROM component WHERE name='component1'") == []


def test_delete_resets_cached_ticket_fields():
    """Deleting component resets cached ticket fields."""
    component1 = Component.fetch("component1")
    assert "component1" in _get_component_ticket_field()["options"]

    component1.delete()
    component_field = _get_component_ticket_field()

    assert component_field is not None
    assert "component1" not in component_field["options"]


def test_delete_updates_tickets():
    """Tickets are updated when component is deleted."""
    insert_ticket(component="component1")
    component1 = Component.fetch("component1")

    component1.delete()

    # Skip test: FIXME #11367
    # assert Ticket.fetch(1)["component"] is None


def test_delete_nonexistent_raises():
    """TracError is raised when deleting a non-existent component.
    The component may not have been inserted, or may have already
    been deleted.
    """
    component0 = Component()
    component0.name = "component0"
    component1 = Component.fetch("component1")
    component1.delete()

    with pytest.raises(TracError) as excinfo0:
        component0.delete()
    with pytest.raises(TracError) as excinfo1:
        component1.delete()

    exc_message = "Cannot delete non-existent component."
    assert str(excinfo0.value) == exc_message
    assert not component0.exists
    assert str(excinfo1.value) == exc_message
    assert not component1.exists


def test_insert():
    """Insert a new component."""
    component = Component()
    component.name = "component3"
    component.insert()
    component_field = _get_component_ticket_field()

    assert component._old_name == component.name
    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component3'"
    ) == [("component3", None, None)]
    assert component_field is not None
    assert "component3" in component_field["options"]


def test_insert_whitespace_removed():
    """Whitespace is stripped from text fields when inserting component."""
    component = Component()
    component.name = " component3 "
    component.owner = " "
    component.description = " "
    component.insert()

    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component3'"
    ) == [("component3", None, " ")]


def test_insert_invalid_name_raises():
    """TracError is raised when inserting component with empty name."""
    component1 = Component()
    component1.name = None
    component2 = Component()
    component2.name = ""
    component3 = Component()
    component3.name = " "

    with pytest.raises(TracError) as excinfo1:
        component1.insert()
    with pytest.raises(TracError) as excinfo2:
        component2.insert()
    with pytest.raises(TracError) as excinfo3:
        component3.insert()

    exc_message = "Invalid component name."
    assert str(excinfo1.value) == exc_message
    assert str(excinfo2.value) == exc_message
    assert str(excinfo3.value) == exc_message


def test_insert_existing_raises():
    """ResourceExistsError is raised when `insert`ing an existing
    component.
    """
    component = Component()
    component.name = "component1"

    with pytest.raises(ResourceExistsError) as excinfo:
        component.insert()

    assert str(excinfo.value) == 'Component "component1" already exists.'


def test_insert_existing_renamed_raises():
    """ResourceExistsError is raised when `insert`ing existing renamed
    component.
    """
    component = Component.fetch("component1")
    component.name = "component3"

    with pytest.raises(ResourceExistsError) as excinfo:
        component.insert()

    assert str(excinfo.value) == 'Component "component3" already exists.'


def test_update():
    """Update existing component."""
    component = Component.fetch("component1")
    component.owner = "the new owner"
    component.description = "the new description"
    component.update()

    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component1'"
    ) == [("component1", "the new owner", "the new description")]


def test_update_nonexistent_raises():
    """TracError is raised when updating a non-existent component."""
    component = Component()
    component.name = "component3"

    assert not component.exists
    with pytest.raises(TracError):
        component.update()


def test_update_invalid_name_raises():
    """TracError is raised when `update`ing component with empty name."""
    component1 = Component()
    component1.name = None
    component2 = Component()
    component2.name = ""
    component3 = Component()
    component3.name = " "

    with pytest.raises(TracError):
        component1.update()
    with pytest.raises(TracError):
        component2.update()
    with pytest.raises(TracError):
        component3.update()


def test_update_empty_strings_to_null():
    """Empty strings are converted to NULL."""
    component = Component.fetch("component1")
    component.name = "component1"
    component.owner = ""
    component.description = ""
    component.update()

    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component1'"
    ) == [("component1", None, None)]


def test_update_whitespace_removed():
    """Whitespace is stripped from text fields when updating component."""
    component = Component.fetch("component1")
    component.name = " component1 "
    component.owner = " owner "
    component.description = " text "
    component.update()

    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component1'"
    ) == [("component1", "owner", " text ")]


def test_rename():
    """Rename a component."""
    insert_ticket(component="component1")
    component = Component.fetch("component1")
    component.name = "component3"
    component.update()
    component_field = _get_component_ticket_field()

    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component3'"
    ) == [("component3", "the owner", "the description")]
    assert component._old_name == component.name
    assert Component.fetch("component3").exists
    with pytest.raises(ResourceNotFound):
        Component.fetch("component1")
    assert component_field is not None
    assert "component3" in component_field["options"]
    assert Ticket.fetch(1)["component"] == "component3"


def test_rename_new_name_exists_raises():
    """TracError is raised when renamed component exists."""
    component = Component.fetch("component1")
    component.name = "component2"

    with pytest.raises(ResourceExistsError):
        component.update()


def test_select():
    components = []
    for c in Component.select():
        components.append(c)

    assert len(components) == 2
    assert components[0].exists
    assert components[0].name == "component1"
    assert components[0].owner == "the owner"
    assert components[0].description == "the description"
    assert components[1].exists
    assert components[1].name == "component2"
    assert components[1].owner == ""
    assert components[1].description == ""


# -- beyond Trac's tests


def test_resource():
    assert Component.fetch("component1").resource == Resource("component", "component1")
    assert Component.fetch(None).name is None
    assert not Component.fetch("").exists


def test_failed_rename_leaves_everything_as_it_was():
    insert_ticket(component="component1")
    component = Component.fetch("component1")
    component.name = "component2"
    with pytest.raises(ResourceExistsError) as excinfo:
        component.update()
    assert str(excinfo.value) == 'Component "component2" already exists.'
    assert component._old_name == "component1"
    assert Component.fetch("component1").owner == "the owner"
    assert Ticket.fetch(1)["component"] == "component1"


def test_rows_saved_and_deleted_as_django_models():
    """The Django way of working on the rows stores what Trac stores and
    the caches follow."""
    assert _get_component_ticket_field()["options"] == ["component1", "component2"]

    component = Component.objects.create(name="component0", owner="", description="")
    assert component.exists
    assert db_query(
        "SELECT name, owner, description FROM component WHERE name='component0'"
    ) == [("component0", None, None)]
    assert _get_component_ticket_field()["options"] == [
        "component0",
        "component1",
        "component2",
    ]

    component = Component.objects.get(name="component2")
    assert (component.owner, component.description) == ("", "")
    component.owner = "joe"
    component.save()
    assert component.owner == "joe"
    assert component.description == ""
    assert db_query(
        "SELECT owner, description FROM component WHERE name='component2'"
    ) == [("joe", None)]

    Component.objects.filter(name="component1").delete()
    assert _get_component_ticket_field()["options"] == ["component0", "component2"]
