"""Ticket batch modification (``trac/ticket/tests/batch.py``).

Trac's tests call ``BatchModifyModule.process_request`` and catch the
``RequestDone`` of its redirect; here the view returns the redirect.
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.http import HttpResponseRedirect
from django.urls import resolve

from tracjo.accounts.prefs import UserPreferences
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.api import ITicketActionController, ITicketManipulator
from tracjo.tickets.batch import BatchModifyModule
from tracjo.tickets.models import Component as TicketComponent
from tracjo.tickets.models import Ticket
from tracjo.tickets.testing import insert_ticket
from tracjo.tickets.web_ui import TicketModule
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import web_context

from .web_ui_helpers import make_request

pytestmark = pytest.mark.django_db


# -- ChangeListTestCase


def _change_list_test_helper(original, new, new2, mode):
    return BatchModifyModule()._change_list(original, new, new2, mode)


def _add_list_test_helper(original, to_add):
    return _change_list_test_helper(original, to_add, "", "+")


def _remove_list_test_helper(original, to_remove):
    return _change_list_test_helper(original, to_remove, "", "-")


def _add_remove_list_test_helper(original, to_add, to_remove):
    return _change_list_test_helper(original, to_add, to_remove, "+-")


def _assign_list_test_helper(original, new):
    return _change_list_test_helper(original, new, "", "=")


# Assign list items


def test_replace_empty_with_single(db):
    """Replace empty field with single item."""
    assert _assign_list_test_helper("", "alice") == "alice"


def test_replace_empty_with_items(db):
    """Replace empty field with items."""
    assert _assign_list_test_helper("", "alice, bob") == "alice, bob"


def test_replace_item(db):
    """Replace item with a different item."""
    assert _assign_list_test_helper("alice", "bob") == "bob"


def test_replace_item_with_items(db):
    """Replace item with different items."""
    assert _assign_list_test_helper("alice", "bob, carol") == "bob, carol"


def test_replace_items_with_item(db):
    """Replace items with a different item."""
    assert _assign_list_test_helper("alice, bob", "carol") == "carol"


def test_replace_items(db):
    """Replace items with different items."""
    assert _assign_list_test_helper("alice, bob", "carol, dave") == "carol, dave"


def test_replace_items_partial(db):
    """Replace items with different (or not) items."""
    assert _assign_list_test_helper("alice, bob", "bob, dave") == "bob, dave"


def test_clear(db):
    """Clear field."""
    assert _assign_list_test_helper("alice bob", "") == ""


# Add / remove list items


def test_add_item(db):
    """Append additional item."""
    assert _add_list_test_helper("alice", "bob") == "alice, bob"


def test_add_items(db):
    """Append additional items."""
    assert _add_list_test_helper("alice, bob", "carol, dave") == (
        "alice, bob, carol, dave"
    )


def test_remove_item(db):
    """Remove existing item."""
    assert _remove_list_test_helper("alice, bob", "bob") == "alice"


def test_remove_items(db):
    """Remove existing items."""
    assert _remove_list_test_helper("alice, bob, carol", "alice, carol") == "bob"


def test_remove_idempotent(db):
    """Ignore missing item to be removed."""
    assert _remove_list_test_helper("alice", "bob") == "alice"


def test_remove_mixed(db):
    """Ignore only missing item to be removed."""
    assert _remove_list_test_helper("alice, bob", "bob, carol") == "alice"


def test_add_remove(db):
    """Remove existing item and append additional item."""
    assert _add_remove_list_test_helper("alice, bob", "carol", "alice") == (
        "bob, carol"
    )


def test_add_no_duplicates(db):
    """Existing items are not duplicated."""
    assert _add_list_test_helper("alice, bob", "bob, carol") == "alice, bob, carol"


def test_remove_all_duplicates(db):
    """Remove all duplicates."""
    assert _remove_list_test_helper("alice, bob, alice", "alice") == "bob"


# -- BatchModifyTestCase


@pytest.fixture
def ticket_manipulators():
    """The ticket manipulators of Trac's test, defined but not enabled."""

    class TicketValidator1(Component, ITicketManipulator):
        def prepare_ticket(self, req, ticket, fields, actions):
            pass

        def validate_ticket(self, req, ticket):
            errors = []
            if ticket["component"] == "component3":
                errors.append(("component", "Invalid Component"))
            return errors

    class TicketValidator2(Component, ITicketManipulator):
        def prepare_ticket(self, req, ticket, fields, actions):
            pass

        def validate_ticket(self, req, ticket):
            return []

        def validate_comment(self, req, comment):
            if "badword" in comment:
                yield "Word is not allowed in comment"

    registry.disable_component(TicketValidator1)
    registry.disable_component(TicketValidator2)
    return [TicketValidator1, TicketValidator2]


def _insert_ticket(summary, **kw):
    """Helper for inserting a ticket into the database"""
    ticket = insert_ticket(summary=summary, **kw)
    return ticket.id


def _insert_component(name):
    component = TicketComponent()
    component.name = name
    component.insert()


@pytest.fixture
def env(default_data):
    config.set("trac", "permission_policies", "DefaultPermissionPolicy")
    config.set("ticket-custom", "text1", "text")
    config.set("ticket-custom", "text1.max_size", 5)
    config.set("ticket-custom", "time1", "time")
    config.set("ticket-custom", "time1.format", "date")
    config.set("ticket-workflow", "acknowledge", "* -> acknowledged")
    config.save()
    ps = PermissionSystem()
    ps.grant_permission("has_ta_&_bm", "TICKET_ADMIN")
    ps.grant_permission("has_bm", "TICKET_BATCH_MODIFY")
    ps.grant_permission("has_ta_&_bm", "TICKET_BATCH_MODIFY")
    for username in ("has_ta_&_bm", "has_bm"):
        session = UserPreferences(username)
        session.set("query_href", "")
        session.save()
    _insert_ticket(
        "Ticket 1",
        reporter="user1",
        component="component1",
        description="the desc",
        keywords="foo one",
        status="new",
    )
    _insert_ticket(
        "Ticket 2",
        reporter="user1",
        component="component2",
        description="the desc",
        keywords="baz two",
        status="new",
    )


def assert_comment_added(ticket_id, comment):
    ticket = Ticket.fetch(int(ticket_id))
    changes = ticket.get_changelog()
    comment_change = [c for c in changes if c[2] == "comment"][-1]
    assert comment_change[4] == comment


def assert_field_value(ticket_id, field, new_value):
    ticket = Ticket.fetch(int(ticket_id))
    assert ticket[field] == new_value


def _process_request(req):
    """Have the batch modification serve `req` (Trac's ``match_request``,
    then ``process_request``), and return the response."""
    match = resolve(req.path_info)
    assert match.func.handler is BatchModifyModule
    return match.func(req)


def test_require_post_method(env):
    """Request must use POST method."""
    req = make_request(method="GET", path_info="/batchmodify")
    req.prefs["query_href"] = req.href.query()

    with pytest.raises(HTTPBadRequest):
        _process_request(req)

    req = make_request(
        method="POST", path_info="/batchmodify", args={"selected_tickets": ""}
    )
    req.prefs["query_href"] = req.href.query()

    assert isinstance(_process_request(req), HttpResponseRedirect)


def test_redirect_to_query_href_in_req_args(env):
    req = make_request(method="POST", path_info="/batchmodify")
    query_opened_tickets = req.href.query(status="!closed")
    query_default = req.href.query()
    req.args = {"selected_tickets": "", "query_href": query_opened_tickets}
    from tracjo.web.api import RequestArgs

    req.args = RequestArgs(req.args)
    req.prefs["query_href"] = query_default

    response = _process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    assert response.status_code == 302  # not permanent
    assert response.url == query_opened_tickets


def test_save_comment(env):
    """Comments are saved to all selected tickets."""
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_comment": "the comment",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_comment_added(1, "the comment")
    assert_comment_added(2, "the comment")


def test_save_values(env):
    """Changed values are saved to all tickets."""
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_component": "component1",
            "batchmod_value_comment": "",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "component", "component1")
    assert_field_value(2, "component", "component1")


def test_list_fields_add(env):
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_mode_keywords": "+",
            "batchmod_primary_keywords": "baz new",
            "batchmod_secondary_keywords": "*****",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "keywords", "foo, one, baz, new")
    assert_field_value(2, "keywords", "baz, two, new")


def test_list_fields_addrem(env):
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_mode_keywords": "+-",
            "batchmod_primary_keywords": "one three four",
            "batchmod_secondary_keywords": "baz missing",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "keywords", "foo, one, three, four")
    assert_field_value(2, "keywords", "two, one, three, four")


def test_list_fields_rem(env):
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_mode_keywords": "-",
            "batchmod_primary_keywords": "foo two",
            "batchmod_secondary_keywords": "*****",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "keywords", "one")
    assert_field_value(2, "keywords", "baz")


def test_list_fields_set(env):
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_mode_keywords": "=",
            "batchmod_primary_keywords": "orange",
            "batchmod_secondary_keywords": "*****",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "keywords", "orange")
    assert_field_value(2, "keywords", "orange")


def test_action_with_state_change(env):
    """Actions can have change status."""
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "action": "acknowledge",
            "batchmod_value_comment": "",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "status", "acknowledged")
    assert_field_value(2, "status", "acknowledged")


def test_action_with_side_effects(env):
    """Actions can have operations with side effects."""
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "action": "reassign",
            "action_reassign_reassign_owner": "user3",
            "batchmod_value_comment": "",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "owner", "user3")
    assert_field_value(2, "owner", "user3")
    assert_field_value(1, "status", "assigned")
    assert_field_value(2, "status", "assigned")


def test_timeline_events(env):
    """Regression test for #11288"""
    req1 = make_request()
    tktmod = TicketModule()
    now = datetime_now(utc)
    start = now - timedelta(hours=1)
    stop = now + timedelta(hours=1)
    events = tktmod.get_timeline_events(req1, start, stop, ["ticket_details"])
    assert all(ev[0] != "batchmodify" for ev in events)

    prio_ids = {}
    for i in range(20):
        priority = ("", "minor", "major", "critical")[i % 4]
        t = insert_ticket(summary=f"Ticket {i}", priority=priority)
        prio_ids.setdefault(t["priority"], []).append(t.id)
    tktids = prio_ids["critical"] + prio_ids["major"] + prio_ids["minor"] + prio_ids[""]

    req2 = make_request(
        method="POST",
        authname="has_ta_&_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_summary": "batch updated ticket",
            "batchmod_value_owner": "ticket11288",
            "batchmod_value_reporter": "ticket11288",
            "action": "leave",
            "selected_tickets": ",".join(str(t) for t in tktids),
        },
    )

    assert isinstance(_process_request(req2), HttpResponseRedirect)

    # shuffle ticket_change records
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM ticket_change")
        rows = cursor.fetchall()
        cursor.execute("DELETE FROM ticket_change")
        rows = rows[0::4] + rows[1::4] + rows[2::4] + rows[3::4]
        cursor.executemany(
            "INSERT INTO ticket_change VALUES ({})".format(
                ",".join(("%s",) * len(rows[0]))
            ),
            rows,
        )

    events = tktmod.get_timeline_events(req1, start, stop, ["ticket_details"])
    events = [ev for ev in events if ev[0] == "batchmodify"]
    assert len(events) == 1
    batch_ev = events[0]
    assert batch_ev[2] == "has_ta_&_bm"
    assert batch_ev[3][0] == tktids
    assert batch_ev[3][1] == "updated"

    context = web_context(req2)
    assert tktmod.render_timeline_event(context, "url", batch_ev) == (
        req2.href.query(id=",".join(str(t) for t in tktids))
    )


def test_modify_summary_and_description(env):
    """The ticket summary and description cannot be modified."""
    req = make_request(
        authname="has_ta_&_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_summary": "the new summary",
            "batchmod_value_description": "the new description",
            "batchmod_value_comment": "",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "description", "the desc")
    assert_field_value(1, "summary", "Ticket 1")
    assert_field_value(2, "description", "the desc")
    assert_field_value(2, "summary", "Ticket 2")


def test_modify_reporter_with_ticket_admin(env):
    """User with TICKET_ADMIN can batch modify the reporter."""
    req = make_request(
        method="POST",
        authname="has_ta_&_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_reporter": "user2",
            "batchmod_value_comment": "",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "reporter", "user2")
    assert_field_value(2, "reporter", "user2")


def test_modify_reporter_without_ticket_admin(env):
    """User without TICKET_ADMIN cannot batch modify the reporter."""
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_reporter": "user2",
            "batchmod_value_comment": "",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_field_value(1, "reporter", "user1")
    assert_field_value(2, "reporter", "user1")


def test_validate_ticket_comment_size(env):
    """The [ticket] max_comment_size value is enforced."""
    config.set("ticket", "max_comment_size", 5)
    req1 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_comment": "12345",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )
    req2 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_comment": "123456",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req1), HttpResponseRedirect)

    assert req1.chrome["warnings"] == []
    assert_comment_added(1, "12345")
    assert_comment_added(2, "12345")

    assert isinstance(_process_request(req2), HttpResponseRedirect)

    assert len(req2.chrome["warnings"]) == 1
    assert str(req2.chrome["warnings"][0]) == (
        "The ticket comment is invalid: Must be less than or equal to 5 characters"
    )
    assert len(Ticket.fetch(1).get_changelog()) == 1
    assert len(Ticket.fetch(2).get_changelog()) == 1


def test_validate_select_fields(env):
    """The select field values are validated."""
    req = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_component": "component3",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert len(req.chrome["warnings"]) == 1
    assert str(req.chrome["warnings"][0]) == (
        'The ticket field <strong>component</strong> is invalid: "component3" '
        "is not a valid value"
    )


def test_validate_ticket_custom_field_max_size(env):
    """The [ticket-custom] max_size attribute is enforced."""
    req1 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_text1": "12345",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )
    req2 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_text1": "123456",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req1), HttpResponseRedirect)

    assert req1.chrome["warnings"] == []
    assert Ticket.fetch(1)["text1"] == "12345"
    assert Ticket.fetch(2)["text1"] == "12345"

    assert isinstance(_process_request(req2), HttpResponseRedirect)

    assert len(req2.chrome["warnings"]) == 1
    assert str(req2.chrome["warnings"][0]) == (
        "The ticket field <strong>Text1</strong> is invalid: Must be less than "
        "or equal to 5 characters"
    )
    assert Ticket.fetch(1)["text1"] == "12345"
    assert Ticket.fetch(2)["text1"] == "12345"


def test_validate_time_fields(env):
    """The time fields are validated."""
    from datetime import datetime

    req1 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_time1": "2016-01-02T12:34:56Z",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )
    req2 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_time1": "invalid",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )
    dt = datetime(2016, 1, 2, 12, 34, 56, tzinfo=utc)

    assert isinstance(_process_request(req1), HttpResponseRedirect)

    assert Ticket.fetch(1)["time1"] == dt
    assert Ticket.fetch(2)["time1"] == dt
    assert req1.chrome["warnings"] == []

    assert isinstance(_process_request(req2), HttpResponseRedirect)

    import re

    assert len(req2.chrome["warnings"]) == 1
    assert re.search(
        'The ticket field <strong>Time1</strong> is invalid: "invalid" '
        "is an invalid date, or the date format is not known. "
        'Try "[^"]+" or "[^"]+" instead.',
        str(req2.chrome["warnings"][0]),
    )
    assert Ticket.fetch(1)["time1"] == dt
    assert Ticket.fetch(2)["time1"] == dt


def test_ticket_manipulators(env, ticket_manipulators):
    """The ticket manipulators are called to valid the ticket."""
    _insert_component("component3")
    _insert_component("component4")
    registry.enable_component(ticket_manipulators[0])
    registry.enable_component(ticket_manipulators[1])
    req1 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_component": "component3",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req1), HttpResponseRedirect)

    assert len(req1.chrome["warnings"]) == 1
    assert str(req1.chrome["warnings"][0]) == (
        "The ticket field <strong>component</strong> is invalid: Invalid Component"
    )
    assert_field_value(1, "component", "component1")
    assert_field_value(2, "component", "component2")

    req2 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_component": "component4",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req2), HttpResponseRedirect)

    assert req2.chrome["warnings"] == []
    assert_field_value(1, "component", "component4")
    assert_field_value(2, "component", "component4")

    req3 = make_request(
        authname="has_bm",
        method="POST",
        path_info="/batchmodify",
        args={
            "batchmod_value_comment": "this comment has the badword!",
            "batchmod_value_component": "component3",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req3), HttpResponseRedirect)

    assert str(req3.chrome["warnings"][0]) == (
        "The ticket comment is invalid: Word is not allowed in comment"
    )
    assert_field_value(1, "component", "component4")
    assert_field_value(2, "component", "component4")


def test_post_process_request_add_template_data(env):
    """Template data added by post_process_request."""
    _insert_ticket("Ticket 1", status="new")
    _insert_ticket("Ticket 2", status="new")
    req = make_request(path_info="/query")
    req.prefs["query_href"] = "/query?status=!closed"
    batch = BatchModifyModule()
    data_in = {"tickets": [{"id": 1}, {"id": 2}]}

    data_out = batch.post_process_request(req, "query.html", data_in, "text/html")[1]

    assert data_out["batch_modify"]
    assert [a[0] for a in data_out["action_controls"]] == [
        "leave",
        "resolve",
        "reassign",
        "acknowledge",
        "accept",
    ]


def test_actions_added_by_additional_ticket_action_controllers(env):
    """Actions added by custom ticket action controller.

    Regression test for #12938.
    """

    class TestOperation(Component, ITicketActionController):
        """TicketActionController that directly provides an action."""

        def get_ticket_actions(self, req, ticket):
            return [(0, "test")]

        def get_all_status(self):
            return []

        def render_ticket_action_control(self, req, ticket, action):
            return "test", "", "This is a null action."

        def get_ticket_changes(self, req, ticket, action):
            return {}

        def apply_action_side_effects(self, req, ticket, action):
            pass

    _insert_ticket("Ticket 1", status="new")
    _insert_ticket("Ticket 2", status="new")
    req = make_request(path_info="/query")
    req.prefs["query_href"] = "/query?status=!closed"
    batch = BatchModifyModule()
    data_in = {"tickets": [{"id": 1}, {"id": 2}]}
    config.set("ticket", "workflow", "ConfigurableTicketWorkflow, TestOperation")
    registry.enable_component(TestOperation)

    data_out = batch.post_process_request(req, "query.html", data_in, "text/html")[1]

    assert [a[0] for a in data_out["action_controls"]] == [
        "leave",
        "test",
        "resolve",
        "reassign",
        "acknowledge",
        "accept",
    ]


def test_post_process_request_error_handling(env):
    """Exception not raised in post_process_request error handling."""
    module = BatchModifyModule()
    req = make_request(path_info="/query")
    assert module.post_process_request(req, None, None, None) == (None, None, None)


# -- beyond Trac's tests


def test_permission_actions(db):
    """``TICKET_BATCH_MODIFY`` comes with the batch modification, and
    implies ``TICKET_MODIFY``; ``TICKET_ADMIN`` implies it."""
    ps = PermissionSystem()
    ps.grant_permission("joe", "TICKET_BATCH_MODIFY")
    ps.grant_permission("admin", "TICKET_ADMIN")
    assert "TICKET_BATCH_MODIFY" in ps.get_actions()
    assert "TICKET_MODIFY" in ps.get_user_permissions("joe")
    assert "TICKET_BATCH_MODIFY" in ps.get_user_permissions("admin")


def test_batch_modify_needs_permission(env):
    req = make_request(
        method="POST",
        authname="anonymous",
        path_info="/batchmodify",
        args={"selected_tickets": "1", "action": "leave"},
    )
    from tracjo.perm.api import PermissionDenied

    with pytest.raises(PermissionDenied):
        _process_request(req)


def test_batch_modify_sends_notification(env):
    """The batch modification is notified as one change of all the tickets
    (Trac's ``BatchTicketChangeEvent``)."""
    from tracjo.notification.testing import Outbox, parse_smtp_message

    config.set("project", "name", "TracTest")
    config.set("notification", "smtp_enabled", "true")
    config.set("notification", "smtp_always_cc", "joe@example.org")
    outbox = Outbox()
    outbox.cleanup()
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_component": "component2",
            "batchmod_value_comment": "the comment",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert req.chrome["warnings"] == []
    assert len(outbox.get_messages()) == 1
    assert outbox.get_recipients() == ["joe@example.org"]
    headers, body = parse_smtp_message(outbox.get_message())
    assert headers["Subject"] == "[TracTest] Batch modify: #1, #2"
    assert "Batch modification to #1, #2 by has_bm:" in body
    assert "the comment" in body


def test_batch_modify_notification_failure(env, monkeypatch):
    """The changes are saved when the notification fails, and the user is
    told about the failure."""
    from tracjo.notification.api import NotificationSystem

    def notify(self, event):
        raise RuntimeError("no mail today")

    monkeypatch.setattr(NotificationSystem, "notify", notify)
    req = make_request(
        method="POST",
        authname="has_bm",
        path_info="/batchmodify",
        args={
            "batchmod_value_comment": "the comment",
            "action": "leave",
            "selected_tickets": "1,2",
        },
    )

    assert isinstance(_process_request(req), HttpResponseRedirect)

    assert_comment_added(1, "the comment")
    assert_comment_added(2, "the comment")
    assert [str(w) for w in req.chrome["warnings"]] == [
        "The changes have been saved, but an error occurred while sending "
        "notifications: no mail today"
    ]


def test_not_a_valid_default_handler(db):
    assert BatchModifyModule.is_valid_default_handler is False
