"""Tests of the notification preferences (ported from
``trac/notification/tests/prefs.py``).

The panel returns a redirect where Trac's raises ``RequestDone``. Trac's
``test_change_format`` sends ``format-email`` with the value `None`, which
a Django request cannot hold: the empty value used here is what the panel
gets from it in Trac.
"""

import pytest
from django.db import connection, transaction
from django.http import HttpResponseRedirect

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.notification.api import INotificationFormatter
from tracjo.notification.models import Subscription
from tracjo.notification.prefs import SubscriberListMacro
from tracjo.prefs.web_ui import PreferencesModule
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def _add_subscription(**kwargs):
    props = {
        "sid": None,
        "authenticated": 1,
        "distributor": "email",
        "format": "text/plain",
        "adverb": "always",
        "class": "TicketOwnerSubscriber",
    }
    props.update(
        (k.rstrip("_"), (v or None) if isinstance(v, str) else v)
        for k, v in kwargs.items()
    )
    assert props["sid"] is not None
    return Subscription.add(props)


def _add_subscriptions(rows):
    with transaction.atomic():
        return [_add_subscription(**row) for row in rows]


def _get_rules(sid, authenticated=1):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT distributor, format, priority, adverb, class
            FROM notify_subscription
            WHERE sid=%s AND authenticated=1
            ORDER BY distributor, priority
            """,
            (sid,),
        )
        return cursor.fetchall()


def _request(**kwargs):
    kwargs.setdefault("method", "POST")
    kwargs.setdefault("path_info", "/prefs/notification")
    return MockRequest(**kwargs)


def _process(req):
    response = PreferencesModule().process_request(req, "notification")
    assert isinstance(response, HttpResponseRedirect)
    assert response.url == "/prefs/notification"
    return response


@pytest.fixture
def rules(db):
    """The subscriptions of ``NotificationPreferencesTestCase.setUp``."""
    ids = _add_subscriptions(
        [
            {"sid": "foo", "class_": "TicketOwnerSubscriber"},
            {"sid": "foo", "class_": "CarbonCopySubscriber"},
            {"sid": "foo", "class_": "TicketReporterSubscriber"},
            {"sid": "bar", "class_": "CarbonCopySubscriber"},
        ]
    )
    return {
        "foo_rule0": ids[0],
        "foo_rule1": ids[1],
        "foo_rule2": ids[2],
        "bar_rule0": ids[3],
    }


@pytest.fixture
def html_formatter():
    """A formatter of e-mail in ``text/html``. Trac's ``test_change_format``
    relies on the ``TestFormatter`` of Trac's mail tests, a component of
    ``trac.*`` which is enabled when the whole test suite runs."""

    class HtmlFormatter(Component, INotificationFormatter):
        def get_supported_styles(self, transport):
            if transport == "email":
                yield "text/plain", "test"
                yield "text/html", "test"

        def format(self, transport, style, event):
            return None

    registry.enable_component(HtmlFormatter)


# -- NotificationPreferencesTestCase


def test_add_rule(rules):
    args = {
        "action": "add-rule_email",
        "new-adverb-email": "never",
        "format-email": "",
        "new-rule-email": "TicketOwnerSubscriber",
    }
    req = _request(authname="baz", args=args)
    _process(req)
    assert _get_rules("baz") == [("email", None, 1, "never", "TicketOwnerSubscriber")]

    args = {
        "action": "add-rule_email",
        "new-adverb-email": "always",
        "format-email": "text/plain",
        "new-rule-email": "CarbonCopySubscriber",
    }
    req = _request(authname="baz", args=args)
    _process(req)
    assert _get_rules("baz") == [
        ("email", None, 1, "never", "TicketOwnerSubscriber"),
        ("email", "text/plain", 2, "always", "CarbonCopySubscriber"),
    ]


def test_delete_rule(rules):
    req = _request(
        authname="foo", args={"action": "delete-rule_{}".format(rules["foo_rule1"])}
    )
    _process(req)
    assert _get_rules("foo") == [
        ("email", "text/plain", 1, "always", "TicketOwnerSubscriber"),
        ("email", "text/plain", 2, "always", "TicketReporterSubscriber"),
    ]

    # try to delete non-existent rule
    old_rules = _get_rules("foo")
    req = _request(
        authname="foo", args={"action": "delete-rule_{}".format(rules["foo_rule1"])}
    )
    _process(req)
    assert _get_rules("foo") == old_rules

    # try to delete non-owned rules
    old_rules = _get_rules("bar")
    req = _request(
        authname="foo", args={"action": "delete-rule_{}".format(rules["bar_rule0"])}
    )
    _process(req)
    assert _get_rules("bar") == old_rules


def test_move_rule(rules):
    foo_rule1 = rules["foo_rule1"]
    # move to last
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-3"})
    _process(req)
    assert _get_rules("foo") == [
        ("email", "text/plain", 1, "always", "TicketOwnerSubscriber"),
        ("email", "text/plain", 2, "always", "TicketReporterSubscriber"),
        ("email", "text/plain", 3, "always", "CarbonCopySubscriber"),
    ]
    assert _get_rules("bar") == [
        ("email", "text/plain", 1, "always", "CarbonCopySubscriber")
    ]

    # move to first
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-1"})
    _process(req)
    assert _get_rules("foo") == [
        ("email", "text/plain", 1, "always", "CarbonCopySubscriber"),
        ("email", "text/plain", 2, "always", "TicketOwnerSubscriber"),
        ("email", "text/plain", 3, "always", "TicketReporterSubscriber"),
    ]

    # move to same position
    old_rules = _get_rules("foo")
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-1"})
    _process(req)
    assert _get_rules("foo") == old_rules

    # try to move to out of range
    old_rules = _get_rules("foo")
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-42"})
    _process(req)
    assert _get_rules("foo") == old_rules

    # try to move non-owned rules
    old_rules = _get_rules("foo")
    req = _request(authname="bar", args={"action": f"move-rule_{foo_rule1}-3"})
    _process(req)
    assert _get_rules("foo") == old_rules

    old_rules = _get_rules("foo")

    # try to move non-existent rule
    req = _request(authname="foo", args={"action": "move-rule_42-1"})
    _process(req)
    assert _get_rules("foo") == old_rules

    # invalid id
    req = _request(authname="foo", args={"action": "move-rule_0-1"})
    _process(req)
    assert _get_rules("foo") == old_rules
    req = _request(authname="foo", args={"action": "move-rule_a-1"})
    _process(req)
    assert _get_rules("foo") == old_rules

    # invalid priority
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-0"})
    _process(req)
    assert _get_rules("foo") == old_rules
    req = _request(authname="foo", args={"action": f"move-rule_{foo_rule1}-a"})
    _process(req)
    assert _get_rules("foo") == old_rules


def test_change_format(rules, html_formatter):
    # set text/html
    old_rules = _get_rules("foo")
    arg_list = [
        ("action", "replace_all"),
        ("format-email", "text/html"),
        *(("adverb-email", r[3]) for r in old_rules),
        *(("class-email", r[4]) for r in old_rules),
    ]
    req = _request(authname="foo", arg_list=arg_list)
    assert "notification.format.email" not in req.prefs
    _process(req)
    assert _get_rules("foo") == [
        ("email", "text/html", 1, "always", "TicketOwnerSubscriber"),
        ("email", "text/html", 2, "always", "CarbonCopySubscriber"),
        ("email", "text/html", 3, "always", "TicketReporterSubscriber"),
    ]
    assert _get_rules("bar") == [
        ("email", "text/plain", 1, "always", "CarbonCopySubscriber")
    ]
    assert req.prefs["notification.format.email"] == "text/html"
    req.prefs.save()

    # set default format
    arg_list[1] = ("format-email", "")
    req = _request(authname="foo", arg_list=arg_list)
    _process(req)
    assert _get_rules("foo") == [
        ("email", None, 1, "always", "TicketOwnerSubscriber"),
        ("email", None, 2, "always", "CarbonCopySubscriber"),
        ("email", None, 3, "always", "TicketReporterSubscriber"),
    ]
    assert "notification.format.email" not in req.prefs


def test_replace(rules):
    arg_list = [
        ("action", "replace_all"),
        ("format-email", "text/plain"),
        ("adverb-email", "always"),
        ("adverb-email", "never"),
        ("adverb-email", "always"),
        ("adverb-email", "always"),
        ("class-email", "TicketOwnerSubscriber"),
        ("class-email", "CarbonCopySubscriber"),
        ("class-email", "TicketReporterSubscriber"),
        ("class-email", "TicketUpdaterSubscriber"),
    ]
    req = _request(authname="foo", arg_list=arg_list)
    _process(req)
    assert _get_rules("foo") == [
        ("email", "text/plain", 1, "always", "TicketOwnerSubscriber"),
        ("email", "text/plain", 2, "never", "CarbonCopySubscriber"),
        ("email", "text/plain", 3, "always", "TicketReporterSubscriber"),
        ("email", "text/plain", 4, "always", "TicketUpdaterSubscriber"),
    ]
    assert _get_rules("bar") == [
        ("email", "text/plain", 1, "always", "CarbonCopySubscriber")
    ]

    arg_list = [
        ("action", "replace_all"),
        ("format-email", ""),
        ("adverb-email", "always"),
        ("class-email", "TicketOwnerSubscriber"),
    ]
    req = _request(authname="foo", arg_list=arg_list)
    _process(req)
    assert _get_rules("foo") == [("email", None, 1, "always", "TicketOwnerSubscriber")]

    arg_list = [("action", "replace_all"), ("format-email", "")]
    req = _request(authname="foo", arg_list=arg_list)
    _process(req)
    assert _get_rules("foo") == []


# -- Not in Trac's tests


def test_panel(rules):
    """The panel shows the rules of the user, the subscribers they can
    choose from and the default rules."""
    config.set("notification-subscriber", "always_notify_cc", "CarbonCopySubscriber")
    req = MockRequest(authname="foo", path_info="/prefs/notification")
    response = PreferencesModule().process_request(req, "notification")
    assert response.template_name == "prefs_notification.html"
    data = response.context_data["data"]
    assert [
        (rule["class"], rule["priority"], rule["adverb"])
        for rule in data["rules"]["email"]
    ] == [
        ("TicketOwnerSubscriber", 1, "always"),
        ("CarbonCopySubscriber", 2, "always"),
        ("TicketReporterSubscriber", 3, "always"),
    ]
    assert data["default_rules"] == {
        "email": [
            {
                "adverb": "always",
                "description": "Ticket that I'm listed in the CC field is modified",
            }
        ]
    }
    assert data["default_format"] == {"email": "text/plain"}
    assert data["formatters"] == {"email": ["text/plain"]}
    assert "NewTicketSubscriber" in {s["class"] for s in data["subscribers"]}

    html = response.render().content.decode()
    assert 'value="move-rule_{}-0"'.format(rules["foo_rule0"]) in html
    assert 'value="move-rule_{}-3"'.format(rules["foo_rule1"]) in html
    assert 'value="delete-rule_{}"'.format(rules["foo_rule2"]) in html
    assert "Notify: Ticket that I own is created or modified" in html
    assert '<option value="">Default: text/plain</option>' in html
    assert '<input type="hidden" name="class-email"' in html
    assert '<li class="default_rule">' in html


def test_anonymous_rules(db):
    """An anonymous visitor's rules belong to their Django session, which
    adding a rule creates; they can only choose the subscribers that do not
    require authentication."""
    req = _request(
        args={
            "action": "add-rule_email",
            "new-adverb-email": "always",
            "new-rule-email": "NewTicketSubscriber",
        }
    )
    assert req.session.session_key is None
    _process(req)
    sid = req.session.session_key
    assert sid
    assert Subscription.find_by_sid_and_distributor(sid, 0, "email")[0]["class"] == (
        "NewTicketSubscriber"
    )

    req = MockRequest(path_info="/prefs/notification")
    req.session = type(req.session)(session_key=sid)
    response = PreferencesModule().process_request(req, "notification")
    data = response.context_data["data"]
    assert [rule["class"] for rule in data["rules"]["email"]] == ["NewTicketSubscriber"]
    assert {s["class"] for s in data["subscribers"]} == {"NewTicketSubscriber"}


def test_subscriber_list_macro():
    """``[[SubscriberList]]`` lists the subscribers and their
    descriptions."""
    html = str(SubscriberListMacro().expand_macro(None, "SubscriberList", "Ticket*"))
    assert html.startswith('<div class="trac-subscriberlist"><table class="wiki">')
    assert "<th>Subscriber</th><th>Description</th>" in html
    assert (
        '<tr class="even"><td><code>TicketOwnerSubscriber</code></td>'
        "<td>Ticket that I own is created or modified</td></tr>"
    ) in html
    assert "CarbonCopySubscriber" not in html
