"""Tickets (``TicketTestCase``, ``TicketCommentEditTestCase`` and
``TicketCommentDeleteTestCase`` of ``trac/ticket/tests/model.py``)."""

from datetime import datetime, timedelta

import pytest
from django.template import Context, Template

from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceNotFound
from tracjo.tickets import signals
from tracjo.tickets.api import TicketSystem
from tracjo.tickets.models import (
    Ticket,
    TicketChange,
    TicketCustom,
    sort_tickets_by_priority,
)
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import datetime_now, to_utimestamp, utc
from tracjo.utils.text import empty

from .helpers import db_query, listening

pytestmark = pytest.mark.django_db


@pytest.fixture
def listener():
    with listening("ticket") as listener:
        yield listener


# -- TicketTestCase


@pytest.fixture
def env(default_data):
    config.set("ticket-custom", "foo", "text")
    config.set("ticket-custom", "cbon", "checkbox")
    config.set("ticket-custom", "cboff", "checkbox")


def _insert_ticket(summary, **kw):
    """Helper for inserting a ticket into the database"""
    ticket = insert_ticket(summary=summary, **kw)
    return ticket.id


def _create_a_ticket():
    ticket = Ticket()
    ticket["reporter"] = "santa"
    ticket["summary"] = "Foo"
    ticket["foo"] = "This is a custom field"
    return ticket


def test_resource_id_is_none(env):
    ticket = Ticket()
    assert ticket.resource == Resource("ticket")


def test_resource_exists(env):
    ticket_id = _insert_ticket("Foo")
    ticket = Ticket.fetch(ticket_id)
    assert ticket.resource == Resource("ticket", 1)


def test_invalid_ticket_id(env):
    assert Ticket.id_is_valid(-1) is False
    assert Ticket.id_is_valid(0) is False
    assert Ticket.id_is_valid(1) is True
    assert Ticket.id_is_valid(1 << 31) is True
    assert Ticket.id_is_valid(1 << 32) is False
    with pytest.raises(ResourceNotFound):
        Ticket.fetch(-1)
    with pytest.raises(ResourceNotFound):
        Ticket.fetch(1 << 32)


def test_repr(env):
    ticket = _create_a_ticket()
    assert repr(ticket) == "<Ticket None>"
    ticket.insert()
    assert repr(ticket) == "<Ticket 1>"


def test_create_ticket_1(env):
    ticket = _create_a_ticket()
    assert ticket["reporter"] == "santa"
    assert ticket["summary"] == "Foo"
    assert ticket["foo"] == "This is a custom field"
    ticket.insert()


def test_create_ticket_2(env):
    ticket = _create_a_ticket()
    ticket.insert()
    assert ticket.id == 1
    # Retrieving ticket
    ticket2 = Ticket.fetch(1)
    assert ticket2.id == 1
    assert ticket2["reporter"] == "santa"
    assert ticket2["summary"] == "Foo"
    assert ticket2["foo"] == "This is a custom field"


def _modify_a_ticket():
    ticket2 = _create_a_ticket()
    ticket2.insert()
    ticket2["summary"] = "Bar"
    ticket2["foo"] = "New value"
    ticket2.save_changes("santa", "this is my comment")
    return ticket2


def test_create_ticket_3(env):
    _modify_a_ticket()
    # Retrieving ticket
    ticket3 = Ticket.fetch(1)
    assert ticket3.id == 1
    assert ticket3["reporter"] == "santa"
    assert ticket3["summary"] == "Bar"
    assert ticket3["foo"] == "New value"


def test_create_ticket_4(env):
    ticket3 = _modify_a_ticket()
    # Testing get_changelog()
    log = ticket3.get_changelog()
    assert len(log) == 3
    ok_vals = ["foo", "summary", "comment"]
    assert log[0][2] in ok_vals
    assert log[1][2] in ok_vals
    assert log[2][2] in ok_vals


def test_create_ticket_5(env):
    ticket3 = _modify_a_ticket()
    # Testing delete()
    ticket3.delete()
    log = ticket3.get_changelog()
    assert len(log) == 0
    with pytest.raises(TracError):
        Ticket.fetch(1)


def _test_empty_strings_stored_as_null(ticket):
    """Ticket fields that contain empty strings are stored as NULLs
    in the database. NULLs are cast to empty strings on fetch.
    """
    std_fields = [
        name for name in ticket.std_fields if name not in ticket.protected_fields
    ]
    cst_fields = [
        name for name in ticket.custom_fields if name not in ticket.protected_fields
    ]

    # Values are stored as NULL in the database
    assert db_query(
        "SELECT {} FROM ticket WHERE id=%s".format(",".join(std_fields)),
        (ticket.id,),
    ) == [(None,) * len(std_fields)]
    assert db_query(
        "SELECT value FROM ticket_custom WHERE ticket=%s AND name IN ({})".format(
            ",".join(["%s"] * len(cst_fields))
        ),
        [ticket.id, *cst_fields],
    ) == [(None,)] * len(cst_fields)
    # Values are returned from the model as empty strings
    for name in ticket.editable_fields:
        assert ticket[name] == "", name


def test_create_empty_strings_stored_as_null(env):
    """Ticket fields with empty strings are NULL when creating ticket."""
    config.set("ticket-custom", "time1", "time")
    config.save()
    ticket = Ticket()
    ticket.populate(dict.fromkeys(ticket.editable_fields, ""))
    ticket.insert()

    _test_empty_strings_stored_as_null(ticket)


def test_change_empty_strings_stored_as_null(env):
    """Ticket fields with empty strings are NULL when changing ticket."""
    config.set("ticket-custom", "time1", "time")
    config.save()
    ticket = insert_ticket()
    ticket.populate(dict.fromkeys(ticket.editable_fields, ""))
    ticket.save_changes()

    _test_empty_strings_stored_as_null(ticket)


def test_whitespace_stripped_from_text_field(env):
    """Whitespace is stripped from text fields.
    Test for regression of #11891.
    """
    ticket = insert_ticket(keywords="kw1", milestone="milestone1")
    ticket["keywords"] = "  kw1"
    ticket["milestone"] = "milestone2"
    ticket.save_changes()
    changes = db_query("SELECT oldvalue, newvalue FROM ticket_change")

    assert ticket["keywords"] == "kw1"
    assert ticket["milestone"] == "milestone2"
    assert len(changes) == 2
    assert ("milestone1", "milestone2") in changes
    assert ("1", None) in changes


def test_ticket_id_is_always_int(env):
    ticket_id = _insert_ticket("Foo")
    assert ticket_id == int(ticket_id)
    ticket = Ticket.fetch(str(ticket_id))
    assert ticket.id == ticket_id
    assert ticket.resource.id == ticket_id


def test_resource_not_found_for_invalid_ticket_id(env):
    with pytest.raises(ResourceNotFound) as excinfo:
        Ticket.fetch("42")
    assert str(excinfo.value) == "Ticket 42 does not exist."
    with pytest.raises(ResourceNotFound) as excinfo:
        Ticket.fetch("blah")
    assert str(excinfo.value) == "Ticket blah does not exist."


def test_can_save_ticket_without_explicit_comment(env):
    ticket = insert_ticket()

    ticket["summary"] = "another summary"
    ticket.save_changes("foo")

    changes = ticket.get_changelog()
    comment_change = next(c for c in changes if c[2] == "comment")
    assert comment_change[3] == "1"
    assert comment_change[4] == ""


def test_can_save_ticket_without_explicit_username(env):
    ticket = insert_ticket()

    ticket["summary"] = "another summary"
    ticket.save_changes()

    for change in ticket.get_changelog():
        assert change[1] is None


def test_comment_with_whitespace_only_is_not_saved(env):
    ticket = insert_ticket()

    ticket.save_changes(comment="\n \n ")
    assert len(ticket.get_changelog()) == 0


def test_prop_whitespace_change_is_not_saved(env):
    ticket = insert_ticket(summary="ticket summary")

    ticket["summary"] = " ticket summary "
    ticket.save_changes()
    assert len(ticket.get_changelog()) == 0


def test_ticket_default_values(env):
    """
    Verify that a ticket uses default values specified in the configuration
    when created.
    """
    # Set defaults for some standard fields
    config.set("ticket", "default_type", "defect")
    config.set("ticket", "default_component", "component1")

    # Add a custom field of type 'text' with a default value
    config.set("ticket-custom", "foo", "text")
    config.set("ticket-custom", "foo.value", "Something")

    # Add a custom field of type 'select' with a default value specified as
    # the value itself
    config.set("ticket-custom", "bar", "select")
    config.set("ticket-custom", "bar.options", "one|two|three")
    config.set("ticket-custom", "bar.value", "two")

    # Add a custom field of type 'select' with a default value specified as
    # index into the options list
    config.set("ticket-custom", "baz", "select")
    config.set("ticket-custom", "baz.options", "one|two|three")
    config.set("ticket-custom", "baz.value", "2")

    ticket = Ticket()
    assert ticket["type"] == "defect"
    assert ticket["component"] == "component1"
    assert ticket["foo"] == "Something"
    assert ticket["bar"] == "two"
    assert ticket["baz"] == "three"


def test_ticket_custom_field_default_values(env):
    """Ticket created before a custom field is added will have the
    default value for the custom field.
    """
    tid = _insert_ticket("The summary")
    config.set("ticket-custom", "baz", "text")
    config.set("ticket-custom", "baz.value", "Something")
    config.set("ticket-custom", "bar", "select")
    config.set("ticket-custom", "bar.options", "one|two|three")
    config.set("ticket-custom", "bar.value", "two")
    TicketSystem().reset_ticket_fields()
    del TicketSystem().custom_fields
    ticket = Ticket.fetch(tid)

    assert ticket["baz"] == "Something"
    assert ticket["bar"] == "two"


def test_set_field_stripped(env):
    """
    Verify that whitespace around ticket fields is stripped, except for
    textarea fields.
    """
    ticket = Ticket()
    ticket["component"] = "  foo  "
    ticket["description"] = "  bar  "
    assert ticket["component"] == "foo"
    assert ticket["description"] == "  bar  "


def test_set_field_multi(env):
    """
    Ticket fields can't yet be multi-valued
    """
    ticket = Ticket()
    with pytest.raises(TracError):
        ticket["component"] = ["  foo  ", "  bar  "]


def test_populate_ticket(env):
    data = {
        "summary": "Hello world",
        "reporter": "john",
        "foo": "bar",
        "checkbox_cbon": "",
        "cbon": "on",
        "checkbox_cboff": "",
    }
    ticket = Ticket()
    ticket.populate(data)

    # Standard fields
    assert ticket["summary"] == "Hello world"
    assert ticket["reporter"] == "john"

    # An unknown field
    assert ticket["bar"] is None

    # Custom field
    assert ticket["foo"] == "bar"

    # Custom field of type 'checkbox'
    assert ticket["cbon"] == "on"
    assert ticket["cboff"] == "0"


def test_custom_time(env):
    # Add a custom field of type 'time'
    config.set("ticket-custom", "due", "time")
    config.set("ticket-custom", "start", "time")
    config.set("ticket-custom", "start.value", "20111130T0000Z")
    start_default = datetime(2011, 11, 30, 0, 0, 0, 0, utc)
    ticket = Ticket()
    assert "due" not in ticket.std_fields
    assert "due" in ticket.time_fields
    assert "start" not in ticket.std_fields
    assert "start" in ticket.time_fields

    ticket["reporter"] = "john"
    ticket["summary"] = "Time custom field"
    tktid = ticket.insert()
    ticket = Ticket.fetch(tktid)
    assert ticket["due"] is None
    assert ticket["start"] == start_default

    ts = datetime(2011, 11, 11, 0, 0, 0, 0, utc)
    ticket["due"] = ts
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    ticket.save_changes("joe", when=t1)
    assert ticket["due"] == ts
    assert len(ticket.get_changelog()) == 2

    ticket["due"] = None
    ticket["start"] = None
    t2 = datetime(2001, 1, 1, 1, 1, 2, 0, utc)
    ticket.save_changes("joe", when=t2)
    assert ticket["due"] is None
    assert ticket["start"] is None
    assert len(ticket.get_changelog()) == 5

    # Check regression from #13133: ticket change log entry must be
    # saved when time custom field changed from None to default value
    ticket["start"] = start_default
    t3 = datetime(2001, 1, 1, 1, 1, 3, 0, utc)
    ticket.save_changes("user", when=t3)
    assert ticket["start"] == start_default
    changelog = ticket.get_changelog()
    assert len(changelog) == 7
    assert changelog[6] == (t3, "user", "start", "", start_default, 1)


def test_changelog(env):
    tkt_id = _insert_ticket("Test", reporter="joe", component="foo", milestone="bar")
    ticket = Ticket.fetch(tkt_id)
    ticket["component"] = "bar"
    ticket["milestone"] = "foo"
    now = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    ticket.save_changes("jane", "Testing", now)
    changelog = ticket.get_changelog()
    assert changelog == [
        (now, "jane", "comment", "1", "Testing", True),
        (now, "jane", "component", "foo", "bar", True),
        (now, "jane", "milestone", "bar", "foo", True),
    ]


def test_changelog_with_attachment(env):
    """Verify ordering of attachments and comments in the changelog."""
    tkt_id = _insert_ticket("Test", reporter="joe", component="foo")
    ticket = Ticket.fetch(tkt_id)
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    ticket.save_changes("jane", "Testing", t1)
    t2 = datetime(2001, 1, 1, 1, 1, 2, 0, utc)
    db_query(
        """
        INSERT INTO attachment (type, id, filename, size, time,
                                description, author)
        VALUES ('ticket',%s,'file.txt',1234,%s, 'My file','mark')
        """,
        (str(tkt_id), to_utimestamp(t2)),
    )
    t3 = datetime(2001, 1, 1, 1, 1, 3, 0, utc)
    ticket.save_changes("jim", "Other", t3)
    log = ticket.get_changelog()
    assert len(log) == 4
    assert log[0] == (t1, "jane", "comment", "1", "Testing", True)
    assert log[1:3] == [
        (t2, "mark", "attachment", "", "file.txt", False),
        (t2, "mark", "comment", "", "My file", False),
    ]
    assert log[3] == (t3, "jim", "comment", "2", "Other", True)


def test_subsecond_change(env):
    """Perform two ticket changes within a second."""
    tkt_id = _insert_ticket("Test", reporter="joe", component="foo")
    ticket = Ticket.fetch(tkt_id)
    t1 = datetime(2001, 1, 1, 1, 1, 1, 123456, utc)
    ticket.save_changes("jane", "Testing", t1)
    t2 = datetime(2001, 1, 1, 1, 1, 1, 123789, utc)
    ticket.save_changes("jim", "Other", t2)
    log = ticket.get_changelog()
    assert len(log) == 2
    assert log[0] == (t1, "jane", "comment", "1", "Testing", True)
    assert log[1] == (t2, "jim", "comment", "2", "Other", True)


def test_changelog_with_reverted_change(env):
    tkt_id = _insert_ticket("Test", reporter="joe", component="foo")
    ticket = Ticket.fetch(tkt_id)
    ticket["component"] = "bar"
    ticket["component"] = "foo"
    now = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    ticket.save_changes("jane", "Testing", now)
    assert list(ticket.get_changelog()) == [
        (now, "jane", "comment", "1", "Testing", True)
    ]


def test_changelog_for_new_custom_field(env):
    """Ticket change entry is not added for a custom field with
    default value that is added after the ticket is created.
    """
    tkt_id = _insert_ticket("Test")
    config.set("ticket-custom", "text1", "text")
    config.set("ticket-custom", "checkbox1", "checkbox")
    config.set("ticket-custom", "checkbox1.value", "1")
    config.set("ticket-custom", "date1", "time")
    config.set("ticket-custom", "date1.value", "Aug 5, 2019")
    config.set("ticket-custom", "date1.format", "date")
    config.save()
    TicketSystem().reset_ticket_fields()
    del TicketSystem().custom_fields

    ticket = Ticket.fetch(tkt_id)
    ticket.save_changes("jane", "Change 1")
    ticket_changes = list(ticket.get_changelog())

    assert len(ticket_changes) == 1
    assert ticket_changes[0][2] == "comment"


def test_change_listener_created(env, listener):
    ticket = _create_a_ticket()
    ticket.insert()

    assert listener.action == "created"
    assert listener.ticket == ticket
    assert ticket.id == ticket.resource.id


def test_change_listener_changed(env, listener):
    data = {"component": "foo", "milestone": "bar"}
    tkt_id = _insert_ticket("Hello World", reporter="john", **data)

    ticket = Ticket.fetch(tkt_id)
    ticket["component"] = "new component"
    ticket["milestone"] = "new milestone"

    comment = "changing ticket"
    ticket.save_changes("author", comment)

    assert listener.action == "changed"
    assert listener.comment == comment
    assert listener.author == "author"
    for key, value in data.items():
        assert listener.old_values[key] == value


def test_change_listener_deleted(env, listener):
    ticket = _create_a_ticket()
    ticket.insert()
    ticket.delete()

    assert listener.action == "deleted"
    assert listener.ticket == ticket


# -- TicketCommentTestCase


class CommentCase:
    """A ticket with comments, and what Trac's ``TicketCommentTestCase``
    has to work on it."""

    def insert_ticket(self, summary, when, **kwargs):
        ticket = insert_ticket(summary=summary, when=when, **kwargs)
        self.id = ticket.id

    def modify_ticket(self, author, comment, when, replyto=None, **kwargs):
        ticket = Ticket.fetch(self.id)
        for k, v in kwargs.items():
            ticket[k] = v
        ticket.save_changes(author, comment, when, replyto)

    def find_change(self, ticket, cnum):
        (ts, _author, _comment) = ticket._find_change(cnum)
        return ts

    def assert_change(self, ticket, cnum, date, author, **fields):
        change = ticket.get_change(cnum=cnum)
        assert change == dict(date=date, author=author, fields=fields)


# -- TicketCommentEditTestCase


@pytest.fixture
def edit(default_data):
    tc = CommentCase()
    tc.created = datetime(2001, 1, 1, 1, 0, 0, 0, utc)
    tc.insert_ticket("Test ticket", tc.created, owner="john", keywords="a, b, c")
    tc.t1 = tc.created + timedelta(seconds=1)
    tc.modify_ticket("jack", "Comment 1", tc.t1)
    tc.t2 = tc.created + timedelta(seconds=2)
    tc.modify_ticket("john", "Comment 2", tc.t2, "1", owner="jack")
    tc.t3 = tc.created + timedelta(seconds=3)
    tc.modify_ticket("jim", "Comment 3", tc.t3, keywords="a, b")
    return tc


def test_modify_comment(edit):
    """Check modification of a "standalone" comment"""
    ticket = Ticket.fetch(edit.id)
    edit.assert_change(
        ticket,
        1,
        edit.t1,
        "jack",
        comment=dict(author="jack", old="1", new="Comment 1"),
    )
    edit.assert_change(
        ticket,
        2,
        edit.t2,
        "john",
        owner=dict(author="john", old="john", new="jack"),
        comment=dict(author="john", old="1.2", new="Comment 2"),
    )
    edit.assert_change(
        ticket,
        3,
        edit.t3,
        "jim",
        keywords=dict(author="jim", old="a, b, c", new="a, b"),
        comment=dict(author="jim", old="3", new="Comment 3"),
    )

    t = edit.created + timedelta(seconds=10)
    ticket.modify_comment(edit.find_change(ticket, 1), "joe", "New comment 1", t)
    edit.assert_change(
        ticket,
        1,
        edit.t1,
        "jack",
        comment=dict(author="jack", old="1", new="New comment 1"),
        _comment0=dict(author="joe", old="Comment 1", new=str(to_utimestamp(t))),
    )
    assert Ticket.fetch(edit.id)["changetime"] == t


def test_threading(edit):
    """Check modification of a "threaded" comment"""
    ticket = Ticket.fetch(edit.id)
    t = edit.created + timedelta(seconds=20)
    ticket.modify_comment(edit.find_change(ticket, 2), "joe", "New comment 2", t)
    edit.assert_change(
        ticket,
        2,
        edit.t2,
        "john",
        owner=dict(author="john", old="john", new="jack"),
        comment=dict(author="john", old="1.2", new="New comment 2"),
        _comment0=dict(author="joe", old="Comment 2", new=str(to_utimestamp(t))),
    )


def test_modify_missing_cnum(edit):
    """Editing a comment with no cnum in oldvalue"""
    db_query("UPDATE ticket_change SET oldvalue='' WHERE oldvalue='3'")
    ticket = Ticket.fetch(edit.id)
    t = edit.created + timedelta(seconds=30)
    ticket.modify_comment(edit.find_change(ticket, 3), "joe", "New comment 3", t)
    edit.assert_change(
        ticket,
        3,
        edit.t3,
        "jim",
        keywords=dict(author="jim", old="a, b, c", new="a, b"),
        comment=dict(author="jim", old="", new="New comment 3"),
        _comment0=dict(author="joe", old="Comment 3", new=str(to_utimestamp(t))),
    )


def test_modify_missing_comment(edit):
    """Editing a comment where the comment field is missing"""
    db_query("DELETE FROM ticket_change WHERE field='comment' AND oldvalue='1.2'")
    ticket = Ticket.fetch(edit.id)
    t = edit.created + timedelta(seconds=40)
    ticket.modify_comment(edit.find_change(ticket, 2), "joe", "New comment 2", t)
    edit.assert_change(
        ticket,
        2,
        edit.t2,
        "john",
        owner=dict(author="john", old="john", new="jack"),
        comment=dict(author="john", old="", new="New comment 2"),
        _comment0=dict(author="joe", old="", new=str(to_utimestamp(t))),
    )


def test_modify_missing_cnums_and_comment(edit):
    """Editing a comment when all cnums are missing and one comment
    field is missing
    """
    db_query("UPDATE ticket_change SET oldvalue='' WHERE oldvalue='1'")
    db_query("DELETE FROM ticket_change WHERE field='comment' AND oldvalue='1.2'")
    db_query("UPDATE ticket_change SET oldvalue='' WHERE oldvalue='3'")

    # Modify after missing comment
    ticket = Ticket.fetch(edit.id)
    t = edit.created + timedelta(seconds=50)
    ticket.modify_comment(edit.find_change(ticket, 3), "joe", "New comment 3", t)
    edit.assert_change(
        ticket,
        3,
        edit.t3,
        "jim",
        keywords=dict(author="jim", old="a, b, c", new="a, b"),
        comment=dict(author="jim", old="", new="New comment 3"),
        _comment0=dict(author="joe", old="Comment 3", new=str(to_utimestamp(t))),
    )

    # Modify missing comment
    t = edit.created + timedelta(seconds=60)
    ticket.modify_comment(edit.find_change(ticket, 2), "joe", "New comment 2", t)
    edit.assert_change(
        ticket,
        2,
        edit.t2,
        "john",
        owner=dict(author="john", old="john", new="jack"),
        comment=dict(author="john", old="", new="New comment 2"),
        _comment0=dict(author="joe", old="", new=str(to_utimestamp(t))),
    )


def test_missing_comment_edit(edit):
    """Modify a comment where one edit is missing"""
    ticket = Ticket.fetch(edit.id)
    t1 = edit.created + timedelta(seconds=70)
    ticket.modify_comment(edit.find_change(ticket, 1), "joe", "New comment 1", t1)
    t2 = edit.created + timedelta(seconds=80)
    ticket.modify_comment(edit.find_change(ticket, 1), "joe", "Other comment 1", t2)

    edit.assert_change(
        ticket,
        1,
        edit.t1,
        "jack",
        comment=dict(author="jack", old="1", new="Other comment 1"),
        _comment0=dict(author="joe", old="Comment 1", new=str(to_utimestamp(t1))),
        _comment1=dict(author="joe", old="New comment 1", new=str(to_utimestamp(t2))),
    )

    db_query("DELETE FROM ticket_change WHERE field='_comment0'")

    t3 = edit.created + timedelta(seconds=90)
    ticket.modify_comment(edit.find_change(ticket, 1), "joe", "Newest comment 1", t3)

    edit.assert_change(
        ticket,
        1,
        edit.t1,
        "jack",
        comment=dict(author="jack", old="1", new="Newest comment 1"),
        _comment1=dict(author="joe", old="New comment 1", new=str(to_utimestamp(t2))),
        _comment2=dict(author="joe", old="Other comment 1", new=str(to_utimestamp(t3))),
    )


def test_comment_history(edit):
    """Check the generation of the comment history"""
    ticket = Ticket.fetch(edit.id)
    t = [edit.t1]
    for i in range(1, 32):
        t.append(edit.created + timedelta(minutes=i))
        ticket.modify_comment(
            edit.find_change(ticket, 1), f"joe ({i})", f"Comment 1 ({i})", t[-1]
        )
    history = ticket.get_comment_history(cnum=1)
    assert history[0] == (0, t[0], "jack", "Comment 1")
    assert len(history) == 32
    for i in range(1, len(history)):
        assert history[i] == (i, t[i], f"joe ({i})", f"Comment 1 ({i})")
    history = ticket.get_comment_history(cdate=edit.t1)
    assert history[0] == (0, t[0], "jack", "Comment 1")
    assert len(history) == 32
    for i in range(1, len(history)):
        assert history[i] == (i, t[i], f"joe ({i})", f"Comment 1 ({i})")


def test_change_listener_comment_modified(edit, listener):
    ticket = Ticket.fetch(edit.id)
    ticket.modify_comment(
        cdate=edit.t2, author="jack", comment="New Comment 2", when=datetime_now(utc)
    )

    assert listener.action == "comment_modified"
    assert listener.ticket == ticket
    assert listener.cdate == edit.t2
    assert listener.author == "jack"
    assert listener.comment == "New Comment 2"
    assert listener.old_comment == "Comment 2"


def test_get_comment_number(edit):
    ticket = Ticket.fetch(edit.id)
    assert ticket.get_comment_number(edit.created + timedelta(seconds=1)) == 1
    assert ticket.get_comment_number(edit.created + timedelta(seconds=2)) == 2
    assert ticket.get_comment_number(edit.created + timedelta(seconds=3)) == 3


# -- TicketCommentDeleteTestCase


@pytest.fixture
def deletion(default_data):
    tc = CommentCase()
    config.set("ticket-custom", "foo", "text")
    tc.created = datetime(2001, 1, 1, 1, 0, 0, 0, utc)
    tc.insert_ticket(
        "Test ticket", tc.created, owner="john", keywords="a, b, c", foo="initial"
    )
    tc.t1 = tc.created + timedelta(seconds=1)
    tc.modify_ticket("jack", "Comment 1", tc.t1, foo="change 1")
    tc.t2 = tc.created + timedelta(seconds=2)
    tc.modify_ticket("john", "Comment 2", tc.t2, "1", owner="jack", foo="change2")
    tc.t3 = tc.created + timedelta(seconds=3)
    tc.modify_ticket("jim", "Comment 3", tc.t3, keywords="a, b", foo="change3")
    tc.t4 = tc.created + timedelta(seconds=4)
    tc.modify_ticket("joe", "Comment 4", tc.t4, keywords="a", foo="change4")
    return tc


def test_delete_last_comment(deletion):
    ticket = Ticket.fetch(deletion.id)
    assert ticket["keywords"] == "a"
    assert ticket["foo"] == "change4"
    t = datetime_now(utc)
    ticket.delete_change(cnum=4, when=t)
    assert ticket["keywords"] == "a, b"
    assert ticket["foo"] == "change3"
    assert ticket.get_change(cnum=4) is None
    assert ticket.get_change(cnum=3) is not None
    assert ticket["changetime"] == t


def test_delete_last_comment_when_custom_field_gone(deletion):
    """Regression test for https://trac.edgewall.org/ticket/10858"""
    ticket = Ticket.fetch(deletion.id)
    assert ticket["keywords"] == "a"
    assert ticket["foo"] == "change4"
    # we simulate the removal of the definition of the 'foo' custom field
    config.remove("ticket-custom", "foo")
    del TicketSystem().fields
    del TicketSystem().custom_fields
    ticket = Ticket.fetch(deletion.id)
    #
    t = datetime_now(utc)
    ticket.delete_change(cnum=4, when=t)
    assert ticket["keywords"] == "a, b"
    # 'foo' is no longer defined for the ticket
    assert ticket["foo"] is None
    # however, 'foo=change3' is still in the database
    assert db_query(
        "SELECT value FROM ticket_custom WHERE ticket=%s AND name='foo'",
        (deletion.id,),
    ) == [("change3",)]
    assert ticket.get_change(cnum=4) is None
    assert ticket.get_change(cnum=3) is not None
    assert ticket["changetime"] == t


def test_delete_last_comment_by_date(deletion):
    ticket = Ticket.fetch(deletion.id)
    assert ticket["keywords"] == "a"
    assert ticket["foo"] == "change4"
    t = datetime_now(utc)
    ticket.delete_change(cdate=deletion.t4, when=t)
    assert ticket["keywords"] == "a, b"
    assert ticket["foo"] == "change3"
    assert ticket.get_change(cdate=deletion.t4) is None
    assert ticket.get_change(cdate=deletion.t3) is not None
    assert ticket["changetime"] == t


def test_delete_mid_comment(deletion):
    ticket = Ticket.fetch(deletion.id)
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="a, b", new="a"),
        foo=dict(author="joe", old="change3", new="change4"),
    )
    t = datetime_now(utc)
    ticket.delete_change(cnum=3, when=t)
    assert ticket.get_change(cnum=3) is None
    assert ticket["keywords"] == "a"
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="a, b, c", new="a"),
        foo=dict(author="joe", old="change2", new="change4"),
    )
    assert ticket["changetime"] == t


def test_delete_mid_comment_by_date(deletion):
    ticket = Ticket.fetch(deletion.id)
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="a, b", new="a"),
        foo=dict(author="joe", old="change3", new="change4"),
    )
    t = datetime_now(utc)
    ticket.delete_change(cdate=deletion.t3, when=t)
    assert ticket.get_change(cdate=deletion.t3) is None
    assert ticket["keywords"] == "a"
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="a, b, c", new="a"),
        foo=dict(author="joe", old="change2", new="change4"),
    )
    assert ticket["changetime"] == t


def test_delete_mid_comment_inconsistent(deletion):
    # Make oldvalue on keywords for change 4 inconsistent. This should
    # result in no change in oldvalue when deleting change 3. The
    # oldvalue of foo should change normally.
    db_query(
        "UPDATE ticket_change SET oldvalue='1, 2' "
        "WHERE field='keywords' AND oldvalue='a, b'"
    )
    ticket = Ticket.fetch(deletion.id)
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="1, 2", new="a"),
        foo=dict(author="joe", old="change3", new="change4"),
    )
    ticket.delete_change(3)
    assert ticket.get_change(3) is None
    assert ticket["keywords"] == "a"
    deletion.assert_change(
        ticket,
        4,
        deletion.t4,
        "joe",
        comment=dict(author="joe", old="4", new="Comment 4"),
        keywords=dict(author="joe", old="1, 2", new="a"),
        foo=dict(author="joe", old="change2", new="change4"),
    )


def test_delete_all_comments(deletion):
    ticket = Ticket.fetch(deletion.id)
    ticket.delete_change(4)
    ticket.delete_change(3)
    ticket.delete_change(2)
    t = datetime_now(utc)
    ticket.delete_change(1, when=t)
    assert ticket["changetime"] == t


def test_ticket_change_deleted(deletion, listener):
    ticket = Ticket.fetch(deletion.id)

    ticket.delete_change(cdate=deletion.t3, when=datetime_now(utc))
    assert listener.action == "change_deleted"
    assert listener.ticket == ticket
    assert listener.cdate == deletion.t3
    assert listener.changes == dict(
        keywords=("a, b, c", "a, b"), foo=("change2", "change3")
    )

    ticket.delete_change(cnum=2, when=datetime_now(utc))
    assert listener.action == "change_deleted"
    assert listener.ticket == ticket
    assert listener.cdate == deletion.t2
    assert listener.changes == dict(owner=("john", "jack"), foo=("change 1", "change2"))


# -- beyond Trac's tests: the tickets as Django models


def test_rows_of_a_ticket(env):
    """The tables and columns are Trac's."""
    t0 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t1 = datetime(2001, 1, 1, 1, 1, 2, 0, utc)
    ticket = insert_ticket(reporter="joe", foo="bar", when=t0)
    ticket["owner"] = "jack"
    ticket.save_changes("jane", "Mine.", t1)

    assert db_query(
        "SELECT id, type, time, changetime, component, severity, priority, "
        "owner, reporter, cc, version, milestone, status, resolution, "
        "summary, description, keywords FROM ticket"
    ) == [
        (
            1,
            "defect",
            to_utimestamp(t0),
            to_utimestamp(t1),
            None,
            None,
            "major",
            "jack",
            "joe",
            None,
            None,
            None,
            "new",
            None,
            "the summary",
            None,
            None,
        )
    ]
    assert db_query(
        "SELECT ticket, time, author, field, oldvalue, newvalue "
        "FROM ticket_change ORDER BY field"
    ) == [
        (1, to_utimestamp(t1), "jane", "comment", "1", "Mine."),
        (1, to_utimestamp(t1), "jane", "owner", "< default >", "jack"),
    ]
    assert db_query("SELECT ticket, name, value FROM ticket_custom ORDER BY name") == [
        (1, "cboff", "0"),
        (1, "cbon", "0"),
        (1, "foo", "bar"),
    ]


def test_ticket_loaded_by_a_queryset(env):
    """A ticket read through the ORM is the ticket that `fetch` returns;
    its values are only read when they are needed."""
    tkt_id = _insert_ticket("Foo", reporter="santa", foo="custom")
    ticket = Ticket.objects.get(pk=tkt_id)
    assert ticket._values is None
    assert ticket.summary == "Foo"

    assert ticket["summary"] == "Foo"
    assert ticket["foo"] == "custom"
    assert ticket["milestone"] is empty
    assert ticket._old == {}
    assert ticket.exists
    assert ticket.values == Ticket.fetch(tkt_id).values

    ticket["summary"] = "Bar"
    assert ticket.summary == "Bar"
    assert ticket._old == {"summary": "Foo"}
    ticket.refresh_from_db()
    assert ticket["summary"] == "Foo"
    assert ticket._old == {}


def test_new_ticket_from_keyword_arguments(env):
    ticket = Ticket(summary="Foo", reporter="santa")
    assert ticket["summary"] == "Foo"
    assert ticket["type"] == "defect"
    assert ticket.type == "defect"
    assert ticket._old == {}
    ticket.insert()
    assert Ticket.fetch(ticket.id)["reporter"] == "santa"


def test_columns_follow_the_fields(env):
    ticket = insert_ticket(milestone="milestone1")
    assert (ticket.milestone, ticket.status) == ("milestone1", "new")
    ticket["milestone"] = ""
    assert ticket.milestone is None
    ticket["milestone"] = "milestone2"
    ticket.save_changes()
    assert Ticket.objects.get(pk=ticket.id).milestone == "milestone2"
    assert list(Ticket.objects.filter(milestone="milestone2")) == [ticket]


def test_save_stores_empty_text_as_null(env):
    ticket = Ticket.objects.create(summary="Foo", keywords="", status="")
    assert db_query("SELECT summary, keywords, status FROM ticket") == [
        ("Foo", None, None)
    ]
    assert Ticket.fetch(ticket.id)["keywords"] == ""


def test_resource_version(env):
    tkt_id = _insert_ticket("Foo", version="2.0")
    ticket = Ticket.fetch(tkt_id, version=3)
    assert ticket.resource == Resource("ticket", tkt_id, 3)
    assert ticket.version == ticket["version"] == "2.0"


def test_ticket_in_a_template(env):
    """Django's templates look up ``ticket.id`` as ``ticket["id"]`` first."""
    ticket = Ticket.fetch(insert_ticket(summary="Foo", foo="bar").id)
    template = Template(
        "{{ ticket.id }}|{{ ticket.exists }}|{{ ticket.summary }}|"
        "{{ ticket.foo }}|{{ ticket.resource.realm }}|{{ ticket.keywords }}|"
        "{{ ticket.nothing }}"
    )
    assert template.render(Context({"ticket": ticket})) == "1|True|Foo|bar|ticket||None"
    with pytest.raises(KeyError):
        ticket["id"]
    with pytest.raises(TypeError):
        iter(ticket)


def test_field_without_values_is_not_a_field(env):
    """A select field without options doesn't exist, but its column
    does."""
    ticket = insert_ticket()
    assert "severity" not in ticket.fields
    assert ticket["severity"] is None
    ticket["severity"] = "high"
    ticket.save_changes("joe")
    assert db_query("SELECT severity FROM ticket") == [("high",)]
    assert ticket.get_change(1)["fields"]["severity"] == {
        "author": "joe",
        "old": None,
        "new": "high",
    }


def test_delete_cascades(env):
    ticket = _modify_a_ticket()
    other = insert_ticket(foo="other")
    other.save_changes("joe", "A comment")
    ticket.delete()

    assert ticket.id == 1
    assert list(Ticket.objects.values_list("id", flat=True)) == [other.id]
    assert set(TicketChange.objects.values_list("ticket_id", flat=True)) == {other.id}
    assert set(TicketCustom.objects.values_list("ticket_id", flat=True)) == {other.id}


def test_failing_listener_of_insert_and_save_is_ignored(env):
    def failing(sender, **kwargs):
        raise RuntimeError("failing listener")

    signals.ticket_created.connect(failing)
    signals.ticket_changed.connect(failing)
    try:
        ticket = insert_ticket()
        ticket["summary"] = "changed"
        assert ticket.save_changes("joe") == 1
    finally:
        signals.ticket_created.disconnect(failing)
        signals.ticket_changed.disconnect(failing)
    assert Ticket.fetch(ticket.id)["summary"] == "changed"


def test_failing_listener_cancels_deletion(env):
    def failing(sender, **kwargs):
        raise RuntimeError("failing listener")

    ticket = _modify_a_ticket()
    signals.ticket_deleted.connect(failing)
    try:
        with pytest.raises(RuntimeError):
            ticket.delete()
    finally:
        signals.ticket_deleted.disconnect(failing)
    assert ticket.id == 1
    assert len(Ticket.fetch(1).get_changelog()) == 3


def test_reply_and_comment_numbers(env):
    ticket = insert_ticket()
    assert ticket.save_changes("joe", "First") == 1
    assert ticket.save_changes("jack", "Reply", replyto="1") == 2
    assert ticket.save_changes("joe", "Third") == 3
    assert ticket.get_change(2)["fields"]["comment"]["old"] == "1.2"
    assert ticket.save_changes() is False


def test_sort_tickets_by_priority(env):
    ids = [
        insert_ticket(priority=priority).id
        for priority in ("minor", "blocker", None, "unknown", "major", "blocker")
    ]
    assert sort_tickets_by_priority([*ids, 42]) == [2, 6, 5, 1, 3, 4]
    assert sort_tickets_by_priority([str(ids[0]), ids[1]]) == [2, 1]
