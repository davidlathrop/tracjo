"""The ticket pages (``trac/ticket/tests/web_ui.py``), followed by tests of
what Trac only checks with its functional tests or not at all.

Trac's tests call ``TicketModule.process_request`` and look at the
template data it returns, or catch ``RequestDone`` when it redirects. Here
the ticket pages return a response: its ``context_data``, or a redirect.
"""

import io
import logging
import re
from datetime import UTC, datetime, timedelta

import pytest
from django.http import HttpResponseRedirect

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceNotFound
from tracjo.perm.api import IPermissionRequestor, PermissionCache, PermissionSystem
from tracjo.tickets.api import ITicketActionController, ITicketManipulator, TicketSystem
from tracjo.tickets.models import Milestone, Ticket, Version, invalidate_caches
from tracjo.tickets.testing import insert_ticket
from tracjo.tickets.web_ui import DefaultTicketPolicy, TicketModule
from tracjo.utils.datefmt import (
    datetime_now,
    format_date,
    format_datetime,
    to_utimestamp,
    user_time,
    utc,
)
from tracjo.utils.html import HTMLTransform
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import Chrome

from .helpers import db_query
from .web_ui_helpers import data_of, make_request, process_request, query_module

pytestmark = pytest.mark.django_db

QUERY_MODULE = (
    "needs the query module (chunk 7): without it, the values of the ticket "
    "fields are not links to queries, as in Trac when QueryModule is disabled"
)


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """The attachments of the tickets are looked up there."""
    settings.MEDIA_ROOT = tmp_path / "files"


# -- TicketModuleTestCase


@pytest.fixture
def mock_ticket_operation():
    """Trac's ``MockTicketOperation``: an action controller whose ``mock``
    action counts the calls of its side effects."""

    class MockTicketOperation(Component, ITicketActionController):
        def __init__(self):
            self.side_effect_count = 0

        def get_ticket_actions(self, req, ticket):
            return [(0, "mock")]

        def get_all_status(self):
            return []

        def render_ticket_action_control(self, req, ticket, action):
            return "test", "", "This is a mock operation."

        def get_ticket_changes(self, req, ticket, action):
            return {}

        def apply_action_side_effects(self, req, ticket, action):
            if action == "mock":
                self.side_effect_count += 1

    registry.enable_component(MockTicketOperation)
    return MockTicketOperation


@pytest.fixture
def mock_ticket_manipulator():
    """Trac's ``MockTicketManipulator``, which counts the calls of its
    validation methods."""

    class MockTicketManipulator(Component, ITicketManipulator):
        def __init__(self):
            self.validate_ticket_called = 0
            self.validate_comment_called = 0

        def prepare_ticket(self, req, ticket, fields, actions):
            pass

        def validate_ticket(self, req, ticket):
            self.validate_ticket_called += 1
            return []

        def validate_comment(self, req, comment):
            self.validate_comment_called += 1
            return []

    registry.enable_component(MockTicketManipulator)
    return MockTicketManipulator


@pytest.fixture
def env(default_data):
    """Trac's ``EnvironmentStub(default_data=True)`` with the permission
    policies of ``TicketModuleTestCase``."""
    config.set(
        "trac",
        "permission_policies",
        "DefaultTicketPolicy, DefaultPermissionPolicy, LegacyAttachmentPolicy",
    )


def _create_ticket_with_change(old_props, new_props, author="anonymous"):
    """Create a ticket with `old_props` and apply properties
    in `new_props`.
    """
    t = insert_ticket(**old_props)
    comment = new_props.pop("comment", None)
    t.populate(new_props)
    t.save_changes(author, comment=comment)
    return t


def _has_auto_preview(req):
    return any(
        "/chrome/common/js/auto_preview.js" in s["attrs"]["src"]
        for s in req.chrome["scripts"]
    )


def _prepare_newticket_post_request():
    config.set("ticket", "default_component", "component1")
    config.set("ticket", "default_milestone", "milestone1")
    req = make_request(method="GET", path_info="/newticket", authname="user1")

    data = data_of(process_request(req))

    fields = {f"field_{f['name']}": f.get("value", "") for f in data["fields"]}
    fields["field_summary"] = "The summary"
    req = make_request(
        method="POST",
        path_info="/newticket",
        authname="user1",
        args=dict(action=data["action"], submit="Create ticket", **fields),
    )
    return req


def _prepare_ticket_post_request(tid):
    path_info = f"/ticket/{tid}"
    req = make_request(method="GET", path_info=path_info, authname="user1")

    data = data_of(process_request(req))

    start_time = to_utimestamp(data["start_time"])
    ticket = data["ticket"]
    fields = {f"field_{f}": v for f, v in ticket.values.items()}
    req = make_request(
        method="POST",
        path_info=path_info,
        authname="user1",
        args=dict(
            action=data["action"],
            submit="Submit changes",
            comment="",
            replyto="",
            start_time=start_time,
            view_time=start_time,
            **fields,
        ),
    )
    return req


def _get_field_by_name(data, name):
    for field in data["fields"]:
        if field["name"] == name:
            return field


def _reset_ticket_fields():
    tktsys = TicketSystem()
    tktsys.reset_ticket_fields()
    del tktsys.custom_fields


def test_ticket_module_as_default_handler(env):
    """The New Ticket mainnav entry is active when TicketModule is the
    `default_handler` and navigating to the base url. Test for regression
    of https://trac.edgewall.org/ticket/8791.
    """
    req = make_request()
    nav = Chrome().get_navigation_items(req, TicketModule())

    name = None
    for item in nav["mainnav"]:
        if item["active"] is True:
            name = item["name"]
            break
    assert name == "newticket"


@pytest.mark.xfail(strict=True, reason=QUERY_MODULE)
def test_reporter_and_owner_full_name_is_displayed(env, insert_users):
    """Full name of reporter and owner are used in ticket properties."""
    insert_users([("user1", "User One", ""), ("user2", "User Two", "")])
    ticket = insert_ticket(reporter="user1", owner="user2")
    PermissionSystem().grant_permission("user2", "TICKET_VIEW")
    req = make_request(
        authname="user2", method="GET", args={"id": ticket.id, "replyto": "1"}
    )

    data = data_of(process_request(req))

    assert str(data["reporter_link"]) == (
        '<a class="trac-author" href="/query?'
        'reporter=user1&amp;status=!closed">User One</a>'
    )
    assert str(data["owner_link"]) == (
        '<a class="trac-author-user" href="/query?'
        'owner=user2&amp;status=!closed">User Two</a>'
    )


@pytest.mark.xfail(strict=True, reason=QUERY_MODULE)
def test_version_release_date_displayed(env):
    """Version release date is shown in ticket properties."""
    v1 = Version()
    v1.name = "v1"
    v1.time = datetime_now(utc) - timedelta(weeks=2)
    v1.insert()
    v2 = Version()
    v2.name = "v2"
    v2.insert()
    ticket = [
        insert_ticket(summary="ticket 1", version="v1"),
        insert_ticket(summary="ticket 2", version="v2"),
        insert_ticket(summary="ticket 3", version="v3"),
    ]

    def version_field(data):
        for field in data["fields"]:
            if field["name"] == "version":
                return field

    # Version with release data.
    req = make_request(method="GET", args={"id": ticket[0].id})
    data = data_of(process_request(req))
    assert 'title="Released ' in str(version_field(data)["rendered"])

    # Version without release data.
    req = make_request(method="GET", args={"id": ticket[1].id})
    data = data_of(process_request(req))
    assert 'title="Released ' not in str(version_field(data)["rendered"])

    # Non-existent version.
    req = make_request(method="GET", args={"id": ticket[2].id})
    data = data_of(process_request(req))
    assert 'title="Released ' not in str(version_field(data)["rendered"])


def test_comment_save(env):
    req = _prepare_newticket_post_request()
    process_request(req)

    req = _prepare_ticket_post_request(1)
    req.args["comment"] = "The comment"
    response = process_request(req)

    assert data_of(response) is None
    assert req.chrome["warnings"] == []
    assert response.url == "/ticket/1#comment:1"
    assert len(Ticket.fetch(1).get_changelog()) == 1


def test_whitespace_comment_not_saved(env):
    req = _prepare_newticket_post_request()
    process_request(req)

    req = _prepare_ticket_post_request(1)
    req.args["comment"] = "​\t\t\n\n\n\n​"
    response = process_request(req)

    assert data_of(response) is None
    assert req.chrome["warnings"] == []
    assert response.url == "/ticket/1"
    assert len(Ticket.fetch(1).get_changelog()) == 0


def test_quoted_reply_author_is_obfuscated(env):
    """Reply-to author is obfuscated in a quoted reply."""
    author = "author <author@example.net>"
    tkt = _create_ticket_with_change({}, {"comment": "the comment"}, author)
    req = make_request(method="GET", args={"id": tkt.id, "replyto": "1"})

    data = data_of(process_request(req))

    comment = "Replying to [comment:1 author <author@…>]:\n> the comment\n"
    assert data["comment"] == comment
    assert data["change_preview"]["comment"] == comment


def test_quoted_reply_author_full_name_is_displayed(env, insert_users):
    """Full name of reply-to author is used in quoted reply."""
    insert_users([("author", "The Author", "author@example.net")])
    tkt = _create_ticket_with_change({}, {"comment": "the comment"}, "author")
    req = make_request(method="GET", args={"id": tkt.id, "replyto": "1"})

    data = data_of(process_request(req))

    comment = "Replying to [comment:1 The Author]:\n> the comment\n"
    assert data["comment"] == comment
    assert data["change_preview"]["comment"] == comment


def test_ticket_property_diff_owner_change(env):
    """Property diff message when ticket owner is changed."""
    t = _create_ticket_with_change({"owner": "owner1"}, {"owner": "owner2"})
    PermissionSystem().grant_permission("owner1", "TICKET_VIEW")

    req = make_request(authname="owner1", args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["owner"]

    assert str(field["rendered"]) == (
        'changed from <span class="trac-author-user">owner1'
        '</span> to <span class="trac-author">owner2</span>'
    )


def test_ticket_property_diff_owner_change_from_anonymous(env):
    """Property diff message when ticket owner is changed from anonymous."""
    t = _create_ticket_with_change({"owner": "anonymous"}, {"owner": "owner1"})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["owner"]

    assert str(field["rendered"]) == (
        'changed from <span class="trac-author-anonymous">'
        'anonymous</span> to <span class="trac-author">'
        "owner1</span>"
    )


def test_ticket_property_diff_owner_add(env):
    """Property diff message when ticket owner is added."""
    t = _create_ticket_with_change({"owner": ""}, {"owner": "owner2"})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["owner"]

    assert str(field["rendered"]) == 'set to <span class="trac-author">owner2</span>'


def test_ticket_property_diff_owner_remove(env):
    """Property diff message when ticket owner is removed."""
    t = _create_ticket_with_change({"owner": "owner1"}, {"owner": ""})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["owner"]

    assert str(field["rendered"]) == '<span class="trac-author">owner1</span> removed'


def test_ticket_property_diff_reporter_change(env):
    """Property diff message when ticket reporter is changed."""
    t = _create_ticket_with_change({"reporter": "reporter1"}, {"reporter": "reporter2"})
    PermissionSystem().grant_permission("reporter2", "TICKET_VIEW")

    req = make_request(authname="reporter2", args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["reporter"]

    assert str(field["rendered"]) == (
        'changed from <span class="trac-author">reporter1'
        '</span> to <span class="trac-author-user">reporter2'
        "</span>"
    )


def test_ticket_property_diff_reporter_add(env):
    """Property diff message when ticket reporter is added."""
    t = _create_ticket_with_change({"reporter": ""}, {"reporter": "reporter2"})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["reporter"]

    assert str(field["rendered"]) == (
        'set to <span class="trac-author">reporter2</span>'
    )


def test_ticket_property_diff_reporter_remove(env):
    """Property diff message when ticket reporter is removed."""
    t = _create_ticket_with_change({"reporter": "reporter1"}, {"reporter": ""})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["reporter"]

    assert str(field["rendered"]) == (
        '<span class="trac-author">reporter1</span> removed'
    )


def test_ticket_property_diff_cc_separator_changed(env):
    """No change when CC list separator changed."""
    t = _create_ticket_with_change(
        {"cc": "user1@d.org, user2@d.org"}, {"cc": "user1@d.org; user2@d.org"}
    )

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))

    assert len(data["changes"]) == 0


def test_ticket_property_diff_cc_duplicate_added(env):
    """No change when CC list duplicate added."""
    t = _create_ticket_with_change(
        {"cc": "user1@d.org, user2@d.org"},
        {"cc": "user1@d.org, user2@d.org, user2@d.org"},
    )

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))

    assert len(data["changes"]) == 0


def test_ticket_property_diff_keywords_separator_changed(env):
    t = _create_ticket_with_change({"keywords": "kw1 kw2"}, {"keywords": "kw1, kw2"})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["keywords"]

    assert str(field["rendered"]) == "kw1 kw2 → kw1, kw2"


def test_ticket_property_diff_keywords_duplicate_added(env):
    t = _create_ticket_with_change({"keywords": "kw1 kw2"}, {"keywords": "kw1 kw2 kw2"})

    req = make_request(args={"id": t.id})
    data = data_of(process_request(req))
    field = data["changes"][0]["fields"]["keywords"]

    assert str(field["rendered"]) == "kw1 kw2 → kw1 kw2 kw2"


def _test_invalid_cnum_raises(action, cnum=None):
    insert_ticket()
    req = make_request(args={"action": action, "id": "1"})
    if cnum is not None:
        req.args.update({"cnum": cnum})

    with pytest.raises(HTTPBadRequest):
        process_request(req)


def test_comment_history_cnum_missing_raises(env):
    _test_invalid_cnum_raises("comment-history")


def test_comment_history_cnum_invalid_type_raises(env):
    _test_invalid_cnum_raises("comment-history", "a")


def test_comment_history_cnum_empty_raises(env):
    _test_invalid_cnum_raises("comment-history", "")


def test_comment_history_cnum_out_of_range(env):
    """Out of range cnum returns an empty history."""
    insert_ticket()
    req = make_request(args={"action": "comment-history", "id": "1", "cnum": "1"})

    resp = process_request(req)
    assert resp.context_data["history"] == []


def test_comment_diff_cnum_missing_raises(env):
    _test_invalid_cnum_raises("comment-diff")


def test_comment_diff_cnum_invalid_type_raises(env):
    _test_invalid_cnum_raises("comment-diff", "a")


def test_comment_diff_cnum_empty_raises(env):
    _test_invalid_cnum_raises("comment-diff", "")


def test_comment_diff_cnum_out_of_range_raises(env):
    insert_ticket()
    req = make_request(args={"action": "comment-diff", "id": "1", "cnum": "1"})

    with pytest.raises(ResourceNotFound):
        process_request(req)


def test_edit_comment_cnum_missing_raises(env):
    ticket = insert_ticket()
    req = make_request(
        method="POST",
        path_info=f"/ticket/{ticket.id}",
        args={"edit_comment": "Submit changes", "cnum_edit": "42"},
    )
    with pytest.raises(TracError) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "Comment 42 not found"


def test_edit_comment_validate_max_comment_size(env):
    """The [ticket] max_comment_size attribute is validated during
    ticket comment edit.
    """
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("user1", "TICKET_VIEW")
    perm_sys.grant_permission("user1", "TICKET_APPEND")
    config.set("ticket", "max_comment_size", 5)
    ticket = insert_ticket(summary="the summary")
    ticket.save_changes("user1", "12345")
    req = make_request(
        method="POST",
        authname="user1",
        path_info=f"/ticket/{ticket.id}",
        args={
            "id": "1",
            "edit_comment": True,
            "cnum_edit": "1",
            "edited_comment": "123456",
        },
    )

    process_request(req)

    assert str(req.chrome["warnings"][0]) == (
        "The ticket comment is invalid: Must be less than or equal to 5 characters"
    )


def test_preview_comment_validate_max_comment_size(env):
    """The [ticket] max_comment_size attribute is validated during
    ticket comment edit preview.
    """
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("user1", "TICKET_VIEW")
    perm_sys.grant_permission("user1", "TICKET_APPEND")
    config.set("ticket", "max_comment_size", 5)
    ticket = insert_ticket(summary="the summary")
    ticket.save_changes("user1", "12345")
    req = make_request(
        method="POST",
        authname="user1",
        path_info=f"/ticket/{ticket.id}",
        args={
            "id": "1",
            "preview_comment": True,
            "cnum_edit": "1",
            "edited_comment": "123456",
        },
    )

    process_request(req)

    assert str(req.chrome["warnings"][0]) == (
        "The ticket comment is invalid: Must be less than or equal to 5 characters"
    )


def _test_template_data_for_time_field(req, value, expected, format):
    config.set("ticket-custom", "timefield", "time")
    if format:
        config.set("ticket-custom", "timefield.format", format)
    insert_ticket(summary="Time fields", timefield=value)
    assert Ticket.fetch(1)["timefield"] == value

    data = data_of(process_request(req))

    for f in data["fields"]:
        if f["name"] == "timefield":
            assert f["edit"] == expected
            break
    else:
        pytest.fail("Missing timefield field")


def test_template_data_for_time_field_with_formats(env):
    req = make_request(method="GET", path_info="/ticket/1", tz="GMT +12:00")
    value = datetime(2016, 1, 2, 23, 34, 45, tzinfo=utc)
    expected = user_time(req, format_datetime, value)
    assert "11" in expected  # check 11 in hour part

    _test_template_data_for_time_field(req, value, expected, None)
    _test_template_data_for_time_field(req, value, expected, "datetime")
    _test_template_data_for_time_field(req, value, expected, "relative")


def test_template_data_for_time_field_with_date_format(env):
    value = datetime(2016, 2, 22, 22, 22, 22, tzinfo=utc)
    config.set("ticket-custom", "timefield", "time")
    config.set("ticket-custom", "timefield.format", "date")
    insert_ticket(summary="Time fields", timefield=value)
    assert Ticket.fetch(1)["timefield"] == value

    req = make_request(method="GET", path_info="/ticket/1", tz="GMT +12:00")
    expected = user_time(req, format_date, value)
    assert "23" in expected  # check 23 in day part
    data = data_of(process_request(req))

    for f in data["fields"]:
        if f["name"] == "timefield":
            assert f["edit"] == expected
            break
    else:
        pytest.fail("Missing timefield field")


def test_template_data_for_invalid_time_field(env):
    config.set("ticket-custom", "timefield", "time")
    insert_ticket(summary="Time fields", timefield=datetime_now(utc))
    db_query(
        "UPDATE ticket_custom SET value='invalid' WHERE ticket=1 AND name='timefield'"
    )
    assert Ticket.fetch(1)["timefield"] is None

    req = make_request(method="GET", path_info="/ticket/1")
    data = data_of(process_request(req))
    assert data["ticket"]["timefield"] is None

    for f in data["fields"]:
        if f["name"] == "timefield":
            assert f["edit"] == ""
            break
    else:
        pytest.fail("Missing timefield field")


def test_template_data_for_invalid_time_field_on_newticket(env):
    config.set("ticket-custom", "timefield", "time")
    req = make_request(method="GET", path_info="/newticket")
    req.args["timefield"] = "invalid"
    data = data_of(process_request(req))
    assert data["ticket"]["timefield"] == "invalid"

    for f in data["fields"]:
        if f["name"] == "timefield":
            assert f["edit"] == "invalid"
            break
    else:
        pytest.fail("Missing timefield field")


def test_template_data_changes_for_time_field(env):
    config.set("ticket-custom", "timefield", "time")
    dt1 = datetime(2015, 7, 8, tzinfo=utc)
    dt2 = datetime(2015, 12, 11, tzinfo=utc)
    insert_ticket(summary="Time fields", timefield=datetime_now(utc))
    db_query(
        """
        UPDATE ticket_custom SET value='invalid'
        WHERE ticket=1 AND name='timefield'
        """
    )
    t = Ticket.fetch(1)
    t["timefield"] = dt1
    t.save_changes("anonymous")
    t = Ticket.fetch(1)
    t["timefield"] = dt2
    t.save_changes("anonymous")

    req = make_request(method="GET", path_info="/ticket/1")
    data = data_of(process_request(req))
    changes = data["changes"]
    dt1_text = user_time(req, format_datetime, dt1)
    dt2_text = user_time(req, format_datetime, dt2)
    assert len(changes) == 2
    assert str(changes[0]["fields"]["timefield"]["rendered"]) == (
        f'→ <span class="trac-field-new">{dt1_text}</span>'
    )
    assert str(changes[1]["fields"]["timefield"]["rendered"]) == (
        f'<span class="trac-field-old">{dt1_text}</span> → '
        f'<span class="trac-field-new">{dt2_text}</span>'
    )


def test_submit_with_time_field(env):
    config.set("ticket-custom", "timefield", "time")
    insert_ticket(summary="Time fields", timefield="")
    ticket = Ticket.fetch(1)
    args_base = {
        "submit": "*",
        "action": "leave",
        "id": "1",
        "field_summary": ticket["summary"],
        "field_reporter": ticket["reporter"],
        "field_description": ticket["description"],
        "view_time": str(to_utimestamp(ticket["changetime"])),
    }
    for f in ticket.fields:
        args_base[f"field_{f['name']}"] = ticket[f["name"]] or ""

    args = args_base.copy()
    args["field_timefield"] = "invalid datetime"
    req = make_request(method="POST", path_info="/ticket/1", args=args)
    process_request(req)
    warnings = req.chrome["warnings"]
    assert warnings != []
    assert len(warnings) == 1
    assert "is an invalid date, or the date format is not known." in str(warnings[0])
    ticket = Ticket.fetch(1)
    assert ticket["timefield"] is None

    args = args_base.copy()
    args["field_timefield"] = "2016-01-02T12:34:56Z"
    req = make_request(method="POST", path_info="/ticket/1", args=args)
    assert isinstance(process_request(req), HttpResponseRedirect)
    ticket = Ticket.fetch(1)
    assert ticket["timefield"] == datetime(2016, 1, 2, 12, 34, 56, tzinfo=utc)


class _TimefieldExtractor(HTMLTransform):
    """select('//td[@headers="h_timefield"') replacement"""

    pick_next_text = False
    value = ""

    def handle_starttag(self, tag, attrs):
        if tag == "td":
            for name, value in attrs:
                if name == "headers" and value == "h_timefield":
                    self.pick_next_text = True

    def handle_data(self, data):
        if self.pick_next_text:
            self.value += data

    def handle_endtag(self, tag):
        if self.pick_next_text:
            self.pick_next_text = False


def _test_render_time_field(format, req, value, expected):
    config.set("ticket-custom", "timefield", "time")
    config.set("ticket-custom", "timefield.format", format)

    def timefield_text():
        response = process_request(req)
        content = response.render().content.decode("utf-8")
        extractor = _TimefieldExtractor(io.StringIO())
        extractor.feed(content)
        return extractor.value.strip()

    insert_ticket(summary="Time fields")
    assert timefield_text() == ""

    ticket = Ticket.fetch(1)
    ticket["timefield"] = value
    ticket.save_changes("anonymous")
    assert timefield_text() == expected


def test_render_time_field_date(env):
    req = make_request(method="GET", path_info="/ticket/1")
    value = datetime(2015, 7, 8, tzinfo=utc)
    expected = user_time(req, format_date, value)
    _test_render_time_field("date", req, value, expected)


def test_render_time_field_datetime(env):
    req = make_request(method="GET", path_info="/ticket/1")
    value = datetime(2015, 7, 8, 12, 34, 56, tzinfo=utc)
    expected = user_time(req, format_datetime, value)
    _test_render_time_field("datetime", req, value, expected)


def test_render_time_field_relative(env):
    req = make_request(method="GET", path_info="/ticket/1")
    value = datetime_now(utc) - timedelta(days=1)
    _test_render_time_field("relative", req, value, "24 hours ago")


def _test_newticket_with_enum_as_custom_field(field_name):
    config.set("ticket-custom", field_name, "text")
    config.set("ticket-custom", f"{field_name}.label", f"({field_name})")
    if field_name in ("milestone", "component", "version"):
        db_query(f"DELETE FROM {field_name}")
    elif field_name == "type":
        db_query("DELETE FROM enum WHERE type='ticket_type'")
    else:
        db_query("DELETE FROM enum WHERE type=%s", (field_name,))
    invalidate_caches()  # rows deleted with SQL send no signals
    _reset_ticket_fields()

    req = make_request(path_info="/newticket")
    resp = process_request(req)
    for field in resp.context_data["fields"]:
        if field["name"] == field_name:
            assert field["label"] == f"({field_name})"
            assert field["custom"]
            assert not field["options"]
            assert not field.get("optgroups")
            break
    else:
        pytest.fail(f"Missing {field_name} in fields")


def test_newticket_with_component_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("component")


def test_newticket_with_milestone_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("milestone")


def test_newticket_with_priority_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("priority")


def test_newticket_with_resolution_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("resolution")


def test_newticket_with_severity_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("severity")


def test_newticket_with_type_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("type")


def test_newticket_with_version_as_custom_field(env):
    _test_newticket_with_enum_as_custom_field("version")


def test_add_comment_requires_ticket_append(env):
    """Adding a ticket comment requires TICKET_APPEND."""
    ps = PermissionSystem()
    ps.revoke_permission("authenticated", "TICKET_MODIFY")
    ps.grant_permission("user1", "TICKET_APPEND")
    ps.grant_permission("user2", "TICKET_CHGPROP")
    ticket = insert_ticket(summary="the summary")
    comment = "the comment"

    def make_req(authname):
        change_time = Ticket.fetch(1)["changetime"]
        return make_request(
            authname=authname,
            method="POST",
            path_info="/ticket/1",
            args={
                "comment": comment,
                "action": "leave",
                "submit": True,
                "view_time": str(to_utimestamp(change_time)),
            },
        )

    req = make_req("user1")
    assert isinstance(process_request(req), HttpResponseRedirect)
    assert req.chrome["warnings"] == []
    assert ticket.get_change(1)["fields"]["comment"]["new"] == comment

    req = make_req("user2")
    process_request(req)
    assert len(req.chrome["warnings"]) == 1
    assert str(req.chrome["warnings"][0]) == "No permissions to add a comment."


def test_change_milestone_requires_milestone_view(env):
    """Changing ticket milestone requires MILESTONE_VIEW."""
    perm_sys = PermissionSystem()
    perm_sys.revoke_permission("anonymous", "MILESTONE_VIEW")
    perm_sys.grant_permission("user_w_mv", "MILESTONE_VIEW")
    insert_ticket(summary="the summary")

    def make_req(authname):
        return make_request(authname=authname, method="GET", path_info="/ticket/1")

    def get_milestone_field(fields):
        for field in fields:
            if field["name"] == "milestone":
                return field

    req = make_req("user")

    data = data_of(process_request(req))
    milestone_field = get_milestone_field(data["fields"])
    assert not milestone_field["editable"]
    assert milestone_field["optgroups"][0]["options"] == []
    assert milestone_field["optgroups"][1]["options"] == []

    req = make_req("user_w_mv")

    data = data_of(process_request(req))
    milestone_field = get_milestone_field(data["fields"])
    assert milestone_field["editable"]
    assert milestone_field["optgroups"][0]["options"] == []
    assert milestone_field["optgroups"][1]["options"] == [
        "milestone1",
        "milestone2",
        "milestone3",
        "milestone4",
    ]


def test_newticket_has_auto_preview(env):
    """New ticket page has autopreview."""
    req = make_request(method="GET", path_info="/newticket")

    process_request(req)

    assert _has_auto_preview(req)


def test_newticket_autopreview_disabled_when_no_workflow_actions(env):
    """Newticket autopreview disabled when no workflow actions."""
    config.remove("ticket-workflow", "create")
    config.remove("ticket-workflow", "create_and_assign")
    req = make_request(method="GET", path_info="/newticket")

    data = data_of(process_request(req))

    assert data["action_controls"] == []
    assert not _has_auto_preview(req)
    assert data["disable_submit"]


def test_ticket_autopreview_disabled_when_no_workflow_actions(env):
    """Ticket autopreview disabled when no workflow actions."""
    for option in list(config.options("ticket-workflow")):
        if not option[0].startswith("leave"):
            config.remove("ticket-workflow", option[0])
    insert_ticket(summary="the summary")
    req = make_request(method="GET", path_info="/ticket/1")

    data = data_of(process_request(req))

    assert data["action_controls"] == []
    assert not _has_auto_preview(req)
    assert data["disable_submit"]


def test_new_ticket_without_ticket_edit_cc(env):
    """User without TICKET_EDIT_CC can only add themselves to CC."""
    PermissionSystem().grant_permission("user", "TICKET_CREATE")
    req = make_request(authname="user", path_info="/newticket")

    data = data_of(process_request(req))
    cc_field = _get_field_by_name(data, "cc")

    assert cc_field["edit_label"] == "Add Cc"
    assert cc_field["cc_entry"] == "user"
    assert cc_field["cc_action"] == "add"
    assert not cc_field["cc_update"]


def test_new_ticket_with_ticket_edit_cc(env):
    """User with TICKET_EDIT_CC can edit CC field."""
    for p in ("TICKET_CREATE", "TICKET_EDIT_CC"):
        PermissionSystem().grant_permission("user", p)
    req = make_request(authname="user", path_info="/newticket")

    data = data_of(process_request(req))
    cc_field = _get_field_by_name(data, "cc")

    for k in ("cc_action", "cc_entry", "cc_update", "edit_label"):
        assert k not in cc_field


def test_existing_ticket_no_ticket_edit_cc(env):
    """User without TICKET_EDIT_CC can only add self to CC field."""
    PermissionSystem().grant_permission("user", "TICKET_VIEW")
    insert_ticket(reporter="reporter")
    req = make_request(authname="user", path_info="/ticket/1")

    data = data_of(process_request(req))
    cc_field = _get_field_by_name(data, "cc")

    assert "cc_entry" in cc_field
    assert cc_field["cc_entry"] == "user"
    assert "cc_action" in cc_field
    assert cc_field["cc_action"] == "add"


def test_existing_ticket_ticket_edit_cc(env):
    """User with TICKET_EDIT_CC can modify the CC field."""
    ps = PermissionSystem()
    for perm in ("TICKET_EDIT_CC", "TICKET_VIEW"):
        ps.grant_permission("user", perm)
    insert_ticket(reporter="reporter")
    req = make_request(authname="user", path_info="/ticket/1")

    data = data_of(process_request(req))
    cc_field = _get_field_by_name(data, "cc")

    assert "cc_entry" not in cc_field
    assert "cc_action" not in cc_field


def test_action_side_effects_applied(env, mock_ticket_operation, caplog):
    config.set("ticket", "workflow", "ConfigurableTicketWorkflow, MockTicketOperation")
    ticket = insert_ticket(reporter="reporter", summary="the summary", status="new")
    change_time = Ticket.fetch(ticket.id)["changetime"]
    view_time = str(to_utimestamp(change_time))
    req = make_request(
        method="POST",
        path_info="/ticket/1",
        args={"submit": True, "action": "mock", "id": "1", "view_time": view_time},
    )
    operation = mock_ticket_operation()

    assert operation.side_effect_count == 0
    with caplog.at_level(logging.DEBUG):
        assert isinstance(process_request(req), HttpResponseRedirect)

    assert operation.side_effect_count == 1
    assert ("DEBUG", "Side effect for MockTicketOperation") in [
        (record.levelname, record.getMessage()) for record in caplog.records
    ]


def test_old_values_in_script_data_with_time_field(env):
    when = datetime(2009, 1, 12, 13, 21, 20, 123456, utc)
    when_ts = str(to_utimestamp(when))

    config.set("ticket-custom", "due", "text")
    _reset_ticket_fields()
    for due in ("", "invalid", "001234567890123456"):
        insert_ticket(
            when=when, reporter="joe", summary="the summary", status="new", due=due
        )
    config.set("ticket-custom", "due", "time")
    _reset_ticket_fields()
    for due in ("", datetime(2010, 3, 14, 22, 30, 29, 234567, utc)):
        insert_ticket(
            when=when, reporter="joe", summary="the summary", status="new", due=due
        )

    def get_old_values(method, path_info, **kwargs):
        req = make_request(method=method, path_info=path_info, **kwargs)
        rv = process_request(req)
        assert rv.template_name == "ticket.html"
        assert not req.chrome["warnings"]
        return req.chrome["script_data"]["old_values"]

    old_values = get_old_values("GET", "/ticket/1")
    assert old_values["due"] is None
    assert old_values["time"] == "2009-01-12T13:21:20Z"
    assert old_values["changetime"] == "2009-01-12T13:21:20Z"
    old_values = get_old_values("GET", "/ticket/2")
    assert old_values["due"] is None
    old_values = get_old_values("GET", "/ticket/3")
    assert old_values["due"] == "2009-02-13T23:31:30Z"
    old_values = get_old_values("GET", "/ticket/4")
    assert old_values["due"] is None
    old_values = get_old_values("GET", "/ticket/5")
    assert old_values["due"] == "2010-03-14T22:30:29Z"

    old_values = get_old_values(
        "POST",
        "/ticket/1",
        args={
            "field_due": "now",
            "preview": "1",
            "action": "leave",
            "start_time": when_ts,
            "view_time": when_ts,
        },
    )
    assert old_values["due"] is None
    assert old_values["time"] == "2009-01-12T13:21:20Z"
    assert old_values["changetime"] == "2009-01-12T13:21:20Z"
    old_values = get_old_values(
        "POST",
        "/ticket/3",
        args={
            "field_due": "",
            "preview": "1",
            "action": "leave",
            "start_time": when_ts,
            "view_time": when_ts,
        },
    )
    assert old_values["due"] == "2009-02-13T23:31:30Z"


def test_newticket_ticket_validate_comment_not_called(env, mock_ticket_manipulator):
    req = _prepare_newticket_post_request()

    response = process_request(req)

    assert req.chrome["warnings"] == []
    assert response.url == "/ticket/1"
    tm = mock_ticket_manipulator()
    assert tm.validate_comment_called == 0
    assert tm.validate_ticket_called == 1


def _test_custom_field_with_ticketlink_query_option(ticketlink_query):
    ticket_custom = config["ticket-custom"]
    ticket_custom.set("select1", "select")
    ticket_custom.set("select1.options", "one|two")
    if ticketlink_query is not None:
        ticket_custom.set("select1.ticketlink_query", ticketlink_query)
    ticket_custom.set("checkbox1", "checkbox")
    if ticketlink_query is not None:
        ticket_custom.set("checkbox1.ticketlink_query", ticketlink_query)
    ticket_custom.set("radio1", "radio")
    ticket_custom.set("radio1.options", "1|2")
    if ticketlink_query is not None:
        ticket_custom.set("radio1.ticketlink_query", ticketlink_query)
    ticket_custom.set("text1", "text")
    ticket_custom.set("text1.format", "plain")
    if ticketlink_query is not None:
        ticket_custom.set("text1.ticketlink_query", ticketlink_query)
    ticket_custom.set("text2", "text")
    ticket_custom.set("text2.format", "wiki")
    if ticketlink_query is not None:
        ticket_custom.set("text2.ticketlink_query", ticketlink_query)
    ticket_custom.set("text3", "text")
    ticket_custom.set("text3.format", "reference")
    if ticketlink_query is not None:
        ticket_custom.set("text3.ticketlink_query", ticketlink_query)
    ticket_custom.set("text4", "text")
    ticket_custom.set("text4.format", "list")
    if ticketlink_query is not None:
        ticket_custom.set("text4.ticketlink_query", ticketlink_query)
    ticket_custom.set("textarea1", "textarea")
    if ticketlink_query is not None:
        ticket_custom.set("textarea1.ticketlink_query", ticketlink_query)
    ticket_custom.set("time1", "time")
    if ticketlink_query is not None:
        ticket_custom.set("time1.ticketlink_query", ticketlink_query)

    insert_ticket(
        reporter="reporter",
        summary="the summary",
        status="new",
        select1="two",
        checkbox1="1",
        radio1="2",
        text1="word1",
        text2="WordTwo",
        text3="word2",
        text4="word3 word4",
        textarea1="word5\nword6",
        time1=datetime(2010, 3, 14, 22, 30, 29, 234567, utc),
    )
    req = make_request(method="GET", path_info="/ticket/1")

    data = data_of(process_request(req))

    base = '<a href="/query'
    if ticketlink_query is not None:
        query = ticketlink_query.lstrip("?")
    else:
        query = "status=!closed"
    amp = "&amp;" if query else ""
    field = _get_field_by_name(data, "select1")
    assert str(field["rendered"]) == f'{base}?select1=two{amp}{query}">two</a>'
    field = _get_field_by_name(data, "checkbox1")
    assert str(field["rendered"]) == f'{base}?checkbox1=1{amp}{query}">yes</a>'
    field = _get_field_by_name(data, "radio1")
    assert str(field["rendered"]) == f'{base}?radio1=2{amp}{query}">2</a>'
    field = _get_field_by_name(data, "text1")
    assert "rendered" not in field
    field = _get_field_by_name(data, "text2")
    assert "rendered" not in field
    field = _get_field_by_name(data, "text3")
    assert str(field["rendered"]) == f'{base}?{query}{amp}text3=word2">word2</a>'
    field = _get_field_by_name(data, "text4")
    assert str(field["rendered"]) == (
        f'{base}?{query}{amp}text4=~word3">word3</a> '
        f'{base}?{query}{amp}text4=~word4">word4</a>'
    )
    field = _get_field_by_name(data, "textarea1")
    assert "rendered" not in field
    field = _get_field_by_name(data, "time1")
    assert "rendered" not in field


@pytest.mark.xfail(strict=True, reason=QUERY_MODULE)
def test_custom_field_custom_ticketlink_query_option(env):
    """Custom fields with default ticketlink_query."""
    ticketlink_query = "status=accepted"
    _test_custom_field_with_ticketlink_query_option(ticketlink_query)


@pytest.mark.xfail(strict=True, reason=QUERY_MODULE)
def test_custom_field_custom_ticketlink_query_option_none(env):
    """Custom fields with custom ticketlink_query."""
    _test_custom_field_with_ticketlink_query_option(None)


@pytest.mark.xfail(strict=True, reason=QUERY_MODULE)
def test_custom_field_custom_ticketlink_query_option_empty(env):
    """Custom fields with custom ticketlink_query."""
    _test_custom_field_with_ticketlink_query_option("")


# -- CustomFieldMaxSizeTestCase


def _setup_env_and_req(max_size, field_value):
    config.set("ticket-custom", "text1", "text")
    config.set("ticket-custom", "text1.max_size", max_size)
    ticket = insert_ticket(text1="init")
    change_time = Ticket.fetch(ticket.id)["changetime"]
    view_time = str(to_utimestamp(change_time))
    req = make_request(
        method="POST",
        path_info=f"/ticket/{ticket.id}",
        args={
            "submit": "Submit changes",
            "field_text1": field_value,
            "action": "leave",
            "view_time": view_time,
            "start_time": view_time,
        },
    )
    return req


def test_ticket_custom_field_greater_than_max_size(default_data):
    """Validation fails for a ticket custom field with content length
    greater than max_size.
    """
    max_size = 5
    field_value = "a" * (max_size + 1)
    req = _setup_env_and_req(max_size, field_value)

    process_request(req)

    assert req.args["preview"]
    assert len(req.chrome["warnings"]) == 1
    assert (
        "The ticket field <strong>Text1</strong> is invalid: "
        "Must be less than or equal to 5 characters"
    ) in str(req.chrome["warnings"][0])


def test_ticket_custom_field_less_than_max_size(default_data):
    """Validation succeeds for a ticket custom field with content length
    less than or equal to max_size.
    """
    max_size = 5
    field_value = "a" * max_size
    req = _setup_env_and_req(max_size, field_value)

    assert isinstance(process_request(req), HttpResponseRedirect)

    assert len(req.chrome["warnings"]) == 0
    assert Ticket.fetch(1)["text1"] == field_value


def test_ticket_custom_field_max_size_is_zero(default_data):
    """Validation is skipped when max_size attribute is <= 0."""
    max_size = 0
    field_value = "a" * 100
    req = _setup_env_and_req(max_size, field_value)

    assert isinstance(process_request(req), HttpResponseRedirect)

    assert len(req.chrome["warnings"]) == 0
    assert Ticket.fetch(1)["text1"] == field_value


# -- DefaultTicketPolicyTestCase


@pytest.fixture
def policy_env(db):
    config.set(
        "trac", "permission_policies", "DefaultTicketPolicy,DefaultPermissionPolicy"
    )


@pytest.fixture
def extra_permission():
    """Define ``TICKET_CHG_MILESTONE``, as Trac's tests do with
    ``[extra-permissions] _perms`` and ``ExtraPermissionsProvider``
    (``tracopt.perm.config_perm_provider``, chunk 13), whose stand-in this
    is."""

    class ExtraPermissionsProvider(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return ["TICKET_CHG_MILESTONE"]

    registry.enable_component(ExtraPermissionsProvider)


def _insert_policy_ticket(reporter):
    return insert_ticket(
        reporter=reporter, summary="The summary", description="The text."
    )


def test_reporter_can_edit_own_ticket_description(policy_env):
    """Authenticated user can modify description of ticket they
    reported. The authenticated user must have TICKET_CHGPROP or
    TICKET_APPEND.
    """
    policy = DefaultTicketPolicy()
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("somebody1", "TICKET_CHGPROP")
    perm_sys.grant_permission("somebody2", "TICKET_APPEND")
    ticket1 = _insert_policy_ticket("somebody1")
    ticket2 = _insert_policy_ticket("somebody2")
    ticket3 = _insert_policy_ticket("somebody3")
    action = "TICKET_EDIT_DESCRIPTION"

    perm_cache = PermissionCache("somebody1", ticket1.resource)
    assert action in perm_cache
    assert policy.check_permission(
        action, perm_cache.username, ticket1.resource, perm_cache
    )

    perm_cache = PermissionCache("somebody2", ticket2.resource)
    assert action in perm_cache
    assert policy.check_permission(
        action, perm_cache.username, ticket2.resource, perm_cache
    )

    perm_cache = PermissionCache("somebody3", ticket3.resource)
    assert action not in perm_cache
    assert (
        policy.check_permission(
            action, perm_cache.username, ticket3.resource, perm_cache
        )
        is None
    )


def test_reporter_cannot_edit_other_ticket_description(policy_env):
    """Authenticated user cannot modify description of ticket they
    didn't report.
    """
    policy = DefaultTicketPolicy()
    ticket = _insert_policy_ticket("somebodyelse")
    perm_cache = PermissionCache("somebody", ticket.resource)
    action = "TICKET_EDIT_DESCRIPTION"

    assert action not in perm_cache
    assert (
        policy.check_permission(
            action, perm_cache.username, ticket.resource, perm_cache
        )
        is None
    )


def test_anonymous_cannot_edit_ticket_description(policy_env):
    """Anonymous user cannot modify description of ticket they
    reported.
    """
    policy = DefaultTicketPolicy()
    ticket = _insert_policy_ticket("anonymous")
    perm_cache = PermissionCache("anonymous")
    action = "TICKET_EDIT_DESCRIPTION"

    assert "TICKET_EDIT_DESCRIPTION" not in perm_cache(ticket.resource)
    assert (
        policy.check_permission(
            action, perm_cache.username, ticket.resource, perm_cache
        )
        is None
    )


def _test_edit_ticket_comment(commenter, editor):
    ticket = _insert_policy_ticket(commenter)
    ticket.save_changes(commenter, comment="The comment")
    comment_resource = Resource("comment", 1, parent=ticket.resource)
    perm_cache = PermissionCache(editor, comment_resource)
    return perm_cache, comment_resource


def test_user_can_edit_own_ticket_comment(policy_env):
    """Authenticated user can modify their own ticket comment."""
    PermissionSystem().grant_permission("somebody", "TICKET_APPEND")
    perm_cache, resource = _test_edit_ticket_comment("somebody", "somebody")
    action = "TICKET_EDIT_COMMENT"

    assert action in perm_cache
    assert DefaultTicketPolicy().check_permission(
        action, perm_cache.username, resource, perm_cache
    )


def test_user_must_have_ticket_append_to_edit(policy_env):
    """Authenticated user must have TICKET_APPEND to edit own ticket
    comment.
    """
    perm_cache, resource = _test_edit_ticket_comment("somebody", "somebody")
    action = "TICKET_EDIT_COMMENT"

    assert action not in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


def test_user_cannot_edit_other_ticket_comment(policy_env):
    """Authenticated user cannot modify the ticket comment of another
    user.
    """
    PermissionSystem().grant_permission("somebody", "TICKET_APPEND")
    perm_cache, resource = _test_edit_ticket_comment("someother", "somebody")
    action = "TICKET_EDIT_COMMENT"

    assert action not in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


def test_anonymous_cannot_edit_ticket_comment(policy_env):
    """Anonymous user cannot modify a ticket comment."""
    PermissionSystem().grant_permission("anonymous", "TICKET_APPEND")
    perm_cache, resource = _test_edit_ticket_comment("anonymous", "anonymous")
    action = "TICKET_EDIT_COMMENT"

    assert action not in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


def _test_change_milestone(editor):
    milestone = Milestone()
    milestone.name = "milestone1"
    milestone.insert()
    perm_cache = PermissionCache(editor, milestone.resource)
    return perm_cache, milestone.resource


def test_user_with_milestone_view_can_change_milestone(policy_env):
    """User with MILESTONE_VIEW can change the ticket milestone."""
    action = "TICKET_CHG_MILESTONE"
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("user_w_mv", "MILESTONE_VIEW")
    perm_cache, resource = _test_change_milestone("user_w_mv")

    assert action not in perm_sys.actions
    assert action in perm_cache
    assert DefaultTicketPolicy().check_permission(
        action, perm_cache.username, resource, perm_cache
    )


def test_user_without_milestone_view_cannot_change_milestone(policy_env):
    """User without MILESTONE_VIEW cannot change the ticket milestone."""
    action = "TICKET_CHG_MILESTONE"
    perm_sys = PermissionSystem()
    perm_cache, resource = _test_change_milestone("user_w_mv")

    assert action not in perm_sys.actions
    assert action not in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


def test_user_with_ticket_chg_milestone_can_change_milestone(
    policy_env, extra_permission
):
    """User with TICKET_CHG_MILESTONE can change the ticket milestone."""
    action = "TICKET_CHG_MILESTONE"
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("user1", action)
    perm_cache, resource = _test_change_milestone("user1")

    assert action in perm_sys.actions
    assert action in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


def test_user_without_ticket_chg_milestone_can_change_milestone(
    policy_env, extra_permission
):
    """User without MILESTONE_VIEW cannot change the ticket milestone."""
    action = "TICKET_CHG_MILESTONE"
    perm_sys = PermissionSystem()
    perm_cache, resource = _test_change_milestone("user1")

    assert action in perm_sys.get_actions()
    assert action not in perm_cache
    assert (
        DefaultTicketPolicy().check_permission(
            action, perm_cache.username, resource, perm_cache
        )
        is None
    )


# -- The query links, with a stand-in for the query module
#
# The expected failures above fail only for want of the query module
# (chunk 7): with the ticket pages told that it is there, they pass.


def test_reporter_and_owner_links_with_query_module(env, insert_users, monkeypatch):
    query_module(monkeypatch)
    test_reporter_and_owner_full_name_is_displayed(env, insert_users)


def test_version_release_date_with_query_module(env, monkeypatch):
    query_module(monkeypatch)
    test_version_release_date_displayed(env)


@pytest.mark.parametrize("ticketlink_query", ["status=accepted", None, ""])
def test_custom_field_ticketlink_query_with_query_module(
    env, monkeypatch, ticketlink_query
):
    query_module(monkeypatch)
    _test_custom_field_with_ticketlink_query_option(ticketlink_query)


# -- What Trac only checks with its functional tests, or not at all


def test_default_permission_policies_include_the_ticket_policy(db):
    names = [type(p).__name__ for p in PermissionSystem().policies]
    assert names == [
        "DefaultWikiPolicy",
        "DefaultTicketPolicy",
        "DefaultPermissionPolicy",
        "LegacyAttachmentPolicy",
    ]


def test_navigation_items(env):
    req = make_request(authname="anonymous")
    nav = Chrome().get_navigation_items(req, None)
    assert "newticket" not in [item["name"] for item in nav.get("mainnav", [])]

    req = make_request(authname="joe", path_info="/ticket/1")
    nav = Chrome().get_navigation_items(req, TicketModule())
    item = next(i for i in nav["mainnav"] if i["name"] == "newticket")
    assert str(item["label"]) == '<a href="/newticket">New Ticket</a>'
    assert TicketModule().get_active_navigation_item(req) == "tickets"


def test_newticket_with_id_is_an_error(env):
    req = make_request(path_info="/newticket", args={"id": "1"})
    with pytest.raises(
        TracError, match=re.escape("id can't be set for a new ticket request.")
    ):
        process_request(req)


def test_invalid_replyto_is_an_error(env):
    from tracjo.core.exceptions import TracValueError

    insert_ticket()
    req = make_request(
        method="POST",
        path_info="/ticket/1",
        args={"preview": "1", "action": "leave", "replyto": "x"},
    )
    with pytest.raises(TracValueError, match="Invalid comment threading identifier"):
        process_request(req)


def _post_change(ticket, headers=None, **args):
    view_time = str(to_utimestamp(ticket["changetime"]))
    args = {"action": "leave", "view_time": view_time, "start_time": view_time, **args}
    return make_request(
        method="POST", path_info=f"/ticket/{ticket.id}", args=args, headers=headers
    )


def test_mid_air_collision(env):
    ticket = insert_ticket(summary="the summary")
    req = _post_change(ticket, comment="first", submit="1")
    old = Ticket.fetch(ticket.id)
    assert isinstance(process_request(req), HttpResponseRedirect)

    # Somebody else saved a change in the meantime.
    req = _post_change(old, comment="second", submit="1")
    data = data_of(process_request(req))
    assert [str(w) for w in req.chrome["warnings"]] == [
        "Your changes have not been saved because this ticket has been "
        "modified since you started editing."
    ]
    assert len(Ticket.fetch(ticket.id).get_changelog()) == 1
    assert data["conflicts"] == set()

    req = _post_change(old, comment="second", preview="1")
    process_request(req)
    assert [str(w) for w in req.chrome["warnings"]] == [
        "This ticket has been modified since you started editing."
    ]


def test_preview_of_a_change(env):
    ticket = insert_ticket(summary="the summary", keywords="a")
    req = _post_change(ticket, comment="the comment", preview="1", field_keywords="b")
    response = process_request(req)
    data = data_of(response)
    assert response.template_name == "ticket.html"
    assert req.chrome["warnings"] == []
    preview = data["change_preview"]
    assert preview["comment"] == "the comment"
    assert str(preview["fields"]["keywords"]["rendered"]) == "b added; a removed"
    assert Ticket.fetch(ticket.id)["keywords"] == "a"
    content = response.render().content.decode("utf-8")
    assert '<div id="ticketchange" class="ticketdraft">' in content
    assert 'name="revert_keywords"' in content


def test_automatic_previews(env):
    """The requests of the automatic preview get fragments of page, and
    leave no messages behind for the next page."""
    from django.contrib import messages

    headers = {"X-Requested-With": "XMLHttpRequest"}
    req = make_request(
        method="POST",
        path_info="/newticket",
        args={"preview": "1", "field_summary": ""},
        headers=headers,
    )
    response = process_request(req)
    assert response.template_name == "ticket_box.html"
    content = response.render().content.decode("utf-8")
    assert content.lstrip().startswith('<div id="ticket">')
    assert "Tickets must contain a summary." in content
    # The warnings are marked as shown: the response stores none of them.
    assert messages.get_messages(req).used

    ticket = insert_ticket(summary="the summary")
    req = _post_change(ticket, comment="a //comment//", preview="1", headers=headers)
    response = process_request(req)
    assert response.template_name == "ticket_preview.html"
    content = response.render().content.decode("utf-8")
    assert '<div id="preview">' in content
    assert "<em>comment</em>" in content

    req = make_request(
        method="POST",
        path_info=f"/ticket/{ticket.id}",
        args={"preview_comment": "1", "edited_comment": "**bold**"},
        headers=headers,
    )
    response = process_request(req)
    assert "<strong>bold</strong>" in response.content.decode("utf-8")


def test_navigation_in_query_results(env):
    """The links to the other tickets of the query the ticket was found in
    (written by the query module in the session), or to the other tickets.
    """
    for _ in range(5):
        insert_ticket()

    req = make_request(path_info="/ticket/3")
    process_request(req)
    links = {
        rel: [link["href"] for link in links]
        for rel, links in req.chrome["links"].items()
    }
    assert links["first"] == ["/ticket/1"]
    assert links["prev"] == ["/ticket/2"]
    assert links["next"] == ["/ticket/4"]
    assert links["last"] == ["/ticket/5"]
    assert "up" not in links

    req = make_request(path_info="/ticket/3")
    req.prefs["query_tickets"] = "5 3 1"
    req.prefs["query_href"] = "/query?status=new"
    process_request(req)
    links = {
        rel: [link["href"] for link in links]
        for rel, links in req.chrome["links"].items()
    }
    assert links["first"] == ["/ticket/5"]
    assert links["prev"] == ["/ticket/5"]
    assert links["next"] == ["/ticket/1"]
    assert links["last"] == ["/ticket/1"]
    assert links["up"] == ["/query?status=new"]
    ctxtnav = [str(item) for item in req.chrome["ctxtnav"]]
    assert '<a href="/query?status=new">Back to Query</a>' in ctxtnav


def test_description_history_and_diff(env):
    ticket = insert_ticket(summary="the summary", description="one")
    ticket["description"] = "two"
    ticket.save_changes("joe", "changed")
    ticket = Ticket.fetch(ticket.id)
    ticket.save_changes("joe", "just a comment")

    req = make_request(path_info="/ticket/1", args={"action": "history"})
    response = process_request(req)
    assert response.template_name == "history_view.html"
    history = response.context_data["history"]
    assert [item["version"] for item in history] == [1, 0]

    req = make_request(path_info="/ticket/1", args={"action": "diff", "version": "1"})
    response = process_request(req)
    assert response.template_name == "diff_view.html"
    data = response.context_data
    assert (data["old_version"], data["new_version"]) == (0, 1)
    content = response.render().content.decode("utf-8")
    assert "Changes between" in content


def test_create_ticket_and_attach_files(env):
    req = make_request(
        method="POST",
        path_info="/newticket",
        authname="joe",
        args={"field_summary": "S", "submit": "1", "attachment": "on"},
    )
    response = process_request(req)
    assert response.url == "/attachment/ticket/1?action=new"
    assert [str(n) for n in req.chrome["notices"]] == [
        'The ticket <a href="/ticket/1">#1</a> has been created. You can now '
        "attach the desired files."
    ]


def test_create_ticket_without_permission_to_view_it(env):
    ps = PermissionSystem()
    ps.revoke_permission("anonymous", "TICKET_VIEW")
    ps.grant_permission("anonymous", "TICKET_CREATE")
    req = make_request(
        method="POST",
        path_info="/newticket",
        authname="anonymous",
        args={"field_summary": "S", "submit": "1"},
    )
    response = process_request(req)
    assert response.url == "/newticket"
    assert "but you don't have permission to view it" in str(req.chrome["notices"][0])


def test_notification_hook(env, monkeypatch):
    """Creating and changing a ticket calls `TicketModule._notify`, which
    chunk 10 fills in; a failure is reported and the change is kept."""
    calls = []

    def notify(self, category, ticket, time, author, comment=None):
        calls.append((category, ticket.id, time, author, comment))

    monkeypatch.setattr(TicketModule, "_notify", notify)
    req = make_request(
        method="POST",
        path_info="/newticket",
        authname="joe",
        args={"field_summary": "S", "field_reporter": "jim", "submit": "1"},
    )
    process_request(req)
    ticket = Ticket.fetch(1)
    assert calls == [("created", 1, ticket["time"], "joe", None)]

    calls.clear()
    req = _post_change(ticket, comment="hello", submit="1")
    process_request(req)
    ticket = Ticket.fetch(1)
    assert calls == [("changed", 1, ticket["changetime"], "anonymous", "hello")]

    def failing_notify(self, *args, **kwargs):
        raise TracError("No SMTP server")

    monkeypatch.setattr(TicketModule, "_notify", failing_notify)
    req = _post_change(ticket, comment="again", submit="1")
    response = process_request(req)
    assert response.url == "/ticket/1"  # no fragment
    assert str(req.chrome["warnings"][0]) == (
        'The <a href="#comment:2">change</a> has been saved, but an error '
        "occurred while sending notifications: No SMTP server"
    )
    assert len(Ticket.fetch(1).get_changelog()) == 2


def test_attachments_in_the_change_history(env, settings):
    from tracjo.attachments.models import Attachment

    ticket = insert_ticket(summary="the summary")
    attachment = Attachment(parent_realm="ticket", parent_id=str(ticket.id))
    attachment.description = "My file"
    attachment.author = "joe"
    attachment.insert("file.txt", io.BytesIO(b"data"), 4)

    req = make_request(path_info="/ticket/1")
    data = data_of(process_request(req))
    change = data["changes"][0]
    assert not change["permanent"]
    assert change["fields"]["attachment"]["new"] == "file.txt"
    assert change["comment"] == "My file"

    # Without ATTACHMENT_VIEW, the change is left out: without
    # LegacyAttachmentPolicy, TICKET_VIEW does not give it.
    config.set("trac", "permission_policies", "DefaultPermissionPolicy")
    PermissionSystem().grant_permission("viewer", "TICKET_VIEW")
    req = make_request(authname="viewer", path_info="/ticket/1")
    data = data_of(process_request(req))
    assert data["changes"] == []


def test_cc_update_without_ticket_edit_cc(env):
    """A user without TICKET_EDIT_CC adds themselves to the Cc list, or
    removes themselves from it, with the cc_update checkbox."""
    ticket = insert_ticket(summary="the summary", cc="someone")
    req = make_request(authname="joe", method="POST", path_info="/ticket/1")
    view_time = str(to_utimestamp(ticket["changetime"]))
    args = {"action": "leave", "view_time": view_time, "submit": "1", "cc_update": "1"}
    req = make_request(authname="joe", method="POST", path_info="/ticket/1", args=args)
    assert isinstance(process_request(req), HttpResponseRedirect)
    ticket = Ticket.fetch(1)
    assert ticket["cc"] == "someone, joe"

    args["view_time"] = str(to_utimestamp(ticket["changetime"]))
    req = make_request(authname="joe", method="POST", path_info="/ticket/1", args=args)
    assert isinstance(process_request(req), HttpResponseRedirect)
    assert Ticket.fetch(1)["cc"] == "someone"


def test_comment_edit_requires_permission(env):
    from tracjo.perm.api import PermissionDenied

    ticket = insert_ticket(summary="the summary")
    ticket.save_changes("jane", "her comment")
    req = make_request(
        method="POST",
        authname="joe",
        path_info="/ticket/1",
        args={"edit_comment": "1", "cnum_edit": "1", "edited_comment": "mine"},
    )
    with pytest.raises(PermissionDenied):
        process_request(req)

    req = make_request(
        method="POST",
        authname="jane",
        path_info="/ticket/1",
        args={"edit_comment": "1", "cnum_edit": "1", "edited_comment": "edited"},
    )
    response = process_request(req)
    assert response.url == "/ticket/1#comment:1"
    assert Ticket.fetch(1).get_change(1)["fields"]["comment"]["new"] == "edited"


def test_time_field_displayed_without_seconds_is_not_changed(env):
    """A time custom field holding seconds is displayed without them:
    sending the form back as it is does not change it (PORTING.md)."""
    config.set("ticket-custom", "due", "time")
    value = datetime(2016, 1, 2, 12, 34, 56, tzinfo=utc)
    ticket = insert_ticket(summary="the summary", due=value)
    req = make_request(path_info="/ticket/1")
    data = data_of(process_request(req))
    edit = _get_field_by_name(data, "due")["edit"]
    assert edit == user_time(req, format_datetime, value)

    req = _post_change(ticket, submit="1", field_due=edit, comment="x")
    assert isinstance(process_request(req), HttpResponseRedirect)
    ticket = Ticket.fetch(1)
    assert ticket["due"] == value
    assert [c[2] for c in ticket.get_changelog()] == ["comment"]


# -- the timeline and the search


def _timeline(req, filters, start=None, stop=None):
    start = start or datetime(2000, 1, 1, tzinfo=UTC)
    stop = stop or datetime_now(utc) + timedelta(days=1)
    return list(TicketModule().get_timeline_events(req, start, stop, filters))


def test_timeline_events(env):
    from tracjo.web.chrome import web_context

    t1 = datetime(2010, 1, 1, tzinfo=utc)
    ticket = insert_ticket(summary="the summary", description="desc", when=t1)
    t2 = datetime(2010, 1, 2, tzinfo=utc)
    ticket["keywords"] = "kw"
    ticket.save_changes("joe", "a comment", t2)
    t3 = datetime(2010, 1, 3, tzinfo=utc)
    ticket["status"] = "closed"
    ticket["resolution"] = "fixed"
    ticket.save_changes("jim", None, t3)

    req = make_request()
    filters = TicketModule().get_timeline_filters(req)
    assert [f[0] for f in filters] == ["ticket", "ticket_details"]

    events = _timeline(req, ["ticket"])
    assert sorted((e[0], e[1], e[2]) for e in events) == [
        ("closedticket", t3, "jim"),
        ("newticket", t1, None),  # the ticket has no reporter
    ]
    events = _timeline(req, ["ticket", "ticket_details"])
    kinds = sorted(e[0] for e in events)
    assert kinds == ["closedticket", "editedticket", "newticket"]

    context = web_context(req)
    edited = next(e for e in events if e[0] == "editedticket")
    module = TicketModule()
    assert module.render_timeline_event(context, "url", edited) == (
        "/ticket/1#comment:1"
    )
    assert str(module.render_timeline_event(context, "title", edited)) == (
        # The status of the event is in the title, as in Trac.
        'Ticket <em title="defect: the summary (edit)">#1</em> (the summary) updated'
    )
    description = str(module.render_timeline_event(context, "description", edited))
    assert description.startswith("<i>Keywords</i> changed<br />")
    assert "a comment" in description


def test_timeline_batch_modify_event(env):
    t = datetime(2010, 1, 2, tzinfo=utc)
    for _ in range(2):
        ticket = insert_ticket(summary="s", when=datetime(2010, 1, 1, tzinfo=utc))
        ticket["keywords"] = "kw"
        ticket.save_changes("joe", "batch", t)

    req = make_request()
    events = [e for e in _timeline(req, ["ticket_details"]) if e[1] == t]
    assert [e[0] for e in events] == ["batchmodify"]
    from tracjo.web.chrome import web_context

    context = web_context(req)
    module = TicketModule()
    assert module.render_timeline_event(context, "url", events[0]) == "/query?id=1%2C2"
    assert "batch updated" in str(
        module.render_timeline_event(context, "title", events[0])
    )


def test_search_results(env):
    config.set("ticket-custom", "extra", "text")
    insert_ticket(summary="needle in the summary")
    t2 = insert_ticket(summary="other")
    t2.save_changes("joe", "a needle in a comment")
    insert_ticket(summary="third", extra="needle in a custom field")
    insert_ticket(summary="nothing")

    req = make_request()
    assert list(TicketModule().get_search_filters(req)) == [("ticket", "Tickets")]
    results = list(TicketModule().get_search_results(req, ["needle"], ["ticket"]))
    assert sorted(r[0] for r in results) == ["/ticket/1", "/ticket/2", "/ticket/3"]
    first = next(r for r in results if r[0] == "/ticket/1")
    assert str(first[1]) == (
        '<span class="new">#1</span>: defect: needle in the summary (new)'
    )

    results = list(TicketModule().get_search_results(req, ["4"], ["ticket"]))
    assert [r[0] for r in results] == ["/ticket/4"]
    assert list(TicketModule().get_search_results(req, ["needle"], ["wiki"])) == []


def test_exports_leave_no_warnings(env):
    """An export shows no warnings and leaves none behind for the next
    page, as Trac forgets the warnings of a request when it ends."""
    from django.contrib import messages

    for name, _value in list(config.options("ticket-workflow")):
        config.remove("ticket-workflow", name)
    insert_ticket(summary="the summary")
    req = make_request(path_info="/ticket/1", args={"format": "csv"})
    response = process_request(req)
    assert response["Content-Type"] == "text/csv;charset=utf-8"
    assert response["Content-Disposition"] == "attachment; filename=t1.csv"
    assert [str(w) for w in req.chrome["warnings"]] == [
        "There are no workflow actions defined for this ticket's status."
    ]
    assert messages.get_messages(req).used
