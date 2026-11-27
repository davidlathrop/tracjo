"""The scenarios of ``trac/timeline/tests/functional.py``, which drive a
browser through the timeline, played with Django's test client.

Trac's scenarios create wiki pages and attachments and look at what the
timeline shows of them. Here the events come from providers defined by
the tests, which give the events of wiki pages and of attachments the way
Trac's ``WikiModule`` and ``AttachmentModule`` do: the scenarios test the
timeline, not the wiki. The tests after ``test_rss_format`` have no
counterpart in Trac.
"""

import re
from datetime import timedelta

import pytest

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.resource import Resource, get_resource_name
from tracjo.perm.api import PermissionSystem
from tracjo.timeline.api import ITimelineEventProvider
from tracjo.utils.datefmt import datetime_now, http_date, utc
from tracjo.utils.html import tag
from tracjo.utils.translation import _, tag_
from tracjo.wiki.formatter import format_to

from .conftest import only_provider

pytestmark = pytest.mark.django_db


def text(response):
    return response.content.decode()


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


@pytest.fixture
def wiki():
    """The events of the wiki, as ``WikiModule`` provides them, for the
    changes that a test records with `wiki.changes.append((name, version,
    comment, author, time))`, and those of the attachments in
    `wiki.attachments`, a list of ``(page, filename, description, author,
    time)``.
    """

    class AttachmentEvents(Component):
        def render_timeline_event(self, context, field, event):
            page, filename, description = event[3]
            if field == "url":
                return context.href.attachment("wiki", page, filename)
            elif field == "title":
                return tag_(
                    "%(attachment)s attached to %(resource)s",
                    attachment=tag.em(filename),
                    resource=tag.em(page, title=page),
                )
            elif field == "description":
                return format_to(None, context, description)

    class WikiEvents(Component, ITimelineEventProvider):
        changes = []
        attachments = []

        def get_timeline_filters(self, req):
            yield ("wiki", _("Wiki changes"))

        def get_timeline_events(self, req, start, stop, filters):
            if "wiki" in filters:
                wiki_realm = Resource("wiki")
                for name, version, comment, author, time in self.changes:
                    wiki_page = wiki_realm(id=name, version=version)
                    yield ("wiki", time, author, (wiki_page, comment))

                # Attachments
                for page, filename, description, author, time in self.attachments:
                    yield (
                        "attachment",
                        time,
                        author,
                        (page, filename, description),
                        AttachmentEvents(),
                    )

        def render_timeline_event(self, context, field, event):
            wiki_page, comment = event[3]
            if field == "url":
                return context.href.wiki(wiki_page.id, version=wiki_page.version)
            elif field == "title":
                name = tag.em(get_resource_name(wiki_page))
                if wiki_page.version > 1:
                    return tag_("%(page)s edited", page=name)
                else:
                    return tag_("%(page)s created", page=name)
            elif field == "description":
                markup = format_to(None, context.child(resource=wiki_page), comment)
                if wiki_page.version > 1:
                    diff_href = context.href.wiki(
                        wiki_page.id, version=wiki_page.version, action="diff"
                    )
                    markup = tag(markup, " (", tag.a(_("diff"), href=diff_href), ")")
                return markup

    only_provider(WikiEvents)
    registry.enable_component(AttachmentEvents)
    return WikiEvents


#: The item of the timeline in the main navigation, when it is the active one.
ACTIVE_ITEM = r'<li class="[^"]*\bactive\b[^"]*"><a href="/timeline">Timeline</a></li>'


def go_to_timeline(client, **params):
    response = client.get("/timeline", params)
    assert response.status_code == 200
    return text(response)


def test_regression_rev5883(client, admin, wiki):
    """Test for regression of the timeline fix in r5883
    From Tim:
    the issue was that event.markup was never being output anywhere, so
    you actually have to render the template with a wiki modification
    and see if '(diff)' shows up as the text in a link
    also note that (diff) should _not_ show up for a wiki creation
    """
    pagename = "RandomPage"
    now = datetime_now(utc)
    wiki.changes.append((pagename, 1, "", "admin", now - timedelta(minutes=2)))
    html = go_to_timeline(client)
    assert pagename in html
    assert not re.search(pagename + ".*diff</a>\\)", html, re.DOTALL)
    wiki.changes.append(
        (pagename, 2, "A random sentence.", "admin", now - timedelta(minutes=1))
    )
    html = go_to_timeline(client)
    assert re.search(pagename + ".*diff</a>\\)", html, re.DOTALL)
    assert (
        f'A random sentence. (<a href="/wiki/{pagename}?action=diff&amp;version=2">'
        "diff</a>)"
    ) in html


def test_regression_ticket12946(client, admin, wiki):
    """Empty <dd> element should not be created when there is
    no comment associated with an event.
    """
    pagename = "RandomPage"
    now = datetime_now(utc)
    wiki.changes.append((pagename, 1, "", "admin", now - timedelta(minutes=2)))
    go_to_timeline(client)
    wiki.attachments.append(
        (pagename, "file.txt", "", "admin", now - timedelta(minutes=1))
    )
    html = go_to_timeline(client)
    assert re.search('<dt class="attachment unread">.*?</dt>', html, re.DOTALL)
    assert not re.search(
        '<dt class="attachment unread">.*?</dt>[ \t\n]+'
        '<dd class="attachment">[ \t\n]*</dd>',
        html,
        re.DOTALL,
    )
    assert '<dd class="attachment">' not in html
    assert '<dd class="wiki">' not in html


def test_rss_format(client, admin, wiki):
    """Test timeline in RSS format."""
    set_config("project", "name", "Functional Tests")
    pagename = "RandomPage"
    time = datetime_now(utc) - timedelta(minutes=1)
    wiki.changes.append((pagename, 1, "A random sentence.", "admin", time))
    html = go_to_timeline(client)
    link = re.search(
        r'<a rel="nofollow" href="([^"]+)" class="rss">\s*RSS Feed</a>', html
    )
    href = link.group(1).replace("&amp;", "&")
    response = client.get(href, follow=True)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/rss+xml;charset=utf-8"
    content = text(response)
    pattern = rf"""<\?xml version="1.0"\?>[\n]+
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Functional Tests</title>
    <link>http://testserver/timeline</link>
    <description>Trac Timeline</description>
    <language>en</language>
    <generator>Tracjo [^<]+</generator>
    <image>
      <title>Functional Tests</title>
      <url>http://testserver/chrome/site/your_project_logo.png</url>
      <link>http://testserver/timeline</link>
    </image>
    <item>
      <title>{pagename} created</title>

      <dc:creator>admin</dc:creator>
      <pubDate>{http_date(time)}</pubDate>
      <link>http://testserver/wiki/{pagename}\?version=1</link>
      <guid isPermaLink="false">http://testserver/wiki/{pagename}\?version=1/\d+</guid>
      <description>[^<]+</description>
      <category>wiki</category>
    </item>
"""
    assert re.match(pattern, content, re.MULTILINE | re.DOTALL), content
    # the whole document, whitespace included, is as Trac writes it
    assert content.endswith("    </item>\n   </channel>\n</rss>")


# -- Not in Trac's functional tests


def test_timeline_page(client, admin, wiki):
    """The page: its form, the events grouped by day, the links to the
    other periods and to the feed."""
    now = datetime_now(utc)
    wiki.changes.extend(
        [
            ("PageOne", 1, "", "admin", now),
            ("PageTwo", 1, "With ''a'' comment", None, now - timedelta(days=1)),
            ("PageOne", 2, "", "joe", now - timedelta(days=1, minutes=1)),
            ("PageTwo", 2, "", "joe", now - timedelta(days=5)),
        ]
    )
    html = go_to_timeline(client)

    assert "<title>Timeline – My Project</title>" in html
    assert '<link rel="stylesheet" href="/chrome/common/css/timeline.css"' in html
    assert re.search(ACTIVE_ITEM, html)
    assert '<form id="prefs" method="get" action="/timeline">' in html
    assert re.search(
        r'<label>View changes from <input type="text" id="fromdate" '
        r'class="trac-datepicker" size="10"\s+name="from" value="[^"]+" /></label> '
        r'<br /> <label>going back <input type="text" size="3" name="daysback" '
        r'value="30" /> days</label> <br /> <label>by author <input type="text" '
        r'size="16" name="authors" value="" /></label>',
        html,
    )
    assert re.search(
        r'<input type="checkbox" name="wiki"\s+checked="checked"/> Wiki changes', html
    )
    assert '<input type="submit" name="update" value="Update" />' in html

    # one heading per day, the most recent day first
    content = html.split('<div id="content" class="timeline">')[1]
    headings = re.findall(r"<h2>([^<]*)</h2>", content)
    assert len(headings) == 3
    assert headings[0].endswith(": Today")
    assert headings[1].endswith(": Yesterday")
    assert headings[2].endswith(": ")
    assert html.count("<dl>") == 3
    titles = re.findall(r"<em>(\w+)</em> (created|edited)", html)
    assert titles == [
        ("PageOne", "created"),
        ("PageTwo", "created"),
        ("PageOne", "edited"),
        ("PageTwo", "edited"),
    ]
    # an event with an author, and one without
    assert re.search(
        r'<dt class="wiki">\s*<a href="/wiki/PageOne\?version=1">\s*'
        r'<span class="time">[^<]+</span> <em>PageOne</em> created by '
        r'<span class="trac-author-user">admin</span>\s*</a>\s*</dt>',
        html,
    )
    assert re.search(
        r'<span class="time">[^<]+</span> <em>PageTwo</em> created\s*</a>\s*</dt>\s*'
        r'<dd class="wiki">\s*With <em>a</em> comment\s*</dd>',
        html,
    )

    assert (
        '<a class="prev" href="/timeline?authors=&amp;daysback=30&amp;from='
    ) in html
    assert '<span class="missing">Next Period &rarr;</span>' in html
    assert re.search(
        r'<link rel="alternate" class="rss" '
        r'href="/login\?next=%2Ftimeline%3Fwiki%3Don%26authors%3D%26daysback%3D90'
        r'%26format%3Drss%26max%3D50" title="RSS Feed" type="application/rss\+xml" />',
        html,
    )
    assert "var jquery_ui=" in html
    assert '<a href="/wiki/TracTimeline">TracTimeline</a>' in html


def test_new_events_are_marked(client, admin, wiki):
    """What happened since the last visit is set apart, in each day."""
    now = datetime_now(utc)
    wiki.changes.append(("PageOne", 1, "", "admin", now - timedelta(minutes=30)))
    html = go_to_timeline(client)
    assert "unread" not in html

    wiki.changes.append(("PageTwo", 1, "comment", "admin", now - timedelta(minutes=20)))
    html = go_to_timeline(client)
    assert re.search(
        r'<dl class="unread">\s*<dt class="wiki unread">\s*'
        r'<a href="/wiki/PageTwo\?version=1">.*?</dt>\s*<dd class="wiki">\s*'
        r'comment\s*</dd>\s*</dl>\s*<dl>\s*<dt class="wiki">\s*'
        r'<a href="/wiki/PageOne\?version=1">',
        html,
        re.DOTALL,
    )
    # still new when the form is submitted
    html = go_to_timeline(client, update="Update", wiki="on")
    assert html.count('<dl class="unread">') == 1
    # no longer on the visit after the next
    go_to_timeline(client)
    assert "unread" not in go_to_timeline(client)


def test_event_of_the_requested_time_is_highlighted(client, admin, wiki):
    """A link to a point in time (`timeline:` links, the dates of the
    pages) highlights the events of that time."""
    wiki.changes.extend(
        [
            ("PageOne", 1, "one", "admin", _utc(2018, 4, 28, 10, 11, 12, 500000)),
            ("PageTwo", 1, "two", "admin", _utc(2018, 4, 28, 10, 11, 13)),
            ("PageThree", 1, "", "admin", _utc(2018, 4, 28, 10, 50)),
            ("PageFour", 1, "", "admin", _utc(2018, 4, 28, 11, 11, 12)),
        ]
    )

    def highlighted(precision):
        html = go_to_timeline(
            client, **{"from": "2018-04-28T10:11:12Z", "precision": precision}
        )
        events = re.findall(
            r'<dt class="wiki( highlight)?">\s*<a href="/wiki/(\w+)\?', html
        )
        assert len(events) == 4
        descriptions = re.findall(r'<dd class="wiki highlight">\s*(\w+)', html)
        return [name for mark, name in events if mark], descriptions

    assert highlighted("second") == (["PageOne"], ["one"])
    assert highlighted("minutes") == (["PageTwo", "PageOne"], ["two", "one"])
    assert highlighted("hours") == (
        ["PageThree", "PageTwo", "PageOne"],
        ["two", "one"],
    )
    assert highlighted("") == ([], [])


def _utc(*args):
    from datetime import datetime

    return datetime(*args, tzinfo=utc)


def test_timeline_requires_permission(client):
    response = client.get("/timeline")
    assert response.status_code == 403
    assert "TIMELINE_VIEW privileges are required" in text(response)
    PermissionSystem().grant_permission("anonymous", "TIMELINE_VIEW")
    assert client.get("/timeline").status_code == 200
    # anonymous visitors get the feed directly
    html = go_to_timeline(client)
    assert 'href="/timeline?' in html and "format=rss" in html


def test_invalid_from_date(client, admin, wiki):
    html = go_to_timeline(client, **{"from": "tomorrow-ish"})
    assert "&#34;tomorrow-ish&#34; is an invalid date" in html or (
        '"tomorrow-ish" is an invalid date' in html
    )


def test_timeline_as_default_handler(client, admin, wiki):
    """`TimelineModule` can serve the start page of the site."""
    set_config("trac", "default_handler", "TimelineModule")
    wiki.changes.append(("PageOne", 1, "", "admin", datetime_now(utc)))
    response = client.get("/")
    assert response.status_code == 200
    html = text(response)
    assert '<div id="content" class="timeline">' in html
    assert '<form id="prefs" method="get" action="/">' in html
    assert "<em>PageOne</em> created" in html
    assert re.search(ACTIVE_ITEM, html)


def test_disabled_module(client, admin):
    """The timeline does not exist when its component is disabled, while
    dates are still shown."""
    from tracjo.timeline.web_ui import TimelineModule

    set_config("components", "tracjo.timeline.web_ui.timelinemodule", "disabled")
    assert client.get("/timeline").status_code == 404
    assert registry[TimelineModule] is None


def test_feed_of_failing_provider(client, admin, wiki):
    """A provider that fails does not break the page: the user is warned."""

    class Failing(Component, ITimelineEventProvider):
        def get_timeline_filters(self, req):
            return [("failing", "Failing")]

        def get_timeline_events(self, req, start, stop, filters):
            raise RuntimeError("out of <order>")

        def render_timeline_event(self, context, field, event):
            return None

    registry.enable_component(Failing)
    wiki.changes.append(("PageOne", 1, "", "admin", datetime_now(utc)))
    html = go_to_timeline(client)
    assert "Failing failed with RuntimeError: out of &lt;order&gt;" in html
    assert "<em>PageOne</em> created" in html
