"""The reports (ported from ``trac.ticket.report``).

`ReportModule` serves ``/report``, the list of the reports, and
``/report/<id>``: running a report, whose SQL query is written by users
against Trac's tables, with its dynamic variables (``$USER`` and those
given as request arguments, always bound as parameters), its sorting and
paging and the conventions of its column names (``__group__``,
``__color__``, ``__style__``, ``_hidden``, ``_full_row_``...), and its
exports as CSV, tab-delimited text, RSS and SQL; creating, editing,
copying and deleting reports. A report whose query starts with
``query:`` is a saved custom query, which the query module shows. The
module also gives the tickets their ``View Tickets`` navigation item and
renders the ``report:`` links and the ``{1}`` shorthand.

The reports of a new environment, Trac's default reports, are inserted
when the ``environment_created`` signal is sent (`insert_default_reports`).

The views are `report`, which hands the request to
`ReportModule.process_request` as Trac's request dispatcher does.
"""

import csv
import io
import re

from django.db import connection, transaction
from django.http import HttpResponse, StreamingHttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from tracjo.core.components import Component, registry
from tracjo.core.config import IntOption
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, ResourceNotFound
from tracjo.core.signals import environment_created
from tracjo.perm.api import IPermissionRequestor
from tracjo.utils import as_int, content_disposition
from tracjo.utils.datefmt import format_datetime, format_time, from_utimestamp
from tracjo.utils.html import tag
from tracjo.utils.presentation import Paginator
from tracjo.utils.text import (
    exception_to_unicode,
    quote_query_string,
    sub_vars,
    sub_vars_re,
    to_unicode,
)
from tracjo.utils.translation import _, tag_
from tracjo.web.api import (
    HTTPBadRequest,
    INavigationContributor,
    IRequestHandler,
    handled_by,
)
from tracjo.web.chrome import (
    Chrome,
    add_ctxtnav,
    add_link,
    add_notice,
    add_script_data,
    add_stylesheet,
    add_warning,
    auth_link,
    web_context,
)
from tracjo.wiki.api import IWikiSyntaxProvider
from tracjo.wiki.parser import WikiParser

from . import sql as db
from .api import TicketSystem
from .models import Report

__all__ = [
    "LIMIT_OFFSET",
    "SORT_COLUMN",
    "Report",
    "ReportModule",
    "cell_value",
    "default_reports",
    "insert_default_reports",
    "report",
    "split_sql",
    "sql_skeleton",
]

SORT_COLUMN = "@SORT_COLUMN@"
LIMIT_OFFSET = "@LIMIT_OFFSET@"


def cell_value(v):
    """Normalize a cell value for display.
    >>> (cell_value(None), cell_value(0), cell_value(1), cell_value('v'))
    ('', '0', '1', 'v')
    """
    return "0" if v == 0 else str(v) if v else ""


_sql_re = re.compile(
    r"""
      --.*$                        # single line "--" comment
    | /\*([^*/]|\*[^/]|/[^*])*\*/  # C style comment
    | '(\\.|[^'\\])*'              # literal string
    | \([^()]+\)                   # parenthesis group
""",
    re.MULTILINE | re.VERBOSE,
)


def _expand_with_space(m):
    return " " * len(m.group(0))


def sql_skeleton(sql):
    r"""Strip an SQL query to leave only its toplevel structure.

    This is probably not 100% robust but should be enough for most
    needs.

    >>> sql = r'''
    ... SELECT a FROM (SELECT x FROM z ORDER BY COALESCE(u, ')/*(')) ORDER
    ...   /* SELECT a FROM (SELECT x /* FROM z
    ...                 ORDER BY */ COALESCE(u, ')X(')) ORDER */
    ...   BY c, (SELECT s FROM f WHERE v in ('ORDER BY', '(\')')
    ...          ORDER BY (1), '') -- LIMIT
    ... '''
    >>> re.sub(r'\s+', lambda m: '<%d>' % len(m.group(0)), sql_skeleton(sql))
    '<1>SELECT<1>a<1>FROM<48>ORDER<99>BY<1>c,<86>'
    """
    old = None
    while sql != old:
        old = sql
        sql = _sql_re.sub(_expand_with_space, old)
    return old


_order_by_re = re.compile(r"ORDER\s+BY", re.MULTILINE)


def split_sql(sql, clause_re, skel=None):
    """Split an SQL query according to a toplevel clause regexp.

    We assume there's only one such clause present in the outer query.

    >>> split_sql('''SELECT a FROM x  ORDER \
            BY u, v''', _order_by_re)
    ('SELECT a FROM x  ', ' u, v')
    """
    if skel is None:
        skel = sql_skeleton(sql)
    blocks = clause_re.split(skel.upper())
    if len(blocks) == 2:
        return sql[: len(blocks[0])], sql[-len(blocks[1]) :]  # (before, after)
    else:
        return sql, ""  # no single clause separator


class ReportModule(
    Component,
    INavigationContributor,
    IPermissionRequestor,
    IRequestHandler,
    IWikiSyntaxProvider,
):
    realm = Report.realm

    items_per_page = IntOption(
        "report",
        "items_per_page",
        100,
        """Number of tickets displayed per page in ticket reports,
        by default. Set to `0` to specify no limit.
        """,
    )

    items_per_page_rss = IntOption(
        "report",
        "items_per_page_rss",
        0,
        """Number of tickets displayed in the rss feeds for reports.
        Set to `0` to specify no limit.
        """,
    )

    REPORT_LIST_ID = -1  # Resource id of the report list page

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return "tickets"

    def get_navigation_items(self, req):
        if "REPORT_VIEW" in req.perm(self.realm, self.REPORT_LIST_ID):
            yield (
                "mainnav",
                "tickets",
                tag.a(_("View Tickets"), href=req.href.report()),
            )

    # IPermissionRequestor methods

    def get_permission_actions(self):
        actions = [
            "REPORT_CREATE",
            "REPORT_DELETE",
            "REPORT_MODIFY",
            "REPORT_SQL_VIEW",
            "REPORT_VIEW",
        ]
        return [*actions, ("REPORT_ADMIN", actions)]

    # IRequestHandler methods

    def process_request(self, req):
        """Serve ``/report`` and ``/report/<id>`` (the ``id`` request
        argument): a `TemplateResponse`, a redirect where Trac redirects,
        or an export."""
        # did the user ask for any special report?
        id = req.args.getint("id", self.REPORT_LIST_ID)
        req.perm(self.realm, id).require("REPORT_VIEW")

        data = {}
        action = req.args.get("action", "view")
        template = None
        if req.method == "POST":
            if action == "new":
                return self._do_create(req)
            elif action == "delete":
                return self._do_delete(req, id)
            elif action == "edit":
                return self._do_save(req, id)
            if action == "clear":
                return self._do_clear(req)
            else:
                raise HTTPBadRequest(_("Invalid request arguments."))
        elif action in ("copy", "edit", "new"):
            template = "report_edit.html"
            data = self._render_editor(req, id, action == "copy")
        elif action == "delete":
            template = "report_delete.html"
            data = self._render_confirm_delete(req, id)
        elif id == self.REPORT_LIST_ID:
            rendered = self._render_list(req)
            if isinstance(rendered, HttpResponseBase):
                return rendered
            template, data, content_type = rendered
            if content_type:  # i.e. alternate format
                return _alternate_response(req, template, data, content_type)
        else:
            rendered = self._render_view(req, id)
            if isinstance(rendered, HttpResponseBase):
                return rendered
            template, data, content_type = rendered
            if content_type:  # i.e. alternate format
                return _alternate_response(req, template, data, content_type)

        from .query import QueryModule

        show_query_link = "TICKET_VIEW" in req.perm(
            TicketSystem.realm
        ) and registry.is_enabled(QueryModule)

        if (id != self.REPORT_LIST_ID or action == "new") and "REPORT_VIEW" in req.perm(
            self.realm, self.REPORT_LIST_ID
        ):
            add_ctxtnav(req, _("Available Reports"), href=req.href.report())
            add_link(req, "up", req.href.report(), _("Available Reports"))
        elif show_query_link:
            add_ctxtnav(req, _("Available Reports"))

        # Kludge: only show link to custom query if the query module
        # is actually enabled
        if show_query_link:
            add_ctxtnav(req, _("New Custom Query"), href=req.href.query())
            data["query_href"] = req.href.query()
            data["saved_query_href"] = req.prefs.get("query_href")
        else:
            data["query_href"] = None

        add_stylesheet(req, "common/css/report.css")
        return TemplateResponse(req, template, data)

    # Internal methods

    def _do_create(self, req):
        req.perm(self.realm).require("REPORT_CREATE")

        if "cancel" in req.args:
            return redirect(req.href.report())

        report = Report()
        report.title = req.args.get("title", "")
        report.query = req.args.get("query", "")
        report.description = req.args.get("description", "")
        report.insert()
        add_notice(req, _("The report has been created."))
        return redirect(req.href.report(report.id))

    def _do_delete(self, req, id):
        req.perm(self.realm, id).require("REPORT_DELETE")

        if "cancel" in req.args:
            return redirect(req.href.report(id))

        Report.fetch(id).delete()
        add_notice(req, _("The report {%(id)d} has been deleted.", id=id))
        return redirect(req.href.report())

    def _do_save(self, req, id):
        """Save report changes to the database"""
        req.perm(self.realm, id).require("REPORT_MODIFY")

        if "cancel" not in req.args:
            report = Report.fetch(id)
            report.title = req.args.get("title", "")
            report.query = req.args.get("query", "")
            report.description = req.args.get("description", "")
            report.update()
            add_notice(req, _("Your changes have been saved."))
        return redirect(req.href.report(id))

    def _do_clear(self, req):
        for name in ("query_href", "query_tickets"):
            if name in req.prefs:
                del req.prefs[name]
        return redirect(req.href.report())

    def _render_confirm_delete(self, req, id):
        req.perm(self.realm, id).require("REPORT_DELETE")

        title = Report.fetch(id).title
        return {
            "title": _("Delete Report {%(num)s} %(title)s", num=id, title=title),
            "action": "delete",
            "report": {"id": id, "title": title},
        }

    def _render_editor(self, req, id, copy):
        if id != self.REPORT_LIST_ID:
            req.perm(self.realm, id).require("REPORT_MODIFY")
            r = Report.fetch(id)
            title, description, query = r.title, r.description, r.query
        else:
            req.perm(self.realm).require("REPORT_CREATE")
            title = description = query = ""

        # an explicitly given 'query' parameter will override the saved query
        query = req.args.get("query", query)

        if copy:
            title += " (copy)"

        if copy or id == self.REPORT_LIST_ID:
            data = {"action": "new", "error": None}
        else:
            data = {"action": "edit", "error": req.args.get("error")}

        data["report"] = {
            "id": id,
            "title": title,
            "sql": query,
            "description": description,
        }

        chrome = Chrome()
        chrome.add_wiki_toolbars(req)
        chrome.add_auto_preview(req)
        return data

    def _render_list(self, req):
        """Render the list of available reports."""
        sort = req.args.get("sort", "report")
        asc = req.args.getint("asc", 1, min=0, max=1)
        format = req.args.get("format")

        rows = [
            (report.id, report.title, report.description)
            for report in Report.select(sort, bool(asc))
            if "REPORT_VIEW" in req.perm(self.realm, report.id)
        ]

        if format == "rss":
            data = {"rows": rows}
            return "report_list.rss", data, "application/rss+xml"
        elif format == "csv":
            return self._send_csv(
                req,
                ["report", "title", "description"],
                rows,
                mimetype="text/csv",
                filename="reports.csv",
            )
        elif format == "tab":
            return self._send_csv(
                req,
                ["report", "title", "description"],
                rows,
                "\t",
                mimetype="text/tab-separated-values",
                filename="reports.tsv",
            )

        def report_href(**kwargs):
            return req.href.report(sort=req.args.get("sort"), asc=asc, **kwargs)

        add_link(
            req,
            "alternate",
            auth_link(req, report_href(format="rss")),
            _("RSS Feed"),
            "application/rss+xml",
            "rss",
        )
        add_link(
            req,
            "alternate",
            report_href(format="csv"),
            _("Comma-delimited Text"),
            "text/plain",
        )
        add_link(
            req,
            "alternate",
            report_href(format="tab"),
            _("Tab-delimited Text"),
            "text/plain",
        )

        reports = [
            (
                id,
                title,
                description,
                "REPORT_MODIFY" in req.perm(self.realm, id),
                "REPORT_DELETE" in req.perm(self.realm, id),
            )
            for id, title, description in rows
        ]
        data = {"reports": reports, "sort": sort, "asc": asc}

        return "report_list.html", data, None

    _html_cols = {
        "__class__",
        "__style__",
        "__color__",
        "__fgcolor__",
        "__bgcolor__",
        "__grouplink__",
    }

    def _render_view(self, req, id):
        """Retrieve the report results and pre-process them for rendering.

        Returns ``(template, data, content_type)``, or a response: the
        redirect to the query module for a saved custom query, an export.
        """
        r = Report.fetch(id)
        title, description, sql = r.title, r.description, r.query

        # If this is a saved custom query, redirect to the query module
        #
        # A saved query is either an URL query (?... or query:?...),
        # or a query language expression (query:...).
        #
        # It may eventually contain newlines, for increased clarity.
        #
        query = "".join(line.strip() for line in sql.splitlines())
        if query and (query[0] == "?" or query.startswith("query:?")):
            query = query if query[0] == "?" else query[6:]
            report_id = f"report={id}"
            if "report=" in query:
                if report_id not in query:
                    err = _(
                        'When specified, the report number should be "%(num)s".',
                        num=id,
                    )
                    return redirect(req.href.report(id, action="edit", error=err))
            else:
                if query[-1] != "?":
                    query += "&"
                query += report_id
            return redirect(req.href.query() + quote_query_string(query))
        elif query.startswith("query:"):
            from .query import Query, QuerySyntaxError

            try:
                query = Query.from_string(query[6:], report=id)
            except QuerySyntaxError as e:
                return redirect(req.href.report(id, action="edit", error=to_unicode(e)))
            else:
                return redirect(query.get_href(req.href))

        format = req.args.get("format")
        if format == "sql":
            return self._send_sql(req, id, title, description, sql)

        title = f"{{{id:d}}} {title}"

        report_resource = Resource(self.realm, id)
        req.perm(report_resource).require("REPORT_VIEW")
        context = web_context(req, report_resource)

        page = req.args.getint("page", 1)
        default_max = {"rss": self.items_per_page_rss, "csv": 0, "tab": 0}.get(
            format, self.items_per_page
        )
        max = req.args.getint("max")
        limit = as_int(max, default_max, min=0)  # explicit max takes precedence
        offset = (page - 1) * limit

        sort_col = req.args.get("sort", "")
        asc = req.args.getint("asc", 0, min=0, max=1)
        args = {}

        def report_href(**kwargs):
            """Generate links to this report preserving user variables,
            and sorting and paging variables.
            """
            params = args.copy()
            if sort_col:
                params["sort"] = sort_col
            if page != 1:
                params["page"] = page
            if max != default_max:
                params["max"] = max
            params.update(kwargs)
            params["asc"] = 1 if params.get("asc", asc) else None
            return req.href.report(id, params)

        # A function of the template data: Django's templates would call it.
        report_href.do_not_call_in_templates = True

        data = {
            "action": "view",
            "report": {"id": id, "resource": report_resource},
            "context": context,
            "title": title,
            "description": description,
            "max": limit,
            "args": args,
            "show_args_form": False,
            "message": None,
            "paginator": None,
            "report_href": report_href,
        }

        try:
            args = self.get_var_args(req)
            sql = self.get_default_var_args(args, sql)
        except ValueError as e:
            data["message"] = _("Report failed: %(error)s", error=e)
            return "report_view.html", data, None
        data.update(
            {
                "args": args,
                "title": sub_vars(title, args),
                "description": sub_vars(description or "", args),
            }
        )

        try:
            res = self.execute_paginated_report(req, id, sql, args, limit, offset)
        except TracError as e:
            data["message"] = _("Report failed: %(error)s", error=e)
        else:
            if len(res) == 2:
                e, sql = res
                data["message"] = tag_(
                    "Report execution failed: %(error)s %(sql)s",
                    error=tag.pre(exception_to_unicode(e)),
                    sql=tag(tag.hr(), tag.pre(sql, style="white-space: pre")),
                )
        if data["message"]:
            return "report_view.html", data, None

        cols, results, num_items, missing_args, limit_offset = res
        need_paginator = limit > 0 and limit_offset
        need_reorder = limit_offset is None
        results = [list(row) for row in results]
        numrows = len(results)

        paginator = None
        if need_paginator:
            paginator = Paginator(results, page - 1, limit, num_items)
            data["paginator"] = paginator
            if paginator.has_next_page:
                add_link(req, "next", report_href(page=page + 1), _("Next Page"))
            if paginator.has_previous_page:
                add_link(req, "prev", report_href(page=page - 1), _("Previous Page"))

            pagedata = []
            shown_pages = paginator.get_shown_pages(21)
            for p in shown_pages:
                pagedata.append(
                    [report_href(page=p), None, str(p), _("Page %(num)d", num=p)]
                )
            fields = ["href", "class", "string", "title"]
            paginator.shown_pages = [
                dict(zip(fields, p, strict=True)) for p in pagedata
            ]
            paginator.current_page = {
                "href": None,
                "class": "current",
                "string": str(paginator.page + 1),
                "title": None,
            }
            numrows = paginator.num_items

        # Place retrieved columns in groups, according to naming conventions
        #  * _col_ means fullrow, i.e. a group with one header
        #  * col_ means finish the current group and start a new one

        field_labels = TicketSystem().get_ticket_field_labels()

        header_groups = [[]]
        for idx, col in enumerate(cols):
            if col in field_labels:
                title = field_labels[col]
            else:
                title = col.strip("_").capitalize()
            header = {
                "col": col,
                "title": title,
                "hidden": False,
                "asc": None,
            }

            if col == sort_col:
                if asc:
                    data["asc"] = asc
                data["sort"] = sort_col
                header["asc"] = bool(asc)
                if not paginator and need_reorder:
                    # this dict will have enum values for sorting
                    # and will be used in sortkey(), if non-empty:
                    sort_values = {}
                    if sort_col in ("status", "resolution", "priority", "severity"):
                        # must fetch sort values for that columns
                        # instead of comparing them as strings
                        with connection.cursor() as cursor:
                            db.execute(
                                cursor,
                                "SELECT name, {} FROM enum WHERE type=%s".format(
                                    db.cast("value", "int")
                                ),
                                (sort_col,),
                            )
                            for name, value in cursor.fetchall():
                                sort_values[name] = value

                    def sortkey(row, idx=idx, sort_values=sort_values):
                        val = row[idx]
                        # check if we have sort_values, then use them as keys.
                        if sort_values:
                            val = sort_values.get(val)
                        # otherwise, continue with string comparison:
                        elif isinstance(val, str):
                            val = val.lower()
                        # Missing values come first, as with Python 2,
                        # for which this was written (Python 3 cannot
                        # compare None with other values).
                        return (val is not None, val if val is not None else 0)

                    results = sorted(results, key=sortkey, reverse=not asc)

            header_group = header_groups[-1]

            if col.startswith("__") and col.endswith("__"):  # __col__
                header["hidden"] = True
            elif col[0] == "_" and col[-1] == "_":  # _col_
                header_group = []
                header_groups.append(header_group)
                header_groups.append([])
            elif col[0] == "_":  # _col
                header["hidden"] = True
            elif col[-1] == "_":  # col_
                header_groups.append([])
            header_group.append(header)

        # The links of the column headers, which sort by the column (Trac's
        # template calls ``report_href``).
        for header_group in header_groups:
            for header in header_group:
                header["href"] = report_href(sort=header["col"], asc=not header["asc"])

        # Structure the rows and cells:
        #  - group rows according to __group__ value, if defined
        #  - group cells the same way headers are grouped
        chrome = Chrome()
        row_groups = []
        authorized_results = []
        prev_group_value = None
        for row_idx, result in enumerate(results):
            col_idx = 0
            cell_groups = []
            row = {"cell_groups": cell_groups}
            realm = TicketSystem.realm
            parent_realm = ""
            parent_id = ""
            email_cells = []
            for header_group in header_groups:
                cell_group = []
                for header in header_group:
                    value = cell_value(result[col_idx])
                    cell = {"value": value, "header": header, "index": col_idx}
                    col = header["col"]
                    col_idx += 1
                    # Detect and create new group
                    if col == "__group__" and value != prev_group_value:
                        prev_group_value = value
                        # Brute force handling of email in group by header
                        row_groups.append(
                            (value and chrome.format_author(req, value), [])
                        )
                    # Other row properties
                    row["__idx__"] = row_idx
                    if col in self._html_cols:
                        row[col] = value
                    if col in ("report", "ticket", "id", "_id"):
                        row["id"] = value
                    # Special casing based on column name
                    col = col.strip("_")
                    if col in ("reporter", "cc", "owner"):
                        email_cells.append(cell)
                    elif col == "realm":
                        realm = value
                    elif col == "parent_realm":
                        parent_realm = value
                    elif col == "parent_id":
                        parent_id = value
                    cell_group.append(cell)
                cell_groups.append(cell_group)
            if parent_realm:
                resource = Resource(
                    realm, row.get("id"), parent=Resource(parent_realm, parent_id)
                )
            else:
                resource = Resource(realm, row.get("id"))
            # FIXME: for now, we still need to hardcode the realm in the action
            if resource.realm.upper() + "_VIEW" not in req.perm(resource):
                continue
            authorized_results.append(result)
            if email_cells:
                for cell in email_cells:
                    emails = chrome.format_emails(
                        context.child(resource), cell["value"]
                    )
                    result[cell["index"]] = cell["value"] = emails
            row["resource"] = resource
            if row_groups:
                row_group = row_groups[-1][1]
            else:
                row_group = []
                row_groups = [(None, row_group)]
            row_group.append(row)

        data.update(
            {
                "header_groups": header_groups,
                "row_groups": row_groups,
                "numrows": numrows,
            }
        )

        if format == "rss":
            data["context"] = web_context(req, report_resource, absurls=True)
            return "report.rss", data, "application/rss+xml"
        elif format == "csv":
            filename = f"report_{id}.csv" if id else "report.csv"
            return self._send_csv(
                req, cols, authorized_results, mimetype="text/csv", filename=filename
            )
        elif format == "tab":
            filename = f"report_{id}.tsv" if id else "report.tsv"
            return self._send_csv(
                req,
                cols,
                authorized_results,
                "\t",
                mimetype="text/tab-separated-values",
                filename=filename,
            )
        else:
            p = page if max is not None else None
            add_link(
                req,
                "alternate",
                auth_link(req, report_href(format="rss", page=None)),
                _("RSS Feed"),
                "application/rss+xml",
                "rss",
            )
            add_link(
                req,
                "alternate",
                report_href(format="csv", page=p),
                _("Comma-delimited Text"),
                "text/plain",
            )
            add_link(
                req,
                "alternate",
                report_href(format="tab", page=p),
                _("Tab-delimited Text"),
                "text/plain",
            )
            if "REPORT_SQL_VIEW" in req.perm(self.realm, id):
                add_link(
                    req,
                    "alternate",
                    req.href.report(id=id, format="sql"),
                    _("SQL Query"),
                    "text/plain",
                )

            # reuse the session vars of the query module so that
            # the query navigation links on the ticket can be used to
            # navigate report results as well
            try:
                req.prefs["query_tickets"] = " ".join(
                    str(int(row["id"])) for rg in row_groups for row in rg[1]
                )
                req.prefs["query_href"] = report_href()
                # Kludge: we have to clear the other query session
                # variables, but only if the above succeeded
                for var in ("query_constraints", "query_time"):
                    if var in req.prefs:
                        del req.prefs[var]
            except ValueError, KeyError:
                pass
            if set(data["args"]) - {"USER"}:
                data["show_args_form"] = True
                # Add values of all select-type ticket fields for autocomplete.
                fields = TicketSystem().get_ticket_fields()
                arg_values = {}
                for arg in set(data["args"]) - {"USER"}:
                    attrs = fields.by_name(arg.lower())
                    if attrs and "options" in attrs:
                        arg_values[attrs["name"]] = attrs["options"]
                if arg_values:
                    add_script_data(req, arg_values=arg_values)
                    Chrome().add_jquery_ui(req)
            if missing_args:
                add_warning(
                    req,
                    _(
                        "The following arguments are missing: %(args)s",
                        args=", ".join(missing_args),
                    ),
                )
            return "report_view.html", data, None

    def execute_paginated_report(self, req, id, sql, args, limit=0, offset=0):
        """
        :param req: `Request` object.
        :param id: Integer id of the report.
        :param sql: SQL query that generates the report.
        :param args: SQL query arguments.
        :param limit: Maximum number of results to return (optional).
        :param offset: Offset to start of results (optional).

        Returns ``(cols, rows, num_items, missing_args, limit_offset)``,
        or ``(exception, sql)`` if the database rejects the query.
        """
        sql, args, missing_args = self.sql_sub_vars(sql, args)
        if not sql:
            raise TracError(_("Report {%(num)s} has no SQL query.", num=id))
        self.log.debug('Report {%d} with SQL "%s"', id, sql)
        self.log.debug("Request args: %r", req.args)

        rows = None
        num_items = 0
        order_by = []
        limit_offset = None
        base_sql = sql.replace(SORT_COLUMN, "1").replace(LIMIT_OFFSET, "")

        with connection.cursor() as cursor:
            if id == self.REPORT_LIST_ID or limit == 0:
                sql = base_sql
            else:
                # The number of tickets is obtained
                count_sql = f"SELECT COUNT(*) FROM (\n{base_sql}\n) AS tab"
                self.log.debug("Report {%d} SQL (count): %s", id, count_sql)
                try:
                    _execute_in_savepoint(cursor, count_sql, args)
                except Exception as e:
                    self.log.warning(
                        "Exception caught while executing Report {%d}: %r, args %r%s",
                        id,
                        count_sql,
                        args,
                        exception_to_unicode(e, traceback=True),
                    )
                    return e, count_sql
                num_items = cursor.fetchone()[0]

                # The column names are obtained
                colnames_sql = f"SELECT * FROM (\n{base_sql}\n) AS tab LIMIT 1"
                self.log.debug("Report {%d} SQL (col names): %s", id, colnames_sql)
                try:
                    _execute_in_savepoint(cursor, colnames_sql, args)
                except Exception as e:
                    self.log.warning(
                        "Exception caught while executing Report {%d}: %r, args %r%s",
                        id,
                        colnames_sql,
                        args,
                        exception_to_unicode(e, traceback=True),
                    )
                    return e, colnames_sql
                cols = db.get_column_names(cursor)

                # The ORDER BY columns are inserted
                sort_col = req.args.get("sort", "")
                asc = req.args.getint("asc", 0, min=0, max=1)
                self.log.debug("%r %s (%s)", cols, sort_col, "^" if asc else "v")
                order_cols = []
                if sort_col and sort_col not in cols:
                    raise TracError(
                        _(
                            'Query parameter "sort=%(sort_col)s"  is invalid',
                            sort_col=sort_col,
                        )
                    )
                skel = None
                if "__group__" in cols:
                    order_cols.append("__group__")
                if sort_col:
                    sort_col = "{} {}".format(
                        db.quote(sort_col), "ASC" if asc else "DESC"
                    )

                if SORT_COLUMN in sql:
                    # Method 1: insert sort_col at specified position
                    sql = sql.replace(SORT_COLUMN, sort_col or "1")
                elif sort_col:
                    # Method 2: automagically insert sort_col (and __group__
                    # before it, if __group__ was specified) as first criteria
                    if "__group__" in cols:
                        order_by.append("__group__ ASC")
                    order_by.append(sort_col)
                    # is there already an ORDER BY in the original sql?
                    skel = sql_skeleton(sql)
                    before, after = split_sql(sql, _order_by_re, skel)
                    if after:  # there were some other criteria, keep them
                        order_by.append(after)
                    sql = " ".join([before, "ORDER BY", ", ".join(order_by)])

                # Add LIMIT/OFFSET if pagination needed
                limit_offset = ""
                if num_items > limit:
                    limit_offset = " ".join(
                        ["LIMIT", str(limit), "OFFSET", str(offset)]
                    )
                if LIMIT_OFFSET in sql:
                    # Method 1: insert LIMIT/OFFSET at specified position
                    sql = sql.replace(LIMIT_OFFSET, limit_offset)
                else:
                    # Method 2: limit/offset is added unless already present
                    skel = skel or sql_skeleton(sql)
                    if "LIMIT" not in skel.upper():
                        sql = " ".join([sql, limit_offset])
                self.log.debug("Report {%d} SQL (order + limit): %s", id, sql)
            try:
                _execute_in_savepoint(cursor, sql, args)
            except Exception as e:
                self.log.warning(
                    "Exception caught while executing Report {%d}: %r, args %r%s",
                    id,
                    sql,
                    args,
                    exception_to_unicode(e, traceback=True),
                )
                if order_by or limit_offset:
                    add_notice(
                        req,
                        _(
                            "Hint: if the report failed due to"
                            " automatic modification of the ORDER"
                            " BY clause or the addition of"
                            " LIMIT/OFFSET, please look up"
                            " %(sort_column)s and %(limit_offset)s"
                            " in TracReports to see how to gain"
                            " complete control over report"
                            " rewriting.",
                            sort_column=SORT_COLUMN,
                            limit_offset=LIMIT_OFFSET,
                        ),
                    )
                return e, sql
            rows = cursor.fetchall() or []
            cols = db.get_column_names(cursor)

        return cols, rows, num_items, missing_args, limit_offset

    # Regular expression for default values of report variables,
    # as defined in SQL comments:
    #
    #   -- VAR = VALUE

    arg_default_re = re.compile(
        r"^\s*--\s*(\w*)[ ]*=[ ]*([^\r\n]*)\r?$", re.MULTILINE | re.UNICODE
    )

    def get_var_args(self, req):
        # reuse somehow for #9574 (wiki vars)
        report_args = {}
        for arg in req.args:
            if not arg.isupper():
                continue
            report_args[arg] = to_unicode(req.args.get(arg))

        # Set some default dynamic variables
        if "USER" not in report_args:
            report_args["USER"] = req.authname

        return report_args

    def get_default_var_args(self, report_args, sql):
        def extract_default_var(fullmatch):
            report_args.setdefault(fullmatch.group(1), fullmatch.group(2))

        return self.arg_default_re.sub(extract_default_var, sql)

    def sql_sub_vars(self, sql, args):
        """Extract $XYZ-style variables from the `sql` query.

        The variables become ``%s`` parameters: their values are never
        written into the SQL. Returns the SQL, the values of the parameters
        and the names of the variables that have no value.
        """
        names = set()
        values = []
        missing_args = []

        def add_value(aname):
            names.add(aname)
            try:
                arg = args[aname]
                # support one level of indirection (e.g. for $USER)
                if arg.startswith("$"):
                    arg = arg[1:]
                    if not arg.startswith("$"):  # $$ quotes for $
                        arg = args[arg]
            except KeyError:
                arg = args[str(aname)] = ""
                missing_args.append(aname)
            values.append(arg)

        # simple parameter substitution outside literal
        def repl(match):
            add_value(match.group(1))
            return "%s"

        # inside a literal break it and concatenate with the parameter
        def repl_literal(expr):
            parts = sub_vars_re.split(expr[1:-1])
            if len(parts) == 1:
                return expr
            params = parts[1::2]
            parts = [f"'{p}'" for p in parts]
            parts[1::2] = ["%s"] * len(params)
            for param in params:
                add_value(param)
            return db.concat(*parts)

        sql_io = io.StringIO()

        # break SQL into literals and non-literals to handle replacing
        # variables within them with query parameters
        for expr in re.split("('(?:[^']|(?:''))*')", sql):
            if expr.startswith("'"):
                sql_io.write(repl_literal(expr))
            else:
                sql_io.write(sub_vars_re.sub(repl, expr))

        # Remove arguments that don't appear in the SQL query
        for name in set(args) - names:
            del args[name]
        return sql_io.getvalue(), values, missing_args

    def _send_csv(self, req, cols, rows, sep=",", mimetype="text/plain", filename=None):
        """Return the response sending `rows` as CSV (Trac sends it and
        raises ``RequestDone``)."""

        def iso_time(t):
            return format_time(from_utimestamp(t), "iso8601")

        def iso_datetime(dt):
            return format_datetime(from_utimestamp(dt), "iso8601")

        col_conversions = {
            "time": iso_time,
            "datetime": iso_datetime,
            "changetime": iso_datetime,
            "date": iso_datetime,
            "created": iso_datetime,
            "modified": iso_datetime,
        }

        def iterate():
            out = io.BytesIO()
            writer = csv.writer(
                io.TextIOWrapper(
                    out, encoding="utf-8", newline="\n", write_through=True
                ),
                delimiter=sep,
                quoting=csv.QUOTE_MINIMAL,
            )

            def writerow(values):
                writer.writerow(values)
                rv = out.getvalue()
                out.truncate(0)
                out.seek(0)
                return rv

            converters = [col_conversions.get(c.strip("_"), cell_value) for c in cols]
            yield b"\xef\xbb\xbf"  # BOM
            yield writerow(c for c in cols if c not in self._html_cols)
            for row in rows:
                yield writerow(
                    converters[i](cell)
                    for i, cell in enumerate(row)
                    if cols[i] not in self._html_cols
                )

        content_type = mimetype + ";charset=utf-8"
        if Chrome().use_chunked_encoding:
            response = StreamingHttpResponse(iterate(), content_type=content_type)
        else:
            data = b"".join(iterate())
            response = HttpResponse(data, content_type=content_type)
            response["Content-Length"] = len(data)
        if filename:
            response["Content-Disposition"] = content_disposition(
                "attachment", filename
            )
        return response

    def _send_sql(self, req, id, title, description, sql):
        """Return the response sending the SQL query of the report."""
        req.perm(self.realm, id).require("REPORT_SQL_VIEW")

        out = io.StringIO()
        out.write(f"-- ## {id}: {title} ## --\n\n")
        if description:
            lines = description.splitlines()
            out.write("-- {}\n\n".format("\n-- ".join(lines)))
        out.write(sql)
        data = out.getvalue().encode("utf-8")

        response = HttpResponse(data, content_type="text/plain;charset=utf-8")
        response["Content-Length"] = len(data)
        if id:
            response["Content-Disposition"] = content_disposition(
                "attachment", f"report_{id}.sql"
            )
        return response

    # IWikiSyntaxProvider methods

    def get_link_resolvers(self):
        yield ("report", self._format_link)

    def get_wiki_syntax(self):
        yield (
            r"!?\{(?P<it_report>%s\s*)[0-9]+\}" % WikiParser.INTERTRAC_SCHEME,  # noqa: UP031
            lambda x, y, z: self._format_link(x, "report", y[1:-1], y, z),
        )

    def _format_link(self, formatter, ns, target, label, fullmatch=None):
        intertrac = formatter.shorthand_intertrac_helper(ns, target, label, fullmatch)
        if intertrac:
            return intertrac
        id, args, _fragment = formatter.split_link(target)
        try:
            Report.fetch(id)
        except ResourceNotFound:
            return tag.a(
                label, class_="missing report", title=_("report does not exist")
            )
        else:
            if "REPORT_VIEW" in formatter.perm(self.realm, id):
                return tag.a(
                    label, href=formatter.href.report(id) + args, class_="report"
                )
            else:
                return tag.a(
                    label,
                    class_="forbidden report",
                    title=_("no permission to view report"),
                )


def _alternate_response(req, template, data, content_type):
    """The response of a report in an alternate format rendered by a
    template (RSS): sent with its charset, as Trac's ``Request.send``
    does."""
    if "charset" not in content_type:
        content_type += ";charset=utf-8"
    return TemplateResponse(req, template, data, content_type=content_type)


def _execute_in_savepoint(cursor, sql, args):
    """Execute `sql`, in a savepoint if a transaction is open: a report
    that the database rejects leaves the transaction usable (PostgreSQL
    refuses any statement in a transaction where one failed)."""
    with transaction.atomic(savepoint=connection.in_atomic_block):
        db.execute(cursor, sql, args)


@handled_by(ReportModule)
def report(request, id=None):
    """``/report`` and ``/report/<id>``: what Trac's ``match_request``
    does, the number of the report in the URL becomes the ``id``
    argument."""
    if id:
        request.args["id"] = str(id)
    return ReportModule().process_request(request)


# -- the reports of a new environment (Trac's ``db_default.get_reports``)


def default_reports():
    """Trac's default reports, as ``(title, description, query)`` tuples,
    with their SQL written for the database Django is connected to."""
    cast_priority = db.cast("p.value", "int")
    return (
        (
            "Active Tickets",
            """\
 * List all active tickets by priority.
 * Color each row based on priority.
""",
            """\
SELECT p.value AS __color__,
   t.id AS ticket, t.summary, t.component, t.version, t.milestone,
   t.type AS type, t.owner, t.status, t.time AS created,
   t.changetime AS _changetime, t.description AS _description,
   t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status <> 'closed'
  ORDER BY """
            + cast_priority
            + """, t.milestone, t.type, t.time
""",
        ),
        # --------------------------------------------------------------------
        (
            "Active Tickets by Version",
            """\
This report shows how to color results by priority,
while grouping results by version.

Last modification time, description and reporter are included as hidden fields
for useful RSS export.
""",
            """\
SELECT p.value AS __color__,
   t.version AS __group__,
   t.id AS ticket, t.summary, t.component, t.version, t.type AS type,
   t.owner, t.status, t.time AS created,
   t.changetime AS _changetime, t.description AS _description,
   t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status <> 'closed'
  ORDER BY (t.version IS NULL), t.version, """
            + cast_priority
            + """, t.type, t.time
""",
        ),
        # --------------------------------------------------------------------
        (
            "Active Tickets by Milestone",
            """\
This report shows how to color results by priority,
while grouping results by milestone.

Last modification time, description and reporter are included as hidden fields
for useful RSS export.
""",
            """\
SELECT p.value AS __color__,
   {} AS __group__,
   t.id AS ticket, t.summary, t.component, t.version, t.type AS type,
   t.owner, t.status, t.time AS created, t.changetime AS _changetime,
   t.description AS _description, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status <> 'closed'
  ORDER BY (t.milestone IS NULL), t.milestone, {}, t.type, t.time
""".format(db.concat("'Milestone '", "t.milestone"), cast_priority),
        ),
        # --------------------------------------------------------------------
        (
            "Accepted, Active Tickets by Owner",
            """\
List accepted tickets, group by ticket owner, sorted by priority.
""",
            """\
SELECT p.value AS __color__,
   t.owner AS __group__,
   t.id AS ticket, t.summary, t.component, t.milestone, t.type AS type,
   t.time AS created, t.changetime AS _changetime,
   t.description AS _description, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status = 'accepted'
  ORDER BY t.owner, """
            + cast_priority
            + """, t.type, t.time
""",
        ),
        # --------------------------------------------------------------------
        (
            "Accepted, Active Tickets by Owner (Full Description)",
            """\
List tickets accepted, group by ticket owner.
This report demonstrates the use of full-row display.
""",
            """\
SELECT p.value AS __color__,
   t.owner AS __group__,
   t.id AS ticket, t.summary, t.component, t.milestone, t.type AS type,
   t.time AS created, t.description AS _description_,
   t.changetime AS _changetime, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status = 'accepted'
  ORDER BY t.owner, """
            + cast_priority
            + """, t.type, t.time
""",
        ),
        # --------------------------------------------------------------------
        (
            "All Tickets By Milestone  (Including closed)",
            """\
A more complex example to show how to make advanced reports.
""",
            """\
SELECT p.value AS __color__,
   t.milestone AS __group__,
   (CASE t.status
      WHEN 'closed' THEN 'color: #777; background: #ddd; border-color: #ccc;'
      ELSE
        (CASE t.owner WHEN $USER THEN 'font-weight: bold' END)
    END) AS __style__,
   t.id AS ticket, t.summary, t.component, t.status, t.resolution, t.version,
   t.type AS type, t.priority, t.owner, t.changetime AS modified,
   t.time AS _time, t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  ORDER BY (t.milestone IS NULL), t.milestone DESC, (t.status = 'closed'),
        (CASE t.status WHEN 'closed' THEN t.changetime ELSE (-1) * %s END) DESC
"""  # noqa: UP031 - the query is written as in Trac
            % cast_priority,
        ),
        # --------------------------------------------------------------------
        (
            "My Tickets",
            """\
This report demonstrates the use of the automatically set
USER dynamic variable, replaced with the username of the
logged in user when executed.
""",
            """\
SELECT p.value AS __color__,
       (CASE
         WHEN t.owner = $USER AND t.status = 'accepted' THEN 'Accepted'
         WHEN t.owner = $USER THEN 'Owned'
         WHEN t.reporter = $USER THEN 'Reported'
         ELSE 'Commented' END) AS __group__,
       t.id AS ticket, t.summary, t.component, t.version, t.milestone,
       t.type AS type, t.priority, t.time AS created,
       t.changetime AS _changetime, t.description AS _description,
       t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status <> 'closed' AND
        (t.owner = $USER OR t.reporter = $USER OR
         EXISTS (SELECT * FROM ticket_change tc
                 WHERE tc.ticket = t.id AND tc.author = $USER AND
                       tc.field = 'comment'))
  ORDER BY (COALESCE(t.owner, '') = $USER AND t.status = 'accepted') DESC,
           COALESCE(t.owner, '') = $USER DESC,
           COALESCE(t.reporter, '') = $USER DESC,
           """
            + cast_priority
            + """, t.milestone, t.type, t.time
""",
        ),
        # --------------------------------------------------------------------
        (
            "Active Tickets, Mine first",
            """\
 * List all active tickets by priority.
 * Show all tickets owned by the logged in user in a group first.
""",
            """\
SELECT p.value AS __color__,
   (CASE t.owner
     WHEN $USER THEN 'My Tickets'
     ELSE 'Active Tickets'
    END) AS __group__,
   t.id AS ticket, t.summary, t.component, t.version, t.milestone,
   t.type AS type, t.owner, t.status, t.time AS created,
   t.changetime AS _changetime, t.description AS _description,
   t.reporter AS _reporter
  FROM ticket t
  LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
  WHERE t.status <> 'closed'
  ORDER BY (COALESCE(t.owner, '') = $USER) DESC, """
            + cast_priority
            + """, t.milestone, t.type, t.time
""",
        ),
    )


def insert_default_reports(default_data=True, **kwargs):
    """Insert Trac's default reports, unless `default_data` is false or
    there are reports already (a receiver of ``environment_created``)."""
    if not default_data or Report.objects.exists():
        return
    for title, description, query in default_reports():
        Report.objects.create(title=title, description=description, query=query)


environment_created.connect(
    insert_default_reports, dispatch_uid="tracjo.tickets.report.default_reports"
)
