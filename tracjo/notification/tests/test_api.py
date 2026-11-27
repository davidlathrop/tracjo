"""Tests of the notification API (ported from
``trac/notification/tests/api.py``)."""

from tracjo.notification.api import parse_subscriber_config

# -- ParseSubscriberConfigTestCase


def test_empty():
    actual = parse_subscriber_config([])
    assert actual == {}
    assert actual["UnknownSubscriber"] == []


def test_subscriber():
    config = [("1", "TicketOwnerSubscriber")]
    expected = {
        "TicketOwnerSubscriber": [
            {
                "name": "1",
                "adverb": "always",
                "format": None,
                "priority": 100,
                "distributor": "email",
                "class": "TicketOwnerSubscriber",
            },
        ],
    }
    assert parse_subscriber_config(config) == expected


def test_subscriber_with_attributes():
    config = [
        ("1.adverb", "never"),
        ("1.distributor", "webhook"),
        ("1.format", "text/html"),
        ("1.priority", "42"),
        ("1", "TicketOwnerSubscriber"),
    ]
    expected = {
        "TicketOwnerSubscriber": [
            {
                "name": "1",
                "adverb": "never",
                "format": "text/html",
                "priority": 42,
                "distributor": "webhook",
                "class": "TicketOwnerSubscriber",
            },
        ],
    }
    assert parse_subscriber_config(config) == expected


def test_subscriber_with_unknown_attributes():
    config = [
        ("1", "TicketOwnerSubscriber"),
        ("1.blah", "blah"),
        ("1.blah.blah", "blah.blah"),
    ]
    expected = {
        "TicketOwnerSubscriber": [
            {
                "name": "1",
                "adverb": "always",
                "format": None,
                "priority": 100,
                "distributor": "email",
                "blah": "blah",
                "blah.blah": "blah.blah",
                "class": "TicketOwnerSubscriber",
            },
        ],
    }
    assert parse_subscriber_config(config) == expected


def test_multiple_subscribers_with_attributes():
    config = [
        ("0", "TicketOwnerSubscriber"),
        ("1", "TicketOwnerSubscriber"),
        ("1.adverb", "never"),
        ("1.distributor", "webhook"),
        ("1.format", "text/html"),
        ("1.priority", "43"),
        ("2", "TicketOwnerSubscriber"),
        ("2.priority", "42"),
    ]
    expected = {
        "TicketOwnerSubscriber": [
            {
                "name": "2",
                "adverb": "always",
                "format": None,
                "priority": 42,
                "distributor": "email",
                "class": "TicketOwnerSubscriber",
            },
            {
                "name": "1",
                "adverb": "never",
                "format": "text/html",
                "priority": 43,
                "distributor": "webhook",
                "class": "TicketOwnerSubscriber",
            },
            {
                "name": "0",
                "adverb": "always",
                "format": None,
                "priority": 100,
                "distributor": "email",
                "class": "TicketOwnerSubscriber",
            },
        ],
    }
    assert parse_subscriber_config(config) == expected


def test_multiple_subscriber_types_with_attributes():
    config = [
        ("ticket_updater", "TicketUpdaterSubscriber"),
        ("ticket_updater.adverb", "never"),
        ("ticket_updater.distributor", "webhook"),
        ("ticket_updater.format", "text/html"),
        ("ticket_updater.priority", "43"),
        ("ticket_owner", "TicketOwnerSubscriber"),
        ("ticket_owner.distributor", "email"),
        ("ticket_owner.priority", "42"),
    ]
    expected = {
        "TicketOwnerSubscriber": [
            {
                "name": "ticket_owner",
                "adverb": "always",
                "format": None,
                "priority": 42,
                "distributor": "email",
                "class": "TicketOwnerSubscriber",
            },
        ],
        "TicketUpdaterSubscriber": [
            {
                "name": "ticket_updater",
                "adverb": "never",
                "format": "text/html",
                "priority": 43,
                "distributor": "webhook",
                "class": "TicketUpdaterSubscriber",
            },
        ],
    }
    assert parse_subscriber_config(config) == expected
