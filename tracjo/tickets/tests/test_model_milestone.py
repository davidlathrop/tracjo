"""Milestones (``MilestoneTestCase`` of ``trac/ticket/tests/model.py``).

The columns ``due`` and ``completed`` are not nullable here: the rows that
Trac's tests insert with a name only are inserted with their dates unset.
"""

from datetime import datetime, timedelta

import pytest

from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceExistsError, ResourceNotFound
from tracjo.tickets import signals
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import Milestone, MilestoneCache, Ticket, invalidate_caches
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import to_utimestamp, utc

from .helpers import db_query, listening

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("default_data")]

created_at = datetime(2001, 1, 1, tzinfo=utc)
updated_at = created_at + timedelta(seconds=1)


@pytest.fixture
def listener():
    with listening("milestone") as listener:
        yield listener


def _insert_milestones(*names):
    for name in names:
        db_query(
            "INSERT INTO milestone (name, due, completed) VALUES (%s, 0, 0)", (name,)
        )


def _create_milestone(**values):
    milestone = Milestone()
    for k, v in values.items():
        setattr(milestone, k, v)
    return milestone


def _insert_ticket(when=None, **kwargs):
    return insert_ticket(when=when or created_at, **kwargs)


def _update_ticket(ticket, author=None, comment=None, when=None, **kwargs):
    for name, value in kwargs.items():
        ticket[name] = value
    ticket.save_changes(author, comment, when or updated_at)


def test_new_milestone():
    milestone = Milestone()
    assert not milestone.exists
    assert milestone.name is None
    assert milestone.due is None
    assert milestone.completed is None
    assert milestone.description == ""
    assert repr(milestone) == "<Milestone None>"


def test_new_milestone_empty_name():
    """
    Verifies that specifying an empty milestone name results in the
    milestone being correctly detected as non-existent.
    """
    milestone = Milestone.fetch("")
    assert not milestone.exists
    assert milestone.name is None
    assert milestone.due is None
    assert milestone.completed is None
    assert milestone.description == ""
    assert repr(milestone) == "<Milestone None>"


def test_existing_milestone():
    _insert_milestones("Test")

    milestone = Milestone.fetch("Test")
    assert milestone.exists
    assert milestone.name == "Test"
    assert milestone.due is None
    assert milestone.completed is None
    assert milestone.description == ""
    assert repr(milestone) == "<Milestone 'Test'>"


def test_create_and_update_milestone():
    milestone = Milestone()
    milestone.name = "Test"
    milestone.insert()

    assert db_query(
        "SELECT name, due, completed, description FROM milestone WHERE name='Test'"
    ) == [("Test", 0, 0, "")]

    # Use the same model object to update the milestone
    milestone.description = "Some text"
    milestone.update()
    assert db_query(
        "SELECT name, due, completed, description FROM milestone WHERE name='Test'"
    ) == [("Test", 0, 0, "Some text")]


def test_move_tickets():
    _insert_milestones("Test", "Testing")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    _update_ticket(tkt2, status="closed", resolution="fixed")
    milestone = Milestone.fetch("Test")
    milestone.move_tickets("Testing", "anonymous", "Move tickets")

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == "Testing"
    assert tkt2["milestone"] == "Testing"
    assert tkt1["changetime"] == tkt2["changetime"]
    assert tkt1["changetime"] != updated_at


def test_move_tickets_exclude_closed():
    _insert_milestones("Test", "Testing")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    _update_ticket(tkt2, status="closed", resolution="fixed")
    milestone = Milestone.fetch("Test")
    milestone.move_tickets("Testing", "anonymous", "Move tickets", exclude_closed=True)

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == "Testing"
    assert tkt2["milestone"] == "Test"
    assert tkt1["changetime"] != updated_at
    assert tkt2["changetime"] == updated_at


def test_move_tickets_target_doesnt_exist():
    _insert_milestones("Test")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    milestone = Milestone.fetch("Test")
    with pytest.raises(ResourceNotFound):
        milestone.move_tickets("Testing", "anonymous")

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == "Test"
    assert tkt2["milestone"] == "Test"
    assert tkt1["changetime"] != updated_at
    assert tkt2["changetime"] != updated_at


def test_create_milestone_without_name():
    milestone = Milestone()
    with pytest.raises(TracError):
        milestone.insert()


def test_delete_milestone():
    _insert_milestones("Test")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    _update_ticket(tkt2, status="closed", resolution="fixed")
    milestone = Milestone.fetch("Test")
    milestone.move_tickets(None, "user")
    milestone.delete()
    assert not milestone.exists
    assert db_query("SELECT * FROM milestone WHERE name='Test'") == []

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == ""
    assert tkt2["milestone"] == ""
    assert tkt1["changetime"] == tkt2["changetime"]
    assert tkt1["changetime"] != updated_at


def test_delete_milestone_retarget_tickets():
    _insert_milestones("Test", "Other")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    _update_ticket(tkt2, status="closed", resolution="fixed")
    milestone = Milestone.fetch("Test")
    milestone.move_tickets("Other", "user")
    milestone.delete()
    assert not milestone.exists

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == "Other"
    assert tkt2["milestone"] == "Other"
    assert tkt1["changetime"] == tkt2["changetime"]
    assert tkt1["changetime"] != updated_at


def test_update_milestone():
    _insert_milestones("Test")

    milestone = Milestone.fetch("Test")
    t1 = datetime(2001, 1, 1, tzinfo=utc)
    t2 = datetime(2002, 2, 2, tzinfo=utc)
    milestone.due = t1
    milestone.completed = t2
    milestone.description = "Foo bar"
    milestone.update()

    assert db_query(
        "SELECT name, due, completed, description FROM milestone WHERE name='Test'"
    ) == [("Test", to_utimestamp(t1), to_utimestamp(t2), "Foo bar")]


def test_update_milestone_without_name():
    _insert_milestones("Test")

    milestone = Milestone.fetch("Test")
    milestone.name = None
    with pytest.raises(TracError):
        milestone.update()


def test_rename_milestone():
    """Without the attachment of Trac's test, which is for the attachment
    app to follow the milestone."""
    milestone = Milestone()
    milestone.name = "OldName"
    milestone.insert()

    milestone = Milestone.fetch("OldName")
    milestone.name = "NewName"
    milestone.update()

    with pytest.raises(ResourceNotFound):
        Milestone.fetch("OldName")
    assert Milestone.fetch("NewName").name == "NewName"


def test_rename_milestone_retarget_tickets():
    _insert_milestones("Test")
    tkt1 = _insert_ticket(status="new", summary="Foo", milestone="Test")
    tkt2 = _insert_ticket(status="new", summary="Bar", milestone="Test")
    _update_ticket(tkt2, status="closed", resolution="fixed")
    milestone = Milestone.fetch("Test")
    milestone.name = "Testing"
    milestone.update()

    tkt1 = Ticket.fetch(tkt1.id)
    tkt2 = Ticket.fetch(tkt2.id)
    assert tkt1["milestone"] == "Testing"
    assert tkt2["milestone"] == "Testing"
    assert tkt1["changetime"] == tkt2["changetime"]
    assert tkt1["changetime"] != updated_at


def test_select_milestones():
    _insert_milestones("1.0", "2.0")

    milestones = list(Milestone.select())
    assert milestones[0].name == "1.0"
    assert milestones[0].exists
    assert milestones[1].name == "2.0"
    assert milestones[1].exists


def test_change_listener_created(listener):
    milestone = _create_milestone(name="Milestone 1")
    milestone.insert()

    assert listener.action == "created"
    assert listener.milestone == milestone


def test_change_listener_changed(listener):
    milestone = _create_milestone(
        name="Milestone 1",
        due=datetime(2001, 1, 1, tzinfo=utc),
        description="The milestone description",
    )
    milestone.insert()

    milestone.name = "Milestone 2"
    milestone.completed = datetime(2001, 2, 3, tzinfo=utc)
    milestone.description = "The changed description"
    milestone.update()

    assert listener.action == "changed"
    assert listener.milestone == milestone
    assert listener.old_values == {
        "name": "Milestone 1",
        "completed": None,
        "description": "The milestone description",
    }


def test_change_listener_deleted(listener):
    milestone = _create_milestone(name="Milestone 1")
    milestone.insert()
    assert milestone.exists
    milestone.delete()
    assert milestone.name == "Milestone 1"
    assert not milestone.exists
    assert listener.action == "deleted"
    assert listener.milestone == milestone


# -- beyond Trac's tests


def test_error_messages():
    with pytest.raises(ResourceNotFound) as excinfo:
        Milestone.fetch("none")
    assert str(excinfo.value) == "Milestone none does not exist."
    assert excinfo.value.title == "Invalid milestone name."
    with pytest.raises(TracError) as excinfo:
        Milestone().insert()
    assert str(excinfo.value) == "Invalid milestone name."
    with pytest.raises(ResourceExistsError) as excinfo:
        _create_milestone(name=" milestone1 ").insert()
    assert str(excinfo.value) == 'Milestone "milestone1" already exists.'


def test_milestone_from_the_cache_is_the_stored_row():
    milestone = Milestone.fetch("milestone1")
    assert milestone.resource == Resource("milestone", "milestone1")
    assert milestone.pk is not None
    assert milestone == Milestone.objects.get(name="milestone1")
    assert not milestone.is_completed
    assert not milestone.is_late
    assert MilestoneCache().milestones["milestone1"] == (
        "milestone1",
        None,
        None,
        "",
    )

    milestone.due = datetime(2001, 1, 1, tzinfo=utc)
    milestone.save()
    assert Milestone.fetch("milestone1").is_late


def test_select_order():
    def names(**kwargs):
        return [m.name for m in Milestone.select(**kwargs)]

    _insert_milestones("milestone10")
    assert names() == [
        "milestone1",
        "milestone2",
        "milestone3",
        "milestone4",
        "milestone10",
    ]
    milestone = Milestone.fetch("milestone3")
    milestone.due = datetime(2030, 1, 1, tzinfo=utc)
    milestone.update()
    milestone = Milestone.fetch("milestone10")
    milestone.completed = datetime(2001, 1, 1, tzinfo=utc)
    milestone.update()
    assert names() == [
        "milestone10",
        "milestone3",
        "milestone1",
        "milestone2",
        "milestone4",
    ]
    assert names(include_completed=False) == [
        "milestone3",
        "milestone1",
        "milestone2",
        "milestone4",
    ]


def test_rename_records_the_change_in_the_tickets():
    tkt = _insert_ticket(milestone="milestone1")
    milestone = Milestone.fetch("milestone1")
    milestone.name = "milestone5"
    milestone.update(author="admin")

    changes = Ticket.fetch(tkt.id).get_changelog()
    assert [change[1:] for change in changes] == [
        ("admin", "comment", "1", "Milestone renamed", 1),
        ("admin", "milestone", "milestone1", "milestone5", 1),
    ]


def test_failed_rename_leaves_everything_as_it_was():
    tkt = _insert_ticket(milestone="milestone1")
    milestone = Milestone.fetch("milestone1")
    milestone.name = "milestone2"
    with pytest.raises(ResourceExistsError) as excinfo:
        milestone.update()
    assert str(excinfo.value) == 'Milestone "milestone2" already exists.'

    assert milestone._old["name"] == "milestone1"
    tkt = Ticket.fetch(tkt.id)
    assert tkt["milestone"] == "milestone1"
    assert tkt.get_changelog() == []
    assert Milestone.fetch("milestone1").exists


def test_failing_listener_of_insert_is_ignored():
    def failing(sender, **kwargs):
        raise RuntimeError("failing listener")

    signals.milestone_created.connect(failing)
    try:
        _create_milestone(name="Test").insert()
    finally:
        signals.milestone_created.disconnect(failing)
    assert Milestone.fetch("Test").exists


def test_failing_listener_cancels_update_and_deletion():
    def failing(sender, **kwargs):
        raise RuntimeError("failing listener")

    tkt = _insert_ticket(milestone="milestone1")
    milestone = Milestone.fetch("milestone1")
    pk = milestone.pk
    signals.milestone_changed.connect(failing)
    signals.milestone_deleted.connect(failing)
    try:
        milestone.name = "milestone5"
        with pytest.raises(RuntimeError):
            milestone.update()
        assert milestone._old["name"] == "milestone1"
        assert Milestone.fetch("milestone1").exists
        assert Ticket.fetch(tkt.id)["milestone"] == "milestone1"

        milestone = Milestone.fetch("milestone1")
        with pytest.raises(RuntimeError):
            milestone.delete()
        assert milestone.exists
        assert milestone.pk == pk
        assert Milestone.fetch("milestone1").exists
    finally:
        signals.milestone_changed.disconnect(failing)
        signals.milestone_deleted.disconnect(failing)


def test_rows_saved_and_deleted_as_django_models(listener):
    """The Django way of working on the rows is seen by the cache and by
    the ticket fields, and sends none of the signals."""

    def options():
        return TicketSystem().fields.by_name("milestone")["options"]

    assert options() == ["milestone1", "milestone2", "milestone3", "milestone4"]

    milestone = Milestone.objects.create(name="milestone0")
    assert milestone.exists
    assert Milestone.fetch("milestone0") == milestone
    assert options()[0] == "milestone0"

    milestone = Milestone.objects.get(name="milestone4")
    assert milestone.exists
    assert milestone.description == ""
    milestone.name = "milestone5"
    milestone.save()
    assert "milestone4" not in MilestoneCache().milestones
    assert options()[-1] == "milestone5"

    Milestone.objects.filter(name="milestone1").delete()
    assert "milestone1" not in options()
    with pytest.raises(ResourceNotFound):
        Milestone.fetch("milestone1")

    # what sends no model signal has to invalidate by itself
    Milestone.objects.filter(name="milestone2").update(name="milestone6")
    assert "milestone2" in options()
    invalidate_caches()
    assert options() == ["milestone0", "milestone3", "milestone5", "milestone6"]

    assert listener.calls == []
