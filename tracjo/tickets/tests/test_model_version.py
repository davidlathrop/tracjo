"""Versions (``VersionTestCase`` of ``trac/ticket/tests/model.py``)."""

from datetime import datetime

import pytest

from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceExistsError, ResourceNotFound
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import Ticket, Version
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import to_utimestamp, utc

from .helpers import db_query

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("default_data")]


def test_exists_negative():
    with pytest.raises(TracError):
        Version.fetch("-1")


def test_exists():
    """
    https://trac.edgewall.org/ticket/4247
    """
    versions = Version.select()
    assert len(versions) == 2
    for v in versions:
        assert v.exists is True


def test_repr():
    assert repr(Version()) == "<Version None>"
    assert repr(Version.fetch("1.0")) == "<Version '1.0'>"


def test_create_and_update():
    version = Version()
    version.name = "Test"
    version.insert()

    assert db_query(
        "SELECT name, time, description FROM version WHERE name='Test'"
    ) == [("Test", 0, None)]

    # Use the same model object to update the version
    version.description = "Some text"
    version.update()
    assert db_query(
        "SELECT name, time, description FROM version WHERE name='Test'"
    ) == [("Test", 0, "Some text")]


# -- beyond Trac's tests


def test_fetch():
    version = Version.fetch("1.0")
    assert version.exists
    assert version.time is None
    assert version.description == ""
    assert version.resource == Resource("version", "1.0")
    assert not Version.fetch(None).exists


def test_error_messages():
    with pytest.raises(ResourceNotFound) as excinfo:
        Version.fetch("none")
    assert str(excinfo.value) == "Version none does not exist."
    with pytest.raises(TracError) as excinfo:
        Version().insert()
    assert str(excinfo.value) == "Invalid version name."
    with pytest.raises(TracError) as excinfo:
        Version().update()
    assert str(excinfo.value) == "Cannot update non-existent version."
    with pytest.raises(TracError) as excinfo:
        Version().delete()
    assert str(excinfo.value) == "Cannot delete non-existent version."
    version = Version()
    version.name = "1.0"
    with pytest.raises(ResourceExistsError) as excinfo:
        version.insert()
    assert str(excinfo.value) == 'Version "1.0" already exists.'
    version = Version.fetch("2.0")
    version.name = "1.0"
    with pytest.raises(ResourceExistsError) as excinfo:
        version.update()
    assert str(excinfo.value) == 'Version "1.0" already exists.'
    assert Version.fetch("2.0").exists


def test_rename_and_delete():
    ticket = insert_ticket(version="2.0")
    version = Version.fetch("2.0")
    version.name = "3.0"
    version.time = t = datetime(2001, 1, 1, tzinfo=utc)
    version.update()

    assert db_query("SELECT name, time FROM version ORDER BY name") == [
        ("1.0", 0),
        ("3.0", to_utimestamp(t)),
    ]
    ticket = Ticket.fetch(ticket.id)
    assert ticket["version"] == "3.0"
    assert ticket.get_changelog() == []
    assert TicketSystem().fields.by_name("version")["options"] == ["1.0", "3.0"]

    version.delete()
    assert not version.exists
    assert version.name is None
    assert TicketSystem().fields.by_name("version")["options"] == ["1.0"]
    assert Ticket.fetch(ticket.id)["version"] == "3.0"


def test_select_order():
    """The versions are listed from the latest to the earliest, those
    without a date first."""
    for name, time in (
        ("0.9", datetime(2001, 1, 1, tzinfo=utc)),
        ("0.10", datetime(2002, 1, 1, tzinfo=utc)),
        ("10.0", None),
    ):
        version = Version()
        version.name = name
        version.time = time
        version.insert()
    assert [v.name for v in Version.select()] == ["10.0", "2.0", "1.0", "0.10", "0.9"]
