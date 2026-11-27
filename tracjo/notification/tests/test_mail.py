"""Tests of the e-mail distribution (ported from
``trac/notification/tests/mail.py``), and of the e-mail senders (from
``trac/tests/notification.py``, adapted to Django's mailers).

The sessions that Trac's tests create (``DetachedSession``) are the
attributes of users (`UserPreferences`), which creates their accounts.
"""

import os
import smtplib
import socket
import sys
from email import message_from_bytes

import pytest
from django.core import mail
from django.core.mail.backends.smtp import EmailBackend as SMTPBackend

from tracjo.accounts.prefs import UserPreferences
from tracjo.core.components import Component, registry
from tracjo.core.config import ConfigurationError, config
from tracjo.notification.api import (
    IEmailAddressResolver,
    IEmailSender,
    INotificationFormatter,
    INotificationSubscriber,
    NotificationEvent,
    NotificationSystem,
)
from tracjo.notification.mail import (
    ComposedEmailMessage,
    RecipientMatcher,
    SendmailEmailSender,
    SmtpEmailSender,
    SMTPWithUnicodeCredsFixup,
)
from tracjo.notification.models import Subscription
from tracjo.notification.testing import SMTPThreadedServer
from tracjo.tickets.models import _fixup_cc_list
from tracjo.utils.datefmt import datetime_now, utc
from tracjo.utils.html import escape

pytestmark = pytest.mark.django_db


class _Model:
    realm = "test"

    def __init__(self, text):
        self.text = text


def _add_session(sid, values=None, **attrs):
    session = UserPreferences(sid)
    if values is not None:
        attrs.update(values)
    for name, value in attrs.items():
        session[name] = value
    session.save()


# -- EmailDistributorTestCase


@pytest.fixture
def sender():
    """Trac's ``EnvironmentStub(enable=['trac.*', TestEmailSender,
    TestFormatter, TestSubscriber, TestEmailAddressResolver])``, with the
    configuration of ``EmailDistributorTestCase``; returns the sender."""

    class TestEmailSender(Component, IEmailSender):
        def __init__(self):
            self.history = []

        def send(self, from_addr, recipients, message):
            self.history.append((from_addr, recipients, message_from_bytes(message)))

    class TestFormatter(Component, INotificationFormatter):
        def get_supported_styles(self, transport):
            if transport == "email":
                yield "text/plain", "test"
                yield "text/html", "test"

        def format(self, transport, style, event):
            if transport != "email":
                return None
            text = event.target.text
            if style == "text/plain":
                if "raise-text-plain" in text:
                    raise ValueError()
                return str(text)
            if style == "text/html":
                if "raise-text-html" in text:
                    raise ValueError()
                return f"<p>{escape(text)}</p>"
            return None

    class TestSubscriber(Component, INotificationSubscriber):
        def _find_subscriptions(self):
            klass = self.__class__.__name__
            return Subscription.find_by_class(klass)

        def matches(self, event):
            if event.realm == "test":
                for model in self._find_subscriptions():
                    yield model.subscription_tuple()

        def description(self):
            return self.__class__.__name__

        def requires_authentication(self):
            return False

        def default_subscriptions(self):
            return ()

    class TestEmailAddressResolver(Component, IEmailAddressResolver):
        def get_address_for_session(self, sid, authenticated):
            if authenticated == 1:
                return f"{sid}@example.net"
            return None

    for cls in (
        TestEmailSender,
        TestFormatter,
        TestSubscriber,
        TestEmailAddressResolver,
    ):
        registry.enable_component(cls)

    config.set("notification", "smtp_from", "trac@example.org")
    config.set("notification", "smtp_enabled", "enabled")
    config.set("notification", "smtp_always_cc", "cc@example.org")
    config.set("notification", "smtp_always_bcc", "bcc@example.org")
    config.set("notification", "email_sender", "TestEmailSender")
    config.set(
        "notification",
        "email_address_resolvers",
        "SessionEmailResolver,TestEmailAddressResolver",
    )
    _add_session("foo", email="foo@example.org")
    _add_session("bar", email="bar@example.org", name="Bäŕ's name")
    _add_session("baz", name="Baz")
    _add_session("qux", tz="UTC")
    _add_session("corge", email="corge-mail")
    return TestEmailSender()


def _notify_event(sender, text, category="created", time=None, author=None):
    sender.history[:] = ()
    event = NotificationEvent(
        "test", category, _Model(text), time or datetime_now(utc), author=author
    )
    NotificationSystem().notify(event)


def _add_subscription(**kwargs):
    subscription = {
        "sid": None,
        "authenticated": 1,
        "distributor": "email",
        "format": "text/plain",
        "adverb": "always",
        "class": "TestSubscriber",
    }
    subscription.update(kwargs)
    Subscription.add(subscription)


def test_smtp_disabled(sender):
    config.set("notification", "smtp_enabled", "disabled")
    _add_subscription(sid="foo")
    _add_subscription(sid="bar")
    _notify_event(sender, "blah")
    assert sender.history == []


def _assert_mail(message, content_type, body):
    assert "Bcc" not in message
    assert message.get_content_type() == "multipart/related"
    payload = list(message.get_payload())
    assert [p.get_content_type() for p in payload] == [content_type]
    assert [p.get_payload().rstrip("\n") for p in payload] == [body]


def _assert_alternative_mail(message, body_plain, body_html):
    assert "Bcc" not in message
    assert message.get_content_type() == "multipart/related"
    payload = list(message.get_payload())
    assert [p.get_content_type() for p in payload] == ["multipart/alternative"]
    alternative = list(payload[0].get_payload())
    assert [p.get_content_type() for p in alternative] == ["text/plain", "text/html"]
    assert [p.get_payload().rstrip("\n") for p in alternative] == [
        body_plain,
        body_html,
    ]


def test_plain(sender):
    _add_subscription(sid="foo")
    _add_subscription(sid="bar")
    _add_subscription(sid="baz")
    _add_subscription(sid="qux")
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert set(recipients) == {
        "foo@example.org",
        "bar@example.org",
        "baz@example.net",
        "qux@example.net",
        "cc@example.org",
        "bcc@example.org",
    }
    _assert_mail(message, "text/plain", "blah")


def test_html(sender):
    _add_subscription(sid="foo", format="text/html")
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 2
    for from_addr, recipients, message in history:
        if "foo@example.org" in recipients:
            assert from_addr == "trac@example.org"
            assert recipients == ["foo@example.org"]
            _assert_alternative_mail(message, "blah", "<p>blah</p>")
        if "cc@example.org" in recipients:
            assert from_addr == "trac@example.org"
            assert set(recipients) == {"cc@example.org", "bcc@example.org"}
            _assert_mail(message, "text/plain", "blah")


def test_plain_and_html(sender):
    _add_subscription(sid="foo", format="text/plain")
    _add_subscription(sid="bar", format="text/html")
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 2
    for _from_addr, recipients, message in history:
        if "foo@example.org" in recipients:
            assert set(recipients) == {
                "foo@example.org",
                "cc@example.org",
                "bcc@example.org",
            }
            _assert_mail(message, "text/plain", "blah")
        if "bar@example.org" in recipients:
            assert recipients == ["bar@example.org"]
            _assert_alternative_mail(message, "blah", "<p>blah</p>")


def test_formats_in_session_and_tracini(sender):
    config.set("notification", "smtp_always_cc", "bar,quux")
    config.set("notification", "smtp_always_bcc", "")
    config.set("notification", "default_format.email", "text/html")
    for user in ("foo", "bar", "baz", "qux", "quux"):
        _add_session(user, email=f"{user}@example.org")
    _add_subscription(sid="foo", format="text/plain")
    # bar - no subscriptions
    _add_session("bar", {"notification.format.email": "text/plain"})
    _add_subscription(sid="baz", format="text/plain")
    _add_session("baz", {"notification.format.email": "text/html"})
    _add_subscription(sid="qux", format="text/html")
    _add_session("qux", {"notification.format.email": "text/plain"})
    # quux - no subscriptions and no preferred format in session
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 2
    for from_addr, recipients, message in history:
        assert from_addr == "trac@example.org"
        recipients = sorted(recipients)
        if "bar@example.org" in recipients:
            assert recipients == [
                "bar@example.org",
                "baz@example.org",
                "foo@example.org",
            ]
            _assert_mail(message, "text/plain", "blah")
        if "qux@example.org" in recipients:
            assert recipients == ["quux@example.org", "qux@example.org"]
            _assert_alternative_mail(message, "blah", "<p>blah</p>")


def test_broken_plain_formatter(sender):
    _add_subscription(sid="foo", format="text/plain")
    _add_subscription(sid="bar", format="text/html")
    _notify_event(sender, "raise-text-plain")

    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert recipients == ["bar@example.org"]
    _assert_mail(message, "text/html", "<p>raise-text-plain</p>")


def test_broken_html_formatter(sender):
    _add_subscription(sid="foo", format="text/html")
    _add_subscription(sid="bar", format="text/plain")
    _notify_event(sender, "raise-text-html")

    # fallback to text/plain
    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert set(recipients) == {
        "foo@example.org",
        "bar@example.org",
        "cc@example.org",
        "bcc@example.org",
    }
    _assert_mail(message, "text/plain", "raise-text-html")


def test_broken_plain_and_html_formatter(sender):
    _add_subscription(sid="foo", format="text/plain")
    _add_subscription(sid="bar", format="text/html")
    _notify_event(sender, "raise-text-plain raise-text-html")

    history = sender.history
    assert history == []


def test_username_in_always_cc(sender):
    config.set("notification", "smtp_always_cc", "foo, cc@example.org")
    config.set("notification", "smtp_always_bcc", "bar, foo, bcc@example.org")
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert set(recipients) == {
        "foo@example.org",
        "bar@example.org",
        "cc@example.org",
        "bcc@example.org",
    }
    assert message["Cc"] == "cc@example.org, foo@example.org"
    assert message["Bcc"] is None
    _assert_mail(message, "text/plain", "blah")


def test_from_author_disabled(sender):
    config.set("notification", "smtp_from_author", "disabled")
    _add_subscription(sid="bar")

    _notify_event(sender, "blah", author="bar")
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "My Project <trac@example.org>"
    assert len(history) == 1

    _notify_event(sender, "blah", author=None)
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "My Project <trac@example.org>"
    assert len(history) == 1

    config.set("notification", "smtp_from_name", "Trac")
    _notify_event(sender, "blah", author=None)
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "Trac <trac@example.org>"
    assert len(history) == 1


def test_from_author_enabled(sender):
    config.set("notification", "smtp_from_author", "enabled")
    _add_subscription(sid="foo")
    _add_subscription(sid="bar")

    _notify_event(sender, "blah", author="bar")
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "bar@example.org"
    assert message["From"] == "=?utf-8?b?QsOkxZUncw==?= name <bar@example.org>"
    assert len(history) == 1

    _notify_event(sender, "blah", author="foo")
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "foo@example.org"
    assert message["From"] == "foo@example.org"
    assert len(history) == 1

    _notify_event(sender, "blah", author=None)
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "My Project <trac@example.org>"
    assert len(history) == 1

    config.set("notification", "smtp_from_name", "Trac")
    _notify_event(sender, "blah", author=None)
    history = sender.history
    assert history != []
    from_addr, _recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "Trac <trac@example.org>"
    assert len(history) == 1


def test_ignore_domains(sender):
    config.set("notification", "smtp_always_cc", "cc@example.org, cc@example.net")
    config.set("notification", "smtp_always_bcc", "bcc@example.org, bcc@example.net")
    config.set("notification", "ignore_domains", "example.org, example.com")

    _add_subscription(sid="foo")
    _add_subscription(sid="bar")
    _add_subscription(sid="baz")
    _add_subscription(sid="qux")
    _notify_event(sender, "blah")

    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, _message = history[0]
    assert from_addr == "trac@example.org"
    assert set(recipients) == {
        "baz@example.net",
        "qux@example.net",
        "cc@example.net",
        "bcc@example.net",
    }


def _test_without_domain(sender, use_short_addr="disabled", smtp_default_domain=""):
    config.set("notification", "use_short_addr", use_short_addr)
    config.set("notification", "smtp_default_domain", smtp_default_domain)
    config.set("notification", "smtp_from", "from-trac")
    config.set("notification", "smtp_always_cc", "qux, cc@example.org")
    config.set("notification", "smtp_always_bcc", "bcc1@example.org, bcc2")
    config.set("notification", "email_address_resolvers", "SessionEmailResolver")
    _add_subscription(sid="foo")
    _add_subscription(sid="baz")
    _add_subscription(sid="corge")
    _notify_event(sender, "blah")
    history = sender.history
    assert history != []
    assert len(history) == 1
    return history


def _assert_equal_sets(expected, actual):
    expected = set(expected)
    actual = set(actual)
    if expected != actual:
        pytest.fail(f"{expected - actual!r} != {actual - expected!r}")


def _cclist(cc):
    return _fixup_cc_list(cc).split(", ")


def test_use_short_addr(sender):
    history = _test_without_domain(sender, use_short_addr="enabled")
    from_addr, recipients, message = history[0]
    assert from_addr == "from-trac"
    assert message["From"] == "My Project <from-trac>"
    _assert_equal_sets(
        [
            "qux",
            "cc@example.org",
            "bcc1@example.org",
            "bcc2",
            "foo@example.org",
            "baz",
            "corge-mail",
        ],
        recipients,
    )
    _assert_equal_sets(["qux", "cc@example.org"], _cclist(message["Cc"]))


def test_smtp_default_domain(sender):
    history = _test_without_domain(sender, smtp_default_domain="example.com")
    from_addr, recipients, message = history[0]
    assert from_addr == "from-trac@example.com"
    assert message["From"] == "My Project <from-trac@example.com>"
    _assert_equal_sets(
        [
            "qux@example.com",
            "cc@example.org",
            "bcc1@example.org",
            "bcc2@example.com",
            "foo@example.org",
            "baz@example.com",
            "corge-mail@example.com",
        ],
        recipients,
    )
    _assert_equal_sets(["qux@example.com", "cc@example.org"], _cclist(message["Cc"]))


def test_username_is_email(sender):
    config.set("notification", "email_address_resolvers", "SessionEmailResolver")
    _add_session(sid="foo@example.com")
    _add_session(sid="bar@example.com", email="foo@bar.example.org")
    _add_subscription(sid="foo@example.com")
    _add_subscription(sid="bar@example.com")
    _add_subscription(sid="baz@example.com")  # no session
    _notify_event(sender, "blah")
    history = sender.history
    assert history != []
    assert len(history) == 1
    from_addr, recipients, message = history[0]
    assert from_addr == "trac@example.org"
    assert message["From"] == "My Project <trac@example.org>"
    assert set(recipients) == {
        "foo@example.com",
        "foo@bar.example.org",
        "baz@example.com",
        "cc@example.org",
        "bcc@example.org",
    }
    _assert_equal_sets(["cc@example.org"], _cclist(message["Cc"]))


# -- RecipientMatcherTestCase


def _add_matcher_session(sid, values=None, **attrs):
    session = UserPreferences(sid)
    session["(dummy)"] = "x"
    if values is not None:
        attrs.update(values)
    for name, value in attrs.items():
        session[name] = value
    session.save()


def test_match_recipient_empty():
    matcher = RecipientMatcher()
    assert matcher.match_recipient(None) is None
    assert matcher.match_recipient("") is None


def test_match_recipient_anonymous():
    matcher = RecipientMatcher()
    assert matcher.match_recipient("anonymous") is None


def test_match_recipient_address():
    matcher = RecipientMatcher()
    expected = (None, 0, "user@example.org")
    assert matcher.match_recipient("user@example.org") == expected
    assert matcher.match_recipient("<user@example.org>") == expected
    assert matcher.match_recipient("Name name <user@example.org>") == expected
    assert matcher.match_recipient("Námë ńämé <user@example.org>") == expected


def test_match_recipient_admit_domains():
    config.set("notification", "admit_domains", "LOCALDOMAIN")
    _add_matcher_session("user1", email="user1@localhost")
    _add_matcher_session("user2", email="user2@localdomain")
    _add_matcher_session("user3", email="user3@example.org")
    _add_matcher_session("user4@localhost")
    _add_matcher_session("user5@localdomain")
    _add_matcher_session("user6@example.org")
    _add_matcher_session("user7@localhost", email="user7@example.org")
    _add_matcher_session("user8@localdomain", email="user8@localhost")
    _add_matcher_session("user9@example.org", email="user9@localdomain")
    matcher = RecipientMatcher()

    # authenticated users
    assert matcher.match_recipient("user1") is None
    assert matcher.match_recipient("user2") == ("user2", 1, "user2@localdomain")
    assert matcher.match_recipient("user3") == ("user3", 1, "user3@example.org")
    assert matcher.match_recipient("user4@localhost") is None
    assert matcher.match_recipient("user5@localdomain") == (
        "user5@localdomain",
        1,
        "user5@localdomain",
    )
    assert matcher.match_recipient("user6@example.org") == (
        "user6@example.org",
        1,
        "user6@example.org",
    )
    assert matcher.match_recipient("user7@localhost") == (
        "user7@localhost",
        1,
        "user7@example.org",
    )
    assert matcher.match_recipient("user8@localdomain") is None
    assert matcher.match_recipient("user9@example.org") == (
        "user9@example.org",
        1,
        "user9@localdomain",
    )
    # anonymous users
    assert matcher.match_recipient("foobar") is None
    assert matcher.match_recipient("anon@localhost") is None
    assert matcher.match_recipient("anon@localdomain") == (
        None,
        0,
        "anon@localdomain",
    )
    assert matcher.match_recipient("anon@example.org") == (
        None,
        0,
        "anon@example.org",
    )


def test_match_recipient_use_short_addr():
    config.set("notification", "use_short_addr", "enabled")
    _add_matcher_session("user1")
    _add_matcher_session("user2", email="user2-email")
    _add_matcher_session("user3", email="user3@example.org")
    _add_matcher_session("user4@example.org", email="user4")
    matcher = RecipientMatcher()

    assert matcher.match_recipient("user1") == ("user1", 1, "user1")
    assert matcher.match_recipient("user2") == ("user2", 1, "user2-email")
    assert matcher.match_recipient("user3") == ("user3", 1, "user3@example.org")
    assert matcher.match_recipient("user4@example.org") == (
        "user4@example.org",
        1,
        "user4",
    )
    assert matcher.match_recipient("user9") == (None, 0, "user9")


def test_match_recipient_smtp_default_domain():
    config.set("notification", "smtp_default_domain", "default.example.net")
    _add_matcher_session("user1")
    _add_matcher_session("user2", email="user2-email")
    _add_matcher_session("user3", email="user3@example.org")
    _add_matcher_session("user4@example.org", email="user4")
    _add_matcher_session("user5@example.org")
    matcher = RecipientMatcher()

    assert matcher.match_recipient("user1") == (
        "user1",
        1,
        "user1@default.example.net",
    )
    assert matcher.match_recipient("user2") == (
        "user2",
        1,
        "user2-email@default.example.net",
    )
    assert matcher.match_recipient("user3") == ("user3", 1, "user3@example.org")
    assert matcher.match_recipient("user4@example.org") == (
        "user4@example.org",
        1,
        "user4@default.example.net",
    )
    assert matcher.match_recipient("user5@example.org") == (
        "user5@example.org",
        1,
        "user5@example.org",
    )
    assert matcher.match_recipient("user9") == (None, 0, "user9@default.example.net")


def test_match_recipient_ignore_domains():
    config.set("notification", "ignore_domains", "example.net,example.com")
    _add_matcher_session("user1", email="user1@example.org")
    _add_matcher_session("user2", email="user2@example.com")
    _add_matcher_session("user3", email="user3@EXAMPLE.COM")
    _add_matcher_session("user4@example.org")
    _add_matcher_session("user5@example.com")
    _add_matcher_session("user6@EXAMPLE.COM")
    matcher = RecipientMatcher()

    # authenticated users
    assert matcher.match_recipient("user1") == ("user1", 1, "user1@example.org")
    assert matcher.match_recipient("user2") is None
    assert matcher.match_recipient("user3") is None
    assert matcher.match_recipient("user4@example.org") == (
        "user4@example.org",
        1,
        "user4@example.org",
    )
    assert matcher.match_recipient("user5@example.com") is None
    assert matcher.match_recipient("user6@EXAMPLE.COM") is None
    # anonymous users
    assert matcher.match_recipient("anon@example.org") == (
        None,
        0,
        "anon@example.org",
    )
    assert matcher.match_recipient("anon@example.com") is None
    assert matcher.match_recipient("anon@EXAMPLE.COM") is None


# -- SendmailEmailSenderTestCase and SmtpEmailSenderTestCase, from
#    ``trac/tests/notification.py``


MESSAGE = (
    "From: admin@example.com\r\n"
    "To: foo@example.com\r\n"
    "Subject: test mail\r\n"
    "\r\n"
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do\r\n"
    "eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut\r\n"
    "enim ad minim veniam, quis nostrud exercitation ullamco laboris\r\n"
    "nisi ut aliquip ex ea commodo consequat. Duis aute irure dolor in\r\n"
    "reprehenderit in voluptate velit esse cillum dolore eu fugiat\r\n"
    "nulla pariatur. Excepteur sint occaecat cupidatat non proident,\r\n"
    "sunt in culpa qui officia deserunt mollit anim id est laborum."
)


def test_sendmail_path_not_found_raises(tmp_path):
    sender = SendmailEmailSender()
    config.set("notification", "sendmail_path", str(tmp_path / "sendmail"))
    with pytest.raises(ConfigurationError):
        sender.send("admin@domain.com", ["foo@domain.com"], b"")


@pytest.mark.skipif(sys.platform == "win32", reason="needs a shell script")
def test_sendmail(tmp_path):
    """The sendmail program receives the options and the message with
    native line endings (not in Trac's tests)."""
    output = tmp_path / "output"
    script = tmp_path / "sendmail"
    script.write_text(f'#!/bin/sh\necho "$@" > {output}.args\ncat > {output}\n')
    script.chmod(0o755)
    config.set("notification", "sendmail_path", str(script))
    SendmailEmailSender().send(
        "admin@example.com", ["foo@example.com"], MESSAGE.encode("utf-8")
    )
    assert (tmp_path / "output.args").read_text() == (
        "-i -f admin@example.com foo@example.com\n"
    )
    assert output.read_bytes() == MESSAGE.replace("\r\n", os.linesep).encode() + (
        os.linesep.encode()
    )


def test_smtp_through_the_default_mailer():
    """`SmtpEmailSender` hands the message, unchanged, to the default
    mailer (the local memory backend in the tests), with the envelope
    sender and recipients (what ``test_smtp_anonymous`` checks with an
    SMTP server)."""
    SmtpEmailSender().send("admin@example.com", ["foo@example.com"], MESSAGE)
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert isinstance(sent, ComposedEmailMessage)
    assert sent.from_email == "admin@example.com"
    assert set(sent.recipients()) == {"foo@example.com"}
    assert sent.composed == MESSAGE.encode("utf-8") + b"\r\n"
    assert sent.message().as_bytes() == sent.composed
    assert sent.message()["Subject"] == "test mail"


def _smtp_mailer(settings, **options):
    mailer = {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}
    if options:
        mailer["OPTIONS"] = options
    settings.MAILERS = {"default": mailer}


def test_smtp_options_default(settings):
    """Without `OPTIONS` nor options, the defaults of the options apply."""
    _smtp_mailer(settings)
    connection = SmtpEmailSender().get_connection()
    assert isinstance(connection, SMTPBackend)
    assert (connection.host, connection.port) == ("localhost", 25)
    assert (connection.username, connection.password) == (None, None)
    assert (connection.use_tls, connection.use_ssl) == (False, False)


def test_smtp_options_of_the_mailer(settings):
    """The `OPTIONS` of the mailer apply when the options are not set."""
    _smtp_mailer(
        settings,
        host="mail.example.org",
        port=587,
        username="joe",
        password="secret",
        use_tls=True,
        timeout=10,
    )
    connection = SmtpEmailSender().get_connection()
    assert (connection.host, connection.port) == ("mail.example.org", 587)
    assert (connection.username, connection.password) == ("joe", "secret")
    assert (connection.use_tls, connection.use_ssl) == (True, False)
    assert connection.timeout == 10


def test_smtp_options_override_the_mailer(settings):
    """The options that are set replace the `OPTIONS` of the mailer, even
    when set to their default value."""
    _smtp_mailer(
        settings,
        host="mail.example.org",
        port=587,
        username="joe",
        password="secret",
        use_tls=True,
        timeout=10,
    )
    config.set("notification", "smtp_server", "smtp.example.net")
    config.set("notification", "smtp_port", "25")
    config.set("notification", "smtp_user", "jim")
    config.set("notification", "smtp_password", "")
    config.set("notification", "use_tls", "false")
    config.set("notification", "use_ssl", "true")
    connection = SmtpEmailSender().get_connection()
    assert (connection.host, connection.port) == ("smtp.example.net", 25)
    assert (connection.username, connection.password) == ("jim", "")
    assert (connection.use_tls, connection.use_ssl) == (False, True)
    assert connection.timeout == 10


def test_smtp_options_ssl_port(settings):
    """Without a port, SSL connects to Django's default port."""
    _smtp_mailer(settings, use_ssl=True)
    connection = SmtpEmailSender().get_connection()
    assert (connection.port, connection.use_ssl) == (465, True)


def test_smtp_options_unicode_credentials(settings):
    """Credentials that are not ASCII are sent as Trac sends them."""
    _smtp_mailer(settings)
    config.set("notification", "smtp_user", "trácusér")
    config.set("notification", "smtp_password", "paśsẅørd")
    connection = SmtpEmailSender().get_connection()
    assert isinstance(connection, SMTPBackend)
    assert connection.connection_class is SMTPWithUnicodeCredsFixup


def test_smtp_options_ignored_by_other_backends():
    """The local memory mailer of the tests takes no SMTP options."""
    config.set("notification", "smtp_server", "smtp.example.net")
    config.set("notification", "smtp_port", "2525")
    connection = SmtpEmailSender().get_connection()
    assert not isinstance(connection, SMTPBackend)
    assert not hasattr(connection, "host")


def _test_smtp(settings, authmethod=None, user=None, password=None, sent=None):
    """Send `MESSAGE` with Django's SMTP backend to a real SMTP server
    requiring the authentication method given (Trac's ``_test_smtp``);
    `sent` is the password configured, `password` by default."""
    _smtp_mailer(settings)
    smtpd = SMTPThreadedServer(0, authmethod, user, password)
    smtpd.start()
    try:
        config.set("notification", "smtp_server", "127.0.0.1")
        config.set("notification", "smtp_port", str(smtpd.port))
        if authmethod:
            config.set("notification", "smtp_user", user)
            config.set("notification", "smtp_password", sent or password)
        sender = SmtpEmailSender()
        sender.send("admin@example.com", ["foo@example.com"], MESSAGE)
    finally:
        smtpd.stop()

    assert smtpd.get_sender() == "admin@example.com"
    assert set(smtpd.get_recipients()) == {"foo@example.com"}
    assert smtpd.get_message() == MESSAGE


def test_smtp_anonymous(settings):
    _test_smtp(settings)


def test_smtp_auth_plain_with_ascii_creds(settings):
    _test_smtp(settings, "PLAIN", "tracuser", "password")


def test_smtp_auth_plain_with_unicode_creds(settings):
    _test_smtp(settings, "PLAIN", "trácusér", "paśsẅørd")


def test_smtp_auth_login_with_ascii_creds(settings):
    _test_smtp(settings, "LOGIN", "tracuser", "password")


def test_smtp_auth_login_with_unicode_creds(settings):
    _test_smtp(settings, "LOGIN", "trácusér", "paśsẅørd")


def test_smtp_auth_cram_md5_with_ascii_creds(settings):
    _test_smtp(settings, "CRAM-MD5", "tracuser", "password")


def test_smtp_auth_cram_md5_with_unicode_creds(settings):
    _test_smtp(settings, "CRAM-MD5", "trácusér", "paśsẅørd")


def test_smtp_auth_wrong_password_raises(settings):
    """The test server does check the credentials (not in Trac's tests)."""
    for method in ("PLAIN", "LOGIN", "CRAM-MD5"):
        with pytest.raises(smtplib.SMTPAuthenticationError):
            _test_smtp(settings, method, "tracuser", "password", sent="wrong")


def test_smtp_server_not_found_raises(settings):
    _smtp_mailer(settings)
    with socket.socket() as sock:  # a port on which nothing listens
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config.set("notification", "smtp_server", "127.0.0.1")
    config.set("notification", "smtp_port", str(port))
    sender = SmtpEmailSender()
    with pytest.raises(ConfigurationError):
        sender.send("admin@domain.com", ["foo@domain.com"], b"")
