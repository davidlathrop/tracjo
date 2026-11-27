"""Reports (``ReportTestCase`` of ``trac/ticket/tests/model.py``)."""

import pytest

from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceNotFound
from tracjo.tickets.models import Report
from tracjo.tickets.report import insert_default_reports

from .helpers import db_query

pytestmark = pytest.mark.django_db


@pytest.fixture
def env(default_data):
    """Trac's ``EnvironmentStub(default_data=True)``, with the default
    reports."""
    insert_default_reports()


def test_repr(env):
    report = Report()
    report.query = "SELECT 1"
    report.insert()
    assert repr(Report.fetch(1)) == "<Report 1>"
    assert repr(Report()) == "<Report None>"


def test_create(env):
    report = Report.fetch(4)
    assert report.exists
    assert report.id == 4
    assert report.title == "Accepted, Active Tickets by Owner"
    assert report.description == (
        "List accepted tickets, group by ticket owner, sorted by priority.\n"
    )
    assert "SELECT p.value AS __color__," in report.query


def test_create_exists_false(env):
    with pytest.raises(ResourceNotFound):
        Report.fetch(9)


def test_insert(env):
    report = Report()
    report.title = "The report"
    report.description = "The description"
    report.query = "SELECT 1"
    report.insert()
    assert report.id == 9


def test_insert_query_is_empty(env):
    """TracError is raised when query attribute is empty."""
    report = Report()
    report.title = "The report"
    report.description = "The description"
    report.query = ""

    with pytest.raises(TracError) as cm:
        report.insert()
    assert report.id is None
    assert str(cm.value) == "Query cannot be empty."


def test_insert_existing_report(env):
    report = Report.fetch(1)
    with pytest.raises(AssertionError):
        report.insert()


def test_delete(env):
    report = Report.fetch(1)
    report.delete()
    assert not report.exists
    with pytest.raises(ResourceNotFound):
        Report.fetch(1)


def test_delete_not_exists(env):
    report = Report()
    with pytest.raises(AssertionError):
        report.delete()


def test_update(env):
    report = Report.fetch(1)
    title, description, query = report.title, report.description, report.query
    report.title = "The report"
    report.description = "The description"
    report.query = "SELECT 1"
    report.update()

    report = Report.fetch(1)
    assert report.title != title
    assert report.description != description
    assert report.query != query
    assert report.title == "The report"
    assert report.description == "The description"
    assert report.query == "SELECT 1"


def test_update_query_is_empty(env):
    """TracError is raised when query attribute is empty."""
    report = Report.fetch(1)
    report.query = ""

    with pytest.raises(TracError) as cm:
        report.update()
    assert str(cm.value) == "Query cannot be empty."


def test_select(env):
    reports = list(Report.select())
    assert reports[0].id == 1
    assert reports[0].title == "Active Tickets"
    assert reports[0].description == (
        " * List all active tickets by priority.\n"
        " * Color each row based on priority.\n"
    )
    assert "SELECT p.value AS __color__" in reports[0].query
    assert len(reports) == 8
    assert reports[0].id == 1
    assert reports[-1].id == 8


def test_select_sort_desc(env):
    reports = list(Report.select(asc=False))
    assert len(reports) == 8
    assert reports[0].id == 8
    assert reports[-1].id == 1


def test_select_order_by_title(env):
    reports = list(Report.select(sort="title"))
    assert len(reports) == 8
    assert reports[0].id == 4
    assert reports[-1].id == 7


# -- beyond Trac's tests


def test_empty_values_are_stored_as_null(env):
    """As in Trac, the empty text columns of a report are NULL, and read as
    empty strings."""
    report = Report()
    report.query = "SELECT 1"
    report.insert()
    assert db_query(
        "SELECT author, title, description FROM report WHERE id=%s", (report.id,)
    ) == [(None, None, None)]
    report = Report.fetch(report.id)
    assert (report.title, report.description) == ("", "")


def test_default_reports_only_once(env):
    """The default reports are inserted in a new environment only."""
    insert_default_reports()
    assert Report.objects.count() == 8


def test_no_default_reports_without_default_data(db):
    from tracjo.core.signals import environment_created

    environment_created.send(sender=None, default_data=False)
    assert not Report.objects.exists()
    environment_created.send(sender=None, default_data=True)
    assert Report.objects.count() == 8
    assert Report.fetch(7).title == "My Tickets"
