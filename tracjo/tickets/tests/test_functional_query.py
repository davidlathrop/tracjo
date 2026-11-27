"""The scenarios of ``trac/ticket/tests/functional/main.py`` that are about
the custom query and the reports, played with Django's test client through
the browser of `web_ui_helpers` (real CSRF checks, forms filled in and sent
as a browser does): ``TestTicketQueryOrClause``, ``RegressionTestRev5994``,
``RegressionTestTicket7821group``, ``7821var``, ``TestNewReport``,
``TestReportRealmDecoration``, ``TestReportDynamicVariables``,
``TestReportSorting``, ``RegressionTestTicket5930``, ``11176``, ``11590`` and
``12919``. Trac has no functional scenario of the batch modification: one
is added at the end.

The environment is that of Trac's functional tests, with its default
reports (see `setup_functional_environment`). Each scenario starts from a
new one.

Deviations from Trac's scenarios:

- ``RegressionTestTicket11176`` uses a permission policy standing in for
  tracopt's ``AuthzPolicy`` (chunk 13), with its rules given as a list of
  sections where Trac writes an authz file.
- Django writes ``'`` as ``&#x27;`` in HTML, where Trac writes ``&#39;``.
"""

import fnmatch
import re
import textwrap

import pytest
from django.test import Client

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.perm.api import IPermissionPolicy, PermissionSystem
from tracjo.tickets.models import Ticket
from tracjo.tickets.report import insert_default_reports
from tracjo.utils import to_list
from tracjo.utils.text import unicode_quote
from tracjo.wiki.tests.test_functional import random_sentence

from .web_ui_helpers import (
    Browser,
    FunctionalTester,
    internal_error,
    set_config,
    setup_functional_environment,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def environment(basic_workflow, settings, tmp_path):
    """A new environment, as Trac's functional tests create it."""
    setup_functional_environment(settings, tmp_path)
    insert_default_reports()


class QueryTester(FunctionalTester):
    """The tester, with the helpers of Trac's ``FunctionalTester`` about
    the query and the reports."""

    def go_to_view_tickets(self, href="report"):
        """Surf to the View Tickets page. By default this will be the Reports
        page, but 'query' can be specified for the `href` argument to support
        non-default configurations."""
        self.go_to_front()
        self.tc.follow(r"\bView Tickets\b")
        self.tc.assert_url("/" + href.lstrip("/"), regexp=False)

    def go_to_query(self):
        """Surf to the custom query page."""
        self.go_to_front()
        self.tc.follow(r"\bView Tickets\b")
        self.tc.follow(r"\bNew Custom Query\b")
        self.tc.assert_url("/query", regexp=False)

    def go_to_report(self, id, args=None):
        """Surf to the specified report.

        Assumes the report exists. Report variables will be appended if
        specified.

        :param id: id of the report
        :param args: may optionally specify a dictionary of arguments to
                     be encoded as a query string
        """
        report_url = f"/report/{id}"
        if args:
            arglist = []
            for param, value in args.items():
                arglist.append(f"{param.upper()}={unicode_quote(value)}")
            report_url += "?" + "&".join(arglist)
        self.go_to_url(report_url)

    def create_report(self, title, query, description):
        """Create a new report with the given title, query, and description"""
        tc = self.tc
        self.go_to_front()
        tc.follow(r"\bView Tickets\b")
        tc.submit(formname="create_report")
        tc.find("New Report")
        tc.notfind(internal_error)
        form = tc.form("edit_report")
        form.set("title", title)
        form.set("description", description)
        form.set("query", query)
        form.submit()
        reportnum = tc.url.split("/")[-1]
        # TODO: verify the url is correct
        # TODO: verify the report number is correct
        # TODO: verify the report does not cause an internal error
        # TODO: verify the title appears on the report list
        return reportnum


@pytest.fixture
def tester():
    """The tester, with its browser logged in as ``admin``."""
    tester = QueryTester(Browser(Client(enforce_csrf_checks=True)))
    tester.login("admin")
    return tester


@pytest.fixture
def tc(tester):
    """The browser."""
    return tester.tc


@pytest.fixture
def authz_policy():
    """Enable a permission policy standing in for tracopt's ``AuthzPolicy``
    (``enable_authz_permpolicy``): its rules are set with the returned
    function, from the text of an authz file. As tracopt's, the policy
    takes the first section matching the resource (``realm:id@version``,
    with wildcards), then the first entry of that section for the user;
    no permission listed denies them all."""
    sections = []

    def set_rules(authz_content):
        sections.clear()
        for line in textwrap.dedent(authz_content).strip().splitlines():
            line = line.strip()
            if line.startswith("["):
                sections.append((line.strip("[]"), []))
            elif "=" in line:
                who, perms = (part.strip() for part in line.split("=", 1))
                sections[-1][1].append((who, to_list(perms)))

    def normalise_resource(resource):
        def to_descriptor(resource):
            id = resource.id
            return "{}:{}@{}".format(
                resource.realm or "*",
                id if id is not None else "*",
                resource.version or "*",
            )

        def flatten(resource):
            if not resource:
                return ["*:*@*"]
            descriptor = to_descriptor(resource)
            if not resource.realm and resource.id is None:
                return [descriptor]
            parent = resource.parent
            while parent and resource.realm == parent.realm:
                parent = parent.parent
            if parent:
                return [*flatten(parent), descriptor]
            return [descriptor]

        return "/".join(flatten(resource))

    class AuthzPolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if username and username != "anonymous":
                valid_users = ["*", "authenticated", "anonymous", username]
            else:
                valid_users = ["*", "anonymous"]
            resource_key = normalise_resource(resource)
            permissions = None
            for section, entries in sections:
                glob = section if "@" in section else section + "@*"
                if fnmatch.fnmatchcase(resource_key, glob):
                    for who, perms in entries:
                        if who in valid_users:
                            permissions = perms
                            break
                    if permissions is not None:
                        break
            if permissions is None:
                return None
            if permissions == []:
                return False
            ps = PermissionSystem()
            for permission in permissions:
                deny = permission.startswith("!")
                if action in ps.expand_actions([permission.lstrip("!")]):
                    return not deny
            return None

    registry.enable_component(AuthzPolicy)
    policies = config.get("trac", "permission_policies")
    set_config("trac", "permission_policies", "AuthzPolicy, " + policies)
    return set_rules


def test_ticket_query_or_clause(tester, tc):
    """Test ticket query with an or clauses"""
    count = 3
    for i in range(count):
        tester.create_ticket(
            summary=f"TestTicketQueryOrClause{i}", info={"keywords": str(i)}
        )
    tester.go_to_query()
    tc.submit("rm_filter_0_owner_0", "query", **{"0_owner": ""})
    tc.submit("add_0", "query", add_filter_0="summary")
    form = tc.form("query")
    form.set("0_summary", "TestTicketQueryOrClause1")
    form.set("add_clause_1", "keywords")
    form.submit("add_1")
    tc.submit("update", "query", **{"1_keywords": "2"})
    tc.notfind("TestTicketQueryOrClause0")
    for i in (1, 2):
        tc.find(f"TestTicketQueryOrClause{i}")


def test_regression_rev5994(tester, tc):
    """Test for regression of the column label fix in r5994"""
    set_config("ticket-custom", "custfield", "text")
    set_config("ticket-custom", "custfield.label", "Custom Field")
    tester.go_to_query()
    tc.find(
        '<label>( |\\n)*<input[^<]*value="custfield"'
        "[^<]*>( |\\n)*Custom Field( |\\n)*</label>",
        re.S,
    )


def test_regression_ticket7821group(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/7821 group."""
    default_query = (
        "status!=closed&order=status&group=status&max=42"
        "&desc=1&groupdesc=1&col=summary|status|cc"
        "&cc~=$USER"
    )
    set_config("query", "default_query", default_query)
    tester.create_ticket("RegressionTestTicket7821 group")
    tester.go_to_query()
    # $USER
    tc.find('<input type="text" name="0_cc"[ \n]+value="admin" size="[0-9]+"/>')
    # col
    tc.find('<input type="checkbox" name="col" checked="checked" value="summary"/>')
    tc.find('<input type="checkbox" name="col" value="owner"/>')
    tc.find('<input type="checkbox" name="col" checked="checked" value="status"/>')
    tc.find('<input type="checkbox" name="col" checked="checked" value="cc"/>')
    # group
    tc.find('<option selected="selected" value="status">Status</option>')
    # groupdesc
    tc.find(
        '<input type="checkbox" name="groupdesc" id="groupdesc" checked="checked"/>'
    )
    # max
    tc.find('<input type="text" name="max" id="max" size="[0-9]*?"[ \n]+value="42"/>')
    # col in results
    tc.find('<a title="Sort by Ticket [(]ascending[)]"[ \n]+href')
    tc.find('<a title="Sort by Summary [(]ascending[)]"[ \n]+href')
    tc.find('<a title="Sort by Status [(]ascending[)]"[ \n]+href')
    tc.find('<a title="Sort by Cc [(]ascending[)]"[ \n]+href')
    tc.notfind('<a title="Sort by Owner "')


def test_regression_ticket7821var(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/7821 var"""
    default_query = "?status=!closed&cc=~$USER&owner=$USER"
    set_config("query", "default_query", default_query)
    set_config("ticket", "restrict_owner", "no")
    tester.create_ticket("RegressionTestTicket7821 var")
    tester.go_to_query()
    # $USER in default_query
    tc.find('<input type="text" name="0_owner"[ \n]+value="admin" size="[0-9]+"/>')
    tc.find('<input type="text" name="0_cc"[ \n]+value="admin" size="[0-9]+"/>')
    # query:owner=$USER&or&cc~=$USER
    tc.go("/intertrac/query:owner=$USER&or&cc~=$USER")
    tc.assert_url("/query?owner=%24USER&or&cc=~%24USER&order=priority", regexp=False)
    tc.find('<input type="text" name="0_owner"[ \n]+value="admin" size="[0-9]+"/>')
    tc.find('<input type="text" name="1_cc"[ \n]+value="admin" size="[0-9]+"/>')


def test_new_report(tester):
    """Create a new report"""
    tester.create_report(
        "Closed tickets, modified in the past 7 days by owner.",
        """
          SELECT DISTINCT p.value AS __color__,
           id AS ticket,
           summary, component, milestone, t.type AS type,
           reporter, time AS created,
           changetime AS modified, description AS _description,
           priority,
           round(julianday('now') -
                 julianday(changetime, 'unixepoch')) as days,
           resolution,
           owner as __group__
          FROM ticket t
          LEFT JOIN enum p ON p.name = t.priority AND
                              p.type = 'priority'
          WHERE ((julianday('now') -
                  julianday(changetime, 'unixepoch')) < 7)
           AND status = 'closed'
          ORDER BY __group__, changetime, p.value
        """,
        "List of all tickets that are closed, and have been modified in"
        " the past 7 days, grouped by owner.\n\n(So they have probably"
        " been closed this week.)",
    )


def test_report_realm_decoration(tester, tc):
    """Realm/id decoration in report"""
    tester.create_report(
        "Realm/id decoration",
        textwrap.dedent(
            """\
            SELECT NULL AS _realm,
             NULL AS id,
             NULL AS _parent_realm,
             NULL AS _parent_id
            UNION ALL SELECT 'ticket', '42', NULL, NULL
            UNION ALL SELECT 'report', '42', NULL, NULL
            UNION ALL SELECT 'milestone', '42', NULL, NULL
            UNION ALL SELECT 'wiki', 'WikiStart', NULL, NULL
            UNION ALL SELECT 'changeset', '42/trunk', NULL, NULL
            UNION ALL SELECT 'changeset', '42/trunk', 'repository', 'repo'
            UNION ALL SELECT 'changeset', '43/tags', 'repository', ''
            UNION ALL SELECT 'attachment', 'file.ext', 'ticket', '42'
            UNION ALL SELECT 'attachment', 'file.ext', 'milestone', '42'
            UNION ALL SELECT 'attachment', 'file.ext', 'wiki', 'WikiStart'
            """
        ),
        "",
    )
    tc.find('<a title="View ticket"[ \n]+href="[^"]*?/ticket/42">#42</a>')
    tc.find('<a title="View report"[ \n]+href="[^"]*?/report/42">report:42</a>')
    tc.find('<a title="View milestone"[ \n]+href="[^"]*?/milestone/42">42</a>')
    tc.find('<a title="View wiki"[ \n]+href="[^"]*?/wiki/WikiStart">WikiStart</a>')
    tc.find(
        '<a title="View changeset"[ \n]+href="[^"]*?/changeset/42/trunk">'
        "Changeset 42/trunk</a>"
    )
    tc.find(
        '<a title="View changeset"[ \n]+href="[^"]*?/changeset/42/trunk/repo">'
        "Changeset 42/trunk in repo</a>"
    )
    tc.find(
        '<a title="View changeset"[ \n]+href="[^"]*?/changeset/43/tags">'
        "Changeset 43/tags</a>"
    )
    tc.find(
        '<a title="View attachment"[ \n]+'
        'href="[^"]*?/attachment/ticket/42/file[.]ext">'
        "file[.]ext [(]Ticket #42[)]</a>"
    )
    tc.find(
        '<a title="View attachment"[ \n]+'
        'href="[^"]*?/attachment/milestone/42/file[.]ext">'
        "file[.]ext [(]Milestone 42[)]</a>"
    )
    tc.find(
        '<a title="View attachment"[ \n]+'
        'href="[^"]*?/attachment/wiki/WikiStart/file[.]ext">'
        "file[.]ext [(]WikiStart[)]</a>"
    )


def test_report_dynamic_variables(tester, tc):
    """Generate a report with dynamic variables in title, summary
    and SQL"""
    summary = random_sentence(3)
    fields = {"component": "component1"}
    ticket_id = tester.create_ticket(summary, fields)
    fields2 = {"component": "component2"}
    ticket_id2 = tester.create_ticket(summary, fields2)
    reportnum = tester.create_report(
        "$USER's tickets for component $COMPONENT",
        """-- COMPONENT = component2
          SELECT DISTINCT
           t.id AS ticket, summary, component, version, milestone,
           t.type AS type, priority, t.time AS created,
           t.changetime AS _changetime, summary AS _description,
           reporter AS _reporter
          FROM ticket t
          LEFT JOIN enum p ON p.name = t.priority AND p.type = 'priority'
          LEFT JOIN ticket_change tc ON tc.ticket = t.id AND tc.author = $USER
           AND tc.field = 'comment'
          WHERE t.status <> 'closed'
           AND component = $COMPONENT
           AND (owner = $USER OR reporter = $USER OR author = $USER)
        """,
        "Tickets assigned to $USER for component $COMPONENT",
    )
    tester.go_to_report(reportnum, fields)
    tc.find("admin&#x27;s tickets for component component1")
    tc.find("Tickets assigned to admin for component component1")
    tc.find(f'<a title="View ticket"[ \n]+href="/ticket/{ticket_id}">{summary}</a>')
    # Testing default parameter
    tester.go_to_report(reportnum)
    tc.find("admin&#x27;s tickets for component component2")
    tc.find("Tickets assigned to admin for component component2")
    tc.find(f'<a title="View ticket"[ \n]+href="/ticket/{ticket_id2}">{summary}</a>')


def test_report_sorting(tester, tc):
    """Test sorting of report."""
    tid = (tester.create_ticket(), tester.create_ticket())
    sort_href_desc = r'href="/report/1\?sort=ticket"'
    sort_href_asc = r'href="/report/1\?asc=1&amp;sort=ticket"'
    sort_text = r"(?<!New )\bTicket\b"

    def find_table_entries(tid):
        tc.find(
            f'<a [^>]+ href="/ticket/{tid[0]:d}">'
            "(?:(?!</tbody>).)+"
            f'<a [^>]+ href="/ticket/{tid[1]:d}">',
            re.S,
        )

    tester.go_to_report(1)
    tc.find(sort_href_asc)
    find_table_entries(tid)
    tc.follow(sort_text)  # Sort ascending
    tc.find(sort_href_desc)
    find_table_entries(tid)
    tc.follow(sort_text)  # Sort descending
    tc.find(sort_href_asc)
    find_table_entries(tuple(reversed(tid)))
    # Sort order preserved when submitting preferences form.
    sort_href_desc = r'href="/report/1\?sort=summary"'
    sort_href_asc = r'href="/report/1\?asc=1&amp;sort=summary"'
    tc.find(sort_href_asc)
    tc.follow(r"\bSummary\b")
    tc.find(sort_href_desc)
    tc.submit(formname="trac-report-prefs")
    tc.find(sort_href_desc)
    tc.follow(r"\bSummary\b")
    tc.find(sort_href_asc)
    tc.submit(formname="trac-report-prefs")
    tc.find(sort_href_asc)


def test_regression_ticket5930(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/5930
    TypeError: from_string() takes exactly 3 non-keyword arguments (4
    given)
    Caused by a saved query
    """
    tester.create_report("Saved Query", "query:version=1.0", "")
    tc.notfind(internal_error)
    tc.submit(formname="trac-report-edit")
    tc.find("Modify Query:")
    tc.find("Save query")
    # TODO: Add a testcase for the following:
    # Can you also throw in addition of a 1.0 ticket and a 2.0 ticket
    # as part of the demo env, then see that only the correct one shows
    # up in the report?


def test_regression_ticket11176(tester, tc, authz_policy):
    """Test for regression of https://trac.edgewall.org/ticket/11176
    Fine-grained permission checks should be enforced on the Report list
    page, the report pages and query pages."""
    authz_policy(
        """
        [ticket:*]
        anonymous = TICKET_VIEW
        [report:-1]
        anonymous = REPORT_VIEW
        [report:1]
        anonymous = REPORT_VIEW
        [report:2]
        anonymous = REPORT_VIEW
        [report:*]
        anonymous =
        """
    )
    tester.go_to_front()
    tester.logout()
    tester.go_to_view_tickets()
    try:
        # Check that permissions are enforced on the report list page
        tc.find(r'<a title="View report" href="/report/1">[ \n]*<em>\{1\}</em>')
        tc.find(r'<a title="View report" href="/report/2">[ \n]*<em>\{2\}</em>')
        for report_num in range(3, 9):
            tc.notfind(
                r'<a title="View report" '
                rf'href="/report/{report_num}">[ \n]*'
                rf"<em>\{{{report_num}\}}</em>"
            )
        # Check that permissions are enforced on the report pages
        tc.go("/report/1")
        tc.find(
            r"<h1>\{1\} Active Tickets[ \n]*"
            r'(<span class="numrows">\(\d+ matches\)</span>)?'
            r"[ \n]*</h1>"
        )
        tc.go("/report/2")
        tc.find(
            r"<h1>\{2\} Active Tickets by Version[ \n]*"
            r'(<span class="numrows">\(\d+ matches\)</span>)?'
            r"[ \n]*</h1>"
        )
        for report_num in range(3, 9):
            tc.go(f"/report/{report_num}")
            tc.find(r"<h1>Error: Forbidden</h1>")
        # Check that permissions are enforced on the query pages
        tc.go("/query?report=1")
        tc.find(r'<h1>Active Tickets <span class="numrows">\(\d+ matches\)</span></h1>')
        tc.go("/query?report=2")
        tc.find(
            r"<h1>Active Tickets by Version "
            r'<span class="numrows">\(\d+ matches\)</span></h1>'
        )
        for report_num in range(3, 9):
            tc.go(f"/query?report={report_num}")
            tc.find(r"<h1>Error: Forbidden</h1>")
    finally:
        tester.login("admin")


def test_regression_ticket11590(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/11590"""
    report_id = tester.create_report("#11590", "SELECT 1", "[. this report]")
    tester.go_to_view_tickets()
    tc.notfind(internal_error)
    tc.find(f'<a class="report" href="[^>"]*?/report/{report_id}">this report</a>')


def test_regression_ticket12919(tester, tc):
    """Test for regression https://trac.edgewall.org/ticket/12919"""
    tester.create_report("#12919.", "SELECT 'blah' as keywords", "")
    tc.find(r'<td class="fullrow keywords" colspan="100">blah\s*<hr />')


# -- beyond Trac's scenarios


def test_batch_modify(tester, tc):
    """Change two tickets of a query together, with the batch modification
    form under the results (no counterpart in Trac's scenarios)."""
    ids = [tester.create_ticket(f"TestBatchModify{i}") for i in range(3)]
    tc.go("/query?summary=~TestBatchModify&order=id")
    query_url = tc.url
    tc.find(r"\(3 matches\)")
    form = tc.form("batchmod_form")
    # The tickets are selected with checkboxes added by a script, which
    # fills in this field.
    form.set("selected_tickets", f"{ids[0]},{ids[2]}")
    form.set("batchmod_value_comment", "Changed in batch.")
    form.set("action", "leave")
    form.submit("batchmod_submit")
    tc.assert_url(query_url, regexp=False)
    for tid in (ids[0], ids[2]):
        changes = Ticket.fetch(tid).get_changelog()
        assert [c[4] for c in changes if c[2] == "comment"] == ["Changed in batch."]
    assert Ticket.fetch(ids[1]).get_changelog() == []


def test_batch_modify_form_needs_permission(tester, tc):
    """The batch modification form is shown to who may use it only."""
    tester.create_ticket("A ticket")
    tc.go("/query?status=!closed&order=id")
    tc.find('<form id="batchmod_form"')
    tester.logout()
    tc.go("/query?status=!closed&order=id")
    tc.find("A ticket")
    tc.notfind('<form id="batchmod_form"')
    tester.login("admin")


def test_last_query_navigation(tester, tc):
    """The ticket pages navigate in the results of the last report as in
    those of the last query (``query_tickets``), and the report list offers
    to come back to it."""
    ids = [tester.create_ticket(f"Navigation{i}") for i in range(2)]
    tester.go_to_report(1)
    tc.follow("Navigation0")
    tc.find(f'title="Ticket #{ids[1]}">Next Ticket')
    tc.follow("Back to Query")
    tc.assert_url("/report/1", regexp=False)
    tester.go_to_view_tickets()
    tc.find("Return to Last Query")
    tc.form_of("action").submit()  # the "Clear" button
    tc.assert_url("/report", regexp=False)
    tc.notfind("Return to Last Query")


def test_exports(tester, tc):
    """The query and the reports are exported as CSV, tab-delimited text
    and RSS, and the SQL of a report can be downloaded."""
    tester.create_ticket("Exported, with a comma")
    tc.go("/query?status=!closed&order=id")
    status, content = tc.download_link(r"Comma-delimited Text")
    assert status == 200
    assert content.startswith(b"\xef\xbb\xbfid,Summary,")
    assert b'"Exported, with a comma"' in content
    status, content = tc.download_link(r"Tab-delimited Text")
    assert status == 200
    assert b"\tExported, with a comma\t" in content
    status, content = tc.download_link(r"RSS Feed")
    assert status == 200
    assert b"<title>#1: Exported, with a comma</title>" in content

    tester.go_to_report(1)
    status, content = tc.download_link(r"Comma-delimited Text")
    assert status == 200
    assert content.startswith(b"\xef\xbb\xbfticket,summary,")
    status, content = tc.download_link(r"RSS Feed")
    assert status == 200
    assert b"<title>#1: Exported, with a comma</title>" in content
    status, content = tc.download_link(r"SQL Query")
    assert status == 200
    assert content.startswith(b"-- ## 1: Active Tickets ## --\n\n")
    assert b"SELECT p.value AS __color__," in content

    tester.go_to_view_tickets()
    status, content = tc.download_link(r"RSS Feed")
    assert status == 200
    assert b"<title>{1}: Active Tickets</title>" in content
