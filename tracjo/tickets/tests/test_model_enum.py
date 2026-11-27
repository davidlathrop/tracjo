"""Enums (``EnumTestCase`` of ``trac/ticket/tests/model.py``)."""

import pytest

from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceExistsError, ResourceNotFound
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import (
    AbstractEnum,
    Enum,
    Priority,
    Resolution,
    Severity,
    Status,
    Ticket,
    Type,
)
from tracjo.tickets.testing import insert_ticket

from .helpers import db_query

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("default_data")]


def test_repr():
    assert repr(Priority()) == "<Priority None None>"
    assert repr(Priority.fetch("major")) == "<Priority 'major' '3'>"


def test_priority_fetch():
    priority = Priority.fetch("major")
    assert priority.name == "major"
    assert priority.value == "3"
    assert priority.description == ""


def test_priority_insert():
    priority = Priority()
    priority.name = "foo"
    priority.description = "the description"
    priority.insert()
    assert priority.exists
    assert (
        db_query(
            "SELECT COUNT(*) FROM enum WHERE type='priority' AND name='foo' "
            "AND value='6' AND description='the description'"
        )[0][0]
        == 1
    )


def test_priority_insert_with_value():
    priority = Priority()
    priority.name = "bar"
    priority.value = 100
    priority.description = "the description"
    priority.insert()
    assert priority.exists
    assert (
        db_query(
            "SELECT COUNT(*) FROM enum WHERE type='priority' AND name='bar' "
            "AND value='100' AND description='the description'"
        )[0][0]
        == 1
    )


def test_priority_insert_empty_description_stored_as_null():
    """Empty description is stored as NULL."""
    priority = Priority()
    priority.name = "baz"
    priority.description = ""
    priority.insert()
    assert priority.exists
    assert (
        db_query(
            "SELECT COUNT(*) FROM enum WHERE type='priority' AND name='baz' "
            "AND value='6' AND description IS NULL"
        )[0][0]
        == 1
    )


def test_priority_update():
    priority = Priority.fetch("major")
    priority.name = "foo"
    priority.update()
    assert Priority.fetch("foo").exists
    with pytest.raises(TracError):
        Priority.fetch("major")


def test_priority_update_empty_description_stored_as_null():
    """Empty description is stored as NULL."""
    priority = Priority()
    priority.name = "baz"
    priority.description = "the description"
    priority.insert()
    priority.description = ""
    priority.update()
    assert priority.exists
    assert (
        db_query(
            "SELECT COUNT(*) FROM enum WHERE type='priority' AND name='baz' "
            "AND value='6' AND description IS NULL"
        )[0][0]
        == 1
    )


def test_priority_delete():
    """Delete an enum from the database."""

    def get_count():
        return db_query(
            "SELECT COUNT(*) FROM enum WHERE type='priority' AND name='major'"
        )[0][0]

    priority = Priority.fetch("major")
    assert priority.value == "3"
    assert get_count() == 1
    assert priority.exists
    priority.delete()
    assert get_count() == 0
    assert not priority.exists


def test_priority_delete_nonexistent_raises():
    """Deleting non-existent priority raises a TracError."""
    priority = Priority()
    priority.name = "foo"

    with pytest.raises(TracError):
        priority.delete()


def test_select():
    priorities = list(Priority.select())
    names = ("blocker", "critical", "major", "minor", "trivial")
    assert len(priorities) == len(names)
    for i, name in enumerate(names):
        assert priorities[i].name == name
        assert priorities[i].value == str(i + 1)
        assert priorities[i].description == ""


# -- beyond Trac's tests


def test_delete_closes_the_gap():
    Priority.fetch("critical").delete()
    assert [(p.name, p.value) for p in Priority.select()] == [
        ("blocker", "1"),
        ("major", "2"),
        ("minor", "3"),
        ("trivial", "4"),
    ]
    # the other types are left alone
    assert [(r.name, r.value) for r in Resolution.select()][:2] == [
        ("fixed", "1"),
        ("invalid", "2"),
    ]


def test_select_orders_by_number():
    for i in range(6, 12):
        priority = Priority()
        priority.name = f"p{i}"
        priority.insert()
    assert [p.value for p in Priority.select()] == [str(i) for i in range(1, 12)]


def test_error_messages():
    with pytest.raises(ResourceNotFound) as excinfo:
        Priority.fetch("none")
    assert str(excinfo.value) == "Priority none does not exist."
    with pytest.raises(ResourceNotFound) as excinfo:
        Type.fetch("none")
    assert str(excinfo.value) == "Ticket Type none does not exist."

    with pytest.raises(TracError) as excinfo:
        Severity().delete()
    assert str(excinfo.value) == "Cannot delete non-existent Severity."
    with pytest.raises(TracError) as excinfo:
        Severity().update()
    assert str(excinfo.value) == "Cannot update non-existent enum."
    with pytest.raises(TracError) as excinfo:
        Resolution().insert()
    assert str(excinfo.value) == "Invalid Resolution name."

    with pytest.raises(ResourceExistsError) as excinfo:
        Priority.fetch("major").insert()
    assert str(excinfo.value) == 'Priority value "major" already exists.'
    priority = Priority()
    priority.name = " major "
    with pytest.raises(ResourceExistsError) as excinfo:
        priority.insert()
    assert str(excinfo.value) == 'Priority value "major" already exists'
    assert not priority.exists
    priority = Priority.fetch("minor")
    priority.name = "major"
    with pytest.raises(ResourceExistsError) as excinfo:
        priority.update()
    assert str(excinfo.value) == 'Priority value "major" already exists'
    assert Priority.fetch("minor").value == "4"


def test_rename_updates_tickets():
    ticket = insert_ticket(type="task", priority="major", resolution="fixed")
    type_ = Type.fetch("task")
    type_.name = "chore"
    type_.update()
    priority = Priority.fetch("major")
    priority.name = "normal"
    priority.update()

    ticket = Ticket.fetch(ticket.id)
    assert ticket["type"] == "chore"
    assert ticket["priority"] == "normal"
    assert ticket["resolution"] == "fixed"
    assert ticket.get_changelog() == []
    assert "chore" in TicketSystem().fields.by_name("type")["options"]


def test_proxies_are_the_rows_of_their_type():
    assert AbstractEnum is Enum
    assert (Priority.type, Type.type, Type.ticket_col) == (
        "priority",
        "ticket_type",
        "type",
    )
    assert Type.label == ("Ticket Type", "Ticket Types")
    assert Enum.objects.count() == 13
    assert Priority.objects.count() == 5
    assert Type.objects.count() == 3
    assert Severity.objects.count() == 0
    assert {r.type for r in Resolution.objects.all()} == {"resolution"}
    assert type(Type.objects.first()) is Type

    # the same name in another type
    severity = Severity(name="major")
    assert severity.type == "severity"
    severity.insert()
    assert severity.value == "1"
    assert Priority.fetch("major").value == "3"
    assert db_query(
        "SELECT type, value FROM enum WHERE name='major' ORDER BY type"
    ) == [
        ("priority", "3"),
        ("severity", "1"),
    ]


def test_rows_saved_and_deleted_as_django_models():
    """The Django way of working on the rows keeps the type of a proxy and
    the caches follow."""
    fields = TicketSystem().fields
    assert fields.by_name("severity") is None

    severity = Severity.objects.create(name="high", value="1", description="")
    assert db_query(
        "SELECT type, name, value, description FROM enum WHERE name='high'"
    ) == [("severity", "high", "1", None)]
    assert TicketSystem().fields.by_name("severity")["options"] == ["high"]

    Enum.objects.filter(pk=severity.pk).delete()
    assert TicketSystem().fields.by_name("severity") is None


def test_status():
    assert [status.name for status in Status.select()] == [
        "accepted",
        "assigned",
        "closed",
        "new",
        "reopened",
    ]
    assert repr(next(iter(Status.select()))) == "<Status 'accepted'>"
