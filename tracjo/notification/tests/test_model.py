"""Tests of the subscriptions (ported from
``trac/notification/tests/model.py``).

Trac's ``Subscription.delete(env, rule_id)`` is `Subscription.remove`.
"""

from datetime import datetime

import pytest
from django.db import connection, transaction

from tracjo.notification.models import Subscription, Watch
from tracjo.utils.datefmt import to_utimestamp, utc
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def db_query(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def _add_subscriber(
    req, class_, distributor="email", format="text/plain", adverb="always"
):
    session = req.prefs
    args = {
        "sid": session.sid,
        "authenticated": session.authenticated,
        "distributor": distributor,
        "format": format,
        "adverb": adverb,
        "class": class_,
    }
    return Subscription.add(args)


def _insert_rows():
    rows = [
        ("joe", 1, "email", "text/plain", 1, "always", "EmailSubscriber1"),
        ("joe", 1, "email", "text/html", 2, "always", "EmailSubscriber2"),
        ("joe", 1, "email", "text/plain", 3, "always", "EmailSubscriber3"),
        ("joe", 1, "xmpp", "text/html", 1, "always", "XmppSubscriber1"),
        ("joe", 1, "xmpp", "text/plain", 2, "never", "XmppSubscriber2"),
        ("joe", 1, "xmpp", "text/html", 3, "never", "XmppSubscriber3"),
        ("joe", 1, "irc", "text/plain", 1, "never", "IrcSubscriber1"),
        ("joe", 1, "irc", "text/plain", 2, "never", "IrcSubscriber2"),
        ("joe", 1, "irc", "text/plain", 3, "never", "IrcSubscriber3"),
        ("jes", 1, "email", "text/html", 1, "always", "EmailSubscriber1"),
        ("jes", 1, "email", "text/plain", 2, "never", "EmailSubscriber2"),
        ("jes", 1, "email", "text/html", 3, "always", "EmailSubscriber3"),
        ("jan", 1, "xmpp", "text/plain", 1, "always", "XmppSubscriber1"),
        ("jan", 1, "xmpp", "text/html", 2, "never", "XmppSubscriber2"),
        ("jan", 1, "xmpp", "text/plain", 3, "never", "XmppSubscriber3"),
        ("jim", 1, "irc", "text/html", 1, "always", "IrcSubscriber1"),
        ("jim", 1, "irc", "text/plain", 2, "never", "IrcSubscriber2"),
        ("jim", 1, "irc", "text/html", 3, "always", "IrcSubscriber3"),
    ]
    ts = to_utimestamp(datetime(2016, 2, 3, 12, 34, 56, 987654, utc))
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO notify_subscription (
                time, changetime, sid, authenticated, distributor,
                format, priority, adverb, class)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(ts + idx, ts + idx * 2, *row) for idx, row in enumerate(rows)],
        )


def _props(items, name):
    return [item[name] for item in items]


# -- SubscriptionTestCase


def test_add():
    req = MockRequest(authname="joe")
    with transaction.atomic():
        _add_subscriber(req, "TicketSubscriber1", format="text/html")
        _add_subscriber(req, "TicketSubscriber2")
        _add_subscriber(req, "TicketSubscriber3", format="text/html")
        _add_subscriber(req, "XmppSubscriber1", distributor="xmpp", adverb="never")
    assert db_query(
        """\
        SELECT sid, authenticated, distributor, format, priority,
               adverb, class
        FROM notify_subscription
        WHERE sid=%s AND authenticated=%s
        ORDER BY distributor, priority""",
        ("joe", 1),
    ) == [
        ("joe", 1, "email", "text/html", 1, "always", "TicketSubscriber1"),
        ("joe", 1, "email", "text/plain", 2, "always", "TicketSubscriber2"),
        ("joe", 1, "email", "text/html", 3, "always", "TicketSubscriber3"),
        ("joe", 1, "xmpp", "text/plain", 1, "never", "XmppSubscriber1"),
    ]


def test_delete():
    req = MockRequest(authname="joe")
    with transaction.atomic():
        ids = [
            _add_subscriber(req, "TicketSubscriber1"),
            _add_subscriber(req, "TicketSubscriber2"),
            _add_subscriber(req, "TicketSubscriber3"),
            _add_subscriber(req, "XmppSubscriber1", distributor="xmpp", adverb="never"),
            _add_subscriber(req, "XmppSubscriber2", distributor="xmpp"),
        ]
    assert (
        db_query(
            """\
        SELECT COUNT(*) FROM notify_subscription
        WHERE sid=%s AND authenticated=%s""",
            ("joe", 1),
        )[0][0]
        == 5
    )

    Subscription.remove(ids[1])
    rows = db_query(
        """\
        SELECT id, distributor, priority, class FROM notify_subscription
        WHERE sid=%s AND authenticated=%s
        ORDER BY distributor, priority""",
        ("joe", 1),
    )
    assert rows[0] == (ids[0], "email", 1, "TicketSubscriber1")
    assert rows[1] == (ids[2], "email", 2, "TicketSubscriber3")
    assert rows[2] == (ids[3], "xmpp", 1, "XmppSubscriber1")
    assert rows[3] == (ids[4], "xmpp", 2, "XmppSubscriber2")
    assert len(rows) == 4


def test_find_by_sid_and_distributor():
    _insert_rows()
    items = Subscription.find_by_sid_and_distributor("joe", True, "xmpp")
    assert _props(items, "sid") == ["joe"] * 3
    assert _props(items, "authenticated") == [1] * 3
    assert _props(items, "distributor") == ["xmpp"] * 3
    assert _props(items, "format") == ["text/html", "text/plain", "text/html"]
    assert _props(items, "priority") == [1, 2, 3]
    assert _props(items, "adverb") == ["always", "never", "never"]
    assert _props(items, "class") == [
        "XmppSubscriber1",
        "XmppSubscriber2",
        "XmppSubscriber3",
    ]


def test_find_by_sids_and_class():
    _insert_rows()
    sids = [("joe", True), ("jes", True), ("jan", True), ("jim", True)]
    items = Subscription.find_by_sids_and_class(sids, "IrcSubscriber3")
    assert _props(items, "sid") == ["joe", "jim"]
    assert _props(items, "authenticated") == [1] * 2
    assert _props(items, "distributor") == ["irc"] * 2
    assert _props(items, "format") == ["text/plain", "text/html"]
    assert _props(items, "priority") == [3, 3]
    assert _props(items, "adverb") == ["never", "always"]
    assert _props(items, "class") == ["IrcSubscriber3", "IrcSubscriber3"]


def test_move():
    def query_subs():
        return db_query(
            """\
            SELECT distributor, priority, class
            FROM notify_subscription WHERE sid=%s AND authenticated=%s
            ORDER BY distributor, priority""",
            ("joe", 1),
        )

    req = MockRequest(authname="joe")
    with transaction.atomic():
        rule_ids = {}
        for class_, distributor in [
            ("EmailSubscriber1", "email"),
            ("EmailSubscriber2", "email"),
            ("EmailSubscriber3", "email"),
            ("EmailSubscriber4", "email"),
            ("XmppSubscriber1", "xmpp"),
            ("XmppSubscriber2", "xmpp"),
        ]:
            rule_ids[(class_, distributor)] = _add_subscriber(req, class_, distributor)
    assert query_subs() == [
        ("email", 1, "EmailSubscriber1"),
        ("email", 2, "EmailSubscriber2"),
        ("email", 3, "EmailSubscriber3"),
        ("email", 4, "EmailSubscriber4"),
        ("xmpp", 1, "XmppSubscriber1"),
        ("xmpp", 2, "XmppSubscriber2"),
    ]

    Subscription.move(rule_ids[("EmailSubscriber3", "email")], 1)
    assert query_subs() == [
        ("email", 1, "EmailSubscriber3"),
        ("email", 2, "EmailSubscriber1"),
        ("email", 3, "EmailSubscriber2"),
        ("email", 4, "EmailSubscriber4"),
        ("xmpp", 1, "XmppSubscriber1"),
        ("xmpp", 2, "XmppSubscriber2"),
    ]

    Subscription.move(rule_ids[("EmailSubscriber1", "email")], 4)
    assert query_subs() == [
        ("email", 1, "EmailSubscriber3"),
        ("email", 2, "EmailSubscriber2"),
        ("email", 3, "EmailSubscriber4"),
        ("email", 4, "EmailSubscriber1"),
        ("xmpp", 1, "XmppSubscriber1"),
        ("xmpp", 2, "XmppSubscriber2"),
    ]

    Subscription.move(rule_ids[("EmailSubscriber3", "email")], 3)
    assert query_subs() == [
        ("email", 1, "EmailSubscriber2"),
        ("email", 2, "EmailSubscriber4"),
        ("email", 3, "EmailSubscriber3"),
        ("email", 4, "EmailSubscriber1"),
        ("xmpp", 1, "XmppSubscriber1"),
        ("xmpp", 2, "XmppSubscriber2"),
    ]


def test_replace_all():
    def query(sid, authenticated):
        return db_query(
            """\
            SELECT distributor, format, priority, adverb, class
            FROM notify_subscription
            WHERE sid=%s AND authenticated=%s
            ORDER BY distributor, priority""",
            (sid, authenticated),
        )

    req = MockRequest(authname="joe")
    sess = req.prefs
    items = [
        ("email", "text/plain", "always", "TicketSubscriber1"),
        ("email", "text/html", "always", "TicketSubscriber2"),
        ("email", "text/html", "always", "TicketSubscriber3"),
        ("xmpp", "text/html", "never", "XmppSubscriber1"),
        ("xmpp", "text/plain", "always", "XmppSubscriber2"),
    ]
    items = [
        dict(zip(("distributor", "format", "adverb", "class"), item, strict=True))
        for item in items
    ]
    Subscription.replace_all(sess.sid, sess.authenticated, items)
    rows = query("joe", 1)
    expected = [
        ("email", "text/plain", 1, "always", "TicketSubscriber1"),
        ("email", "text/html", 2, "always", "TicketSubscriber2"),
        ("email", "text/html", 3, "always", "TicketSubscriber3"),
        ("xmpp", "text/html", 1, "never", "XmppSubscriber1"),
        ("xmpp", "text/plain", 2, "always", "XmppSubscriber2"),
    ]
    assert rows == expected

    items = [
        ("email", "text/plain", "never", "TicketSubscriber3"),
        ("xmpp", "text/html", "always", "XmppSubscriber1"),
    ]
    items = [
        dict(zip(("distributor", "format", "adverb", "class"), item, strict=True))
        for item in items
    ]
    Subscription.replace_all(sess.sid, sess.authenticated, items)
    rows = query("joe", 1)
    expected = [
        ("email", "text/plain", 1, "never", "TicketSubscriber3"),
        ("xmpp", "text/html", 1, "always", "XmppSubscriber1"),
    ]
    assert rows == expected

    Subscription.replace_all(sess.sid, sess.authenticated, [])
    assert query("joe", 1) == []


def test_update_format_by_distributor_and_sid():
    _insert_rows()
    Subscription.update_format_by_distributor_and_sid(
        "email", "joe", True, "application/pdf"
    )
    rows = db_query(
        """\
        SELECT distributor, format, priority, adverb, class
        FROM notify_subscription
        WHERE sid=%s AND authenticated=%s
        ORDER BY distributor, priority""",
        ("joe", 1),
    )
    expected = [
        ("email", "application/pdf", 1, "always", "EmailSubscriber1"),
        ("email", "application/pdf", 2, "always", "EmailSubscriber2"),
        ("email", "application/pdf", 3, "always", "EmailSubscriber3"),
        ("irc", "text/plain", 1, "never", "IrcSubscriber1"),
        ("irc", "text/plain", 2, "never", "IrcSubscriber2"),
        ("irc", "text/plain", 3, "never", "IrcSubscriber3"),
        ("xmpp", "text/html", 1, "always", "XmppSubscriber1"),
        ("xmpp", "text/plain", 2, "never", "XmppSubscriber2"),
        ("xmpp", "text/html", 3, "never", "XmppSubscriber3"),
    ]
    assert rows == expected


# -- Not in Trac's tests


def test_subscription_tuple_and_repr():
    _insert_rows()
    sub = Subscription.find_by_class("XmppSubscriber2")[1]
    assert sub.subscription_tuple() == (
        "XmppSubscriber2",
        "xmpp",
        "jan",
        1,
        None,
        "text/html",
        2,
        "never",
    )
    assert repr(sub) == (
        f"<Subscription id={sub.id!r} sid='jan' authenticated=1 "
        "distributor='xmpp' format='text/html' priority=2 adverb='never' "
        "class='XmppSubscriber2'>"
    )
    with pytest.raises(KeyError):
        sub["time"]


def test_remove_and_move_check_the_owner():
    """A rule is removed or moved only if it belongs to the sid given, and
    an invalid id is ignored."""
    _insert_rows()
    rule = Subscription.find_by_sid_and_distributor("jes", 1, "email")[0]
    Subscription.remove(rule.id, "joe", 1)
    Subscription.move(rule.id, 3, "joe", 1)
    Subscription.remove("not a number", "jes", 1)
    assert _props(
        Subscription.find_by_sid_and_distributor("jes", 1, "email"), "id"
    ) == [rule.id, rule.id + 1, rule.id + 2]
    Subscription.move(rule.id, 3, "jes", True)
    Subscription.remove(rule.id + 1, "jes", True)
    assert [
        (sub.id, sub.priority)
        for sub in Subscription.find_by_sid_and_distributor("jes", 1, "email")
    ] == [(rule.id + 2, 1), (rule.id, 2)]


def test_watches():
    Watch.add("joe", 1, "WatchSubscriber", "ticket", ["2", "1"])
    Watch.add("joe", 1, "WatchSubscriber", "wiki", ["WikiStart"])
    Watch.add("jim", 1, "WatchSubscriber", "ticket", ["1"])
    Watch.add("jim", 0, "OtherSubscriber", "ticket", ["1"])

    watches = Watch.find_by_sid_and_class("joe", True, "WatchSubscriber")
    assert [(w["realm"], w["target"]) for w in watches] == [
        ("ticket", "1"),
        ("ticket", "2"),
        ("wiki", "WikiStart"),
    ]
    assert [
        w["sid"]
        for w in Watch.find_by_class_realm_and_target("WatchSubscriber", "ticket", "1")
    ] == ["joe", "jim"]
    assert len(Watch.find_by_class_and_realm("WatchSubscriber", "ticket")) == 3
    assert [
        w["target"]
        for w in Watch.find_by_sid_class_realm_and_target(
            "joe", 1, "WatchSubscriber", "ticket", "2"
        )
    ] == ["2"]

    Watch.delete_by_class_realm_and_target("WatchSubscriber", "ticket", "1")
    assert Watch.objects.filter(target="1").count() == 1
    Watch.delete_by_sid_and_class("joe", True, "WatchSubscriber")
    assert [w["sid"] for w in Watch.objects.all()] == ["jim"]
    Watch.remove(Watch.objects.get().id)
    assert not Watch.objects.exists()
