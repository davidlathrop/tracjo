"""Tests of the timeline (ported from ``trac/timeline/tests/web_ui.py``).

Where Trac's tests make a request without naming its user, the request
gets a permission cache allowing everything (``MockPerm``): that is what
Trac's ``MockRequest`` does.

Trac's ``TimelinePermissionsTestCase`` grants the permission with the
``AuthzPolicy`` of ``tracopt``, which is not ported yet; here a policy
defined by the test decides the same way. The tests after
``test_rss`` have no counterpart in Trac.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from xml.dom import minidom

import pytest
from django.urls import resolve

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import IPermissionPolicy, PermissionDenied, PermissionSystem
from tracjo.timeline.web_ui import TimelineModule, timeline
from tracjo.utils.datefmt import (
    datetime_now,
    format_date,
    format_datetime,
    format_time,
    get_date_format_hint,
    pretty_timedelta,
    to_utimestamp,
    utc,
)
from tracjo.utils.html import plaintext, tag, unescape
from tracjo.web.api import RequestArgs, handler_of
from tracjo.web.chrome import Chrome
from tracjo.web.testing import MockPerm, MockRequest

pytestmark = pytest.mark.django_db


def mock_request(**kwargs):
    """A request of a visitor who is allowed everything."""
    req = MockRequest(**kwargs)
    req.perm = MockPerm()
    return req


def process_request(req):
    """Have the timeline module process a request that the URLconf routes
    to it (Trac's ``match_request``, then ``process_request``)."""
    view = resolve(req.path_info).func
    assert view is timeline
    assert handler_of(view) is TimelineModule
    return TimelineModule().process_request(req)


def warnings(req):
    return [unescape(warning) for warning in req.chrome["warnings"]]


def render(response):
    return response.render().content.decode("utf-8")


# -- PrettyDateinfoTestCase


@pytest.fixture
def req():
    config.set("trac", "base_url", "http://example.org/")
    return mock_request()


def _format_chrome(req, d, format, dateonly):
    return plaintext(Chrome().pretty_dateinfo(req, d, format=format, dateonly=dateonly))


def _format_timeline(req, d, format, dateonly):
    data = Chrome().populate_data(req)
    TimelineModule().post_process_request(req, "timeline.html", data, {})
    return plaintext(data["pretty_dateinfo"](d, format=format, dateonly=dateonly))


def test_relative(req):
    t = datetime_now(utc) - timedelta(days=1)
    label = f"{pretty_timedelta(t)} ago"
    assert label == _format_chrome(req, t, "relative", False)
    assert label == _format_timeline(req, t, "relative", False)


def test_relative_dateonly(req):
    t = datetime_now(utc) - timedelta(days=1)
    label = pretty_timedelta(t)
    assert label == _format_chrome(req, t, "relative", True)
    assert label == _format_timeline(req, t, "relative", True)


def test_absolute(req):
    t = datetime_now(utc) - timedelta(days=1)
    label = "on {} at {}".format(
        format_date(t, locale="en", tzinfo=utc),
        format_time(t, locale="en", tzinfo=utc),
    )
    assert label == _format_chrome(req, t, "absolute", False)
    assert label == _format_timeline(req, t, "absolute", False)


def test_absolute_dateonly(req):
    t = datetime_now(utc) - timedelta(days=1)
    label = format_datetime(t, locale="en", tzinfo=utc)
    assert label == _format_chrome(req, t, "absolute", True)
    assert label == _format_timeline(req, t, "absolute", True)


def test_absolute_iso8601(req):
    t = datetime(2014, 1, 28, 2, 30, 44, 0, utc)
    label = "at 2014-01-28T02:30:44Z"
    req.lc_time = "iso8601"
    assert label == _format_chrome(req, t, "absolute", False)
    assert label == _format_timeline(req, t, "absolute", False)


def test_absolute_iso8601_dateonly(req):
    t = datetime(2014, 1, 28, 2, 30, 44, 0, utc)
    label = "2014-01-28T02:30:44Z"
    req.lc_time = "iso8601"
    assert label == _format_chrome(req, t, "absolute", True)
    assert label == _format_timeline(req, t, "absolute", True)


# -- TimelinePermissionsTestCase


@pytest.fixture
def authz_policy():
    """What the ``[timeline:*]`` section of Trac's test says: ``user1 =
    TIMELINE_VIEW`` and ``user2 =``."""

    class TimelinePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource and resource.realm == "timeline":
                if username == "user1":
                    return True if action == "TIMELINE_VIEW" else None
                if username == "user2":
                    return False
            return None

    registry.enable_component(TimelinePolicy)
    config.set("trac", "permission_policies", "TimelinePolicy, DefaultPermissionPolicy")


def get_navigation_items(req):
    return TimelineModule().get_navigation_items(req)


def test_get_navigation_items_with_timeline_view(authz_policy):
    req = MockRequest(authname="user1", path_info="/timeline")
    assert next(get_navigation_items(req))[1] == "timeline"


def test_get_navigation_items_without_timeline_view(authz_policy):
    req = MockRequest(authname="user2", path_info="/timeline")
    assert list(get_navigation_items(req)) == []


def test_process_request_with_timeline_view(authz_policy):
    req = MockRequest(authname="user1", path_info="/timeline")
    assert process_request(req).template_name == "timeline.html"


def test_process_request_without_timeline_view(authz_policy):
    req = MockRequest(authname="user2", path_info="/timeline")
    with pytest.raises(PermissionDenied):
        process_request(req)


# -- TimelineModuleTestCase


def test_invalid_date_format_add_warning():
    """Warning is added when date format is invalid."""
    req = mock_request(args={"from": "2011-02-02T11:38:50 01:00"})

    TimelineModule().process_request(req)

    assert (
        '"2011-02-02T11:38:50 01:00" is an invalid date, '
        'or the date format is not known. Try "{}" or "{}" '
        "instead.".format(get_date_format_hint("en"), get_date_format_hint("iso8601"))
    ) in warnings(req)


def test_daysback_from_session():
    """Daysback value is retrieved from session attributes."""
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1")
    req.prefs.set("timeline.daysback", "45")

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 45


def test_no_exception_when_from_year_before_1900():
    """Exception not raised when 'from' year before 1900 (#12489)."""
    req = mock_request(args={"from": "1899-12-23", "daysback": 7})

    TimelineModule().process_request(req)

    assert "prev" in req.chrome["links"]


def test_daysback_less_than_min():
    """Daysback minimum value is 1."""
    req = mock_request(args={"daysback": "-1"})

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 1


def test_daysback_greater_than_max():
    """Daysback is limited to [timeline] max_daysback."""
    req = mock_request(args={"daysback": "100"})

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 90


def test_daysback_invalid_default_is_used():
    """Daysback request value is invalid: default value is used."""
    req = mock_request(args={"daysback": "--"})

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 30


def test_daysback_invalid_session_value_default_is_used():
    """Daysback session value is invalid: default value is used."""
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1", args={"daysback": "--"})
    req.prefs.set("timeline.daysback", "45")

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 45


def test_daysback_default_is_90_for_rss_format():
    """Daysback default is 90 for RSS format request."""
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1", args={"format": "rss"})
    req.prefs.set("timeline.daysback", "45")

    data = TimelineModule().process_request(req).context_data

    assert data["daysback"] == 90


# -- TimelineEventProviderTestCase


def test_rss(provider):
    def render_field(context, field, event):
        if event[0] == "test&1":
            if field == "url":
                return "http://example.org/path?foo=bar&baz=1"
            if field == "summary":
                return "summary 1: <b>&</b>"
            if field == "description":
                return tag(tag.h1("Title 1st"), tag.p("body & < >"))
        if event[0] == "test&2":
            if field == "url":
                return "http://example.org/path?baz=2&foo=bar"
            if field == "summary":
                return tag("summary 2: ", tag.b("&"))
            if field == "description":
                return tag(tag.h1("Title 2nd"), tag.p("body & < >"))

    config.set("trac", "use_chunked_encoding", False)
    renderer = SimpleNamespace(render=render_field)
    provider.events = [
        ("test&1", datetime(2018, 4, 27, 12, 34, 56, 123456, utc), "jo&hn", renderer),
        (
            "test&2",
            datetime(2018, 3, 19, 23, 56, 12, 987654, utc),
            "Joe <joe@example.org>",
            renderer,
        ),
    ]
    req = mock_request(path_info="/timeline", args={"format": "rss"})
    response = process_request(req)
    assert response.template_name == "timeline.rss"
    assert response.headers["Content-Type"] == "application/rss+xml;charset=utf-8"
    output = render(response)

    assert "<title>summary 1: &lt;b&gt;&amp;&lt;/b&gt;</title>" in output
    assert "<dc:creator>jo&amp;hn</dc:creator>" in output
    assert "<pubDate>Fri, 27 Apr 2018 12:34:56 GMT</pubDate>" in output
    assert "<link>http://example.org/path?foo=bar&amp;baz=1</link>" in output
    assert (
        '<guid isPermaLink="false">http://example.org/path?'
        "foo=bar&amp;baz=1/1524832496123456</guid>"
    ) in output
    assert (
        "<description>&lt;h1&gt;Title 1st&lt;/h1&gt;"
        "&lt;p&gt;body &amp;amp; &amp;lt; &amp;gt;&lt;/p&gt;"
        "</description>"
    ) in output
    assert "<category>test&amp;1</category>" in output

    assert "<title>summary 2: &amp;</title>" in output
    assert "<author>Joe &lt;joe@example.org&gt;</author>" in output
    assert "<pubDate>Mon, 19 Mar 2018 23:56:12 GMT</pubDate>" in output
    assert "<link>http://example.org/path?baz=2&amp;foo=bar</link>" in output
    assert (
        '<guid isPermaLink="false">http://example.org/path?'
        "baz=2&amp;foo=bar/1521503772987654</guid>"
    ) in output
    assert (
        "<description>&lt;h1&gt;Title 2nd&lt;/h1&gt;"
        "&lt;p&gt;body &amp;amp; &amp;lt; &amp;gt;&lt;/p&gt;"
        "</description>"
    ) in output
    assert "<category>test&amp;2</category>" in output

    assert output[:21] == '<?xml version="1.0"?>'
    minidom.parseString(output)  # verify valid xml


# -- Not in Trac's tests: the options


def test_options():
    module = TimelineModule()
    assert module.default_daysback == 30
    assert module.max_daysback == 90
    assert module.abbreviated_messages is True
    assert module.get_permission_actions() == ["TIMELINE_VIEW"]
    assert module.get_active_navigation_item(mock_request()) == "timeline"


def test_default_daysback_option():
    config.set("timeline", "default_daysback", "7")
    data = TimelineModule().process_request(mock_request()).context_data
    assert data["daysback"] == 7


def test_max_daysback_unlimited():
    """A negative [timeline] max_daysback means no limit."""
    config.set("timeline", "max_daysback", "-1")
    req = mock_request(args={"daysback": "1000"})
    data = TimelineModule().process_request(req).context_data
    assert data["daysback"] == 1000


def test_abbreviated_messages_option():
    response = TimelineModule().process_request(mock_request())
    data = response.context_data
    assert data["abbreviated_messages"] is True
    assert data["context"].get_hint("wiki_flavor") == "oneliner"
    assert data["context"].get_hint("shorten_lines") is True

    config.set("timeline", "abbreviated_messages", "false")
    data = TimelineModule().process_request(mock_request()).context_data
    assert data["abbreviated_messages"] is False
    assert data["context"].get_hint("shorten_lines") is False


# -- Not in Trac's tests: the period and the preferences


def test_period(provider):
    """The events are asked for the `daysback` days before the end of the
    `from` day, in the time zone of the user."""
    req = mock_request(args={"from": "2018-04-28", "daysback": "7"}, tz="Europe/Paris")
    data = TimelineModule().process_request(req).context_data

    (start, stop, filters) = provider.calls[-1]
    assert filters == ["test"]
    assert stop == data["fromdate"]
    assert stop.isoformat() == "2018-04-28T23:59:59.999999+02:00"
    assert start.isoformat() == "2018-04-20T23:59:59.999999+02:00"
    assert data["precisedate"].isoformat() == "2018-04-28T00:00:00+02:00"
    assert data["precision"] is None
    assert data["today"] == datetime_now(req.tz).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    assert data["yesterday"] == data["today"] - timedelta(days=1)


@pytest.mark.parametrize(
    "precision, expected",
    [
        ("seconds", timedelta(seconds=1)),
        ("second", timedelta(seconds=1)),
        ("minutes", timedelta(minutes=1)),
        ("hours", timedelta(hours=1)),
        ("days", None),
        ("", None),
    ],
)
def test_precision(precision, expected):
    req = mock_request(args={"from": "2018-04-28T10:11:12Z", "precision": precision})
    data = TimelineModule().process_request(req).context_data
    assert data["precision"] == expected
    assert data["precisedate"] == datetime(2018, 4, 28, 10, 11, 12, tzinfo=utc)


def test_blank_from_is_today():
    req = mock_request(args={"from": "  "})
    data = TimelineModule().process_request(req).context_data
    assert data["precisedate"] is None
    assert data["fromdate"].date() == datetime_now(req.tz).date()
    assert warnings(req) == []


def test_from_in_the_format_of_the_user():
    """The date is read in the format the form displays it in."""
    req = mock_request()
    shown = format_date(datetime(2018, 4, 28, tzinfo=utc), tzinfo=utc, locale="en")
    req = mock_request(args={"from": shown})
    data = TimelineModule().process_request(req).context_data
    assert data["fromdate"].date().isoformat() == "2018-04-28"
    assert warnings(req) == []


def test_preferences_are_stored():
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(
        authname="user1", args={"daysback": "10", "authors": " joe -jim "}
    )
    data = TimelineModule().process_request(req).context_data
    assert data["authors"] == "joe -jim"
    assert req.prefs["timeline.daysback"] == "10"
    assert req.prefs["timeline.authors"] == "joe -jim"

    # ... and removed when they are the defaults
    req.args = RequestArgs(daysback="30", authors="")
    TimelineModule().process_request(req)
    assert "timeline.daysback" not in req.prefs
    assert "timeline.authors" not in req.prefs


def test_authors_from_preferences():
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1")
    req.prefs["timeline.authors"] = "joe"
    data = TimelineModule().process_request(req).context_data
    assert data["authors"] == "joe"

    # the feed ignores the preferences and does not change them
    req = MockRequest(authname="user1", args={"format": "rss", "daysback": "5"})
    req.prefs["timeline.authors"] = "joe"
    data = TimelineModule().process_request(req).context_data
    assert data["authors"] == ""
    assert req.prefs["timeline.authors"] == "joe"
    assert "timeline.daysback" not in req.prefs


# -- Not in Trac's tests: the events


def event(kind, when, author, **fields):
    fields.setdefault("url", f"/{kind}/{author}")
    fields.setdefault("title", f"{kind} by {author}")
    return (kind, when, author, fields)


def test_events_are_sorted_and_described(provider):
    now = datetime_now(utc)
    provider.events = [
        event("old", now - timedelta(days=3), "joe"),
        event("new", now - timedelta(hours=1), "jim"),
        event("mid", now - timedelta(days=1), None),
    ]
    req = mock_request()
    data = TimelineModule().process_request(req).context_data

    events = data["events"]
    assert [e["kind"] for e in events] == ["new", "mid", "old"]
    first = events[0]
    assert set(first) == {
        "kind",
        "author",
        "date",
        "datetime",
        "datetime_uid",
        "render",
        "unread",
        "event",
        "data",
        "provider",
    }
    assert first["author"] == "jim"
    assert first["datetime"] == provider.events[1][1]
    assert first["datetime"].tzinfo is req.tz
    assert first["date"] == first["datetime"].replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    assert first["datetime_uid"] == to_utimestamp(first["datetime"])
    assert first["event"] is provider.events[1]
    assert first["data"] is provider.events[1][3]
    assert first["provider"] is provider()
    assert first["render"]("title", data["context"]) == "new by jim"
    assert first["render"]("url", data["context"]) == "/new/jim"
    assert not first["unread"]


def test_max(provider):
    now = datetime_now(utc)
    provider.events = [
        event("test", now - timedelta(minutes=i), "joe") for i in range(60)
    ]
    data = TimelineModule().process_request(mock_request()).context_data
    assert len(data["events"]) == 60
    req = mock_request(args={"max": "5"})
    data = TimelineModule().process_request(req).context_data
    assert len(data["events"]) == 5
    assert data["events"][0]["datetime"] == provider.events[0][1]
    # the feed has 50 items unless told otherwise
    req = mock_request(args={"format": "rss"})
    data = TimelineModule().process_request(req).context_data
    assert len(data["events"]) == 50
    req = mock_request(args={"format": "rss", "max": "0"})
    data = TimelineModule().process_request(req).context_data
    assert len(data["events"]) == 60


@pytest.mark.parametrize(
    "authors, expected",
    [
        ("", ["anonymous", "Joe", "jim smith", "o'neil", None]),
        ("joe", ["Joe"]),
        ("JOE", ["Joe"]),
        ("joe anonymous", ["anonymous", "Joe"]),
        ("-joe", ["anonymous", "jim smith", "o'neil", None]),
        ("-joe -anonymous", ["jim smith", "o'neil", None]),
        ('"jim smith"', ["jim smith"]),
        ("'jim smith' joe", ["Joe", "jim smith"]),
        ('-"jim smith"', ["anonymous", "Joe", "o'neil", None]),
        ('"o\'neil"', ["o'neil"]),
        ("joe -joe", []),
        ("nobody", []),
    ],
)
def test_authors(provider, authors, expected):
    """Authors are included by name and excluded with a leading dash;
    names with spaces are quoted."""
    now = datetime_now(utc)
    names = ["anonymous", "Joe", "jim smith", "o'neil", None]
    provider.events = [
        event("test", now - timedelta(minutes=i), name) for i, name in enumerate(names)
    ]
    req = mock_request(args={"authors": authors})
    data = TimelineModule().process_request(req).context_data
    assert [e["author"] for e in data["events"]] == expected


def test_event_with_its_own_provider(provider):
    """An event can name the provider which renders it."""

    class OtherProvider(Component):
        def render_timeline_event(self, context, field, event):
            return f"other {field}"

    registry.enable_component(OtherProvider)
    now = datetime_now(utc)
    provider.events = [
        ("test", now, "joe", {"title": "mine"}),
        ("other", now - timedelta(minutes=1), "joe", None, OtherProvider()),
    ]
    data = TimelineModule().process_request(mock_request()).context_data
    mine, other = data["events"]
    assert mine["provider"] is provider()
    assert mine["render"]("title", None) == "mine"
    assert other["provider"] is OtherProvider()
    assert other["render"]("title", None) == "other title"
    assert other["event"] is provider.events[1]


def test_failing_provider(provider):
    """A provider that fails is reported in a warning and the events of
    the others are shown."""
    from tracjo.timeline.api import ITimelineEventProvider

    class FailingFilters(Component, ITimelineEventProvider):
        def get_timeline_filters(self, req):
            raise ValueError("no filters")

        def get_timeline_events(self, req, start, stop, filters):
            return []

        def render_timeline_event(self, context, field, event):
            return None

    class FailingEvents(Component, ITimelineEventProvider):
        def get_timeline_filters(self, req):
            return [("failing", "Failing")]

        def get_timeline_events(self, req, start, stop, filters):
            yield event("failing", datetime_now(utc), "joe")
            raise RuntimeError("no more events")

        def render_timeline_event(self, context, field, event):
            return event[3].get(field)

    registry.enable_component(FailingFilters)
    registry.enable_component(FailingEvents)
    provider.events = [event("test", datetime_now(utc) - timedelta(hours=1), "joe")]

    req = mock_request()
    response = TimelineModule().process_request(req)
    data = response.context_data

    assert warnings(req) == [
        "FailingFilters failed with ValueError: no filters",
        "FailingEvents failed with RuntimeError: no more events",
    ]
    assert [f["name"] for f in data["filters"]] == ["test", "failing"]
    # the events gathered before the failure are kept
    assert [e["kind"] for e in data["events"]] == ["failing", "test"]
    assert response.template_name == "timeline.html"


# -- Not in Trac's tests: the filters


@pytest.fixture
def filters(provider):
    provider.filters = (
        ("one", "One"),
        ("two", "Two", False),
        ("three", "Three", True),
    )
    return provider


def enabled(response):
    return [f["name"] for f in response.context_data["filters"] if f["enabled"]]


def test_default_filters(filters):
    req = mock_request()
    response = TimelineModule().process_request(req)
    assert response.context_data["filters"] == [
        {"name": "one", "label": "One", "enabled": True},
        {"name": "two", "label": "Two", "enabled": False},
        {"name": "three", "label": "Three", "enabled": True},
    ]
    assert filters.calls[-1][2] == ["one", "three"]


def test_filters_of_the_request(filters):
    req = mock_request(args={"two": "on"})
    assert enabled(TimelineModule().process_request(req)) == ["two"]
    assert filters.calls[-1][2] == ["two"]
    # not stored unless the form was submitted
    assert not [key for key in req.prefs if key.startswith("timeline.filter.")]


def test_filters_are_stored_by_the_form(filters):
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1", args={"two": "on", "update": "Update"})
    req.prefs["timeline.filter.one"] = "1"
    assert enabled(TimelineModule().process_request(req)) == ["two"]
    assert req.prefs["timeline.filter.two"] == "1"
    assert "timeline.filter.one" not in req.prefs

    # the stored filters apply when the request names none
    req.args = RequestArgs()
    assert enabled(TimelineModule().process_request(req)) == ["two"]
    # ... except to the feed
    req.args = RequestArgs(format="rss")
    TimelineModule().process_request(req)
    assert filters.calls[-1][2] == ["one", "three"]


# -- Not in Trac's tests: new events since the last visit


def test_lastvisit(provider):
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    now = datetime_now(utc)
    first = event("test", now - timedelta(hours=2), "joe")
    second = event("test", now - timedelta(hours=1), "joe")
    third = event("test", now - timedelta(minutes=1), "joe")

    def visit(**args):
        req.args = RequestArgs(args)
        data = TimelineModule().process_request(req).context_data
        return [bool(e["unread"]) for e in data["events"]]

    # first visit: nothing is new
    req = MockRequest(authname="user1")
    provider.events = [first]
    assert visit() == [False]
    assert req.prefs["timeline.lastvisit"] == str(to_utimestamp(first[1]))
    assert req.prefs["timeline.nextlastvisit"] == "0"

    # what happened since is new
    provider.events = [first, second]
    assert visit() == [True, False]
    assert req.prefs["timeline.lastvisit"] == str(to_utimestamp(second[1]))
    assert req.prefs["timeline.nextlastvisit"] == str(to_utimestamp(first[1]))

    # ... and stays so while the user updates the form
    provider.events = [first, second, third]
    for args in ({"update": "Update"}, {"daysback": "20"}, {"from": "today"}):
        assert visit(**args) == [True, True, False]
        assert req.prefs["timeline.lastvisit"] == str(to_utimestamp(second[1]))
        assert req.prefs["timeline.nextlastvisit"] == str(to_utimestamp(first[1]))

    # until the next plain visit
    assert visit() == [True, False, False]
    assert req.prefs["timeline.lastvisit"] == str(to_utimestamp(third[1]))
    assert req.prefs["timeline.nextlastvisit"] == str(to_utimestamp(second[1]))
    assert visit() == [False, False, False]

    # the feed neither marks events nor counts as a visit
    provider.events = [first, second, third, event("test", now, "joe")]
    assert visit(format="rss") == [True, False, False, False]
    assert req.prefs["timeline.lastvisit"] == str(to_utimestamp(third[1]))


# -- Not in Trac's tests: links


def test_links(filters):
    req = mock_request(args={"from": "2018-04-28", "daysback": "7", "authors": "joe"})
    TimelineModule().process_request(req)
    links = req.chrome["links"]

    assert links["alternate"] == [
        {
            "href": "/timeline?one=on&three=on&authors=joe&daysback=90"
            "&format=rss&max=50",
            "title": "RSS Feed",
            "type": "application/rss+xml",
            "class": "rss",
        }
    ]
    assert links["prev"] == [
        {
            "href": "/timeline?authors=joe&daysback=7&from=2018-04-20",
            "title": "Previous Period",
            "type": None,
            "class": None,
        }
    ]
    assert links["next"] == [
        {
            "href": "/timeline?authors=joe&daysback=7&from=2018-05-06",
            "title": "Next Period",
            "type": None,
            "class": None,
        }
    ]
    ctxtnav = [str(item) for item in req.chrome["ctxtnav"]]
    assert ctxtnav == [
        '<span>&larr; <a class="prev" href="/timeline?authors=joe&amp;daysback=7'
        '&amp;from=2018-04-20" title="Previous Period">Previous Period</a></span>',
        '<span><a class="next" href="/timeline?authors=joe&amp;daysback=7'
        '&amp;from=2018-05-06" title="Next Period">Next Period</a> &rarr;</span>',
    ]
    stylesheets = [link["href"] for link in links["stylesheet"]]
    assert "/chrome/common/css/timeline.css" in stylesheets
    # the date picker of the form
    assert "jquery_ui" in req.chrome["script_data"]
    scripts = [script["attrs"]["src"] for script in req.chrome["scripts"]]
    assert "/chrome/common/js/jquery-ui.js" in scripts


def test_no_next_period_from_today():
    req = mock_request()
    TimelineModule().process_request(req)
    assert "prev" in req.chrome["links"]
    assert "next" not in req.chrome["links"]
    assert [str(item) for item in req.chrome["ctxtnav"]][1] == (
        '<span class="missing">Next Period &rarr;</span>'
    )


def test_rss_link_of_authenticated_user():
    PermissionSystem().grant_permission("user1", "TIMELINE_VIEW")
    req = MockRequest(authname="user1")
    TimelineModule().process_request(req)
    (link,) = req.chrome["links"]["alternate"]
    assert link["href"].startswith("/login?next=%2Ftimeline%3F")


def test_get_timeline_link():
    module = TimelineModule()
    req = mock_request(tz="Europe/Paris")
    date = datetime(2018, 4, 28, 10, 11, 12, tzinfo=utc)
    assert str(module.get_timeline_link(req, date)) == (
        '<a class="timeline" '
        'href="/timeline?from=2018-04-28T12%3A11%3A12%2B02%3A00&amp;precision=hours" '
        'title="See timeline at 2018-04-28T12:11:12+02:00">'
        "2018-04-28T12:11:12+02:00</a>"
    )
    link = module.get_timeline_link(
        req, date, "label", "seconds", "max=5", "#here", "A title"
    )
    assert str(link) == (
        '<a class="timeline" '
        'href="/timeline?from=2018-04-28T12%3A11%3A12%2B02%3A00'
        '&amp;precision=seconds&amp;max=5#here" title="A title">label</a>'
    )


def test_dates_link_to_the_timeline(req):
    """The request filter gives the templates dates linking to the
    timeline."""
    data = {"something": 1}
    result = TimelineModule().post_process_request(req, "page.html", data, {"x": 1})
    assert result == ("page.html", data, {"x": 1})
    past = datetime(2014, 1, 28, 2, 30, 44, 0, utc)

    link = str(data["pretty_dateinfo"](past))
    assert link.startswith(
        '<a class="timeline" '
        'href="/timeline?from=2014-01-28T02%3A30%3A44Z&amp;precision=second" '
        'title="See timeline at '
    )
    assert link.endswith(f">{pretty_timedelta(past)} ago</a>")
    link = str(data["pretty_dateinfo"](past, "absolute"))
    assert f'title="See timeline {pretty_timedelta(past)} ago"' in link
    assert str(data["dateinfo"](past)).endswith(f">{pretty_timedelta(past)}</a>")
    assert data["pretty_dateinfo"](None) == ""

    # dates in the future are not in the timeline
    future = datetime_now(utc) + timedelta(days=3, hours=1)
    assert str(data["pretty_dateinfo"](future)).startswith('<span title="on ')
    assert str(data["pretty_dateinfo"](future)).endswith(">in 3 days</span>")
    assert str(data["pretty_dateinfo"](future, "absolute")).startswith(
        '<span title="in 3 days">on '
    )

    # nothing to add to a response which is not a page
    assert TimelineModule().post_process_request(req, None, None, None) == (
        None,
        None,
        None,
    )
    assert TimelineModule().pre_process_request(req, "handler") == "handler"
