"""The reports (``trac/ticket/tests/report.py``).

Trac's tests call ``ReportModule.process_request`` and look at the template
data it returns, or catch ``RequestDone`` when it redirects or sends an
export. Here the module returns a response: its ``context_data``, a
redirect or the response of the export. Trac's redirects are absolute URLs
(``http://example.org/trac.cgi/report/9``), Tracjo's are site-relative.
"""

# ruff: noqa: RUF059, UP031 - the tests unpack the results as Trac's do

import doctest
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import resolve

import tracjo.tickets.report
from tracjo.core.components import registry
from tracjo.core.resource import ResourceNotFound
from tracjo.perm.api import PermissionSystem
from tracjo.tickets import sql as db
from tracjo.tickets.models import Report
from tracjo.tickets.query import QueryModule
from tracjo.tickets.report import ReportModule, insert_default_reports
from tracjo.tickets.testing import insert_ticket
from tracjo.timeline.web_ui import TimelineModule
from tracjo.utils.datefmt import (
    format_date,
    format_datetime,
    format_time,
    from_utimestamp,
    time_now,
    to_utimestamp,
    user_time,
    utc,
)
from tracjo.web.api import HTTPBadRequest
from tracjo.web.chrome import Chrome

from .helpers import db_query
from .web_ui_helpers import make_request, render

pytestmark = pytest.mark.django_db


def test_doctests():
    """The examples of the docstrings of the module (Trac's
    ``doctest.DocTestSuite(trac.ticket.report)``)."""
    failures, tests = doctest.testmod(tracjo.tickets.report)
    assert tests > 0
    assert failures == 0


@pytest.fixture
def env(default_data):
    """Trac's ``EnvironmentStub(default_data=True)``, with the default
    reports."""
    insert_default_reports()


def _insert_report(title, query, description):
    db_query(
        "INSERT INTO report (title,query,description) VALUES (%s,%s,%s)",
        (title, query, description),
    )
    return Report.objects.latest("id").id


def _process_request(req):
    """Have the reports serve `req`, through the view of its URL (Trac's
    ``match_request``, then ``process_request``), or directly when the URL
    is not one of theirs."""
    match = resolve(req.path_info)
    if getattr(match.func, "handler", None) is ReportModule:
        return match.func(req, *match.args, **match.kwargs)
    return ReportModule().process_request(req)


def _data(response):
    assert isinstance(response, TemplateResponse), response
    return response.context_data


def _render_template(req, response):
    """Render the page, with the request filter of the timeline, as Trac's
    test does."""
    template, data, _metadata = TimelineModule().post_process_request(
        req, response.template_name, response.context_data, {}
    )
    return render(TemplateResponse(req, template, data))


def _content(response):
    if response.streaming:
        return b"".join(response.streaming_content)
    return response.content


def test_create_report(env):
    req = make_request(
        method="POST",
        args={
            "action": "new",
            "title": "New Report",
            "query": "SELECT 1",
            "description": "The description",
        },
    )

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    assert Report.fetch(9).exists
    assert "The report has been created." in req.chrome["notices"]
    assert response.url == "/report/9"


def test_create_report_cancel(env):
    req = make_request(
        method="POST",
        args={
            "action": "new",
            "cancel": True,
            "title": "New Report",
            "query": "SELECT 1",
            "description": "The description",
        },
    )

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    with pytest.raises(ResourceNotFound):
        Report.fetch(9)
    assert "The report has been created." not in req.chrome["notices"]
    assert response.url == "/report"


def test_delete_report(env):
    req = make_request(method="POST", args={"action": "delete", "id": "1"})

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    with pytest.raises(ResourceNotFound):
        Report.fetch(1)
    assert "The report {1} has been deleted." in req.chrome["notices"]
    assert response.url == "/report"


def test_delete_report_cancel(env):
    req = make_request(
        method="POST", args={"action": "delete", "cancel": True, "id": "1"}
    )

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    assert Report.fetch(1).exists
    assert "The report {1} has been deleted." not in req.chrome["notices"]
    assert response.url == "/report/1"


def test_update_report(env):
    report = Report()
    report.query = "SELECT 1"
    report.insert()
    req = make_request(
        method="POST",
        args={
            "action": "edit",
            "id": "1",
            "title": "New Report edited",
            "query": "SELECT 2",
            "description": "The description edited",
        },
    )

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    report = Report.fetch(1)
    assert report.title == "New Report edited"
    assert report.query == "SELECT 2"
    assert report.description == "The description edited"
    assert "Your changes have been saved." in req.chrome["notices"]


def test_update_report_cancel(env):
    report = Report()
    report.query = "SELECT 1"
    report.insert()
    req = make_request(
        method="POST",
        args={
            "action": "edit",
            "cancel": True,
            "id": "1",
            "title": "New Report edited",
            "query": "SELECT 2",
            "description": "The description edited",
        },
    )

    response = ReportModule().process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    report = Report.fetch(1)
    assert report.title == "Active Tickets"
    assert report.description == (
        " * List all active tickets by priority.\n"
        " * Color each row based on priority.\n"
    )
    assert "SELECT p.value AS __color__" in report.query
    assert "Your changes have been saved." not in req.chrome["notices"]


def test_render_confirm_delete(env):
    req = make_request(method="GET", args={"action": "delete", "id": "1"})

    data = _data(ReportModule().process_request(req))

    assert data["title"] == "Delete Report {1} Active Tickets"
    assert data["action"] == "delete"
    assert data["report"]["id"] == 1
    assert data["report"]["title"] == "Active Tickets"


def test_render_editor(env):
    req = make_request(method="GET", args={"action": "edit", "id": "1"})

    data = _data(ReportModule().process_request(req))

    assert data["report"]["id"] == 1
    assert data["report"]["title"] == "Active Tickets"
    assert data["report"]["description"] == (
        " * List all active tickets by priority.\n"
        " * Color each row based on priority.\n"
    )
    assert "SELECT p.value AS __color__" in data["report"]["sql"]


def test_render_list(env):
    req = make_request(method="GET", args={"action": "view", "id": "-1"})

    data = _data(ReportModule().process_request(req))

    assert data["sort"] == "report"
    assert data["asc"] == 1
    assert len(data["reports"]) == 8
    assert data["reports"][0][0] == 1
    assert data["reports"][0][1] == "Active Tickets"
    assert data["reports"][0][2] == (
        " * List all active tickets by priority.\n"
        " * Color each row based on priority.\n"
    )
    assert data["reports"][0][3]
    assert data["reports"][0][4]


def test_render_view(env):
    req = make_request(method="GET", args={"action": "view", "id": "1"})

    data = _data(ReportModule().process_request(req))

    assert data["report"]["id"] == 1
    assert data["title"] == "{1} Active Tickets"
    assert data["description"] == (
        " * List all active tickets by priority.\n"
        " * Color each row based on priority.\n"
    )


@pytest.mark.parametrize("report_id", ["-1", "1"])
def test_rss_is_sent_with_its_charset(env, report_id):
    # Trac's Request.send adds the charset to the type of the feeds of the
    # report list and of a report.
    req = make_request(
        method="GET", args={"action": "view", "id": report_id, "format": "rss"}
    )

    response = ReportModule().process_request(req)

    assert response["Content-Type"] == "application/rss+xml;charset=utf-8"
    assert response.template_name in ("report.rss", "report_list.rss")


def test_render_empty_report(env):
    """Empty report raises a TracError."""
    rid = _insert_report("Empty report", "", "")
    req = make_request(method="GET", args={"action": "view", "id": rid})
    data = _data(ReportModule().process_request(req))
    assert data["message"] == f"Report failed: Report {{{rid}}} has no SQL query."


def test_render_view_sort_order_preserved_on_update(env):
    """Sort column and order are preserved on update."""
    req = make_request(
        method="GET", args={"action": "view", "id": 1, "sort": "summary", "asc": "1"}
    )

    data = _data(ReportModule().process_request(req))

    assert data["asc"] == 1
    assert data["sort"] == "summary"


def test_sub_var_no_quotes(env):
    sql, values, missing_args = ReportModule().sql_sub_vars("$VAR", {"VAR": "value"})
    assert sql == "%s"
    assert values == ["value"]
    assert missing_args == []


def test_sub_var_digits_underscore(env):
    sql, values, missing_args = ReportModule().sql_sub_vars(
        "$_VAR, $VAR2, $2VAR", {"_VAR": "value1", "VAR2": "value2"}
    )
    assert sql == "%s, %s, $2VAR"
    assert values == ["value1", "value2"]
    assert missing_args == []


def test_sub_var_quotes(env):
    sql, values, missing_args = ReportModule().sql_sub_vars("'$VAR'", {"VAR": "value"})
    assert sql == db.concat("''", "%s", "''")
    assert values == ["value"]
    assert missing_args == []


def test_sub_var_missing_args(env):
    sql, values, missing_args = ReportModule().sql_sub_vars(
        "$VAR, $PARAM, $MISSING", {"VAR": "value"}
    )
    assert sql == "%s, %s, %s"
    assert values == ["value", "", ""]
    assert missing_args == ["PARAM", "MISSING"]


def test_csv_escape(env):
    req = make_request()
    cols = ["TEST_COL", "TEST_ZERO"]
    rows = [("value, needs escaped", 0)]

    response = ReportModule()._send_csv(req, cols, rows)
    assert _content(response) == (
        b'\xef\xbb\xbfTEST_COL,TEST_ZERO\r\n"value, needs escaped",0\r\n'
    )


def test_saved_custom_query_redirect(env):
    query = "query:?type=résumé"
    rid = _insert_report("redirect", query, "")
    req = make_request()

    response = ReportModule()._render_view(req, rid)
    assert isinstance(response, HttpResponseRedirect)
    str_rid = str(rid)
    assert response.url in [
        "/query?type=r%C3%A9sum%C3%A9&report=" + str_rid,
        "/query?report=" + str_rid + "&type=r%C3%A9sum%C3%A9",
    ]


def test_quoted_id_with_var(env):
    req = make_request()
    name = """%s"`'%%%?"""
    sql = f"SELECT 1 AS {db.quote(name)}, $USER AS user"
    rv = ReportModule().execute_paginated_report(req, 1, sql, {"USER": "joe"})
    assert len(rv) == 5, repr(rv)
    cols, results, num_items, missing_args, limit_offset = rv
    assert cols == [name, "user"]
    assert list(results) == [(1, "joe")]
    assert missing_args == []
    assert limit_offset is None


def test_value_error_from_get_var_args(env, monkeypatch):
    req = make_request(path_info="/report/1")

    def get_var_args(self, req):
        raise ValueError("<error>")

    monkeypatch.setattr(ReportModule, "get_var_args", get_var_args)
    data = _data(_process_request(req))
    assert data["message"] == "Report failed: <error>"


def test_title_and_description_with_sub_vars(env):
    id_ = _insert_report(
        "Tickets on $M for $USER",
        "SELECT * FROM ticket WHERE milestone=$M AND owner=$USER",
        "Show tickets on $M for $USER",
    )
    for milestone in ("milestone1", "milestone2"):
        insert_ticket(status="new", summary="Test 1", owner="joe", milestone=milestone)
    req = make_request(
        path_info=f"/report/{id_:d}", authname="joe", args={"M": "milestone2"}
    )
    data = _data(_process_request(req))
    assert data["title"] == f"{{{id_:d}}} Tickets on milestone2 for joe"
    assert data["description"] == "Show tickets on milestone2 for joe"
    assert data["message"] is None
    assert data["numrows"] == 1


def test_title_and_description_with_sub_vars_in_sql(env):
    id_ = _insert_report(
        "Tickets on $M for $USER",
        "-- M=milestone1\r\n"
        "SELECT * FROM ticket WHERE milestone=$M AND owner=$USER\r\n",
        "Show tickets on $M for $USER",
    )
    for milestone in ("milestone1", "milestone2"):
        insert_ticket(status="new", summary="Test 1", owner="joe", milestone=milestone)
    req = make_request(path_info=f"/report/{id_:d}", authname="joe")
    data = _data(_process_request(req))
    assert data["title"] == f"{{{id_:d}}} Tickets on milestone1 for joe"
    assert data["description"] == "Show tickets on milestone1 for joe"
    assert data["message"] is None
    assert data["numrows"] == 1


def test_clear(env):
    req = make_request(method="GET", path_info="/report", args={"action": "clear"})
    req.prefs["query_href"] = req.href.query()
    req.prefs["query_tickets"] = "42"
    response = _process_request(req)
    assert response.template_name == "report_list.html"
    assert "query_href" in req.prefs
    assert "query_tickets" in req.prefs

    req = make_request(method="POST", path_info="/report", args={"action": "clear"})
    req.prefs["query_href"] = req.href.query()
    req.prefs["query_tickets"] = "42"
    response = _process_request(req)
    assert isinstance(response, HttpResponseRedirect)
    assert "query_href" not in req.prefs
    assert "query_tickets" not in req.prefs


def test_valid_html_for_report(env):
    req = make_request(
        method="POST",
        path_info="/report",
        args={
            "action": "new",
            "title": "#13046",
            "query": "SELECT '#13046' AS foo_, 42 AS bar, 'blah' AS _baz_",
            "description": "",
        },
    )
    assert isinstance(_process_request(req), HttpResponseRedirect)

    req = make_request(method="GET", path_info="/report/9")
    rendered = _render_template(req, _process_request(req))
    assert re_search(
        r'<tr[^>]*>\s*<td class="fullrow foo" colspan="100">'
        r"\s*#13046\s*<hr />\s*</td>\s*</tr>",
        rendered,
    )
    assert re_search(
        r'<tr[^>]*>\s*<td class="fullrow bar" colspan="100">'
        r"\s*42\s*<hr />\s*</td>\s*</tr>",
        rendered,
    )
    assert re_search(
        r'<tr[^>]*>\s*<td class="fullrow baz" colspan="100">'
        r"\s*blah\s*<hr />\s*</td>\s*</tr>",
        rendered,
    )


def re_search(regex, text):
    import re

    return re.search(regex, text)


def test_timestamp_columns(env):
    """Trac's test accepts the English or the ISO formats of Babel; the
    dates are formatted with Django's formats in Tracjo (no seconds, "a.m."),
    so what they are expected to read is computed with the same functions.
    """
    now = int(time_now() * 1000000)
    req = make_request(
        method="POST",
        path_info="/report",
        args={
            "action": "new",
            "title": "#13134",
            "query": "SELECT %d AS time, %d AS date, %d AS datetime,\n"
            "       $C AS created, $M AS modified"
            % (
                (1 * 86400 + 42) * 1000000,
                (2 * 86400 + 43) * 1000000,
                (3 * 86400 + 44) * 1000000,
            ),
            "description": "",
        },
    )
    assert isinstance(_process_request(req), HttpResponseRedirect)

    req = make_request(
        method="GET",
        path_info="/report/9",
        args={
            "C": str(now - (1 * 86400 + 42) * 1000000),
            "M": str(now - (2 * 86400 + 43) * 1000000),
        },
    )
    rendered = _render_template(req, _process_request(req))

    def at(seconds):
        return from_utimestamp(seconds * 1000000)

    time = user_time(req, format_time, at(1 * 86400 + 42))
    date = user_time(req, format_date, at(2 * 86400 + 43))
    dt = user_time(req, format_datetime, at(3 * 86400 + 44))
    assert re_search(rf'<td class="date">\s*{time}\s*</td>', rendered)
    assert re_search(rf'<td class="date">\s*{date}\s*</td>', rendered)
    assert re_search(rf'<td class="date">\s*{dt}\s*</td>', rendered)
    assert re_search(
        r'<td class="date">\s*<a class="timeline" href="[^"]*" '
        r'title="See timeline at [^"]*">24 hours ago</a>\s*</td>',
        rendered,
    )
    assert re_search(
        r'<td class="date">\s*<a class="timeline" href="[^"]*" '
        r'title="See timeline at [^"]*">2 days ago</a>\s*</td>',
        rendered,
    )

    ts = to_utimestamp(datetime(2021, 9, 14, 12, 13, 58, 98765, utc))
    req = make_request(
        method="GET",
        path_info="/report/9",
        args={
            "C": str(ts - (1 * 86400 + 42) * 1000000),
            "M": str(ts - (2 * 86400 + 43) * 1000000),
        },
    )
    req.prefs["dateinfo"] = "absolute"
    rendered = _render_template(req, _process_request(req))
    for seconds in (1 * 86400 + 42, 2 * 86400 + 43):
        when = from_utimestamp(ts - seconds * 1000000)
        date = user_time(req, format_date, when)
        time = user_time(req, format_time, when)
        assert re_search(
            r'<td class="date">\s*<a class="timeline" href="[^"]*" '
            rf'title="See timeline [^"]+ ago">on {date} at {time}</a>\s*</td>',
            rendered,
        )


# -- ExecuteReportTestCase


def _save_ticket(ticket, author=None, comment=None, when=None, **kwargs):
    if when is None:
        when = ticket["changetime"] + timedelta(microseconds=1)
    for name, value in kwargs.items():
        ticket[name] = value
    return ticket.save_changes(author=author, comment=comment, when=when)


def _execute_report(id, args=None):
    req = make_request()
    report = Report.fetch(id)
    return ReportModule().execute_paginated_report(req, id, report.query, args or {})


def _generate_tickets(columns, data, attrs):
    tickets = []
    when = datetime(2014, 1, 1, 0, 0, 0, 0, utc)
    for idx, line in enumerate(data.splitlines()):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        values = line.split()
        assert len(columns) == len(values), f"Line {idx + 1}"
        summary = " ".join(values)
        values = [None if v == "None" else v for v in values]
        d = attrs.copy()
        d["summary"] = summary
        d.update(zip(columns, values, strict=True))

        status = None
        if "status" in d:
            status = d.pop("status")
        ticket = insert_ticket(when=when, status="new", **d)
        if status != "new":
            _save_ticket(ticket, status=status, when=when + timedelta(microseconds=1))
        tickets.append(ticket)
        when += timedelta(seconds=1)
    return tickets


REPORT_1_DATA = """\
    # status    priority
    new         minor
    new         major
    new         critical
    closed      minor
    closed      major
    closed      critical"""


def test_report_1_active_tickets(env):
    attrs = dict(
        reporter="joe",
        component="component1",
        version="1.0",
        milestone="milestone1",
        type="defect",
        owner="joe",
    )
    _generate_tickets(("status", "priority"), REPORT_1_DATA, attrs)

    rv = _execute_report(1)
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "new critical",
        "new major",
        "new minor",
    ]
    idx_color = cols.index("__color__")
    assert {r[idx_color] for r in results} == {"2", "3", "4"}


REPORT_2_DATA = """\
    # status    version     priority
    new         2.0         minor
    new         2.0         critical
    new         1.0         minor
    new         1.0         critical
    new         None        minor
    new         None        critical
    closed      2.0         minor
    closed      2.0         critical
    closed      1.0         minor
    closed      1.0         critical
    closed      None        minor
    closed      None        critical"""


def test_report_2_active_tickets_by_version(env):
    attrs = dict(
        reporter="joe",
        component="component1",
        milestone="milestone1",
        type="defect",
        owner="joe",
    )
    _generate_tickets(("status", "version", "priority"), REPORT_2_DATA, attrs)

    rv = _execute_report(2)
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "new 1.0 critical",
        "new 1.0 minor",
        "new 2.0 critical",
        "new 2.0 minor",
        "new None critical",
        "new None minor",
    ]
    idx_color = cols.index("__color__")
    assert {r[idx_color] for r in results} == {"2", "4"}
    idx_group = cols.index("__group__")
    assert {r[idx_group] for r in results} == {"1.0", "2.0", None}


REPORT_3_DATA = """\
    # status    milestone   priority
    new         milestone3  minor
    new         milestone3  major
    new         milestone1  minor
    new         milestone1  major
    new         None        minor
    new         None        major
    closed      milestone3  minor
    closed      milestone3  major
    closed      milestone1  minor
    closed      milestone1  major
    closed      None        minor
    closed      None        major"""


def test_report_3_active_tickets_by_milestone(env):
    attrs = dict(
        reporter="joe",
        component="component1",
        version="1.0",
        type="defect",
        owner="joe",
    )
    _generate_tickets(("status", "milestone", "priority"), REPORT_3_DATA, attrs)

    rv = _execute_report(3)
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "new milestone1 major",
        "new milestone1 minor",
        "new milestone3 major",
        "new milestone3 minor",
        "new None major",
        "new None minor",
    ]
    idx_color = cols.index("__color__")
    assert {r[idx_color] for r in results} == {"3", "4"}
    idx_group = cols.index("__group__")
    assert {r[idx_group] for r in results} == {
        "Milestone milestone1",
        "Milestone milestone3",
        None,
    }


REPORT_4_DATA = """\
    # status    owner   priority
    new         john    trivial
    new         john    blocker
    new         jack    trivial
    new         jack    blocker
    new         foo     trivial
    new         foo     blocker
    accepted    john    trivial
    accepted    john    blocker
    accepted    jack    trivial
    accepted    jack    blocker
    accepted    foo     trivial
    accepted    foo     blocker
    closed      john    trivial
    closed      john    blocker
    closed      jack    trivial
    closed      jack    blocker
    closed      foo     trivial
    closed      foo     blocker"""


def _test_active_tickets_by_owner(report_id, full_description=False):
    attrs = dict(
        reporter="joe",
        component="component1",
        milestone="milestone1",
        version="1.0",
        type="defect",
    )
    _generate_tickets(("status", "owner", "priority"), REPORT_4_DATA, attrs)

    rv = _execute_report(report_id)
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "accepted foo blocker",
        "accepted foo trivial",
        "accepted jack blocker",
        "accepted jack trivial",
        "accepted john blocker",
        "accepted john trivial",
    ]
    idx_color = cols.index("__color__")
    assert {r[idx_color] for r in results} == {"1", "5"}
    idx_group = cols.index("__group__")
    assert {r[idx_group] for r in results} == {"jack", "john", "foo"}
    if full_description:
        assert "_description" not in cols
        assert "_description_" in cols
    else:
        assert "_description_" not in cols
        assert "_description" in cols


def test_report_4_active_tickets_by_owner(env):
    _test_active_tickets_by_owner(4, full_description=False)


def test_report_5_active_tickets_by_owner_full_description(env):
    _test_active_tickets_by_owner(5, full_description=True)


REPORT_6_DATA = """\
    # status    milestone  priority owner
    new         milestone4 trivial  john
    new         milestone4 critical jack
    new         milestone2 trivial  jack
    new         milestone2 critical john
    new         None       trivial  john
    new         None       critical jack
    closed      milestone4 trivial  jack
    closed      milestone4 critical john
    closed      milestone2 trivial  john
    closed      milestone2 critical jack
    closed      None       trivial  jack
    closed      None       critical john"""


def test_report_6_all_tickets_by_milestone(env):
    attrs = dict(reporter="joe", component="component1", version="1.0", type="defect")
    _generate_tickets(
        ("status", "milestone", "priority", "owner"), REPORT_6_DATA, attrs
    )

    rv = _execute_report(6, {"USER": "john"})
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "new milestone4 critical jack",
        "new milestone4 trivial john",
        "closed milestone4 critical john",
        "closed milestone4 trivial jack",
        "new milestone2 critical john",
        "new milestone2 trivial jack",
        "closed milestone2 critical jack",
        "closed milestone2 trivial john",
        "new None critical jack",
        "new None trivial john",
        "closed None critical john",
        "closed None trivial jack",
    ]
    idx_style = cols.index("__style__")
    # closed and owned
    assert results[2][idx_style] == (
        "color: #777; background: #ddd; border-color: #ccc;"
    )
    # closed and not owned
    assert results[3][idx_style] == (
        "color: #777; background: #ddd; border-color: #ccc;"
    )
    assert results[1][idx_style] == "font-weight: bold"  # not closed and owned
    assert results[0][idx_style] is None  # not closed and not owned
    idx_color = cols.index("__color__")
    assert {r[idx_color] for r in results} == {"2", "5"}
    idx_group = cols.index("__group__")
    assert {r[idx_group] for r in results} == {"milestone2", "milestone4", None}


REPORT_7_DATA = """\
    # status    owner   reporter    priority
    accepted    john    foo         minor
    accepted    john    foo         critical
    accepted    foo     foo         major
    new         john    foo         minor
    new         john    foo         blocker
    new         foo     foo         major
    closed      john    foo         major
    closed      foo     foo         major
    new         foo     foo         major
    new         foo     john        trivial
    new         foo     john        major
    closed      foo     foo         major
    closed      foo     john        major
    new         foo     bar         major
    new         bar     foo         major"""


def test_report_7_my_tickets(env):
    attrs = dict(
        component="component1", milestone="milestone1", version="1.0", type="defect"
    )
    tickets = _generate_tickets(
        ("status", "owner", "reporter", "priority"), REPORT_7_DATA, attrs
    )

    rv = _execute_report(7, {"USER": "john"})
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "accepted john foo critical",
        "accepted john foo minor",
        "new john foo blocker",
        "new john foo minor",
        "new foo john major",
        "new foo john trivial",
    ]
    idx_group = cols.index("__group__")
    assert {r[idx_group] for r in results} == {"Accepted", "Owned", "Reported"}

    _save_ticket(tickets[-1], author="john", comment="commented")
    rv = _execute_report(7, {"USER": "john"})
    cols, results, num_items, missing_args, limit_offset = rv

    assert len(results) == 7
    assert results[-1][idx_summary] == "new bar foo major"
    assert {r[idx_group] for r in results} == {
        "Accepted",
        "Owned",
        "Reported",
        "Commented",
    }

    rv = _execute_report(7, {"USER": "blah <blah@example.org>"})
    cols, results, num_items, missing_args, limit_offset = rv
    assert len(results) == 0

    _save_ticket(
        tickets[-1], author="blah <blah@example.org>", comment="from anonymous"
    )
    rv = _execute_report(7, {"USER": "blah <blah@example.org>"})
    cols, results, num_items, missing_args, limit_offset = rv
    assert len(results) == 1
    assert results[0][idx_summary] == "new bar foo major"
    assert results[0][idx_group] == "Commented"


REPORT_8_DATA = """\
    # status    owner   priority
    new         foo     minor
    new         foo     critical
    new         john    minor
    new         john    critical
    closed      john    major
    closed      foo     major"""


def test_report_8_active_tickets_mine_first(env):
    attrs = dict(
        component="component1", milestone="milestone1", version="1.0", type="defect"
    )
    _generate_tickets(("status", "owner", "priority"), REPORT_8_DATA, attrs)

    rv = _execute_report(8, {"USER": "john"})
    cols, results, num_items, missing_args, limit_offset = rv

    idx_summary = cols.index("summary")
    assert [r[idx_summary] for r in results] == [
        "new john critical",
        "new john minor",
        "new foo critical",
        "new foo minor",
    ]
    idx_group = cols.index("__group__")
    assert results[1][idx_group] == "My Tickets"
    assert results[2][idx_group] == "Active Tickets"

    rv = _execute_report(8, {"USER": "anonymous"})
    cols, results, num_items, missing_args, limit_offset = rv

    assert [r[idx_summary] for r in results] == [
        "new foo critical",
        "new john critical",
        "new foo minor",
        "new john minor",
    ]
    idx_group = cols.index("__group__")
    assert sorted({r[idx_group] for r in results}) == ["Active Tickets"]


def test_asc_argument_is_invalid(env):
    """Invalid value for `asc` argument is coerced to default."""
    req = make_request(args={"asc": "--"})

    with pytest.raises(HTTPBadRequest):
        ReportModule().process_request(req)


def test_invalid_post_request_raises_exception(env):
    req = make_request(method="POST")

    with pytest.raises(HTTPBadRequest):
        ReportModule().process_request(req)


# -- NavigationContributorTestCase


def _tickets_link(href):
    return f'<a href="{href}">View Tickets</a>'


def _get_navigation_items(req, module):
    """Return navigation items for `module` in a list."""
    for contributor in Chrome().navigation_contributors:
        if contributor is module:
            return list(contributor.get_navigation_items(req))
    return []


def _assert_nav_item(href, navigation_items):
    """Asserts that `navigation_items` contains only one entry and
    directs to `href`."""
    assert len(navigation_items) == 1
    item = navigation_items[0]
    assert item[0:2] == ("mainnav", "tickets")
    assert str(item[2]) == _tickets_link(href)


def _grant_navigation_permissions():
    perm_sys = PermissionSystem()
    if registry.is_enabled(ReportModule):
        perm_sys.grant_permission("has_report_view", "REPORT_VIEW")
        perm_sys.grant_permission("has_both", "REPORT_VIEW")
    perm_sys.grant_permission("has_ticket_view", "TICKET_VIEW")
    perm_sys.grant_permission("has_both", "TICKET_VIEW")


@pytest.fixture
def nav_enabled(db):
    """``NavContribReportModuleEnabledTestCase``: an environment without
    default data."""
    _grant_navigation_permissions()
    return SimpleNamespace(report_module=ReportModule(), query_module=QueryModule())


@pytest.fixture
def nav_disabled(db):
    """``NavContribReportModuleDisabledTestCase``: the report module is
    disabled."""
    registry.disable_component("tracjo.tickets.report")
    _grant_navigation_permissions()
    return SimpleNamespace(report_module=ReportModule(), query_module=QueryModule())


def test_user_has_no_perms(nav_enabled):
    """No navigation item when user has neither REPORT_VIEW or
    TICKET_VIEW.
    """
    req = make_request(authname="anonymous")

    navigation_items = _get_navigation_items(req, nav_enabled.report_module)
    assert len(navigation_items) == 0

    navigation_items = _get_navigation_items(req, nav_enabled.query_module)
    assert len(navigation_items) == 0


def test_user_has_report_view(nav_enabled):
    """Navigation item directs to ReportModule when ReportModule is
    enabled and the user has REPORT_VIEW.
    """
    req = make_request(authname="has_report_view")

    navigation_items = _get_navigation_items(req, nav_enabled.report_module)
    _assert_nav_item("/report", navigation_items)

    navigation_items = _get_navigation_items(req, nav_enabled.query_module)
    assert len(navigation_items) == 0


def test_user_has_ticket_view(nav_enabled):
    """Navigation item directs to QueryModule when ReportModule is
    enabled and the user has TICKET_VIEW but not REPORT_VIEW.
    """
    req = make_request(authname="has_ticket_view")

    navigation_items = _get_navigation_items(req, nav_enabled.report_module)
    assert len(navigation_items) == 0

    navigation_items = _get_navigation_items(req, nav_enabled.query_module)
    _assert_nav_item("/query", navigation_items)


def test_user_has_report_view_and_ticket_view(nav_enabled):
    """Navigation item directs to ReportModule when ReportModule is
    enabled and the user has REPORT_VIEW and TICKET_VIEW.
    """
    req = make_request(authname="has_both")

    navigation_items = _get_navigation_items(req, nav_enabled.report_module)
    _assert_nav_item("/report", navigation_items)

    navigation_items = _get_navigation_items(req, nav_enabled.query_module)
    assert len(navigation_items) == 0


def test_report_module_disabled_user_has_ticket_view(nav_disabled):
    """Navigation item directs to QueryModule when ReportModule is
    disabled and the user has TICKET_VIEW.
    """
    req = make_request(authname="has_ticket_view")

    navigation_items = _get_navigation_items(req, nav_disabled.report_module)
    assert len(navigation_items) == 0

    navigation_items = _get_navigation_items(req, nav_disabled.query_module)
    _assert_nav_item("/query", navigation_items)


def test_report_module_disabled_user_no_ticket_view(nav_disabled):
    """No Navigation item when ReportModule is disabled and the user
    has only REPORT_VIEW.
    """
    req = make_request(authname="has_report_view")

    navigation_items = _get_navigation_items(req, nav_disabled.report_module)
    assert len(navigation_items) == 0

    navigation_items = _get_navigation_items(req, nav_disabled.query_module)
    assert len(navigation_items) == 0
