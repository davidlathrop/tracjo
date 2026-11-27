"""Tests of the ticket notifications (ported from
``trac/ticket/tests/notification.py``).

Trac's tests run an SMTP server; here the messages go through Django's
local memory mailer, the default mailer of the test settings, which
``SmtpEmailSender`` uses (see `tracjo.notification.testing.Outbox`).
``config_smtp`` therefore does not set ``smtp_server`` and ``smtp_port``.

Trac's ``EnvironmentStub(default_data=True)`` is the ``default_data``
fixture, with ``[trac] base_url`` set as the stub sets it. Users that
Trac inserts as authenticated sessions are accounts; the anonymous
session of ``test_notify_new_tickets`` is a Django session, whose key is
generated (Trac's test uses ``58bd3a``, which is too short for Django).

The two tests of ``BatchTicketNotificationTestCase`` whose names are
also tests of ``FormatSubjectTestCase`` are prefixed with ``batch_``.
"""

import base64
import io
import quopri
import re
from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.sessions.backends.db import SessionStore

from tracjo.accounts.prefs import SESSION_KEY
from tracjo.core.config import config
from tracjo.core.href import Href
from tracjo.notification.api import NotificationSystem
from tracjo.notification.models import Subscription
from tracjo.notification.testing import Outbox, parse_smtp_message
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.models import Ticket
from tracjo.tickets.notification import (
    BatchTicketChangeEvent,
    TicketChangeEvent,
    TicketNotificationSystem,
)
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import datetime_now

pytestmark = pytest.mark.django_db

utc = UTC
MAXBODYWIDTH = 76
smtpd = Outbox()


def notify_ticket_created(ticket):
    smtpd.cleanup()
    event = TicketChangeEvent("created", ticket, ticket["time"], ticket["reporter"])
    NotificationSystem().notify(event)


def notify_ticket_changed(ticket, author="anonymous"):
    smtpd.cleanup()
    event = TicketChangeEvent("changed", ticket, ticket["changetime"], author)
    NotificationSystem().notify(event)


def config_subscriber(updater=False, owner=False, reporter=False):
    section = "notification-subscriber"
    config.set(section, "always_notify_cc", "CarbonCopySubscriber")
    if updater:
        config.set(section, "always_notify_updater", "TicketUpdaterSubscriber")
        config.set(
            section,
            "always_notify_previous_updater",
            "TicketPreviousUpdatersSubscriber",
        )
    if owner:
        config.set(section, "always_notify_owner", "TicketOwnerSubscriber")
    if reporter:
        config.set(section, "always_notify_reporter", "TicketReporterSubscriber")
    del NotificationSystem().subscriber_defaults


def config_smtp():
    config.set("project", "name", "TracTest")
    config.set("notification", "smtp_enabled", "true")


def extract_recipients(header):
    rcpts = [rcpt.strip() for rcpt in header.split(",")]
    return [rcpt for rcpt in rcpts if rcpt]


def abs_href():
    return Href(config.get("trac", "base_url"))


@pytest.fixture(autouse=True)
def environment_stub(db):
    """What all of Trac's environment stubs have."""
    config.set("trac", "base_url", "http://example.org/trac.cgi")
    smtpd.cleanup()


# -- RecipientTestCase: notification test cases for email recipients


@pytest.fixture
def recipient_env(default_data):
    config_smtp()


def test_no_recipients(recipient_env):
    """No recipient case"""
    ticket = insert_ticket(reporter="anonymous", summary="Foo")
    notify_ticket_created(ticket)
    recipients = smtpd.get_recipients()
    sender = smtpd.get_sender()
    message = smtpd.get_message()
    assert recipients == []
    assert sender is None
    assert message is None


def _test_smtp_always_cc(key, sep):
    cc_list = ("joe.user@example.net", "joe.bar@example.net")
    config.set("notification", key, sep.join(cc_list))
    ticket = insert_ticket(
        reporter="joe.bar@example.org",
        owner="joe.user@example.net",
        summary="New ticket recipients",
    )

    notify_ticket_created(ticket)
    recipients = smtpd.get_recipients()

    assert len(recipients) == 2
    for r in cc_list:
        assert r in recipients


def test_smtp_always_cc_comma_separator(recipient_env):
    _test_smtp_always_cc("smtp_always_cc", ", ")


def test_smtp_always_cc_space_separator(recipient_env):
    _test_smtp_always_cc("smtp_always_cc", " ")


def test_smtp_always_bcc_comma_separator(recipient_env):
    _test_smtp_always_cc("smtp_always_bcc", ", ")


def test_smtp_always_bcc_space_separator(recipient_env):
    _test_smtp_always_cc("smtp_always_bcc", " ")


def test_cc_permission_group_new_ticket(recipient_env):
    """Permission groups are resolved in CC for new ticket."""
    config_subscriber()
    ticket = insert_ticket(
        reporter="joe.bar@example.org",
        owner="joe.user@example.net",
        cc="group1, user1@example.net",
        summary="CC permission group",
    )
    group1 = ("user2@example.net", "user3@example.net")
    perm = PermissionSystem()
    for user in group1:
        perm.grant_permission(user, "group1")

    notify_ticket_created(ticket)
    recipients = smtpd.get_recipients()

    assert len(recipients) == 3
    for user in (*group1, "user1@example.net"):
        assert user in recipients


def test_cc_permission_group_changed_ticket(recipient_env):
    """Permission groups are resolved in CC for ticket change."""
    config_subscriber()
    ticket = insert_ticket(
        reporter="joe.bar@example.org",
        owner="joe.user@example.net",
        cc="user1@example.net",
        summary="CC permission group",
    )
    group1 = ("user2@example.net",)
    perm = PermissionSystem()
    for user in group1:
        perm.grant_permission(user, "group1")

    ticket["cc"] += ", group1"
    ticket.save_changes("joe.bar2@example.com", "This is a change")
    notify_ticket_changed(ticket)
    recipients = smtpd.get_recipients()

    assert len(recipients) == 2
    for user in (*group1, "user1@example.net"):
        assert user in recipients


def test_all_subscribers_permission_group(recipient_env, insert_users):
    """Test for regression of https://trac.edgewall.org/ticket/13515"""

    config_subscriber(reporter=True, owner=True, updater=True)
    insert_users(
        [
            ("u-reporter", "User Reporter", "reporter@example.org", 1),
            ("u-owner", "User Owner", "owner@example.org", 1),
            ("u-updater", "User Updater", "updater@example.org", 1),
            ("u-cc", "User Cc", "cc@example.org", 1),
        ]
    )
    perm = PermissionSystem()
    for name in ("reporter", "owner", "updater", "cc"):
        group = f"u-{name}"
        perm.grant_permission(f"{name}-1@example.net", group)
        perm.grant_permission(f"{name}-2@example.net", group)

    ticket = insert_ticket(
        reporter="u-reporter",
        owner="u-owner",
        cc="u-cc",
        summary="Subscribers w/ permission group",
    )
    notify_ticket_created(ticket)
    assert sorted(smtpd.get_recipients()) == [
        "cc-1@example.net",
        "cc-2@example.net",
        "owner@example.org",
        "reporter@example.org",
    ]

    ticket.save_changes("u-updater", "This is a change")
    notify_ticket_changed(ticket)
    assert sorted(smtpd.get_recipients()) == [
        "cc-1@example.net",
        "cc-2@example.net",
        "owner@example.org",
        "reporter@example.org",
        "updater@example.org",
    ]


def test_new_ticket_recipients(recipient_env):
    """Report and CC list should be in recipient list for new tickets."""
    config_subscriber(updater=True)
    always_cc = ("joe.user@example.net", "joe.bar@example.net")
    ticket_cc = ("joe.user@example.com", "joe.bar@example.org")
    config.set("notification", "smtp_always_cc", ", ".join(always_cc))
    ticket = insert_ticket(
        reporter="joe.bar@example.org",
        owner="joe.user@example.net",
        cc=" ".join(ticket_cc),
        summary="New ticket recipients",
    )
    notify_ticket_created(ticket)
    recipients = smtpd.get_recipients()
    for r in always_cc + ticket_cc + (ticket["owner"], ticket["reporter"]):
        assert r in recipients


def test_cc_only(recipient_env):
    """Notification w/o explicit recipients but Cc: (#3101)"""
    always_cc = ("joe.user@example.net", "joe.bar@example.net")
    config.set("notification", "smtp_always_cc", ", ".join(always_cc))
    ticket = insert_ticket(summary="Foo")
    notify_ticket_created(ticket)
    recipients = smtpd.get_recipients()
    for r in always_cc:
        assert r in recipients


def test_always_notify_updater(recipient_env):
    """The `always_notify_updater` option."""

    def _test_updater(enabled):
        config_subscriber(updater=enabled)
        ticket = insert_ticket(
            reporter="joe.user@example.org", summary="This is a súmmäry"
        )
        now = datetime_now(utc)
        ticket.save_changes("joe.bar2@example.com", "This is a change", when=now)
        notify_ticket_changed(ticket)
        recipients = smtpd.get_recipients()
        if enabled:
            assert recipients == ["joe.bar2@example.com"]
        else:
            assert recipients == []

    # Validate with and without a default domain
    for enable in False, True:
        _test_updater(enable)


def test_always_notify_owner(recipient_env):
    """The `always_notify_owner` option."""

    def _test_reporter(enabled):
        config_subscriber(owner=enabled)
        ticket = insert_ticket(
            summary="Foo", reporter="joe@example.org", owner="jim@example.org"
        )
        now = datetime_now(utc)
        ticket.save_changes("joe@example.org", "this is my comment", when=now)
        notify_ticket_changed(ticket)
        recipients = smtpd.get_recipients()
        if enabled:
            assert recipients == ["jim@example.org"]
        else:
            assert recipients == []

    for enable in False, True:
        _test_reporter(enable)


def test_always_notify_reporter(recipient_env):
    """Notification to reporter w/ updater option disabled (#3780)"""

    def _test_reporter(enabled):
        config_subscriber(reporter=enabled)
        ticket = insert_ticket(summary="Foo", reporter="joe@example.org")
        now = datetime_now(utc)
        ticket.save_changes("joe@example.org", "this is my comment", when=now)
        notify_ticket_changed(ticket)
        recipients = smtpd.get_recipients()
        if enabled:
            assert recipients == ["joe@example.org"]
        else:
            assert recipients == []

    for enable in False, True:
        _test_reporter(enable)


def test_notify_new_tickets(recipient_env, insert_users):
    """Notification to NewTicketSubscribers."""

    def _test_new_ticket():
        ticket = Ticket()
        ticket["reporter"] = "user4"
        ticket["owner"] = "user5"
        ticket["summary"] = "New Ticket Subscribers"
        ticket.insert()
        notify_ticket_created(ticket)
        return ticket

    def _add_new_ticket_subscriber(sid, authenticated):
        Subscription.add(
            {
                "sid": sid,
                "authenticated": authenticated,
                "distributor": "email",
                "format": None,
                "adverb": "always",
                "class": "NewTicketSubscriber",
            }
        )

    _test_new_ticket()
    recipients = smtpd.get_recipients()
    assert recipients == []

    insert_users(
        [
            ("user1", "User One", "joe@example.org", 1),
            ("user2", "User Two", "bar@example.org", 1),
        ]
    )
    # ('58bd3a', 'User Three', 'jim@example.org', 0): an anonymous session
    store = SessionStore()
    store[SESSION_KEY] = {"name": "User Three", "email": "jim@example.org"}
    store.save()
    _add_new_ticket_subscriber("user1", 1)
    _add_new_ticket_subscriber(store.session_key, 0)

    ticket = _test_new_ticket()
    assert set(smtpd.get_recipients()) == {"joe@example.org", "jim@example.org"}

    ticket.save_changes("user4", "this is my comment", when=datetime_now(utc))
    notify_ticket_changed(ticket)

    assert smtpd.get_recipients() == []


def test_no_duplicates(recipient_env):
    """Email addresses should be found only once in the recipient list."""
    config.set("notification", "smtp_always_cc", "joe.user@example.com")
    ticket = insert_ticket(
        reporter="joe.user@example.com",
        owner="joe.user@example.com",
        cc="joe.user@example.com",
        summary="No duplicates",
    )
    notify_ticket_created(ticket)
    assert smtpd.get_recipients() == ["joe.user@example.com"]


def test_long_forms(recipient_env):
    """Long forms of SMTP email addresses 'Display Name <address>'"""
    config_subscriber(updater=True, owner=True)
    ticket = insert_ticket(
        reporter='"Joe" <joe.user@example.com>',
        owner="Joe <joe.user@example.net>",
        cc=" \u00a0 Jóe \u3000 < joe.user@example.org > \u00a0 ",
        summary="Long form",
    )
    notify_ticket_created(ticket)
    assert set(smtpd.get_recipients()) == {
        "joe.user@example.com",
        "joe.user@example.net",
        "joe.user@example.org",
    }


# -- NotificationTestCase: notification test cases that send email


@pytest.fixture
def notification_env(default_data):
    config_smtp()
    config.set("trac", "base_url", "http://localhost/trac")
    config.set("project", "url", "http://localhost/project.url")
    config.set("notification", "smtp_enabled", "true")
    config.set(
        "notification", "smtp_always_cc", "joe.user@example.net, joe.bar@example.net"
    )
    config.set("notification", "use_public_cc", "true")


def test_structure(notification_env):
    """Basic SMTP message structure (headers, body)"""
    ticket = insert_ticket(
        reporter='"Joe User" <joe.user@example.org>',
        owner="joe.user@example.net",
        cc="joe.user@example.com, joe.bar@example.org, joe.bar@example.net",
        summary="This is a summary",
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, body = parse_smtp_message(message)
    # checks for header existence
    assert headers
    # checks for body existence
    assert body
    # checks for expected headers
    assert "Date" in headers
    assert "Subject" in headers
    assert headers["Message-ID"] == "<073.8a48f9c2ab2dc64e820e391f8f784a04@localhost>"
    assert "From" in headers
    assert "\n-- \nTicket URL: <" in body


def test_date(notification_env):
    """Date format compliance (RFC822)
    we do not support 'military' format"""
    date_str = (
        r"^((?P<day>\w{3}),\s*)*(?P<dm>\d{2})\s+"
        r"(?P<month>\w{3})\s+(?P<year>\d{4})\s+"
        r"(?P<hour>\d{2}):(?P<min>[0-5][0-9])"
        r"(:(?P<sec>[0-5][0-9]))*\s"
        r"((?P<tz>\w{2,3})|(?P<offset>[+\-]\d{4}))$"
    )
    date_re = re.compile(date_str)
    # python time module does not detect incorrect time values
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    months = [
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ]
    tz = ["UT", "GMT", "EST", "EDT", "CST", "CDT", "MST", "MDT", "PST", "PDT"]
    ticket = insert_ticket(
        reporter='"Joe User" <joe.user@example.org>', summary="This is a summary"
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert "Date" in headers
    mo = date_re.match(headers["Date"])
    assert mo
    if mo.group("day"):
        assert mo.group("day") in days
    assert int(mo.group("dm")) in range(1, 32)
    assert mo.group("month") in months
    assert int(mo.group("hour")) in range(24)
    if mo.group("tz"):
        assert mo.group("tz") in tz


def test_bcc_privacy(notification_env):
    """Visibility of recipients"""

    def run_bcc_feature(public_cc):
        # CC list should be private
        config.set("notification", "use_public_cc", public_cc)
        config.set("notification", "smtp_always_bcc", "joe.foobar@example.net")
        ticket = insert_ticket(
            reporter='"Joe User" <joe.user@example.org>', summary="This is a summary"
        )
        notify_ticket_created(ticket)
        message = smtpd.get_message()
        headers, _body = parse_smtp_message(message)
        # Msg should have a To header
        assert headers["To"] == "undisclosed-recipients: ;"
        # Extract the list of 'Cc' recipients from the message
        cc = extract_recipients(headers["Cc"])
        # Extract the list of the actual SMTP recipients
        rcptlist = smtpd.get_recipients()
        # Build the list of the expected 'Cc' recipients
        ccrcpt = config.getlist("notification", "smtp_always_cc")
        for rcpt in ccrcpt:
            # Each recipient of the 'Cc' list should appear
            # in the 'Cc' header
            assert rcpt in cc
            # Check the message has actually been sent to the recipients
            assert rcpt in rcptlist
        # Build the list of the expected 'Bcc' recipients
        bccrcpt = config.getlist("notification", "smtp_always_bcc")
        for rcpt in bccrcpt:
            # Check the message has actually been sent to the recipients
            assert rcpt in rcptlist

    for public in False, True:
        run_bcc_feature(public)


def test_short_login(notification_env, insert_users):
    """Email addresses without a FQDN"""

    def _test_short_login(use_short_addr, username, address):
        config_subscriber(reporter=True)
        ticket = insert_ticket(reporter=username, summary="This is a summary")
        # Be sure that at least one email address is valid, so that we
        # send a notification even if other addresses are not valid
        config.set("notification", "smtp_always_cc", "joe.bar@example.net, john")
        config.set(
            "notification",
            "use_short_addr",
            "enabled" if use_short_addr else "disabled",
        )
        notify_ticket_created(ticket)
        message = smtpd.get_message()
        recipients = set(smtpd.get_recipients())
        headers, _body = parse_smtp_message(message)
        # Msg should always have a 'To' field
        if use_short_addr:
            assert headers["To"] == address
        else:
            assert headers["To"] == "undisclosed-recipients: ;"
        # Msg should have a 'Cc' field
        assert "Cc" in headers
        cclist = set(extract_recipients(headers["Cc"]))
        if use_short_addr:
            # Msg should be delivered to the reporter
            assert cclist == {"joe.bar@example.net", "john"}
            assert recipients == {address, "joe.bar@example.net", "john"}
        else:
            # Msg should not be delivered to the reporter
            assert cclist == {"joe.bar@example.net"}
            assert recipients == {"joe.bar@example.net"}

    # Validate with and without the short addr option enabled
    insert_users([("bar", "Bar User", ""), ("qux", "Qux User", "qux-mail")])
    for use_short_addr in (False, True):
        _test_short_login(use_short_addr, "foo", "foo")
        _test_short_login(use_short_addr, "bar", "bar")
        _test_short_login(use_short_addr, "qux", "qux-mail")


def test_default_domain(notification_env, insert_users):
    """Default domain name"""

    def _test_default_domain(enable):
        config_subscriber()
        config.set("notification", "smtp_always_cc", "")
        ticket = insert_ticket(
            cc="joenodom, foo, bar, qux, joewithdom@example.com",
            summary="This is a summary",
        )
        # Be sure that at least one email address is valid, so that we
        # send a notification even if other addresses are not valid
        config.set("notification", "smtp_always_cc", "joe.bar@example.net")
        config.set(
            "notification", "smtp_default_domain", "example.org" if enable else ""
        )
        notify_ticket_created(ticket)
        message = smtpd.get_message()
        headers, _body = parse_smtp_message(message)
        # Msg should always have a 'Cc' field
        assert "Cc" in headers
        cclist = set(extract_recipients(headers["Cc"]))
        if enable:
            assert cclist == {
                "joenodom@example.org",
                "foo@example.org",
                "bar@example.org",
                "qux-mail@example.org",
                "joewithdom@example.com",
                "joe.bar@example.net",
            }
        else:
            assert cclist == {"joewithdom@example.com", "joe.bar@example.net"}

    # Validate with and without a default domain
    insert_users([("bar", "Bar User", ""), ("qux", "Qux User", "qux-mail")])
    for enable in (False, True):
        _test_default_domain(enable)


def test_email_map(notification_env, insert_users):
    """Login-to-email mapping"""
    config_subscriber(reporter=True, owner=True)
    config.set("notification", "smtp_always_cc", "joe@example.com")
    insert_users(
        [
            ("joeuser", "Joe User", "user-joe@example.com"),
            ("jim@domain", "Jim User", "user-jim@example.com"),
        ]
    )
    ticket = insert_ticket(
        reporter="joeuser", owner="jim@domain", summary="This is a summary"
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    tolist = sorted(extract_recipients(headers["To"]))
    cclist = sorted(extract_recipients(headers["Cc"]))
    # 'To' list should have been resolved to the real email address
    assert tolist == ["user-jim@example.com", "user-joe@example.com"]
    assert cclist == ["joe@example.com"]


def test_from_author(notification_env, insert_users):
    """Using the reporter or change author as the notification sender"""
    config.set("notification", "smtp_from", "trac@example.com")
    config.set("notification", "smtp_from_name", "My Trac")
    config.set("notification", "smtp_from_author", "true")
    insert_users(
        [
            ("joeuser", "Joe User", "user-joe@example.com"),
            ("jim@domain", "Jim User", "user-jim@example.com"),
            ("noemail", "No e-mail", ""),
            ("noname", "", "user-noname@example.com"),
        ]
    )

    def modtime(delta):
        return datetime(2016, 8, 21, 12, 34, 56, 987654, utc) + timedelta(seconds=delta)

    # Ticket creation uses the reporter
    ticket = insert_ticket(
        reporter="joeuser", summary="This is a summary", when=modtime(0)
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "Joe User <user-joe@example.com>"
    assert headers["Message-ID"] == "<047.54e62c60198a043f858f1311784a5791@example.com>"
    assert "In-Reply-To" not in headers
    assert "References" not in headers
    # Ticket change uses the change author
    ticket["summary"] = "Modified summary"
    ticket.save_changes("jim@domain", "Made some changes", modtime(1))
    notify_ticket_changed(ticket, "jim@domain")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "Jim User <user-jim@example.com>"
    assert headers["Message-ID"] == "<062.a890ee4ad5488fb49e60b68099995ba3@example.com>"
    assert (
        headers["In-Reply-To"] == "<047.54e62c60198a043f858f1311784a5791@example.com>"
    )
    assert headers["References"] == "<047.54e62c60198a043f858f1311784a5791@example.com>"
    # Known author without name uses e-mail address only
    ticket["summary"] = "Final summary"
    ticket.save_changes("noname", "Final changes", modtime(2))
    notify_ticket_changed(ticket, "noname")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "user-noname@example.com"
    assert headers["Message-ID"] == "<062.732a7b25a21f5a86478c4fe47e86ade4@example.com>"
    # Known author without e-mail uses smtp_from and smtp_from_name
    ticket["summary"] = "Other summary"
    ticket.save_changes("noemail", "More changes", modtime(3))
    notify_ticket_changed(ticket, "noemail")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "My Trac <trac@example.com>"
    assert headers["Message-ID"] == "<062.98cff27cb9fabd799bcb09f9edd6c99e@example.com>"
    # Unknown author with name and e-mail address
    ticket["summary"] = "Some summary"
    ticket.save_changes("Test User <test@example.com>", "Some changes", modtime(4))
    notify_ticket_changed(ticket, "Test User <test@example.com>")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "Test User <test@example.com>"
    assert headers["Message-ID"] == "<062.6e08a363c340c1d4e2ed84c6123a1e9d@example.com>"
    # Unknown author with e-mail address only
    ticket["summary"] = "Some summary"
    ticket.save_changes("test@example.com", "Some changes", modtime(5))
    notify_ticket_changed(ticket, "test@example.com")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "test@example.com"
    assert headers["Message-ID"] == "<062.5eb050ae6f322c33dde5940a5f318343@example.com>"
    # Unknown author uses smtp_from and smtp_from_name
    ticket["summary"] = "Better summary"
    ticket.save_changes("unknown", "Made more changes", modtime(6))
    notify_ticket_changed(ticket, "unknown")
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["From"] == "My Trac <trac@example.com>"
    assert headers["Message-ID"] == "<062.6d5543782e7aba4100302487e75ce16f@example.com>"


def test_ignore_domains(notification_env, insert_users):
    """Non-SMTP domain exclusion"""
    config_subscriber(reporter=True, owner=True)
    config.set("notification", "ignore_domains", "example.com, example.org")
    insert_users(
        [
            ("kerberos@example.com", "No Email", ""),
            ("kerberos@example.org", "With Email", "kerb@example.net"),
        ]
    )
    ticket = insert_ticket(
        reporter="kerberos@example.com",
        owner="kerberos@example.org",
        summary="This is a summary",
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    tolist = set(extract_recipients(headers["To"]))
    cclist = set(extract_recipients(headers["Cc"]))
    # 'To' list should not contain addresses with non-SMTP domains
    assert "kerberos@example.com" not in tolist
    assert "kerberos@example.org" not in tolist
    # 'To' list should have been resolved to the actual email address
    assert tolist == {"kerb@example.net"}
    # 'Cc' list should have been resolved to the actual email address
    assert cclist == {"joe.bar@example.net", "joe.user@example.net"}


def test_admit_domains(notification_env):
    """SMTP domain inclusion"""
    config_subscriber(reporter=True)
    config.set("notification", "admit_domains", "localdomain, server")
    ticket = insert_ticket(
        reporter="joeuser@example.com",
        summary="This is a summary",
        cc="joe.user@localdomain, joe.user@unknown, joe.user@server",
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    # Msg should always have a 'To' field
    assert headers["To"] == "joeuser@example.com"
    assert "Cc" in headers
    cclist = set(extract_recipients(headers["Cc"]))
    # 'Cc' list should contain addresses with SMTP included domains
    assert "joe.user@localdomain" in cclist
    assert "joe.user@server" in cclist
    # 'Cc' list should not contain non-FQDN domains
    assert "joe.user@unknown" not in cclist
    assert cclist == {
        "joe.user@localdomain",
        "joe.user@server",
        "joe.user@example.net",
        "joe.bar@example.net",
    }


def test_multiline_header(notification_env):
    """Encoded headers split into multiple lines"""
    config.set("notification", "mime_encoding", "qp")
    ticket = insert_ticket(
        reporter="joe.user@example.org",
        summary="A_very {} súmmäry".format(" ".join(["long"] * 20)),
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    # Discards the project name & ticket number
    subject = headers["Subject"]
    summary = subject[subject.find(":") + 2 :]
    assert summary == ticket["summary"]


def test_mimebody_b64(notification_env):
    """MIME Base64/utf-8 encoding"""
    config.set("notification", "mime_encoding", "base64")
    summary = (
        "This is a long enough summary to cause Trac "
        "to generate a multi-line (2 lines) súmmäry"
    )
    ticket = insert_ticket(reporter="joe.user@example.org", summary=summary)
    _validate_mimebody((base64.b64decode, "base64", "utf-8"), ticket, True)


def test_mimebody_qp(notification_env):
    """MIME QP/utf-8 encoding"""
    config.set("notification", "mime_encoding", "qp")
    summary = (
        "This is a long enough summary to cause Trac "
        "to generate a multi-line (2 lines) súmmäry"
    )
    ticket = insert_ticket(reporter="joe.user@example.org", summary=summary)
    _validate_mimebody((quopri.decodestring, "quoted-printable", "utf-8"), ticket, True)


def test_mimebody_none_7bit(notification_env):
    """MIME None encoding resulting in 7bit"""
    config.set("notification", "mime_encoding", "none")
    ticket = insert_ticket(reporter="joe.user", summary="This is a summary")
    _validate_mimebody((None, "7bit", "utf-8"), ticket, True)


def test_mimebody_none_8bit(notification_env):
    """MIME None encoding resulting in 8bit"""
    config.set("notification", "mime_encoding", "none")
    ticket = insert_ticket(
        reporter="joe.user", summary="This is a summary for Jöe Usèr"
    )
    _validate_mimebody((None, "8bit", "utf-8"), ticket, True)


def _test_msgid_digest(hash_type):
    """MD5 digest w/ non-ASCII recipient address (#3491)"""
    config_subscriber(reporter=True)
    config.set("notification", "smtp_always_cc", "")
    if hash_type:
        config.set("notification", "message_id_hash", hash_type)
    ticket = insert_ticket(
        summary="This is a summary", reporter='"Jöe Usèr" <joe.user@example.org>'
    )
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["To"] == "joe.user@example.org"
    assert "Cc" not in headers
    return headers


def test_md5_digest(notification_env):
    headers = _test_msgid_digest(None)
    assert headers["Message-ID"] == "<071.cbea352f8c4fa58e4b10d24c17b091e6@localhost>"


def test_sha1_digest(notification_env):
    headers = _test_msgid_digest("sha1")
    assert headers["Message-ID"] == (
        "<071.0b6459808bc3603bd642b9a478928d9b5542a803@localhost>"
    )


def test_add_to_cc_list(notification_env):
    """Members added to CC list receive notifications."""
    config_subscriber()
    ticket = insert_ticket(summary="Foo")
    ticket["cc"] = "joe.user1@example.net"
    now = datetime_now(utc)
    ticket.save_changes("joe.bar@example.com", "Added to cc", now)
    notify_ticket_changed(ticket)
    recipients = smtpd.get_recipients()
    assert "joe.user1@example.net" in recipients


def test_previous_cc_list(notification_env):
    """Members removed from CC list receive notifications"""
    config_subscriber()
    ticket = insert_ticket(summary="Foo", cc="joe.user1@example.net")
    ticket["cc"] = "joe.user2@example.net"
    now = datetime_now(utc)
    ticket.save_changes("joe.bar@example.com", "Removed from cc", now)
    notify_ticket_changed(ticket)
    recipients = smtpd.get_recipients()
    assert "joe.user1@example.net" in recipients
    assert "joe.user2@example.net" in recipients


def test_previous_owner(notification_env):
    """Previous owner is notified when ticket is reassigned (#2311)
    if always_notify_owner is set to True"""

    def _test_owner(enabled):
        config_subscriber(owner=enabled)
        prev_owner = "joe.user1@example.net"
        ticket = insert_ticket(summary="Foo", owner=prev_owner)
        ticket["owner"] = new_owner = "joe.user2@example.net"
        now = datetime_now(utc)
        ticket.save_changes("joe.bar@example.com", "Changed owner", now)
        notify_ticket_changed(ticket)
        recipients = smtpd.get_recipients()
        if enabled:
            assert prev_owner in recipients
            assert new_owner in recipients
        else:
            assert prev_owner not in recipients
            assert new_owner not in recipients

    for enable in False, True:
        _test_owner(enable)


def _validate_mimebody(mime, ticket, newtk):
    """Body of a ticket notification message"""
    mime_decoder, mime_name, mime_charset = mime
    if newtk:
        notify_ticket_created(ticket)
    else:
        notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, body = parse_smtp_message(message)
    assert "MIME-Version" in headers
    assert "Content-Type" in headers
    assert re.compile(r"1.\d").match(headers["MIME-Version"])
    ctype_mo = re.match(
        r'\s*([^;\s]*)\s*(?:;\s*boundary="([^"]*)")?', headers["Content-Type"]
    )
    assert ctype_mo.group(1) == "multipart/related"
    boundary_re = re.compile(
        rf"(?:\r\n)*^--{re.escape(ctype_mo.group(2))}(?:--)?(?:\r\n|\Z)",
        re.MULTILINE,
    )
    body = boundary_re.split(message)[1]
    headers, body = parse_smtp_message(body)
    assert "Content-Type" in headers
    assert "Content-Transfer-Encoding" in headers
    type_re = re.compile(r'^text/plain;\scharset="([\w\-\d]+)"$')
    charset = type_re.match(headers["Content-Type"])
    assert charset
    charset = charset.group(1)
    assert charset == mime_charset
    assert mime_name == headers["Content-Transfer-Encoding"]
    # checks the width of each body line
    for line in body.splitlines():
        assert len(line) <= MAXBODYWIDTH
    # attempts to decode the body, following the specified MIME encoding
    # and charset
    try:
        if mime_decoder:
            body = mime_decoder(body)
            body = str(body, charset)
    except Exception as e:
        raise AssertionError(e) from e
    # now processes each line of the body
    bodylines = body.splitlines()
    # body starts with one of more summary lines, first line is prefixed
    # with the ticket number such as #<n>: summary
    # finds the banner after the summary
    banner_delim_re = re.compile(r"^\-+\+\-+$")
    bodyheader = []
    while not banner_delim_re.match(bodylines[0]):
        bodyheader.append(bodylines.pop(0))
    # summary should be present
    assert bodyheader
    # banner should not be empty
    assert bodylines
    # extracts the ticket ID from the first line
    tknum, bodyheader[0] = bodyheader[0].split(" ", 1)
    assert tknum[0] == "#"
    try:
        tkid = int(tknum[1:-1])
        assert tkid == 1
    except ValueError:
        raise AssertionError("invalid ticket number") from None
    assert tknum[-1] == ":"
    summary = " ".join(bodyheader)
    assert ticket["summary"] == summary
    # now checks the banner contents
    assert banner_delim_re.match(bodylines[0])
    banner = True
    footer = None
    props = {}
    for line in bodylines[1:]:
        # detect end of banner
        if banner_delim_re.match(line):
            banner = False
            continue
        if banner:
            # parse banner and fill in a property dict
            properties = line.split("|")
            assert len(properties) == 2
            for prop in properties:
                if prop.strip() == "":
                    continue
                k, v = prop.split(":")
                props[k.strip().lower()] = v.strip()
        # detect footer marker (weak detection)
        if not footer and line.strip() == "--":
            footer = 0
            continue
        # check footer
        if footer is not None:
            footer += 1
            # invalid footer detection
            assert footer <= 3
            # check ticket link
            if line[:11] == "Ticket URL:":
                ticket_link = abs_href().ticket(ticket.id)
                assert line[12:].strip() == f"<{ticket_link}>"
            # note project title / URL are not validated yet

    # ticket properties which are not expected in the banner
    xlist = ["summary", "description", "comment", "time", "changetime"]
    # check banner content (field exists, msg value matches ticket value)
    for p in [prop for prop in ticket.values if prop not in xlist]:
        assert p in props
        # Email addresses might be obfuscated
        if "@" in ticket[p] and "@" in props[p]:
            assert props[p].split("@")[0] == ticket[p].split("@")[0]
        else:
            assert props[p] == ticket[p]


def test_props_format_ambiwidth_single(notification_env):
    config.set("notification", "mime_encoding", "none")
    config.set("notification", "ambiguous_char_width", "")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "аnonymoиs"
    ticket["status"] = "new"
    ticket["owner"] = "somеbody"
    ticket["type"] = "バグ(dеfеct)"
    ticket["priority"] = "メジャー(mаjor)"
    ticket["milestone"] = "マイルストーン1"
    ticket["component"] = "コンポーネント1"
    ticket["version"] = "2.0 аlphа"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  аnonymoиs        |      Owner:  somеbody
      Type:  バグ(dеfеct)     |     Status:  new
  Priority:  メジャー(mаjor)  |  Milestone:  マイルストーン1
 Component:  コンポーネント1  |    Version:  2.0 аlphа
Resolution:  fixed            |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_ambiwidth_double(notification_env):
    config.set("notification", "mime_encoding", "none")
    config.set("notification", "ambiguous_char_width", "double")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "аnonymoиs"
    ticket["status"] = "new"
    ticket["owner"] = "somеbody"
    ticket["type"] = "バグ(dеfеct)"
    ticket["priority"] = "メジャー(mаjor)"
    ticket["milestone"] = "マイルストーン1"
    ticket["component"] = "コンポーネント1"
    ticket["version"] = "2.0 аlphа"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  аnonymoиs       |      Owner:  somеbody
      Type:  バグ(dеfеct)    |     Status:  new
  Priority:  メジャー(mаjor)  |  Milestone:  マイルストーン1
 Component:  コンポーネント1   |    Version:  2.0 аlphа
Resolution:  fixed             |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_obfuscated_email(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "joe@foobar.foo.bar.example.org"
    ticket["status"] = "new"
    ticket["owner"] = "joe.bar@foobar.foo.bar.example.org"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = "milestone1"
    ticket["component"] = "component1"
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  joe@…       |      Owner:  joe.bar@…
      Type:  defect      |     Status:  new
  Priority:  major       |  Milestone:  milestone1
 Component:  component1  |    Version:  2.0
Resolution:  fixed       |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_obfuscated_email_disabled(notification_env):
    config.set("notification", "mime_encoding", "none")
    config.set("trac", "show_email_addresses", "true")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "joe@foobar.foo.bar.example.org"
    ticket["status"] = "new"
    ticket["owner"] = "joe.bar@foobar.foo.bar.example.org"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = "milestone1"
    ticket["component"] = "component1"
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:                          |      Owner:
  joe@foobar.foo.bar.example.org     |  joe.bar@foobar.foo.bar.example.org
      Type:  defect                  |     Status:  new
  Priority:  major                   |  Milestone:  milestone1
 Component:  component1              |    Version:  2.0
Resolution:  fixed                   |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_show_full_names(notification_env, insert_users):
    insert_users(
        [
            ("joefoo", "Joę Fœœ", "joe@foobar.foo.bar.example.org"),
            ("joebar", "Jœe Bær", "joe.bar@foobar.foo.bar.example.org"),
        ]
    )
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "joefoo"
    ticket["status"] = "new"
    ticket["owner"] = "joebar"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = "milestone1"
    ticket["component"] = "component1"
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  Joę Fœœ     |      Owner:  Jœe Bær
      Type:  defect      |     Status:  new
  Priority:  major       |  Milestone:  milestone1
 Component:  component1  |    Version:  2.0
Resolution:  fixed       |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_leftside(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = "milestone1"
    ticket["component"] = (
        "Lorem ipsum dolor sit amet, consectetur "
        "adipisicing elit, sed do eiusmod tempor "
        "incididunt ut labore et dolore magna "
        "aliqua. Ut enim ad minim veniam, quis "
        "nostrud exercitation ullamco laboris nisi "
        "ut aliquip ex ea commodo consequat. Duis "
        "aute irure dolor in reprehenderit in "
        "voluptate velit esse cillum dolore eu "
        "fugiat nulla pariatur. Excepteur sint "
        "occaecat cupidatat non proident, sunt in "
        "culpa qui officia deserunt mollit anim id "
        "est laborum."
    )
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  anonymous                           |      Owner:  somebody
      Type:  defect                              |     Status:  new
  Priority:  major                               |  Milestone:  milestone1
 Component:  Lorem ipsum dolor sit amet,         |    Version:  2.0
  consectetur adipisicing elit, sed do eiusmod   |
  tempor incididunt ut labore et dolore magna    |
  aliqua. Ut enim ad minim veniam, quis nostrud  |
  exercitation ullamco laboris nisi ut aliquip   |
  ex ea commodo consequat. Duis aute irure       |
  dolor in reprehenderit in voluptate velit      |
  esse cillum dolore eu fugiat nulla pariatur.   |
  Excepteur sint occaecat cupidatat non          |
  proident, sunt in culpa qui officia deserunt   |
  mollit anim id est laborum.                    |
Resolution:  fixed                               |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_leftside_unicode(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = "milestone1"
    ticket["component"] = (
        "Trac は BSD ライセンスのもとで配"
        "布されています。[1:]このライセ"
        "ンスの全文は、配布ファイルに"
        "含まれている [3:COPYING] ファイル"
        "と同じものが[2:オンライン]で参"
        "照できます。"
    )
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  anonymous                           |      Owner:  somebody
      Type:  defect                              |     Status:  new
  Priority:  major                               |  Milestone:  milestone1
 Component:  Trac は BSD ライセンスのもとで配布  |    Version:  2.0
  されています。[1:]このライセンスの全文は、配   |
  布ファイルに含まれている [3:COPYING] ファイル  |
  と同じものが[2:オンライン]で参照できます。     |
Resolution:  fixed                               |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_rightside(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = (
        "Lorem ipsum dolor sit amet, consectetur "
        "adipisicing elit, sed do eiusmod tempor "
        "incididunt ut labore et dolore magna "
        "aliqua. Ut enim ad minim veniam, quis "
        "nostrud exercitation ullamco laboris nisi "
        "ut aliquip ex ea commodo consequat. Duis "
        "aute irure dolor in reprehenderit in "
        "voluptate velit esse cillum dolore eu "
        "fugiat nulla pariatur. Excepteur sint "
        "occaecat cupidatat non proident, sunt in "
        "culpa qui officia deserunt mollit anim id "
        "est laborum."
    )
    ticket["component"] = "component1"
    ticket["version"] = "2.0 Standard and International Edition"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  anonymous   |      Owner:  somebody
      Type:  defect      |     Status:  new
  Priority:  major       |  Milestone:  Lorem ipsum dolor sit amet,
                         |  consectetur adipisicing elit, sed do eiusmod
                         |  tempor incididunt ut labore et dolore magna
                         |  aliqua. Ut enim ad minim veniam, quis nostrud
                         |  exercitation ullamco laboris nisi ut aliquip ex
                         |  ea commodo consequat. Duis aute irure dolor in
                         |  reprehenderit in voluptate velit esse cillum
                         |  dolore eu fugiat nulla pariatur. Excepteur sint
                         |  occaecat cupidatat non proident, sunt in culpa
                         |  qui officia deserunt mollit anim id est
                         |  laborum.
 Component:  component1  |    Version:  2.0 Standard and International
                         |  Edition
Resolution:  fixed       |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_rightside_unicode(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = (
        "Trac 在经过修改的BSD协议下发布。"
        "[1:]协议的完整文本可以[2:在线查"
        "看]也可在发布版的 [3:COPYING] 文"
        "件中找到。"
    )
    ticket["component"] = "component1"
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  anonymous   |      Owner:  somebody
      Type:  defect      |     Status:  new
  Priority:  major       |  Milestone:  Trac 在经过修改的BSD协议下发布。
                         |  [1:]协议的完整文本可以[2:在线查看]也可在发布版
                         |  的 [3:COPYING] 文件中找到。
 Component:  component1  |    Version:  2.0
Resolution:  fixed       |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_bothsides(notification_env):
    config.set("notification", "mime_encoding", "none")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = (
        "Lorem ipsum dolor sit amet, consectetur "
        "adipisicing elit, sed do eiusmod tempor "
        "incididunt ut labore et dolore magna "
        "aliqua. Ut enim ad minim veniam, quis "
        "nostrud exercitation ullamco laboris nisi "
        "ut aliquip ex ea commodo consequat. Duis "
        "aute irure dolor in reprehenderit in "
        "voluptate velit esse cillum dolore eu "
        "fugiat nulla pariatur. Excepteur sint "
        "occaecat cupidatat non proident, sunt in "
        "culpa qui officia deserunt mollit anim id "
        "est laborum."
    )
    ticket["component"] = (
        "Lorem ipsum dolor sit amet, consectetur "
        "adipisicing elit, sed do eiusmod tempor "
        "incididunt ut labore et dolore magna aliqua."
    )
    ticket["version"] = "2.0"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = "Ut enim ad minim veniam, ...."
    ticket.insert()
    formatted = """\
  Reporter:  anonymous               |      Owner:  somebody
      Type:  defect                  |     Status:  new
  Priority:  major                   |  Milestone:  Lorem ipsum dolor sit
                                     |  amet, consectetur adipisicing elit,
                                     |  sed do eiusmod tempor incididunt ut
                                     |  labore et dolore magna aliqua. Ut
                                     |  enim ad minim veniam, quis nostrud
                                     |  exercitation ullamco laboris nisi
                                     |  ut aliquip ex ea commodo consequat.
                                     |  Duis aute irure dolor in
                                     |  reprehenderit in voluptate velit
                                     |  esse cillum dolore eu fugiat nulla
 Component:  Lorem ipsum dolor sit   |  pariatur. Excepteur sint occaecat
  amet, consectetur adipisicing      |  cupidatat non proident, sunt in
  elit, sed do eiusmod tempor        |  culpa qui officia deserunt mollit
  incididunt ut labore et dolore     |  anim id est laborum.
  magna aliqua.                      |    Version:  2.0
Resolution:  fixed                   |   Keywords:  Ut enim ad minim
                                     |  veniam, ...."""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_bothsides_unicode(notification_env):
    config.set("notification", "mime_encoding", "none")
    config.set("notification", "ambiguous_char_width", "double")
    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["status"] = "new"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["priority"] = "major"
    ticket["milestone"] = (
        "Trac 在经过修改的BSD协议下发布。"
        "[1:]协议的完整文本可以[2:在线查"
        "看]也可在发布版的 [3:COPYING] 文"
        "件中找到。"
    )
    ticket["component"] = (
        "Trac は BSD ライセンスのもとで配"
        "布されています。[1:]このライセ"
        "ンスの全文は、※配布ファイル"
        "に含まれている[3:CОPYING]ファイ"
        "ルと同じものが[2:オンライン]で"
        "参照できます。"
    )
    ticket["version"] = "2.0 International Edition"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket.insert()
    formatted = """\
  Reporter:  anonymous               |      Owner:  somebody
      Type:  defect                  |     Status:  new
  Priority:  major                   |  Milestone:  Trac 在经过修改的BSD协
 Component:  Trac は BSD ライセンス  |  议下发布。[1:]协议的完整文本可以[2:
  のもとで配布されています。[1:]こ   |  在线查看]也可在发布版的 [3:COPYING]
  のライセンスの全文は、※配布ファ   |  文件中找到。
  イルに含まれている[3:CОPYING]フ   |    Version:  2.0 International
  ァイルと同じものが[2:オンライン]   |  Edition
  で参照できます。                   |
Resolution:  fixed                   |   Keywords:"""
    _validate_props_format(formatted, ticket)


def test_props_format_wrap_ticket_10283(notification_env):
    config.set("notification", "mime_encoding", "none")
    for name, value in (
        ("blockedby", "text"),
        ("blockedby.label", "Blocked by"),
        ("blockedby.order", "6"),
        ("blocking", "text"),
        ("blocking.label", "Blocking"),
        ("blocking.order", "5"),
        ("deployment", "text"),
        ("deployment.label", "Deployment state"),
        ("deployment.order", "1"),
        ("nodes", "text"),
        ("nodes.label", "Related nodes"),
        ("nodes.order", "3"),
        ("privacy", "text"),
        ("privacy.label", "Privacy sensitive"),
        ("privacy.order", "2"),
        ("sensitive", "text"),
        ("sensitive.label", "Security sensitive"),
        ("sensitive.order", "4"),
    ):
        config.set("ticket-custom", name, value)

    ticket = Ticket()
    ticket["summary"] = "This is a summary"
    ticket["reporter"] = "anonymous"
    ticket["owner"] = "somebody"
    ticket["type"] = "defect"
    ticket["status"] = "closed"
    ticket["priority"] = "normal"
    ticket["milestone"] = "iter_01"
    ticket["component"] = "XXXXXXXXXXXXXXXXXXXXXXXXXX"
    ticket["resolution"] = "fixed"
    ticket["keywords"] = ""
    ticket["deployment"] = ""
    ticket["privacy"] = "0"
    ticket["nodes"] = "XXXXXXXXXX"
    ticket["sensitive"] = "0"
    ticket["blocking"] = ""
    ticket["blockedby"] = ""
    ticket.insert()

    formatted = """\
          Reporter:  anonymous                   |             Owner:
                                                 |  somebody
              Type:  defect                      |            Status:
                                                 |  closed
          Priority:  normal                      |         Milestone:
                                                 |  iter_01
         Component:  XXXXXXXXXXXXXXXXXXXXXXXXXX  |        Resolution:
                                                 |  fixed
          Keywords:                              |  Deployment state:
 Privacy sensitive:  0                           |     Related nodes:
                                                 |  XXXXXXXXXX
Security sensitive:  0                           |          Blocking:
        Blocked by:                              |"""
    _validate_props_format(formatted, ticket)


def _validate_props_format(expected, ticket):
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    _headers, body = parse_smtp_message(message)
    bodylines = body.splitlines()
    # Extract ticket properties
    delim_re = re.compile(r"^\-+\+\-+$")
    while not delim_re.match(bodylines[0]):
        bodylines.pop(0)
    lines = []
    for line in bodylines[1:]:
        if delim_re.match(line):
            break
        lines.append(line)
    assert "\n".join(lines) == expected


def test_notification_does_not_alter_ticket_instance(notification_env):
    ticket = insert_ticket(summary="My Summary", description="Some description")
    notify_ticket_created(ticket)
    assert smtpd.get_message() is not None
    assert ticket["summary"] == "My Summary"
    assert ticket["description"] == "Some description"
    valid_fieldnames = {f["name"] for f in ticket.fields}
    current_fieldnames = set(ticket.values)
    assert current_fieldnames - valid_fieldnames == set()


def test_mime_meta_characters_in_from_header(notification_env):
    """MIME encoding with meta characters in From header"""

    config.set("notification", "smtp_from", "trac@example.com")
    config.set("notification", "mime_encoding", "base64")
    ticket = insert_ticket(reporter="joeuser", summary="This is a summary")

    def notify(from_name):
        config.set("notification", "smtp_from_name", from_name)
        notify_ticket_created(ticket)
        message = smtpd.get_message()
        headers, body = parse_smtp_message(message, decode=False)
        return message, headers, body

    _message, headers, _body = notify("Träc")
    assert headers["From"] in (
        "=?utf-8?b?VHLDpGM=?= <trac@example.com>",
        "=?utf-8?q?Tr=C3=A4c?= <trac@example.com>",
    )
    _message, headers, _body = notify("Trac\\")
    assert headers["From"] == r'"Trac\\" <trac@example.com>'
    _message, headers, _body = notify('Trac"')
    assert headers["From"] == r'"Trac\"" <trac@example.com>'
    _message, headers, _body = notify("=?utf-8?q?e_?=")
    assert headers["From"] == (
        "=?utf-8?b?PeKAiz91dGYtOD9xP2VfPz0=?= <trac@example.com>"
    )


def test_mime_meta_characters_in_subject_header(notification_env):
    """MIME encoding with meta characters in Subject header"""

    config.set("notification", "smtp_from", "trac@example.com")
    config.set("notification", "mime_encoding", "base64")
    summary = "=?utf-8?q?e_?="
    ticket = insert_ticket(reporter="joeuser", summary=summary)
    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)
    assert headers["Subject"] == "[TracTest] #1: =\u200b?utf-8?q?e_?="
    assert "\nSubject: [TracTest] #1: =?utf-8?b?PeKAiz91dGYtOD9xP2VfPz0=?=" in message


def test_mail_headers(notification_env):
    def validates(headers):
        assert headers.get("X-URL") == "http://localhost/project.url"
        assert headers.get("X-Trac-Realm") == "ticket"
        assert headers.get("X-Trac-Ticket-ID") == str(ticket.id)

    when = datetime(2015, 1, 1, tzinfo=utc)
    ticket = insert_ticket(reporter="joeuser", summary="Summary", when=when)
    notify_ticket_created(ticket)
    headers, _body = parse_smtp_message(smtpd.get_message())
    validates(headers)
    assert headers.get("X-Trac-Ticket-URL") == (
        f"http://localhost/trac/ticket/{ticket.id}"
    )

    ticket.save_changes(comment="New comment 1", when=when + timedelta(days=1))
    notify_ticket_changed(ticket)
    headers, _body = parse_smtp_message(smtpd.get_message())
    validates(headers)
    assert headers.get("X-Trac-Ticket-URL") == (
        f"http://localhost/trac/ticket/{ticket.id}#comment:1"
    )

    ticket.save_changes(
        comment="Reply to comment:1", replyto="1", when=when + timedelta(days=2)
    )
    notify_ticket_changed(ticket)
    headers, _body = parse_smtp_message(smtpd.get_message())
    validates(headers)
    assert headers.get("X-Trac-Ticket-URL") == (
        f"http://localhost/trac/ticket/{ticket.id}#comment:2"
    )


def test_property_change_author_is_obfuscated(notification_env):
    ticket = insert_ticket(
        reporter="user2@d.com",
        summary="Summary",
        owner="user1@d.com",
        cc="user3@d.com, user4@d.com",
    )
    ticket["owner"] = "user2@d.com"
    ticket["reporter"] = "user1@d.com"
    ticket["cc"] = "user4@d.com"
    ticket.save_changes("user0@d.com", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by user0@…)" in body
    assert "* owner:  user1@… => user2@…\n" in body
    assert "* reporter:  user2@… => user1@…\n" in body
    assert "* cc: user3@… (removed)\n" in body


def test_comment_change_author_is_obfuscated(notification_env):
    ticket = insert_ticket(reporter="joeuser", summary="Summary")
    ticket.save_changes("user@d.com", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Comment (by user@…)" in body


def test_property_change_author_is_not_obfuscated(notification_env):
    config.set("trac", "show_email_addresses", True)
    config.set("trac", "show_full_names", False)
    ticket = insert_ticket(
        reporter="user2@d.com",
        summary="Summary",
        owner="user1@d.com",
        cc="user3@d.com, user4@d.com",
    )
    ticket["owner"] = "user2@d.com"
    ticket["reporter"] = "user1@d.com"
    ticket["cc"] = "user4@d.com"
    ticket.save_changes("user0@d.com", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by user0@d.com)" in body
    assert "* owner:  user1@d.com => user2@d.com\n" in body
    assert "* reporter:  user2@d.com => user1@d.com\n" in body
    assert "* cc: user3@d.com (removed)\n" in body


def test_comment_author_is_not_obfuscated(notification_env):
    config.set("trac", "show_email_addresses", True)
    config.set("trac", "show_full_names", False)
    ticket = insert_ticket(reporter="joeuser", summary="Summary")
    ticket.save_changes("user@d.com", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Comment (by user@d.com)" in body


def test_property_change_author_full_name(notification_env, insert_users):
    config.set("trac", "show_email_addresses", True)
    insert_users(
        [
            ("user0", "Ußęr0", "user0@d.org"),
            ("user1", "Ußęr1", "user1@d.org"),
            ("user2", "Ußęr2", "user2@d.org"),
            ("user3", "Ußęr3", "user3@d.org"),
            ("user4", "Ußęr4", "user4@d.org"),
        ]
    )
    ticket = insert_ticket(
        reporter="user2", summary="Summary", owner="user1", cc="user3, user4"
    )
    ticket["owner"] = "user2"
    ticket["reporter"] = "user1"
    ticket["cc"] = "user4"
    ticket.save_changes("user0", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by Ußęr0)" in body
    assert "* owner:  Ußęr1 => Ußęr2\n" in body
    assert "* reporter:  Ußęr2 => Ußęr1\n" in body
    assert "* cc: Ußęr3 (removed)\n" in body


def test_comment_author_full_name(notification_env, insert_users):
    config.set("trac", "show_email_addresses", True)
    insert_users([("user", "Thę Ußęr", "user@domain.org")])
    ticket = insert_ticket(reporter="joeuser", summary="Summary")
    ticket.save_changes("user", "The comment")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Comment (by Thę Ußęr)" in body


# -- FormatSubjectTestCase

CUSTOM_TEMPLATE = """\
${prefix} (${
   'new' if not changes
   else ticket.resolution if ticket.status == 'closed'
   else ticket.status if 'status' in changes.fields
   else 'commented' if 'comment' in changes.fields
                       and changes.fields['comment']['new']
   else 'updated'
}) #${ticket.id}: ${summary}"""


@pytest.fixture
def subject_env(db):
    TicketNotificationSystem().environment_created()
    config.set("project", "name", "TracTest")
    config.set("notification", "smtp_enabled", "true")


def _insert_subject_ticket():
    return insert_ticket(
        reporter="user@domain.com",
        summary="The summary",
        description="The description",
    )


def test_format_subject_new_ticket(subject_env):
    ticket = _insert_subject_ticket()

    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "[TracTest] #1: The summary"


def test_format_subject_ticket_change(subject_env):
    ticket = _insert_subject_ticket()
    ticket["description"] = "The changed description"
    ticket.save_changes(author="user@domain.com")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "Re: [TracTest] #1: The summary"


def test_format_subject_ticket_summary_changed(subject_env):
    ticket = _insert_subject_ticket()
    ticket["summary"] = "The changed summary"
    ticket.save_changes(author="user@domain.com")

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == (
        "Re: [TracTest] #1: The changed summary (was: The summary)"
    )


def test_format_subject_custom_template_new_ticket(subject_env):
    """Format subject with a custom template for a new ticket."""
    ticket = _insert_subject_ticket()
    config.set("notification", "ticket_subject_template", CUSTOM_TEMPLATE)

    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "[TracTest] (new) #1: The summary"


def test_format_subject_custom_template_changed_ticket(subject_env):
    """Format subject with a custom template for a ticket with
    a changed property.
    """
    ticket = _insert_subject_ticket()
    ticket["description"] = "The changed description"
    ticket.save_changes(author="user@domain.com")
    config.set("notification", "ticket_subject_template", CUSTOM_TEMPLATE)

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "Re: [TracTest] (updated) #1: The summary"


def test_format_subject_custom_template_commented_ticket(subject_env):
    """Format subject with a custom template for a ticket with
    a changed property and a comment.
    """
    ticket = _insert_subject_ticket()
    ticket["description"] = "The changed description"
    ticket.save_changes(author="user@domain.com", comment="the comment")
    config.set("notification", "ticket_subject_template", CUSTOM_TEMPLATE)

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "Re: [TracTest] (commented) #1: The summary"


def test_format_subject_custom_template_status_changed_ticket(subject_env):
    """Format subject with a custom template for a ticket with
    changed status.
    """
    ticket = _insert_subject_ticket()
    ticket["status"] = "accepted"
    ticket.save_changes(author="user@domain.com")
    config.set("notification", "ticket_subject_template", CUSTOM_TEMPLATE)

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "Re: [TracTest] (accepted) #1: The summary"


def test_format_subject_custom_template_closed_ticket(subject_env):
    """Format subject with a custom template for a closed ticket."""
    ticket = _insert_subject_ticket()
    ticket["status"] = "closed"
    ticket["resolution"] = "worksforme"
    ticket.save_changes(author="user@domain.com")
    config.set("notification", "ticket_subject_template", CUSTOM_TEMPLATE)

    notify_ticket_changed(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "Re: [TracTest] (worksforme) #1: The summary"


def test_format_subject_custom_template_with_hash(subject_env):
    """Format subject with a custom template with leading #."""
    ticket = _insert_subject_ticket()
    config.set("notification", "ticket_subject_template", "#${ticket.id}: ${summary}")

    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "#1: The summary"


def test_format_subject_custom_template_with_double_hash(subject_env):
    """Format subject with a custom template with leading ##."""
    ticket = _insert_subject_ticket()
    config.set(
        "notification",
        "ticket_subject_template",
        "##${prefix}## #${ticket.id}: ${summary}",
    )

    notify_ticket_created(ticket)
    message = smtpd.get_message()
    headers, _body = parse_smtp_message(message)

    assert headers["Subject"] == "##[TracTest]## #1: The summary"


# -- AttachmentNotificationTestCase


@pytest.fixture
def attachment_env(default_data, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "files"
    config_smtp()
    config_subscriber(reporter=True)


def _insert_attachment(author):
    from tracjo.attachments.models import Attachment

    ticket = insert_ticket(summary="Ticket summary", reporter=author)
    attachment = Attachment.fetch("ticket", ticket.id)
    attachment.description = "The attachment description"
    attachment.author = author
    attachment.insert("foo.txt", io.BytesIO(), 1)
    return attachment


def test_ticket_notify_attachment_enabled_attachment_added(attachment_env):
    _insert_attachment("user@example.com")

    message = smtpd.get_message()
    headers, body = parse_smtp_message(message)

    assert "Re: [TracTest] #1: Ticket summary" in headers["Subject"]
    assert ' * Attachment "foo.txt" added' in body
    assert "The attachment description" in body


def test_ticket_notify_attachment_enabled_attachment_removed(attachment_env):
    attachment = _insert_attachment("user@example.com")
    attachment.delete()

    message = smtpd.get_message()
    headers, body = parse_smtp_message(message)

    assert "Re: [TracTest] #1: Ticket summary" in headers["Subject"]
    assert ' * Attachment "foo.txt" removed' in body
    assert "The attachment description" in body


def test_author_is_obfuscated(attachment_env):
    config.set("trac", "show_email_addresses", False)
    config.set("trac", "show_full_names", False)
    _insert_attachment("user@example.com")

    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by user@…)" in body


def test_author_is_not_obfuscated(attachment_env):
    config.set("trac", "show_email_addresses", True)
    config.set("trac", "show_full_names", False)
    _insert_attachment("user@example.com")

    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by user@example.com)" in body


def test_author_full_name(attachment_env, insert_users):
    config.set("trac", "show_email_addresses", True)
    insert_users([("user", "Thę Ußęr", "user@domain.org")])
    _insert_attachment("user")

    message = smtpd.get_message()
    body = parse_smtp_message(message)[1]

    assert "Changes (by Thę Ußęr)" in body


# -- BatchTicketNotificationTestCase


@pytest.fixture
def batch_tickets(default_data):
    config_smtp()
    config.set("project", "url", "http://localhost/project.url")

    tktids = []
    for _n in range(2):
        for priority in (
            "",
            "blah",
            "blocker",
            "critical",
            "major",
            "minor",
            "trivial",
        ):
            idx = len(tktids)
            owner = "owner@example.org" if idx == 0 else "anonymous"
            reporter = "reporter@example.org" if idx == 1 else "anonymous"
            cc = "cc1@example.org, cc2@example.org" if idx == 2 else ""
            when = datetime(2001, 7, 12, 12, 34, idx, 0, utc)
            ticket = insert_ticket(
                summary=f"Summary {priority}:{idx}",
                priority=priority,
                owner=owner,
                reporter=reporter,
                cc=cc,
                when=when,
            )
            tktids.append(ticket.id)
    tktids.reverse()
    config_subscriber(updater=True, reporter=True)
    return tktids


def _change_tickets(tktids, author, new_values, comment, when=None):
    from django.db import transaction

    if when is None:
        when = datetime(2016, 8, 21, 12, 34, 56, 987654, utc)
    with transaction.atomic():
        for tktid in tktids:
            t = Ticket.fetch(tktid)
            for name, value in new_values.items():
                t[name] = value
            t.save_changes(author, comment, when=when)
    return BatchTicketChangeEvent(tktids, when, author, comment, new_values, "leave")


def _notify(event):
    smtpd.cleanup()
    NotificationSystem().notify(event)
    recipients = sorted(smtpd.get_recipients())
    sender = smtpd.get_sender()
    message = smtpd.get_message()
    headers, body = parse_smtp_message(message)
    body = body.splitlines()
    return recipients, sender, message, headers, body


def test_batchmod_notify(batch_tickets):
    tktids = batch_tickets
    assert min(tktids) == 1
    assert max(tktids) == 14
    new_values = {"milestone": "milestone1"}
    author = "author@example.org"
    comment = "batch-modify"
    when = datetime(2016, 8, 21, 12, 34, 56, 987654, utc)
    event = _change_tickets(tktids, author, new_values, comment, when)

    recipients, sender, _message, headers, body = _notify(event)

    assert recipients == [
        "author@example.org",
        "cc1@example.org",
        "cc2@example.org",
        "reporter@example.org",
    ]
    assert sender == "trac@localhost"
    assert "Date" in headers
    assert headers["Subject"] == (
        "[TracTest] Batch modify: #3, #10, #4, #11, #5, #12, #6, #13, #7, #14, ..."
    )
    assert headers["From"] == "TracTest <trac@localhost>"
    assert headers["Message-ID"] == "<078.0b9de298f9080302285a0e333c75dd47@localhost>"
    assert (
        "Batch modification to #3, #10, #4, #11, #5, #12, #6, "
        "#13, #7, #14, #1, #2, #8, #9 by author@example.org:" in body
    )
    assert "-- " in body
    assert (
        "Tickets URL: <http://example.org/trac.cgi/query?id=3"
        "%2C10%2C4%2C11%2C5%2C12%2C6%2C13%2C7%2C14%2C1%2C2%2C8"
        "%2C9>" in body
    )


def test_batch_format_subject_custom_template_with_hash(batch_tickets):
    """Format subject with a custom template with leading #."""
    config.set("notification", "batch_subject_template", "#${prefix}# Batch modify")

    event = _change_tickets(
        batch_tickets,
        author="author@example.org",
        new_values={"milestone": "milestone1"},
        comment="batch-modify",
    )

    _recipients, _sender, _message, headers, _body = _notify(event)

    assert headers["Subject"] == "#[TracTest]# Batch modify"


def test_batch_format_subject_custom_template_with_double_hash(batch_tickets):
    """Format subject with a custom template with leading ##."""
    config.set("notification", "batch_subject_template", "##${prefix}## Batch modify")

    event = _change_tickets(
        batch_tickets,
        author="author@example.org",
        new_values={"milestone": "milestone1"},
        comment="batch-modify",
    )

    _recipients, _sender, _message, headers, _body = _notify(event)

    assert headers["Subject"] == "##[TracTest]## Batch modify"


# -- The bodies, compared with Trac's (not in Trac's tests)
#
# The expected bodies were written by Trac 1.6 for the same scenarios
# (EnvironmentStub(default_data=True) and TicketFormatter(env).format()).


class _FakeAttachment:
    filename = "foo.txt"
    description = "The attachment description"
    author = "user@example.com"


def _body_scenarios():
    from tracjo.tickets.notification import TicketFormatter

    config.set("project", "name", "TracTest")
    config.set("project", "url", "http://localhost/project.url")
    config.set("project", "descr", "The project description")
    formatter = TicketFormatter()
    bodies = {}
    t0 = datetime(2020, 1, 2, 3, 4, 5, 678901, utc)

    def body(event):
        return formatter.format("email", "text/plain", event).decode("utf-8")

    def when(n):
        return t0 + timedelta(seconds=n)

    t = insert_ticket(
        reporter="joe@example.org",
        owner="jim",
        summary="The summary of the ticket",
        description="A description\n\nwith two paragraphs which are long enough "
        "to be wrapped by the formatter of the notifications.",
        cc="a@example.org, b@example.org",
        when=when(0),
    )
    bodies["created"] = body(TicketChangeEvent("created", t, t["time"], t["reporter"]))
    # fields and comment
    t["owner"] = "bob"
    t["priority"] = "critical"
    t["cc"] = "b@example.org, c@example.org"
    t.save_changes("alice", "A comment\nover two lines", when=when(1))
    bodies["fields_comment"] = body(TicketChangeEvent("changed", t, when(1), "alice"))
    # description only
    t["description"] = "A new description"
    t.save_changes("alice", None, when=when(2))
    bodies["descr_only"] = body(TicketChangeEvent("changed", t, when(2), "alice"))
    # description and comment
    t["description"] = "Another description\nwith lines"
    t.save_changes("bob", "Why", when=when(3))
    bodies["descr_comment"] = body(TicketChangeEvent("changed", t, when(3), "bob"))
    # comment only
    t.save_changes("carl", "Only a comment", when=when(4))
    bodies["comment_only"] = body(TicketChangeEvent("changed", t, when(4), "carl"))
    # description and fields, no comment
    t["description"] = "Third description"
    t["keywords"] = "kw1 kw2"
    t.save_changes("dave", None, when=when(5))
    bodies["descr_fields"] = body(TicketChangeEvent("changed", t, when(5), "dave"))
    # long values
    t["keywords"] = "x" * 60 + " " + "y" * 30
    t.save_changes("eve", None, when=when(6))
    bodies["long_value"] = body(TicketChangeEvent("changed", t, when(6), "eve"))

    attachment = _FakeAttachment()
    event = TicketChangeEvent(
        "attachment added", t, None, t["reporter"], attachment=attachment
    )
    bodies["attachment"] = body(event)
    attachment.description = ""
    event = TicketChangeEvent(
        "attachment deleted", t, None, t["reporter"], attachment=attachment
    )
    bodies["attachment_nodescr"] = body(event)

    t2 = insert_ticket(
        reporter="joe", summary="Second", when=when(10), priority="blocker"
    )
    event = BatchTicketChangeEvent(
        [t.id, t2.id],
        when(11),
        "author@example.org",
        "batch comment",
        {"milestone": "milestone1", "keywords": "k"},
        "leave",
    )
    bodies["batch"] = body(event)
    event = BatchTicketChangeEvent(
        [t.id, t2.id], None, "author@example.org", "", {"milestone": "milestone2"}, None
    )
    bodies["batch_bare"] = body(event)
    # new ticket without description
    t3 = insert_ticket(reporter="joe", summary="No description", when=when(20))
    bodies["created_nodescr"] = body(
        TicketChangeEvent("created", t3, t3["time"], "joe")
    )
    return bodies


#: The bodies Trac 1.6 writes for the scenarios of `_body_scenarios`.
TRAC_BODIES = {
    "attachment": (
        "#1: The summary of the ticket\n"
        "-------------------------+-------------------------------------------------\n"
        "Reporter:  joe@…         |     Owner:  bob\n"
        "    Type:  defect        |    Status:  new\n"
        "Priority:  critical      |  Keywords:\n"
        "                         |  "
        "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n"
        "                         |  yyyyyyyyyyyyyyyyyyyyyyyyyyyyyy\n"
        "-------------------------+-------------------------------------------------\n"
        "Changes (by user@…):\n"
        "\n"
        ' * Attachment "foo.txt" added.\n'
        "\n"
        " The attachment description\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "attachment_nodescr": (
        "#1: The summary of the ticket\n"
        "-------------------------+-------------------------------------------------\n"
        "Reporter:  joe@…         |     Owner:  bob\n"
        "    Type:  defect        |    Status:  new\n"
        "Priority:  critical      |  Keywords:\n"
        "                         |  "
        "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n"
        "                         |  yyyyyyyyyyyyyyyyyyyyyyyyyyyyyy\n"
        "-------------------------+-------------------------------------------------\n"
        "Changes (by user@…):\n"
        "\n"
        ' * Attachment "foo.txt" removed.\n'
        "\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "batch": (
        "Batch modification to #2, #1 by author@example.org:\n"
        "milestone to milestone1\n"
        "keywords to k\n"
        "Action: leave\n"
        "Comment:\n"
        "batch comment\n"
        "-- \n"
        "Tickets URL: <http://example.org/trac.cgi/query?id=2%2C1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "batch_bare": (
        "Batch modification to #2, #1 by author@example.org:\n"
        "milestone to milestone2\n"
        "-- \n"
        "Tickets URL: <http://example.org/trac.cgi/query?id=2%2C1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "comment_only": (
        "#1: The summary of the ticket\n"
        "---------------------+--------------\n"
        "Reporter:  joe@…     |   Owner:  bob\n"
        "    Type:  defect    |  Status:  new\n"
        "Priority:  critical  |\n"
        "---------------------+--------------\n"
        "Comment (by carl):\n"
        "\n"
        " Only a comment\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:4>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "created": (
        "#1: The summary of the ticket\n"
        "-------------------+--------------\n"
        "Reporter:  joe@…   |   Owner:  jim\n"
        "    Type:  defect  |  Status:  new\n"
        "Priority:  major   |\n"
        "-------------------+--------------\n"
        " A description\n"
        "\n"
        " with two paragraphs which are long enough to be wrapped by the formatter\n"
        " of the notifications.\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "created_nodescr": (
        "#3: No description\n"
        "-------------------+----------------------\n"
        "Reporter:  joe     |   Owner:  < default >\n"
        "    Type:  defect  |  Status:  new\n"
        "Priority:  major   |\n"
        "-------------------+----------------------\n"
        "\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/3>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "descr_comment": (
        "#1: The summary of the ticket\n"
        "---------------------+--------------\n"
        "Reporter:  joe@…     |   Owner:  bob\n"
        "    Type:  defect    |  Status:  new\n"
        "Priority:  critical  |\n"
        "---------------------+--------------\n"
        "\n"
        "Old description:\n"
        "\n"
        "> A new description\n"
        "\n"
        "New description:\n"
        "\n"
        " Another description\n"
        " with lines\n"
        "\n"
        "--\n"
        "Comment (by bob):\n"
        "\n"
        " Why\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:3>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "descr_fields": (
        "#1: The summary of the ticket\n"
        "---------------------+--------------------\n"
        "Reporter:  joe@…     |     Owner:  bob\n"
        "    Type:  defect    |    Status:  new\n"
        "Priority:  critical  |  Keywords:  kw1 kw2\n"
        "---------------------+--------------------\n"
        "Changes (by dave):\n"
        "\n"
        " * keywords:   => kw1 kw2\n"
        "\n"
        "\n"
        "Old description:\n"
        "\n"
        "> Another description\n"
        "> with lines\n"
        "\n"
        "New description:\n"
        "\n"
        " Third description\n"
        "\n"
        "--\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:5>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "descr_only": (
        "#1: The summary of the ticket\n"
        "---------------------+--------------\n"
        "Reporter:  joe@…     |   Owner:  bob\n"
        "    Type:  defect    |  Status:  new\n"
        "Priority:  critical  |\n"
        "---------------------+--------------\n"
        "Description changed by alice:\n"
        "\n"
        "Old description:\n"
        "\n"
        "> A description\n"
        ">\n"
        "> with two paragraphs which are long enough to be wrapped by the formatter\n"
        "> of the notifications.\n"
        "\n"
        "New description:\n"
        "\n"
        " A new description\n"
        "\n"
        "--\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:2>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "fields_comment": (
        "#1: The summary of the ticket\n"
        "---------------------+--------------\n"
        "Reporter:  joe@…     |   Owner:  bob\n"
        "    Type:  defect    |  Status:  new\n"
        "Priority:  critical  |\n"
        "---------------------+--------------\n"
        "Changes (by alice):\n"
        "\n"
        " * cc: a@… (removed)\n"
        " * cc: c@… (added)\n"
        " * owner:  jim => bob\n"
        " * priority:  major => critical\n"
        "\n"
        "Comment:\n"
        "\n"
        " A comment\n"
        " over two lines\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:1>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
    "long_value": (
        "#1: The summary of the ticket\n"
        "-------------------------+-------------------------------------------------\n"
        "Reporter:  joe@…         |     Owner:  bob\n"
        "    Type:  defect        |    Status:  new\n"
        "Priority:  critical      |  Keywords:\n"
        "                         |  "
        "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n"
        "                         |  yyyyyyyyyyyyyyyyyyyyyyyyyyyyyy\n"
        "-------------------------+-------------------------------------------------\n"
        "Changes (by eve):\n"
        "\n"
        " * keywords:  kw1 kw2 =>\n"
        "     xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n"
        "     yyyyyyyyyyyyyyyyyyyyyyyyyyyyyy\n"
        "\n"
        "-- \n"
        "Ticket URL: <http://example.org/trac.cgi/ticket/1#comment:6>\n"
        "TracTest <http://localhost/project.url>\n"
        "The project description"
    ),
}


def test_bodies_are_trac_bodies(default_data):
    bodies = _body_scenarios()
    assert sorted(bodies) == sorted(TRAC_BODIES)
    for name, expected in TRAC_BODIES.items():
        assert bodies[name] == expected, name


# -- The ticket pages and the attachments (not in Trac's tests)


def _post_ticket_change(ticket, authname, **args):
    from tracjo.utils.datefmt import to_utimestamp
    from tracjo.web.testing import MockPerm, MockRequest

    view_time = str(to_utimestamp(ticket["changetime"]))
    args = {
        "id": str(ticket.id),
        "action": "leave",
        "view_time": view_time,
        "start_time": view_time,
        **args,
    }
    req = MockRequest(
        method="POST", path_info=f"/ticket/{ticket.id}", authname=authname, args=args
    )
    req.perm = MockPerm()
    return req


def test_ticket_pages_notify(recipient_env):
    """Creating and changing a ticket through the ticket pages sends the
    notifications (`TicketModule._notify`)."""
    from tracjo.tickets.web_ui import TicketModule
    from tracjo.web.testing import MockRequest

    config_subscriber(reporter=True)
    req = MockRequest(
        method="POST",
        path_info="/newticket",
        authname="joe",
        args={
            "field_summary": "The summary",
            "field_reporter": "jim@example.org",
            "submit": "1",
        },
    )
    TicketModule().process_request(req)
    assert smtpd.get_recipients() == ["jim@example.org"]
    headers, body = parse_smtp_message(smtpd.get_message())
    assert headers["Subject"] == "[TracTest] #1: The summary"
    assert headers["X-Trac-Ticket-URL"] == "http://example.org/trac.cgi/ticket/1"

    smtpd.cleanup()
    ticket = Ticket.fetch(1)
    req = _post_ticket_change(ticket, "joe", comment="A comment", submit="1")
    TicketModule().process_request(req)
    assert smtpd.get_recipients() == ["jim@example.org"]
    headers, body = parse_smtp_message(smtpd.get_message())
    assert headers["Subject"] == "Re: [TracTest] #1: The summary"
    assert headers["X-Trac-Ticket-URL"] == (
        "http://example.org/trac.cgi/ticket/1#comment:1"
    )
    assert "Comment (by joe):\n\n A comment\n" in body
    assert [str(w) for w in req.chrome["warnings"]] == []


def test_ticket_pages_report_notification_errors(recipient_env):
    """A notification that fails is a warning; the ticket is created."""
    from tracjo.tickets.web_ui import TicketModule
    from tracjo.web.testing import MockRequest

    config_subscriber(reporter=True)
    config.set("notification", "mime_encoding", "invalid")
    req = MockRequest(
        method="POST",
        path_info="/newticket",
        authname="joe",
        args={
            "field_summary": "The summary",
            "field_reporter": "jim@example.org",
            "submit": "1",
        },
    )
    TicketModule().process_request(req)
    assert Ticket.fetch(1)["summary"] == "The summary"
    assert smtpd.get_message() is None
    assert [str(w) for w in req.chrome["warnings"]] == [
        "The ticket has been created, but an error occurred while sending "
        "notifications: Invalid email encoding setting: invalid"
    ]


def test_attachment_notifier_disabled(attachment_env):
    from tracjo.core.components import registry
    from tracjo.tickets.notification import TicketAttachmentNotifier

    registry.disable_component(TicketAttachmentNotifier)
    _insert_attachment("user@example.com")
    assert smtpd.get_message() is None


def test_attachments_deleted_with_their_ticket(attachment_env):
    """The attachments of a deleted ticket are deleted once the ticket is
    gone: Trac notifies them, there is no ticket to notify here."""
    attachment = _insert_attachment("user@example.com")
    smtpd.cleanup()
    Ticket.fetch(attachment.parent_id).delete()
    assert smtpd.get_message() is None
    assert not Ticket.objects.exists()
