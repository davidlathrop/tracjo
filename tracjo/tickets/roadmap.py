"""The roadmap and the milestones (ported from ``trac.ticket.roadmap``).

`RoadmapModule` serves ``/roadmap``, the overview of the milestones with
the progress of their tickets, and its iCalendar export. `MilestoneModule`
serves ``/milestone/<name>``: viewing a milestone with the progress of its
tickets grouped by a field, creating, editing, completing (retargeting the
open tickets) and deleting it. It also manages the resources of the
``milestone`` realm, which is what lets milestones have attachments, and
provides their timeline events, search results and ``milestone:`` links.

The statistics shown in the progress bars come from an
`ITicketGroupStatsProvider`, by default `DefaultTicketGroupStatsProvider`,
which groups the tickets by status as ``[milestone-groups]`` says. The
helpers computing them (`get_ticket_stats`, `get_tickets_for_milestone`,
`apply_ticket_permissions`, `milestone_stats_data`, `grouped_stats_data`...)
are used by the query and the report modules too; they keep Trac's names
and arguments, without the ``env`` argument.
"""

import importlib
import importlib.util
import io
import itertools
import logging
import re
from abc import abstractmethod
from copy import deepcopy
from datetime import datetime, timedelta

from django.db.models import Count, F, OuterRef, Subquery
from django.http import HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.safestring import mark_safe

import tracjo
from tracjo.core.components import Component, Interface, registry
from tracjo.core.config import ConfigSection, ExtensionOption, Option
from tracjo.core.exceptions import TracError
from tracjo.core.project import project
from tracjo.core.resource import (
    IResourceManager,
    Resource,
    ResourceExistsError,
    ResourceNotFound,
    get_resource_name,
    get_resource_url,
)
from tracjo.perm.api import IPermissionRequestor
from tracjo.search.api import ISearchSource, search_to_regexps, shorten_result
from tracjo.timeline.api import ITimelineEventProvider
from tracjo.utils import as_bool, partition
from tracjo.utils.datefmt import (
    datetime_now,
    format_date,
    format_datetime,
    get_datetime_format_hint,
    parse_date,
    pretty_timedelta,
    to_datetime,
    user_time,
    utc,
)
from tracjo.utils.html import classes, tag
from tracjo.utils.text import CRLF, exception_to_unicode, to_unicode
from tracjo.utils.translation import _, tag_
from tracjo.web.api import (
    HTTPBadRequest,
    INavigationContributor,
    IRequestHandler,
    handled_by,
)
from tracjo.web.chrome import (
    Chrome,
    accesskey,
    add_link,
    add_notice,
    add_stylesheet,
    add_warning,
    auth_link,
    prevnext_nav,
    web_context,
)
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.formatter import format_to

from .api import TicketSystem
from .models import (
    Milestone,
    MilestoneCache,
    Priority,
    Ticket,
    TicketChange,
    TicketCustom,
)

__all__ = [
    "DefaultTicketGroupStatsProvider",
    "ITicketGroupStatsProvider",
    "MilestoneModule",
    "RoadmapModule",
    "TicketGroupStats",
    "apply_ticket_permissions",
    "get_num_tickets_for_milestone",
    "get_ticket_stats",
    "get_tickets_for_all_milestones",
    "get_tickets_for_milestone",
    "group_milestones",
    "grouped_stats_data",
    "milestone",
    "milestone_stats_data",
    "roadmap",
]

log = logging.getLogger(__name__)


class ITicketGroupStatsProvider(Interface):
    @abstractmethod
    def get_ticket_group_stats(self, ticket_ids):
        """Gather statistics on a group of tickets.

        This method returns a valid `TicketGroupStats` object.
        """


class TicketGroupStats:
    """Encapsulates statistics on a group of tickets."""

    def __init__(self, title, unit):
        """
        :param title: the display name of this group of stats (e.g.
                      ``'ticket status'``)
        :param unit: is the units for these stats in plural form,
                     e.g. ``_('hours'``)
        """
        self.title = title
        self.unit = unit
        self.count = 0
        self.qry_args = {}
        self.intervals = []
        self.done_percent = 0
        self.done_count = 0

    def add_interval(self, title, count, qry_args, css_class, overall_completion=None):
        """Adds a division to this stats' group's progress bar.

        :param title: the display name (e.g. ``'closed'``, ``'spent
                      effort'``) of this interval that will be
                      displayed in front of the unit name
        :param count: the number of units in the interval
        :param qry_args: a dict of extra params that will yield the
                         subset of tickets in this interval on a query.
        :param css_class: is the css class that will be used to
                          display the division
        :param overall_completion: can be set to true to make this
                                   interval count towards overall
                                   completion of this group of
                                   tickets.
        """
        self.intervals.append(
            {
                "title": title,
                "count": count,
                "qry_args": qry_args,
                "css_class": css_class,
                "percent": 0,
                "overall_completion": overall_completion,
            }
        )
        self.count = self.count + count

    def refresh_calcs(self):
        if self.count < 1:
            return
        total_percent = 0
        self.done_percent = 0
        self.done_count = 0
        for interval in self.intervals:
            interval["percent"] = round(
                float(interval["count"] / float(self.count) * 100)
            )
            total_percent = total_percent + interval["percent"]
            if interval["overall_completion"]:
                self.done_percent += interval["percent"]
                self.done_count += interval["count"]

        # We want the percentages to add up to 100%. To do that, we fudge one
        # of the intervals. If we're < 100%, we add to the smallest non-zero
        # interval. If we're > 100%, we subtract from the largest interval.
        # The interval is adjusted to make the intervals sum to 100%.
        if self.done_count and total_percent != 100:
            fudge_amt = 100 - total_percent
            fudge_int = next(
                i
                for i in sorted(
                    self.intervals, key=lambda k: k["percent"], reverse=(fudge_amt < 0)
                )
                if i["percent"]
            )
            fudge_int["percent"] += fudge_amt
            self.done_percent += fudge_amt


class DefaultTicketGroupStatsProvider(Component, ITicketGroupStatsProvider):
    """Configurable ticket group statistics provider.

    See :teo:`TracIni#milestone-groups-section` for a detailed
    example configuration.
    """

    milestone_groups_section = ConfigSection(
        "milestone-groups",
        """As the workflow for tickets is now configurable, there can
        be many ticket states, and simply displaying closed tickets
        vs. all the others is maybe not appropriate in all cases. This
        section enables one to easily create ''groups'' of states that
        will be shown in different colors in the milestone progress
        bar.

        Note that the groups can only be based on the ticket
        //status//, nothing else. In particular, it's not possible to
        distinguish between different closed tickets based on the
        //resolution//.

        Example configuration with three groups, //closed//, //new//
        and //active// (the default only has closed and active):
        {{{
        # the 'closed' group correspond to the 'closed' tickets
        closed = closed

        # .order: sequence number in the progress bar
        closed.order = 0

        # .query_args: optional parameters for the corresponding
        #              query. In this example, the changes from the
        #              default are two additional columns ('created' and
        #              'modified'), and sorting is done on 'created'.
        closed.query_args = group=resolution,order=time,col=id,col=summary,col=owner,col=type,col=priority,col=component,col=severity,col=time,col=changetime

        # .overall_completion: indicates groups that count for overall
        #                      completion percentage
        closed.overall_completion = true

        new = new
        new.order = 1
        new.css_class = new
        new.label = new

        # Note: one catch-all group for other statuses is allowed
        active = *
        active.order = 2

        # .css_class: CSS class for this interval
        active.css_class = open

        # .label: displayed label for this group
        active.label = in progress
        }}}

        The definition consists in a comma-separated list of accepted
        status. Also, '*' means any status and could be used to
        associate all remaining states to one catch-all group.

        The CSS class can be one of: new (yellow), open (no color) or
        closed (green). Other styles can easily be added using custom
        CSS rule: `table.progress td.<class> { background: <color> }`
        to a [TracInterfaceCustomization#SiteAppearance site/style.css] file
        for example.
        """,  # noqa: E501 - the example is kept as it is in Trac
    )

    default_milestone_groups = [
        {
            "name": "closed",
            "status": "closed",
            "query_args": "group=resolution",
            "overall_completion": "true",
        },
        {"name": "active", "status": "*", "css_class": "open"},
    ]

    def _get_ticket_groups(self):
        """Returns a list of dict describing the ticket groups
        in the expected order of appearance in the milestone progress bars.
        """
        if "milestone-groups" in self.config:
            groups = {}
            order = 0
            for groupname, value in self.milestone_groups_section.options():
                qualifier = "status"
                if "." in groupname:
                    groupname, qualifier = groupname.split(".", 1)
                group = groups.setdefault(
                    groupname, {"name": groupname, "order": order}
                )
                group[qualifier] = value
                order = max(order, int(group["order"])) + 1
            return sorted(groups.values(), key=lambda g: int(g["order"]))
        else:
            # A copy: the groups get the set of their statuses below.
            return deepcopy(self.default_milestone_groups)

    def get_ticket_group_stats(self, ticket_ids):
        total_cnt = len(ticket_ids)
        all_statuses = set(TicketSystem().get_all_status())
        status_cnt = {}
        for s in all_statuses:
            status_cnt[s] = 0
        if total_cnt:
            for status, count in _count_statuses(sorted(ticket_ids)):
                status_cnt[status] = count

        stat = TicketGroupStats(_("ticket status"), _("tickets"))
        remaining_statuses = set(all_statuses)
        groups = self._get_ticket_groups()
        catch_all_group = None
        # we need to go through the groups twice, so that the catch up group
        # doesn't need to be the last one in the sequence
        for group in groups:
            status_str = group["status"].strip()
            if status_str == "*":
                if catch_all_group:
                    raise TracError(
                        _(
                            "'%(group1)s' and '%(group2)s' milestone groups "
                            'both are declared to be "catch-all" groups. '
                            "Please check your configuration.",
                            group1=group["name"],
                            group2=catch_all_group["name"],
                        )
                    )
                catch_all_group = group
            else:
                group_statuses = {
                    s.strip() for s in status_str.split(",")
                } & all_statuses
                if group_statuses - remaining_statuses:
                    raise TracError(
                        _(
                            "'%(groupname)s' milestone group reused status "
                            "'%(status)s' already taken by other groups. "
                            "Please check your configuration.",
                            groupname=group["name"],
                            status=", ".join(group_statuses - remaining_statuses),
                        )
                    )
                else:
                    remaining_statuses -= group_statuses
                group["statuses"] = group_statuses
        if catch_all_group:
            catch_all_group["statuses"] = remaining_statuses
        for group in groups:
            group_cnt = 0
            query_args = {}
            for s, cnt in status_cnt.items():
                if s in group["statuses"]:
                    group_cnt += cnt
                    query_args.setdefault("status", []).append(s)
                if "status" in query_args:
                    query_args["status"].sort()
            for arg in [
                kv for kv in group.get("query_args", "").split(",") if "=" in kv
            ]:
                k, v = (a.strip() for a in arg.split("=", 1))
                query_args.setdefault(k, []).append(v)
            stat.add_interval(
                group.get("label", group["name"]),
                group_cnt,
                query_args,
                group.get("css_class", group["name"]),
                as_bool(group.get("overall_completion")),
            )
        stat.refresh_calcs()
        return stat


#: How many ticket ids go into one query: SQLite limits the number of
#: parameters of a statement.
_IDS_PER_QUERY = 500


def _count_statuses(ticket_ids):
    """Count the tickets among `ticket_ids` by status: ``(status, count)``
    pairs, as ``SELECT status, count(status) ... GROUP BY status``."""
    counts = {}
    for start in range(0, len(ticket_ids), _IDS_PER_QUERY):
        rows = (
            Ticket.objects.filter(id__in=ticket_ids[start : start + _IDS_PER_QUERY])
            .values_list("status")
            .annotate(count=Count("status"))
            .order_by()
        )
        for status, count in rows:
            counts[status] = counts.get(status, 0) + count
    return counts.items()


def get_ticket_stats(provider, tickets):
    return provider.get_ticket_group_stats([t["id"] for t in tickets])


def _is_standard_field(field):
    """Tell whether `field` is a standard ticket field, that is a column
    of the ticket table."""
    fields = TicketSystem().get_ticket_fields()
    return any(field == f["name"] and not f.get("custom") for f in fields)


def _tickets_with_field(field):
    """The tickets, with the value of `field` (a standard or a custom
    field, or any name, whose value is then `None`) as ``value``."""
    if _is_standard_field(field):
        return Ticket.objects.annotate(value=F(field))
    custom = TicketCustom.objects.filter(ticket=OuterRef("pk"), name=field).values(
        "value"
    )[:1]
    return Ticket.objects.annotate(value=Subquery(custom))


def get_tickets_for_milestone(milestone=None, field="component"):
    """Retrieve all tickets associated with the given `milestone`."""
    if milestone is None:
        return []  # as ``WHERE milestone=NULL`` in Trac's query
    rows = (
        _tickets_with_field(field)
        .filter(milestone=milestone)
        .order_by("value", "id")
        .values_list("id", "status", "value")
    )
    return [
        {"id": tkt_id, "status": status, field: fieldval}
        for tkt_id, status, fieldval in rows
    ]


def get_tickets_for_all_milestones(field="component"):
    """Retrieve the tickets of all milestones, as a dict mapping the name
    of each milestone to its tickets, with the value of `field`."""
    rows = (
        _tickets_with_field(field)
        .filter(milestone__isnull=False)
        .exclude(milestone="")
        .order_by("milestone", "value", "id")
        .values_list("id", "status", "value", "milestone")
    )
    results = {}
    for milestone, group in itertools.groupby(rows, lambda row: row[3]):
        results[milestone] = [
            {"id": row[0], "status": row[1], field: row[2]} for row in group
        ]
    return results


def get_num_tickets_for_milestone(milestone, exclude_closed=False):
    """Returns the number of tickets associated with the milestone.

    :param milestone: name of a milestone or a Milestone instance.
    :param exclude_closed: whether tickets with status 'closed' should
                           be excluded from the count. Defaults to False.

    :since: 1.2
    """
    name = milestone.name if isinstance(milestone, Milestone) else milestone
    if name is None:
        return 0  # as ``WHERE milestone=NULL`` in Trac's query
    tickets = Ticket.objects.filter(milestone=name)
    if exclude_closed:
        # ``status != 'closed'`` in SQL, which leaves out NULL too
        tickets = tickets.filter(status__isnull=False).exclude(status="closed")
    return tickets.count()


def apply_ticket_permissions(req, tickets):
    """Apply permissions to a set of milestone tickets as returned by
    `get_tickets_for_milestone()`."""
    return [t for t in tickets if "TICKET_VIEW" in req.perm("ticket", t["id"])]


def _query_module_enabled():
    """Tell whether the query module exists and is enabled: the links of
    the progress bars lead to its pages."""
    if importlib.util.find_spec(f"{__package__}.query") is None:
        return False
    module = importlib.import_module(f"{__package__}.query")
    query_module = getattr(module, "QueryModule", None)
    return query_module is not None and registry[query_module] is not None


def milestone_stats_data(req, stat, name, grouped_by="component", group=None):
    has_query = _query_module_enabled()

    def query_href(extra_args):
        if not has_query:
            return None
        args = {"milestone": name, grouped_by: group, "group": "status"}
        args.update(extra_args)
        return req.href.query(args)

    return {
        "stats": stat,
        "stats_href": query_href(stat.qry_args),
        "interval_hrefs": [
            query_href(interval["qry_args"]) for interval in stat.intervals
        ],
    }


def _distinct_values(by):
    """The distinct values of the field `by` in the tickets, NULL counting
    as the empty string, in order (``SELECT DISTINCT COALESCE(by, '')``)."""
    if _is_standard_field(by):
        values = Ticket.objects.values_list(by, flat=True).distinct()
    else:
        values = (
            TicketCustom.objects.filter(name=by)
            .values_list("value", flat=True)
            .distinct()
        )
    return sorted({"" if value is None else value for value in values}, key=str)


def grouped_stats_data(stats_provider, tickets, by, per_group_stats_data):
    """Get the `tickets` stats data grouped by ticket field `by`.

    `per_group_stats_data(gstat, group_name)` should return a data dict to
    include for the group with field value `group_name`.
    """
    group_names = []
    for field in TicketSystem().get_ticket_fields():
        if field["name"] == by:
            if "options" in field:
                group_names = field["options"]
                if field.get("optional"):
                    group_names.insert(0, "")
            elif field.get("custom"):
                group_names = _distinct_values(by)
                if "" not in group_names:
                    group_names.insert(0, "")
            else:
                group_names = _distinct_values(by)
    max_count = 0
    data = []

    for name in group_names:
        values = (name,) if name else (None, name)
        group_tickets = [t for t in tickets if t[by] in values]
        if not group_tickets:
            continue

        gstat = get_ticket_stats(stats_provider, group_tickets)
        if gstat.count > max_count:
            max_count = gstat.count

        gs_dict = {"name": name}
        gs_dict.update(per_group_stats_data(gstat, name))
        data.append(gs_dict)

    for gs_dict in data:
        percent = 1.0
        if max_count:
            gstat = gs_dict["stats"]
            percent = float(gstat.count) / float(max_count) * 100
        gs_dict["percent_of_max_total"] = percent
    return data


def group_milestones(milestones, include_completed):
    """Group milestones into "open with due date", "open with no due date",
    and possibly "completed". Return a list of (label, milestones) tuples."""

    def category(m):
        return 1 if m.is_completed else 2 if m.due else 3

    open_due_milestones, open_not_due_milestones, closed_milestones = partition(
        [(m, category(m)) for m in milestones], (2, 3, 1)
    )
    groups = [
        (_("Open (by due date)"), open_due_milestones),
        (_("Open (no due date)"), open_not_due_milestones),
    ]
    if include_completed:
        groups.append((_("Closed"), closed_milestones))
    return groups


def _notify_batch_change(req, ticket_ids, comment, new_values):
    """Notify the change made to the tickets `ticket_ids` together, as
    Trac does with a ``BatchTicketChangeEvent``.

    The notification system is not there before chunk 10 ports it, under
    Trac's names: until then nothing is sent.
    """
    if (
        importlib.util.find_spec("tracjo.notification") is None
        or importlib.util.find_spec(f"{__package__}.notification") is None
    ):
        return
    notification_api = importlib.import_module("tracjo.notification.api")
    notification = importlib.import_module(f"{__package__}.notification")
    event = notification.BatchTicketChangeEvent(
        ticket_ids, None, req.authname, comment, new_values, None
    )
    try:
        notification_api.NotificationSystem().notify(event)
    except Exception as e:
        log.error(
            "Failure sending notification on ticket batch change: %s",
            exception_to_unicode(e),
        )
        add_warning(
            req,
            tag_(
                "The changes have been saved, but an error occurred while "
                "sending notifications: %(message)s",
                message=to_unicode(e),
            ),
        )


class RoadmapModule(
    Component, INavigationContributor, IPermissionRequestor, IRequestHandler
):
    """Overview of all the milestones."""

    stats_provider = ExtensionOption(
        "roadmap",
        "stats_provider",
        ITicketGroupStatsProvider,
        "DefaultTicketGroupStatsProvider",
        """Name of the component implementing `ITicketGroupStatsProvider`,
        which is used to collect statistics on groups of tickets for display
        in the roadmap views.""",
    )

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return "roadmap"

    def get_navigation_items(self, req):
        if "ROADMAP_VIEW" in req.perm:
            yield (
                "mainnav",
                "roadmap",
                tag.a(
                    _("Roadmap"), href=req.href.roadmap(), accesskey=accesskey(req, 3)
                ),
            )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        actions = [
            "MILESTONE_CREATE",
            "MILESTONE_DELETE",
            "MILESTONE_MODIFY",
            "MILESTONE_VIEW",
            "ROADMAP_VIEW",
        ]
        return ["ROADMAP_VIEW", ("ROADMAP_ADMIN", actions)]

    # IRequestHandler methods

    def process_request(self, req):
        """Serve ``/roadmap``: a `TemplateResponse`, or the iCalendar
        export with ``format=ics``."""
        req.perm.require("ROADMAP_VIEW")

        show = req.args.getlist("show")
        if "all" in show:
            show = ["completed"]

        milestones = Milestone.select("completed" in show)
        if "noduedate" in show:
            milestones = [m for m in milestones if m.due is not None or m.completed]
        milestones = [m for m in milestones if "MILESTONE_VIEW" in req.perm(m.resource)]

        stats = []
        queries = []

        all_tickets = get_tickets_for_all_milestones(field="owner")
        for milestone in milestones:
            tickets = all_tickets.get(milestone.name) or []
            tickets = apply_ticket_permissions(req, tickets)
            stat = get_ticket_stats(self.stats_provider, tickets)
            stats.append(milestone_stats_data(req, stat, milestone.name))
            # milestone['tickets'] = tickets  # for the iCalendar view

        if req.args.get("format") == "ics":
            return self._render_ics(req, milestones)

        # FIXME should use the 'webcal:' scheme, probably
        username = None
        if req.authname and req.authname != "anonymous":
            username = req.authname
        icshref = req.href.roadmap(show=show, user=username, format="ics")
        add_link(
            req,
            "alternate",
            auth_link(req, icshref),
            _("iCalendar"),
            "text/calendar",
            "ics",
        )

        data = {
            "milestones": milestones,
            "milestone_stats": stats,
            "queries": queries,
            "show": show,
        }
        add_stylesheet(req, "common/css/roadmap.css")
        return TemplateResponse(req, "roadmap.html", data)

    # Internal methods

    def _render_ics(self, req, milestones):
        buf = io.StringIO()

        priorities = {}
        for priority in Priority.select():
            priorities[priority.name] = float(priority.value)

        def get_priority(ticket):
            value = priorities.get(ticket["priority"])
            if value:
                return int((len(priorities) + 8 * value - 9) / (len(priorities) - 1))

        def get_status(ticket):
            status = ticket["status"]
            if status == "new" or (status == "reopened" and not ticket["owner"]):
                return "NEEDS-ACTION"
            elif status in ("assigned", "reopened"):
                return "IN-PROCESS"
            elif status == "closed":
                if ticket["resolution"] == "fixed":
                    return "COMPLETED"
                else:
                    return "CANCELLED"
            else:
                return ""

        def escape_value(text):
            s = "".join("\\" + c if c in ";,\\" else c for c in text)
            return "\\n".join(re.split(r"[\r\n]+", s))

        def write_prop(name, value, params=None):
            text = (
                ";".join([name] + [k + "=" + v for k, v in (params or {}).items()])
                + ":"
                + escape_value(value)
            )
            firstline = 1
            text = to_unicode(text)
            while text:
                if not firstline:
                    text = " " + text
                else:
                    firstline = 0
                buf.write(text[:75] + CRLF)
                text = text[75:]

        def write_date(name, value, params=None):
            params = dict(params or {}, VALUE="DATE")
            write_prop(name, format_date(value, "%Y%m%d", req.tz), params)

        def write_utctime(name, value, params=None):
            write_prop(name, format_datetime(value, "%Y%m%dT%H%M%SZ", utc), params)

        base_url = req.abs_href.base
        host = base_url[base_url.find("://") + 3 :]
        user = req.args.get("user", "anonymous")

        write_prop("BEGIN", "VCALENDAR")
        write_prop("VERSION", "2.0")
        write_prop(
            "PRODID", f"-//Edgewall Software//NONSGML Trac {tracjo.__version__}//EN"
        )
        write_prop("METHOD", "PUBLISH")
        write_prop("X-WR-CALNAME", project.name + " - " + _("Roadmap"))
        write_prop("X-WR-CALDESC", project.description)
        write_prop("X-WR-TIMEZONE", str(req.tz))

        all_tickets = get_tickets_for_all_milestones(field="owner")
        for milestone in milestones:
            uid = f"<{req.base_path}/milestone/{milestone.name}@{host}>"
            if milestone.due:
                write_prop("BEGIN", "VEVENT")
                write_prop("UID", uid)
                write_utctime("DTSTAMP", milestone.due)
                write_date("DTSTART", milestone.due)
                write_prop("SUMMARY", _("Milestone %(name)s", name=milestone.name))
                write_prop("URL", req.abs_href.milestone(milestone.name))
                if milestone.description:
                    write_prop("DESCRIPTION", milestone.description)
                write_prop("END", "VEVENT")
            tickets = all_tickets.get(milestone.name) or []
            tickets = apply_ticket_permissions(req, tickets)
            for tkt_id in [
                ticket["id"] for ticket in tickets if ticket["owner"] == user
            ]:
                ticket = Ticket.fetch(tkt_id)
                write_prop("BEGIN", "VTODO")
                write_prop("UID", f"<{req.base_path}/ticket/{tkt_id}@{host}>")
                if milestone.due:
                    write_prop("RELATED-TO", uid)
                    write_date("DUE", milestone.due)
                write_prop(
                    "SUMMARY",
                    _(
                        "Ticket #%(num)s: %(summary)s",
                        num=ticket.id,
                        summary=ticket["summary"],
                    ),
                )
                write_prop("URL", req.abs_href.ticket(ticket.id))
                write_prop("DESCRIPTION", ticket["description"])
                priority = get_priority(ticket)
                if priority:
                    write_prop("PRIORITY", str(priority))
                write_prop("STATUS", get_status(ticket))
                if ticket["status"] == "closed":
                    completed = (
                        TicketChange.objects.filter(ticket_id=ticket.id, field="status")
                        .order_by("-time")
                        .values_list("time", flat=True)
                        .first()
                    )
                    if completed is not None:
                        write_utctime("COMPLETED", completed)
                write_prop("END", "VTODO")
        write_prop("END", "VCALENDAR")

        ics_str = buf.getvalue().encode("utf-8")
        response = HttpResponse(ics_str, content_type="text/calendar;charset=utf-8")
        response["Content-Length"] = len(ics_str)
        return response


class MilestoneModule(
    Component,
    INavigationContributor,
    IPermissionRequestor,
    IRequestHandler,
    IResourceManager,
    ISearchSource,
    ITimelineEventProvider,
    IWikiSyntaxProvider,
):
    """View and edit individual milestones."""

    realm = "milestone"

    stats_provider = ExtensionOption(
        "milestone",
        "stats_provider",
        ITicketGroupStatsProvider,
        "DefaultTicketGroupStatsProvider",
        """Name of the component implementing `ITicketGroupStatsProvider`,
        which is used to collect statistics on groups of tickets for display
        in the milestone views.""",
    )

    default_retarget_to = Option(
        "milestone",
        "default_retarget_to",
        doc="""Default milestone to which tickets are retargeted when
            closing or deleting a milestone. (''since 1.1.2'')""",
    )

    default_group_by = Option(
        "milestone",
        "default_group_by",
        "component",
        """Default field to use for grouping tickets in the grouped
        progress bar. (''since 1.2'')""",
    )

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return "roadmap"

    def get_navigation_items(self, req):
        return []

    # IPermissionRequestor methods

    def get_permission_actions(self):
        actions = [
            "MILESTONE_CREATE",
            "MILESTONE_DELETE",
            "MILESTONE_MODIFY",
            "MILESTONE_VIEW",
        ]
        return [*actions, ("MILESTONE_ADMIN", actions)]

    # ITimelineEventProvider methods

    def get_timeline_filters(self, req):
        if "MILESTONE_VIEW" in req.perm:
            yield ("milestone", _("Milestones completed"))

    def get_timeline_events(self, req, start, stop, filters):
        if "milestone" in filters:
            milestone_realm = Resource(self.realm)
            for (
                name,
                _due,
                completed,
                description,
            ) in MilestoneCache().milestones.values():
                if completed and start <= completed <= stop:
                    # TODO: creation and (later) modifications should also be
                    #       reported
                    milestone = milestone_realm(id=name)
                    if "MILESTONE_VIEW" in req.perm(milestone):
                        yield (
                            "milestone",
                            completed,
                            "",  # FIXME: author?
                            (milestone, description),
                        )

            # Attachments
            yield from _attachment_module().get_timeline_events(
                req, milestone_realm, start, stop
            )

    def render_timeline_event(self, context, field, event):
        milestone, description = event[3]
        if field == "url":
            return context.href.milestone(milestone.id)
        elif field == "title":
            return tag_("Milestone %(name)s completed", name=tag.em(milestone.id))
        elif field == "description":
            child_resource = context.child(resource=milestone)
            return format_to(None, child_resource, description)

    # IRequestHandler methods

    def process_request(self, req):
        """Serve the milestone named by the ``id`` request argument, which
        the `milestone` view takes from the URL.

        Returns a `TemplateResponse`, or a redirect where Trac redirects.
        """
        milestone_id = req.args.get("id")
        action = req.args.get("action", "view")
        if not milestone_id and action == "view":
            return redirect(req.href.roadmap())
        req.perm(self.realm, milestone_id).require("MILESTONE_VIEW")

        add_link(req, "up", req.href.roadmap(), _("Roadmap"))

        try:
            milestone = Milestone.fetch(milestone_id)
        except ResourceNotFound:
            if "MILESTONE_CREATE" not in req.perm(self.realm, milestone_id):
                raise
            milestone = Milestone()
            milestone.name = milestone_id
            action = "edit"  # rather than 'new', so it works for POST/save

        if req.method == "POST":
            if "cancel" in req.args:
                if milestone.exists:
                    return redirect(req.href.milestone(milestone.name))
                else:
                    return redirect(req.href.roadmap())
            elif action == "edit":
                return self._do_save(req, milestone)
            elif action == "delete":
                return self._do_delete(req, milestone)
            else:
                raise HTTPBadRequest(_("Invalid request arguments."))
        elif action in ("new", "edit"):
            return self._render_editor(req, milestone)
        elif action == "delete":
            return self._render_confirm(req, milestone)

        if not milestone.name:
            return redirect(req.href.roadmap())

        return self._render_view(req, milestone)

    # Public methods

    def get_default_due(self, req):
        """Returns a `datetime` object representing the default due date in
        the user's timezone. The default due time is 18:00 in the user's
        time zone.
        """
        now = datetime_now(req.tz)
        default_due = datetime(now.year, now.month, now.day, 18)
        if now.hour > 18:
            default_due += timedelta(days=1)
        return to_datetime(default_due, req.tz)

    def save_milestone(self, req, milestone):
        """Save the milestone with the values of the request, or add
        warnings to the request and return `False` if they are not
        valid."""
        # Instead of raising one single error, check all the constraints
        # and let the user fix them by going back to edit mode and showing
        # the warnings
        warnings = []

        def warn(msg):
            add_warning(req, msg)
            warnings.append(msg)

        milestone.description = req.args.get("description", "")

        if "due" in req.args:
            duedate = req.args.get("duedate")
            milestone.due = (
                user_time(req, parse_date, duedate, hint="datetime")
                if duedate
                else None
            )
        else:
            milestone.due = None

        # -- check completed date
        if "completed" in req.args:
            completed = req.args.get("completeddate", "")
            completed = (
                user_time(req, parse_date, completed, hint="datetime")
                if completed
                else None
            )
            if completed and completed > datetime_now(utc):
                warn(_("Completion date may not be in the future"))
        else:
            completed = None
        milestone.completed = completed

        # -- check the name
        # If the name has changed, check that the milestone doesn't already
        # exist
        # FIXME: the whole .exists business needs to be clarified
        #        (#4130) and should behave like a WikiPage does in
        #        this respect.
        new_name = req.args.get("name")
        try:
            new_milestone = Milestone.fetch(new_name)
        except ResourceNotFound:
            milestone.name = new_name
        else:
            if new_milestone.name != milestone.name:
                if new_milestone.name:
                    warn(
                        _(
                            'Milestone "%(name)s" already exists, please '
                            "choose another name.",
                            name=new_milestone.name,
                        )
                    )
                else:
                    warn(_("You must provide a name for the milestone."))

        if warnings:
            return False

        # -- actually save changes
        if milestone.exists:
            try:
                milestone.update(author=req.authname)
            except ResourceExistsError:
                raise ResourceExistsError(
                    _(
                        'Milestone "%(name)s" already exists, please choose '
                        "another name.",
                        name=milestone.name,
                    )
                ) from None
            if completed and "retarget" in req.args:
                comment = req.args.get("comment", "")
                retarget_to = req.args.get("target") or None
                retargeted_tickets = milestone.move_tickets(
                    retarget_to, req.authname, comment, exclude_closed=True
                )
                add_notice(
                    req,
                    _(
                        "The open tickets associated with "
                        'milestone "%(name)s" have been retargeted '
                        'to milestone "%(retarget)s".',
                        name=milestone.name,
                        retarget=retarget_to,
                    ),
                )
                new_values = {"milestone": retarget_to}
                comment = comment or _("Open tickets retargeted after milestone closed")
                _notify_batch_change(req, retargeted_tickets, comment, new_values)
            add_notice(req, _("Your changes have been saved."))
        else:
            try:
                milestone.insert()
            except ResourceExistsError:
                raise ResourceExistsError(
                    _(
                        'Milestone "%(name)s" already exists, please choose '
                        "another name.",
                        name=milestone.name,
                    )
                ) from None
            add_notice(
                req, _('The milestone "%(name)s" has been added.', name=milestone.name)
            )

        return True

    # Internal methods

    _default_retarget_to = default_retarget_to

    @property
    def default_retarget_to(self):
        if self._default_retarget_to and not any(
            self._default_retarget_to == m.name for m in Milestone.select()
        ):
            self.log.warning(
                'Milestone "%s" does not exist. Update the '
                '"default_retarget_to" option in the '
                "[milestone] section of the configuration",
                self._default_retarget_to,
            )
        return self._default_retarget_to

    def _do_delete(self, req, milestone):
        req.perm(milestone.resource).require("MILESTONE_DELETE")

        retarget_to = req.args.get("target") or None
        # Don't translate ticket comment (comment:40:ticket:5658)
        retargeted_tickets = milestone.move_tickets(
            retarget_to, req.authname, "Ticket retargeted after milestone deleted"
        )
        milestone.delete()
        add_notice(
            req, _('The milestone "%(name)s" has been deleted.', name=milestone.name)
        )
        if retargeted_tickets:
            add_notice(
                req,
                _(
                    "The tickets associated with milestone "
                    '"%(name)s" have been retargeted to milestone '
                    '"%(retarget)s".',
                    name=milestone.name,
                    retarget=retarget_to,
                ),
            )
            new_values = {"milestone": retarget_to}
            comment = _("Tickets retargeted after milestone deleted")
            _notify_batch_change(req, retargeted_tickets, comment, new_values)

        return redirect(req.href.roadmap())

    def _do_save(self, req, milestone):
        if milestone.exists:
            req.perm(milestone.resource).require("MILESTONE_MODIFY")
        else:
            req.perm(milestone.resource).require("MILESTONE_CREATE")

        if self.save_milestone(req, milestone):
            return redirect(req.href.milestone(milestone.name))

        return self._render_editor(req, milestone)

    def _render_confirm(self, req, milestone):
        from tracjo.attachments.models import Attachment

        req.perm(milestone.resource).require("MILESTONE_DELETE")

        milestones = [
            m
            for m in Milestone.select()
            if m.name != milestone.name and "MILESTONE_VIEW" in req.perm(m.resource)
        ]
        attachments = Attachment.select(self.realm, milestone.name)
        data = {
            "milestone": milestone,
            "milestone_groups": group_milestones(
                milestones, "TICKET_ADMIN" in req.perm
            ),
            "num_tickets": get_num_tickets_for_milestone(milestone),
            "retarget_to": self.default_retarget_to,
            "attachments": list(attachments),
        }
        add_stylesheet(req, "common/css/roadmap.css")
        return TemplateResponse(req, "milestone_delete.html", data)

    def _render_editor(self, req, milestone):
        data = {
            "milestone": milestone,
            "datetime_hint": get_datetime_format_hint(req.lc_time),
            "default_due": self.get_default_due(req),
            "milestone_groups": [],
        }

        if milestone.exists:
            req.perm(milestone.resource).require("MILESTONE_MODIFY")
            milestones = [
                m
                for m in Milestone.select()
                if m.name != milestone.name and "MILESTONE_VIEW" in req.perm(m.resource)
            ]
            data["milestone_groups"] = group_milestones(
                milestones, "TICKET_ADMIN" in req.perm
            )
            data["num_open_tickets"] = get_num_tickets_for_milestone(
                milestone, exclude_closed=True
            )
            data["retarget_to"] = self.default_retarget_to
        else:
            req.perm(milestone.resource).require("MILESTONE_CREATE")
            if milestone.name:
                add_notice(
                    req,
                    _(
                        "Milestone %(name)s does not exist. You can create it here.",
                        name=milestone.name,
                    ),
                )

        chrome = Chrome()
        chrome.add_jquery_ui(req)
        chrome.add_wiki_toolbars(req)
        chrome.add_auto_preview(req)
        add_stylesheet(req, "common/css/roadmap.css")
        return TemplateResponse(req, "milestone_edit.html", data)

    def _render_view(self, req, milestone):
        milestone_groups = []
        available_groups = []
        default_group_by_available = False
        ticket_fields = TicketSystem().get_ticket_fields()

        # collect fields that can be used for grouping
        for field in ticket_fields:
            if (field["type"] == "select" and field["name"] != "milestone") or field[
                "name"
            ] in ("owner", "reporter"):
                available_groups.append(
                    {"name": field["name"], "label": field["label"]}
                )
                if field["name"] == self.default_group_by:
                    default_group_by_available = True

        # determine the field currently used for grouping
        by = None
        if default_group_by_available:
            by = self.default_group_by
        elif available_groups:
            by = available_groups[0]["name"]
        by = req.args.getfirst("by", by)

        tickets = get_tickets_for_milestone(milestone=milestone.name, field=by)
        tickets = apply_ticket_permissions(req, tickets)
        stat = get_ticket_stats(self.stats_provider, tickets)

        context = web_context(req, milestone.resource)
        data = {
            "context": context,
            "milestone": milestone,
            "attachments": _attachment_module().attachment_data(context),
            "available_groups": available_groups,
            "grouped_by": by,
            "groups": milestone_groups,
        }
        data.update(milestone_stats_data(req, stat, milestone.name))

        if by:

            def per_group_stats_data(gstat, group_name):
                return milestone_stats_data(req, gstat, milestone.name, by, group_name)

            milestone_groups.extend(
                grouped_stats_data(
                    self.stats_provider, tickets, by, per_group_stats_data
                )
            )

        add_stylesheet(req, "common/css/roadmap.css")

        def add_milestone_link(rel, milestone):
            href = req.href.milestone(milestone.name, by=req.args.get("by"))
            add_link(req, rel, href, _('Milestone "%(name)s"', name=milestone.name))

        milestones = [
            m for m in Milestone.select() if "MILESTONE_VIEW" in req.perm(m.resource)
        ]
        idx = [i for i, m in enumerate(milestones) if m.name == milestone.name]
        if idx:
            idx = idx[0]
            if idx > 0:
                add_milestone_link("first", milestones[0])
                add_milestone_link("prev", milestones[idx - 1])
            if idx < len(milestones) - 1:
                add_milestone_link("next", milestones[idx + 1])
                add_milestone_link("last", milestones[-1])
        prevnext_nav(
            req, _("Previous Milestone"), _("Next Milestone"), _("Back to Roadmap")
        )

        return TemplateResponse(req, "milestone_view.html", data)

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield ("milestone", self._format_link)

    def _format_link(self, formatter, ns, name, label):
        name, query, fragment = formatter.split_link(name)
        return self._render_link(formatter.context, name, label, query + fragment)

    def _render_link(self, context, name, label, extra=""):
        if not (name or extra):
            return tag()
        try:
            milestone = Milestone.fetch(name)
        except ResourceNotFound:
            milestone = None
        # Note: the above should really not be needed, `Milestone.exists`
        # should simply be false if the milestone doesn't exist in the db
        # (related to #4130)
        href = context.href.milestone(name)
        exists = milestone and milestone.exists
        if exists:
            if "MILESTONE_VIEW" in context.perm(milestone.resource):
                title = None
                if hasattr(context, "req"):
                    if milestone.is_completed:
                        title = _(
                            "Completed %(duration)s ago (%(date)s)",
                            duration=pretty_timedelta(milestone.completed),
                            date=user_time(
                                context.req, format_datetime, milestone.completed
                            ),
                        )
                    elif milestone.is_late:
                        title = _(
                            "%(duration)s late (%(date)s)",
                            duration=pretty_timedelta(milestone.due),
                            date=user_time(context.req, format_datetime, milestone.due),
                        )
                    elif milestone.due:
                        title = _(
                            "Due in %(duration)s (%(date)s)",
                            duration=pretty_timedelta(milestone.due),
                            date=user_time(context.req, format_datetime, milestone.due),
                        )
                    else:
                        title = _("No date set")
                closed = "closed " if milestone.is_completed else ""
                return tag.a(
                    label, class_=f"{closed}milestone", href=href + extra, title=title
                )
        elif "MILESTONE_CREATE" in context.perm(self.realm, name):
            return tag.a(
                label, class_="missing milestone", href=href + extra, rel="nofollow"
            )
        return tag.a(label, class_=classes("milestone", missing=not exists))

    # IResourceManager methods

    def get_resource_realms(self):
        yield self.realm

    def get_resource_description(self, resource, format=None, context=None, **kwargs):
        desc = resource.id
        if format != "compact":
            desc = _("Milestone %(name)s", name=resource.id)
        if context:
            # Markup, which `render_resource_link` takes as the link itself
            return mark_safe(self._render_link(context, resource.id, desc).__html__())
        else:
            return desc

    def resource_exists(self, resource):
        """Return whether the milestone exists.

        >>> m1 = Milestone()
        >>> m1.name = 'M1'
        >>> m1.insert()

        >>> MilestoneModule().resource_exists(Resource('milestone', 'M1'))
        True
        >>> MilestoneModule().resource_exists(Resource('milestone', 'M2'))
        False
        """
        return resource.id in MilestoneCache().milestones

    # ISearchSource methods

    def get_search_filters(self, req):
        if "MILESTONE_VIEW" in req.perm:
            yield ("milestone", _("Milestones"))

    def get_search_results(self, req, terms, filters):
        if "milestone" not in filters:
            return
        term_regexps = search_to_regexps(terms)
        milestone_realm = Resource(self.realm)
        for name, due, completed, description in MilestoneCache().milestones.values():
            if all(r.search(description) or r.search(name) for r in term_regexps):
                milestone = milestone_realm(id=name)
                if "MILESTONE_VIEW" in req.perm(milestone):
                    dt = completed if completed else due if due else datetime_now(utc)
                    yield (
                        get_resource_url(milestone, req.href),
                        get_resource_name(milestone),
                        dt,
                        "",
                        shorten_result(description, terms),
                    )

        # Attachments
        yield from _attachment_module().get_search_results(req, milestone_realm, terms)


@handled_by(RoadmapModule)
def roadmap(request):
    """``/roadmap``."""
    return RoadmapModule().process_request(request)


@handled_by(MilestoneModule)
def milestone(request, id=None):
    """``/milestone`` and ``/milestone/<name>``: what Trac's
    ``match_request`` does, the name in the URL becomes the ``id``
    argument."""
    if id:
        request.args["id"] = id
    return MilestoneModule().process_request(request)


# -- the attachments of the milestones


def _attachment_module():
    from tracjo.attachments.web_ui import AttachmentModule

    return AttachmentModule()
