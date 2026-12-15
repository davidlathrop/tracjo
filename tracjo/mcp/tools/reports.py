"""The tools of the reports."""

import itertools
from typing import Annotated

from tracjo.core.components import Component
from tracjo.core.exceptions import TracError
from tracjo.tickets.models import Report
from tracjo.tickets.report import ReportModule
from tracjo.utils.datefmt import from_utimestamp

from ..api import IMcpToolProvider, iso, mcp_tool
from .tickets import run_query

__all__ = ["ReportTools", "report_data", "viewable_report", "viewable_reports"]


def viewable_reports(ctx):
    return [
        report
        for report in Report.select()
        if "REPORT_VIEW" in ctx.perm("report", report.id)
    ]


def viewable_report(ctx, number):
    ctx.perm("report", number).require("REPORT_VIEW")
    return Report.fetch(number)


def report_data(ctx, report):
    data = {
        "id": report.id,
        "title": report.title,
        "url": ctx.request.abs_href.report(report.id),
        "description": report.description,
    }
    if "REPORT_SQL_VIEW" in ctx.perm(report.resource):
        data["query"] = report.query
    return data


#: The columns that hold dates, which the pages and the exports format.
_DATE_COLUMNS = frozenset(
    {"changetime", "created", "date", "datetime", "modified", "time"}
)


def _cell_value(name, value):
    if name in _DATE_COLUMNS and value.isdecimal():
        return iso(from_utimestamp(int(value)))
    return value


class ReportTools(Component, IMcpToolProvider):
    """MCP tools to run the reports."""

    mcp_module = ReportModule
    mcp_realm = "report"

    @mcp_tool("List reports", requires="REPORT_VIEW")
    def list_reports(self, ctx):
        """List the saved reports and ticket queries of the site."""
        return {
            "reports": [
                {"id": report.id, "title": report.title}
                for report in viewable_reports(ctx)
            ]
        }

    @mcp_tool("Run a report", requires="REPORT_VIEW")
    def run_report(
        self,
        ctx,
        report: Annotated[int, "Number of the report.", {"minimum": 1}],
        variables: Annotated[
            dict[str, str] | None,
            "Values of the variables of the report, whose names are in capitals.",
        ] = None,
        page: Annotated[int, "Page of the results.", {"minimum": 1}] = 1,
        page_size: Annotated[
            int, "Rows per page.", {"minimum": 1, "maximum": 500}
        ] = 100,
    ):
        """Run a saved report and get its rows."""
        saved = viewable_report(ctx, report)
        result = {"report": report_data(ctx, saved)}
        query = saved.query.strip()
        if query.startswith(("?", "query:")):
            ctx.perm("ticket").require("TICKET_VIEW")
            query = run_query(ctx, query, report=report, page=page, max=page_size)
            return {**result, **query}

        variables = variables or {}
        if not all(name.isupper() for name in variables):
            raise TracError("The names of the variables must be in capitals.")
        response = ctx.visit(
            ReportModule().process_request,
            id=report,
            page=page,
            max=page_size,
            **variables,
        )
        data = response.context_data
        if data["message"]:
            raise TracError(data["message"])
        rows = []
        for group, group_rows in data["row_groups"]:
            for row in group_rows:
                # The columns about the look of the page are left out.
                values = {"group": group} if group else {}
                for cell in itertools.chain(*row["cell_groups"]):
                    column = cell["header"]["col"]
                    if column not in ReportModule._html_cols and column != "__group__":
                        name = column.strip("_")
                        values[name] = _cell_value(name, cell["value"])
                rows.append(values)
        return {**result, "total": data["numrows"], "page": page, "rows": rows}
