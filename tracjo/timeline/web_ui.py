"""The timeline (ported from ``trac.timeline.web_ui``).

``/timeline`` lists what happened in the project, most recent first: the
events come from the `ITimelineEventProvider` components. ``format=rss``
turns the list into a feed.

The module is also a request filter: it replaces the ``pretty_dateinfo``
and ``dateinfo`` functions of the template data with versions whose dates
link to the timeline.
"""

import re
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta

from django.template.response import TemplateResponse

from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.config import BoolOption, IntOption
from tracjo.core.exceptions import TracError
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils.datefmt import (
    datetime_now,
    format_date,
    format_datetime,
    format_time,
    localtz,
    parse_date,
    pretty_timedelta,
    to_datetime,
    to_utimestamp,
    truncate_datetime,
    user_time,
    utc,
)
from tracjo.utils.html import tag
from tracjo.utils.text import to_unicode
from tracjo.utils.translation import _
from tracjo.web.api import (
    INavigationContributor,
    IRequestFilter,
    IRequestHandler,
    handled_by,
)
from tracjo.web.chrome import (
    Chrome,
    accesskey,
    add_link,
    add_stylesheet,
    add_warning,
    auth_link,
    component_guard,
    prevnext_nav,
    web_context,
)
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.formatter import (
    concat_path_query_fragment,
    split_url_into_path_query_fragment,
)

from .api import ITimelineEventProvider

__all__ = ["TimelineModule", "timeline"]

#: The content type of the feed, as Trac sends it.
RSS_CONTENT_TYPE = "application/rss+xml;charset=utf-8"


class TimelineModule(
    Component,
    INavigationContributor,
    IPermissionRequestor,
    IRequestHandler,
    IRequestFilter,
    IWikiSyntaxProvider,
):
    event_providers = ExtensionPoint(ITimelineEventProvider)

    default_daysback = IntOption(
        "timeline",
        "default_daysback",
        30,
        """Default number of days displayed in the Timeline, in days.
        """,
    )

    max_daysback = IntOption(
        "timeline",
        "max_daysback",
        90,
        """Maximum number of days (-1 for unlimited) displayable in the
        Timeline.
        """,
    )

    abbreviated_messages = BoolOption(
        "timeline",
        "abbreviated_messages",
        True,
        """Whether wiki-formatted event messages should be truncated or not.

        This only affects the default rendering, and can be overridden by
        specific event providers, see their own documentation.
        """,
    )

    _authors_pattern = re.compile(r'(-)?(?:"([^"]*)"|\'([^\']*)\'|([^\s]+))')

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "timeline"

    def get_navigation_items(self, request):
        if "TIMELINE_VIEW" in request.perm("timeline"):
            yield (
                "mainnav",
                "timeline",
                tag.a(
                    _("Timeline"),
                    href=request.href.timeline(),
                    accesskey=accesskey(request, 2),
                ),
            )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return ["TIMELINE_VIEW"]

    # IRequestHandler methods

    def process_request(self, request):
        request.perm("timeline").require("TIMELINE_VIEW")

        format = request.args.get("format")
        maxrows = request.args.getint("max", 50 if format == "rss" else 0)
        lastvisit = request.prefs.as_int("timeline.lastvisit", 0)

        # indication of new events is unchanged when form is updated by user
        revisit = any(
            a in request.args for a in ["update", "from", "daysback", "author"]
        )
        if revisit:
            lastvisit = request.prefs.as_int("timeline.nextlastvisit", lastvisit)

        # Parse the from date and adjust the timestamp to the last second of
        # the day
        fromdate = datetime_now(request.tz)
        today = truncate_datetime(fromdate)
        yesterday = to_datetime(
            today.replace(tzinfo=None) - timedelta(days=1), request.tz
        )
        precisedate = precision = None
        if "from" in request.args:
            # Acquire from date only from non-blank input
            reqfromdate = request.args.get("from").strip()
            if reqfromdate:
                try:
                    precisedate = user_time(request, parse_date, reqfromdate)
                except TracError as e:
                    add_warning(request, e)
                else:
                    fromdate = precisedate.astimezone(request.tz)
            precision = request.args.get("precision", "")
            if precision.startswith("second"):
                precision = timedelta(seconds=1)
            elif precision.startswith("minute"):
                precision = timedelta(minutes=1)
            elif precision.startswith("hour"):
                precision = timedelta(hours=1)
            else:
                precision = None
        fromdate = to_datetime(
            datetime(fromdate.year, fromdate.month, fromdate.day, 23, 59, 59, 999999),
            request.tz,
        )

        pref = request.prefs.as_int("timeline.daysback", self.default_daysback)
        default = 90 if format == "rss" else pref
        # A negative `max_daysback` lifts the limit, as its documentation
        # says. (Trac passes the option on as it is, which turns every
        # requested value into -1.)
        max_daysback = self.max_daysback
        daysback = request.args.as_int(
            "daysback", default, min=1, max=max_daysback if max_daysback >= 0 else None
        )

        authors = request.args.get("authors")
        if authors is None and format != "rss":
            authors = request.prefs.get("timeline.authors")
        authors = (authors or "").strip()

        data = {
            "fromdate": fromdate,
            "daysback": daysback,
            "authors": authors,
            "today": today,
            "yesterday": yesterday,
            "precisedate": precisedate,
            "precision": precision,
            "events": [],
            "filters": [],
            "abbreviated_messages": self.abbreviated_messages,
        }

        available_filters = []
        for event_provider in self.event_providers:
            with _guard(request, event_provider):
                available_filters += event_provider.get_timeline_filters(request) or []

        # check the request or session for enabled filters, or use default
        filters = [f[0] for f in available_filters if f[0] in request.args]
        if not filters and format != "rss":
            filters = [
                f[0]
                for f in available_filters
                if request.prefs.as_int("timeline.filter." + f[0])
            ]
        if not filters:
            filters = [f[0] for f in available_filters if len(f) == 2 or f[2]]

        # save the results of submitting the timeline form to the session
        if "update" in request.args:
            for filter_ in available_filters:
                key = f"timeline.filter.{filter_[0]}"
                if filter_[0] in request.args:
                    request.prefs[key] = "1"
                elif key in request.prefs:
                    del request.prefs[key]

        stop = fromdate
        start = to_datetime(
            stop.replace(tzinfo=None) - timedelta(days=daysback + 1), request.tz
        )

        # create author include and exclude sets
        include = set()
        exclude = set()
        for match in self._authors_pattern.finditer(authors):
            name = (match.group(2) or match.group(3) or match.group(4)).lower()
            if match.group(1):
                exclude.add(name)
            else:
                include.add(name)

        # gather all events for the given period of time
        events = []
        for provider in self.event_providers:
            with _guard(request, provider):
                for event in (
                    provider.get_timeline_events(request, start, stop, filters) or []
                ):
                    author = (event[2] or "").lower()
                    if (not include or author in include) and author not in exclude:
                        events.append(
                            self._event_data(request, provider, event, lastvisit)
                        )

        # prepare sorted global list
        events = sorted(events, key=lambda e: e["datetime"], reverse=True)
        if maxrows:
            events = events[:maxrows]

        data["events"] = events

        if format == "rss":
            rss_context = web_context(request, absurls=True)
            rss_context.set_hints(wiki_flavor="html", shorten_lines=False)
            data["context"] = rss_context
            return TemplateResponse(
                request, "timeline.rss", data, content_type=RSS_CONTENT_TYPE
            )
        else:
            request.prefs.set("timeline.daysback", daysback, self.default_daysback)
            request.prefs.set("timeline.authors", authors, "")
            # store lastvisit
            if events and not revisit:
                lastviewed = to_utimestamp(events[0]["datetime"])
                request.prefs["timeline.lastvisit"] = max(lastvisit, lastviewed)
                request.prefs["timeline.nextlastvisit"] = lastvisit
            html_context = web_context(request)
            html_context.set_hints(
                wiki_flavor="oneliner", shorten_lines=self.abbreviated_messages
            )
            data["context"] = html_context

        add_stylesheet(request, "common/css/timeline.css")
        rss_href = request.href.timeline(
            [(f, "on") for f in filters],
            daysback=90,
            max=50,
            authors=authors,
            format="rss",
        )
        add_link(
            request,
            "alternate",
            auth_link(request, rss_href),
            _("RSS Feed"),
            "application/rss+xml",
            "rss",
        )
        Chrome().add_jquery_ui(request)

        for filter_ in available_filters:
            data["filters"].append(
                {
                    "name": filter_[0],
                    "label": filter_[1],
                    "enabled": filter_[0] in filters,
                }
            )

        # Navigation to the previous/next period of 'daysback' days
        previous_start = fromdate.replace(tzinfo=None) - timedelta(days=daysback + 1)
        previous_start = format_date(
            previous_start, format="iso8601", tzinfo=request.tz
        )
        add_link(
            request,
            "prev",
            request.href.timeline(
                from_=previous_start, authors=authors, daysback=daysback
            ),
            _("Previous Period"),
        )
        if today - fromdate > timedelta(days=0):
            next_start = fromdate.replace(tzinfo=None) + timedelta(days=daysback + 1)
            next_start = format_date(
                to_datetime(next_start, request.tz),
                format="iso8601",
                tzinfo=request.tz,
            )
            add_link(
                request,
                "next",
                request.href.timeline(
                    from_=next_start, authors=authors, daysback=daysback
                ),
                _("Next Period"),
            )
        prevnext_nav(request, _("Previous Period"), _("Next Period"))

        return TemplateResponse(request, "timeline.html", data)

    # IRequestFilter methods

    def pre_process_request(self, request, handler):
        return handler

    def post_process_request(self, request, template, data, metadata=None):
        if data:

            def pretty_dateinfo(date, format=None, dateonly=False):
                if not date:
                    return ""
                if format == "date":
                    absolute = user_time(request, format_date, date)
                else:
                    absolute = user_time(request, format_datetime, date)
                now = datetime_now(localtz)
                relative = pretty_timedelta(date, now)
                if not format:
                    format = request.prefs.get(
                        "dateinfo", Chrome().default_dateinfo_format
                    )
                if format == "relative":
                    if date > now:
                        label = (
                            _("in %(relative)s", relative=relative)
                            if not dateonly
                            else relative
                        )
                        title = _(
                            "on %(date)s at %(time)s",
                            date=user_time(request, format_date, date),
                            time=user_time(request, format_time, date),
                        )
                        return tag.span(label, title=title)
                    else:
                        label = (
                            _("%(relative)s ago", relative=relative)
                            if not dateonly
                            else relative
                        )
                        title = _(
                            "See timeline at %(absolutetime)s", absolutetime=absolute
                        )
                else:
                    if dateonly:
                        label = absolute
                    elif request.lc_time == "iso8601":
                        label = _("at %(iso8601)s", iso8601=absolute)
                    elif format == "date":
                        label = _("on %(date)s", date=absolute)
                    else:
                        label = _(
                            "on %(date)s at %(time)s",
                            date=user_time(request, format_date, date),
                            time=user_time(request, format_time, date),
                        )
                    if date > now:
                        title = _("in %(relative)s", relative=relative)
                        return tag.span(label, title=title)
                    title = _(
                        "See timeline %(relativetime)s ago", relativetime=relative
                    )
                return self.get_timeline_link(
                    request, date, label, precision="second", title=title
                )

            def dateinfo(date):
                return pretty_dateinfo(date, format="relative", dateonly=True)

            # Django's templates call the callables they find in their
            # data; these two take arguments and are for template tags.
            pretty_dateinfo.do_not_call_in_templates = True
            dateinfo.do_not_call_in_templates = True
            data["pretty_dateinfo"] = pretty_dateinfo
            data["dateinfo"] = dateinfo
        return template, data, metadata

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        def link_resolver(formatter, ns, target, label):
            path, query, fragment = split_url_into_path_query_fragment(target)
            precision = None
            time = path.split("T", 1)
            if len(time) > 1:
                time = time[1].split("Z")[0]
                if len(time) >= 6:
                    precision = "seconds"
                elif len(time) >= 4:
                    precision = "minutes"
                elif len(time) >= 2:
                    precision = "hours"
            try:
                dt = parse_date(path, utc, locale="iso8601", hint="iso8601")
                return self.get_timeline_link(
                    formatter.req, dt, label, precision, query, fragment
                )
            except TracError as e:
                return tag.a(label, title=to_unicode(e), class_="timeline missing")

        yield "timeline", link_resolver

    # Public methods

    def get_timeline_link(
        self,
        req,
        date,
        label=None,
        precision="hours",
        query=None,
        fragment=None,
        title=None,
    ):
        iso_date = format_datetime(date, "iso8601", req.tz)
        href = req.href.timeline(from_=iso_date, precision=precision)
        return tag.a(
            label or iso_date,
            class_="timeline",
            title=title or _("See timeline at %(absolutetime)s", absolutetime=iso_date),
            href=concat_path_query_fragment(href, query, fragment),
        )

    # Internal methods

    def _event_data(self, req, provider, event, lastvisit):
        """Compose the timeline event date from the event tuple and prepared
        provider methods"""
        if len(event) == 5:  # with special provider
            kind, date, author, data, provider = event
        else:
            kind, date, author, data = event

        def render(field, context):
            return provider.render_timeline_event(context, field, event)

        # Called with arguments by the template tags, never by a template.
        render.do_not_call_in_templates = True
        localized_datetime = to_datetime(date, tzinfo=req.tz)
        localized_date = truncate_datetime(localized_datetime)
        datetime_uid = to_utimestamp(localized_datetime)
        return {
            "kind": kind,
            "author": author,
            "date": localized_date,
            "datetime": localized_datetime,
            "datetime_uid": datetime_uid,
            "render": render,
            "unread": lastvisit and lastvisit < datetime_uid,
            "event": event,
            "data": data,
            "provider": provider,
        }


@contextmanager
def _guard(request, component):
    """Trap any exception raised while working with an event provider: the
    error is logged, the user is warned, and the timeline goes on with what
    the other providers have.

    This is what Trac's ``component_guard`` does. Tracjo's logs and warns
    likewise, then lets the exception through.
    """
    with suppress(Exception), component_guard(request, component):
        yield


@handled_by(TimelineModule)
def timeline(request):
    """``/timeline``."""
    return TimelineModule().process_request(request)
