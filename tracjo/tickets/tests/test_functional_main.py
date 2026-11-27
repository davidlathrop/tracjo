"""The scenarios of ``trac/ticket/tests/functional/main.py`` that are about
the ticket pages, played with Django's test client through the browser of
`tracjo.web.testing` (real CSRF checks, forms filled in and sent as a
browser does).

The environment is that of Trac's functional tests: see
`setup_functional_environment`. Each scenario starts from a new one, where
Trac's scenarios share an environment and sometimes depend on the
scenarios played before: such scenarios set up what they need.

Not here, as they are about other pages: the reports (``TestNewReport``,
``TestReportRealmDecoration``, ``TestReportDynamicVariables``,
``TestReportSorting``, ``RegressionTestTicket5930``, ``11176``, ``11590``,
``12919``) and the query (``TestTicketQueryOrClause``,
``RegressionTestRev5994``, ``7821group``, ``7821var``) are in
`test_functional_query`; the roadmap, the milestones and the ticket admin
panels (``TestMilestone*``, ``RegressionTestTicket5602``, ``6912a``,
``6912b``, ``8247``, ``8861``, ``10010``, ``11028``) in
`test_functional_milestone` and `test_functional_admin`.

Deviations from Trac's scenarios:

- ``TestTicketManipulator`` enables a component defined by the test where
  Trac writes a plugin file and restarts the server.
- ``RegressionTestTicket5497prep``, which creates the component that
  ``RegressionTestTicket5497a`` to ``d`` use, through the admin panel of
  the components, is played as a scenario of its own; the scenarios ``a`` to
  ``d`` create the component with the model (`regression5497_component`).
- ``tc.toggle_foldable``, ``tc.click`` and ``tc.move_to`` act on scripts
  only, and are left out.
- Django writes ``'`` as ``&#x27;`` in HTML, where Trac writes ``&#39;``.
"""

import re

import pytest

from tracjo.core.components import Component, registry
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.api import ITicketManipulator
from tracjo.tickets.models import Component as TicketComponent
from tracjo.tickets.models import Ticket
from tracjo.utils.html import tag
from tracjo.utils.translation import tag_
from tracjo.web.testing import (
    Browser,
    random_sentence,
    random_unique_camel,
    random_word,
)

from .roadmap_helpers import create_component
from .web_ui_helpers import (
    FunctionalTester,
    internal_error,
    regex_owned_by,
    set_config,
    setup_functional_environment,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def environment(basic_workflow, settings, tmp_path):
    """A new environment, as Trac's functional tests create it."""
    setup_functional_environment(settings, tmp_path)


@pytest.fixture
def tester():
    """The tester, with its browser logged in as ``admin``."""
    tester = FunctionalTester(Browser())
    tester.login("admin")
    return tester


@pytest.fixture
def tc(tester):
    """The browser."""
    return tester.tc


def find_field_deleted(tc, name, find=True):
    markup = f'<td>[ \n]+<span class="trac-field-deleted">{name}</span>[ \n]+</td>'
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


def find_field_change(tc, old_name, new_name, find=True):
    markup = (
        f'<span class="trac-field-old">{old_name}</span>'
        "[ \n]+→[ \n]+"
        f'<span class="trac-field-new">{new_name}</span>'
    )
    if find:
        tc.find(markup)
    else:
        tc.notfind(markup)


def test_tickets(tester):
    """Create a ticket and comment on it."""
    # TODO: this should be split into multiple tests
    id = tester.create_ticket()
    tester.add_comment(id)


def test_ticket_max_summary_size(tester, tc):
    """Test `[ticket] max_summary_size` option.
    https://trac.edgewall.org/ticket/11472"""
    short_summary = "abcdefghijklmnopqrstuvwxyz"
    long_summary = short_summary + "."
    max_summary_size = len(short_summary)
    warning_message = (
        "The ticket field <strong>summary</strong> is "
        f"invalid: Must be less than or equal to {max_summary_size} "
        "characters"
    )
    set_config("ticket", "max_summary_size", str(max_summary_size))
    tester.create_ticket(short_summary)
    tc.find(short_summary)
    tc.notfind(warning_message)
    tester.go_to_front()
    tc.follow(r"\bNew Ticket\b")
    tc.notfind(internal_error)
    tc.assert_url("/newticket", regexp=False)
    tc.submit("submit", "propertyform", field_summary=long_summary)
    tc.assert_url("/newticket#ticket", regexp=False)
    tc.find(warning_message)


def test_ticket_add_attachment(tester, tc):
    """Add attachment to a ticket. Test that the attachment button
    reads 'Attach file' when no files have been attached, and 'Attach
    another file' when there are existing attachments.
    Feature added in https://trac.edgewall.org/ticket/10281"""
    id = tester.create_ticket()
    tc.find("Attach file")
    filename = tester.attach_file_to_ticket(id)

    tester.go_to_ticket(id)
    tc.find("Attach another file")
    tc.find(r'Attachments[ \n]+<span class="trac-count">\(1\)</span>')
    tc.find(re.escape(filename))
    tc.find(
        r'Download all attachments as:\s+<a rel="nofollow" '
        rf'href="/zip-attachment/ticket/{id}/">.zip</a>'
    )


def test_ticket_preview(tester, tc):
    """Preview ticket creation"""
    tester.go_to_front()
    tc.follow("New Ticket")
    summary = random_sentence(5)
    desc = random_sentence(5)
    tc.submit(
        "preview",
        "propertyform",
        **{"field-summary": summary, "field-description": desc},
    )
    tc.assert_url("/newticket#ticket", regexp=False)
    tc.find("ticket not yet created")
    tc.find(summary)
    tc.find(desc)


def test_ticket_no_summary(tester, tc):
    """Creating a ticket without summary should fail"""
    tester.go_to_front()
    tc.follow("New Ticket")
    desc = random_sentence(5)
    tc.submit("submit", "propertyform", **{"field-description": desc})
    tc.find(desc)
    tc.find("Tickets must contain a summary.")
    tc.find("Create New Ticket")
    tc.find("ticket not yet created")


@pytest.fixture
def ticket_manipulator():
    """The plugin of ``TestTicketManipulator``."""

    class TicketManipulator(Component, ITicketManipulator):
        def prepare_ticket(self, req, ticket, fields, actions):
            pass

        def validate_ticket(self, req, ticket):
            field = "reporter"
            yield (
                None,
                tag_(
                    "A ticket with the summary %(summary)s already exists.",
                    summary=tag.em("Testing ticket manipulator"),
                ),
            )
            yield (
                field,
                tag_(
                    "The ticket %(field)s is %(status)s.",
                    field=tag.strong(field),
                    status=tag.em("invalid"),
                ),
            )

    registry.enable_component(TicketManipulator)


def test_ticket_manipulator(tester, tc, ticket_manipulator):
    tester.go_to_front()
    tc.follow("New Ticket")
    tc.submit(
        "submit",
        "propertyform",
        **{"field-description": "Testing ticket manipulator"},
    )
    tc.assert_url("/newticket#ticket", regexp=False)
    tc.find(
        "The ticket field <strong>summary</strong> is invalid: "
        "Tickets must contain a summary."
    )
    tc.find(
        "The ticket field <strong>reporter</strong> is invalid: "
        "The ticket <strong>reporter</strong> is "
        "<em>invalid</em>."
    )


def test_ticket_alt_formats(tester, tc):
    """Download ticket in alternative formats"""
    summary = random_sentence(5)
    summary_bytes = summary.encode("utf-8")
    tester.create_ticket(summary)
    for fmt in ("Comma-delimited Text", "Tab-delimited Text", "RSS Feed"):
        code, content = tc.download_link(fmt)
        assert code == 200
        assert content.find(summary_bytes) >= 0, f"Summary missing from {fmt} format"


def test_ticket_csv_format(tester, tc):
    """Download ticket in CSV format"""
    tester.create_ticket()
    _code, csv = tc.download_link("Comma-delimited Text")
    assert csv.startswith(b"\xef\xbb\xbfid,summary,"), (  # BOM
        f"Bad CSV format: {csv!r}"
    )


def test_ticket_tab_format(tester, tc):
    """Download ticket in Tab-delimited format"""
    tester.create_ticket()
    _code, tab = tc.download_link("Tab-delimited Text")
    assert tab.startswith(b"\xef\xbb\xbfid\tsummary\t"), (  # BOM
        f"Bad tab delimited format: {tab!r}"
    )


def test_ticket_rss_format(tester, tc):
    """Download ticket in RSS format"""
    summary = random_sentence(5)
    tester.create_ticket(summary)
    # Make a number of changes to exercise all of the RSS feed code
    form = tc.form("propertyform")
    form.set("comment", random_sentence(3))
    form.set("field-type", "task")
    form.set("field-description", summary + "\n\n" + random_sentence(8))
    form.set("field-keywords", "key")
    form.submit("submit")
    tc.submit("submit", "propertyform", **{"field-keywords": ""})

    tc.find("RSS Feed")
    _code, rss = tc.download_link("RSS Feed")
    assert rss.startswith(b'<?xml version="1.0"?>'), "RSS Feed not valid feed"


def test_ticket_search(tester, tc):
    """Test ticket search"""
    summary = random_sentence(4)
    tester.create_ticket(summary)
    tester.go_to_front()
    tc.follow("Search")
    tc.submit(formname="fullsearch", ticket=True, q=summary)
    tc.find('class="searchable">.*' + re.escape(summary))
    tc.notfind("No matches found")


def test_non_ticket_search(tester, tc):
    """Test non-ticket search"""
    # Create a summary containing only unique words
    summary = " ".join(random_word() + "_TestNonTicketSearch" for i in range(5))
    tester.create_ticket(summary)
    tester.go_to_front()
    tc.follow("Search")
    tc.submit(formname="fullsearch", ticket=False, q=summary)
    tc.notfind('class="searchable">' + summary)
    tc.find("No matches found")


def test_ticket_history(tester, tc):
    """Test ticket history"""
    summary = random_sentence(5)
    ticketid = tester.create_ticket(summary)
    comment = tester.add_comment(ticketid, "The original comment")
    tester.go_to_ticket(ticketid)
    tc.find(r"<a [^>]+>\bModify\b</a>")
    tc.find(r"\bAttach file\b")
    tc.find(r"\bAdd Comment\b")
    tc.find(r"\bModify Ticket\b")
    tc.find(r"\bPreview\b")
    tc.find(r"\bSubmit changes\b")
    url = tc.url

    tc.go(url + "?version=0")
    tc.find("at +<[^>]*>*Initial Version")
    tc.find(summary)
    tc.notfind(comment)
    tc.notfind(r"<a [^>]+>\bModify\b</a>")
    tc.notfind(r"\bAttach file\b")
    tc.notfind(r"\bAdd Comment\b")
    tc.notfind(r"\bModify Ticket\b")
    tc.notfind(r"\bPreview\b")
    tc.notfind(r"\bSubmit changes\b")

    tc.go(url + "?version=1")
    tc.find("at[ \n]+<[^>]*>*Version 1")
    tc.find(summary)
    tc.find(comment)
    tc.notfind(r"<a [^>]+>\bModify\b</a>")
    tc.notfind(r"\bAttach file\b")
    tc.notfind(r"\bAdd Comment\b")
    tc.notfind(r"\bModify Ticket\b")
    tc.notfind(r"\bPreview\b")
    tc.notfind(r"\bSubmit changes\b")

    tc.go(url + "?cnum_edit=1")
    revised_comment = "The edited comment."
    tc.submit("edit_comment", "trac-comment-editor", edited_comment=revised_comment)

    # View comment versions.
    tester.go_to_ticket(ticketid)
    tc.follow(r"\bprevious\b")
    tc.assert_url(url + "?cnum_hist=1&cversion=0#comment:1", regexp=False)
    tc.find(rf"[^\"]{comment}[^\"]")
    tc.notfind(rf"[^\"]{revised_comment}[^\"]")
    tc.follow(r"\bnext\b")
    tc.notfind(rf"[^\"]{comment}[^\"]")
    tc.find(rf"[^\"]{revised_comment}[^\"]")
    tc.assert_url(url + "?cnum_hist=1&cversion=1#comment:1", regexp=False)

    # View comment diff.
    tc.follow(rf"^/ticket/{ticketid}\?action=comment-diff&cnum=1&version=1$")
    tc.notfind(r"\bComment:\b")
    tc.find(r"\bChanges between\b")
    tc.assert_url(url + "?action=comment-diff&cnum=1&version=1", regexp=False)

    # View ticket comment history.
    tc.follow(r"\bTicket Comment History\b")
    tc.notfind(r'<th class="comment">Comment</th>')
    tc.find(
        r"\bChange History for "
        r'<a href="/ticket/\d+#comment:1">Ticket #\d+, comment 1</a>'
    )


def test_ticket_history_diff(tester, tc):
    """Test ticket history (diff)"""
    tester.create_ticket()
    tc.submit("submit", "propertyform", field_description=random_sentence(6))
    tc.find("Description:</th>[ \n]+<td>[ \n]+modified \\(<[^>]*>diff", re.S)
    tc.follow("diff")
    tc.find(
        "Changes\\s*between\\s*<[^>]*>Initial Version<[^>]*>\\s*and"
        "\\s*<[^>]*>Version 1<[^>]*>\\s*of\\s*<[^>]*>Ticket #",
        re.S,
    )


def test_ticket_history_invalid_comment_version(tester, tc):
    """Viewing an invalid comment version does not raise a KeyError
    or AttributeError. Regression test for
    https://trac.edgewall.org/ticket/12060 and
    https://trac.edgewall.org/ticket/12277.
    """
    tkt = tester.create_ticket()
    tester.add_comment(tkt, "the comment")
    tc.submit(formname="edit-comment-1")
    tc.submit(
        "edit_comment", "trac-comment-editor", edited_comment="the revised comment"
    )

    for cversion in ("1", "2", "A"):
        tc.go(f"/ticket/{tkt}?cversion={cversion}&cnum_hist=1")
        tc.notfind(internal_error)
        tc.find("the revised comment")
        tc.find("Last edited")
    for cversion in ("0", "-1"):
        tc.go(f"/ticket/{tkt}?cversion={cversion}&cnum_hist=1")
        tc.notfind(internal_error)
        tc.find("the comment")
        tc.find("Version 0")


def test_ticket_query_links(tester, tc):
    """Test ticket query links"""
    count = 3
    ticket_ids = [
        tester.create_ticket(f"TestTicketQueryLinks{i}") for i in range(count)
    ]
    tc.go("/query")
    # We don't have the luxury of javascript, so this is a multi-step
    # process
    tc.submit("add_0", "query", add_filter_0="summary")
    tc.submit("rm_filter_0_owner_0", "query", **{"0_owner": "nothing"})
    tc.submit("update", "query", **{"0_summary": "TestTicketQueryLinks"})
    query_url = tc.url
    tc.find(rf"\({count:d} matches\)")
    for i in range(count):
        tc.find(f"TestTicketQueryLinks{i}")

    tc.follow("TestTicketQueryLinks0")
    tc.find('class="missing">&larr; Previous Ticket')
    tc.find(f'title="Ticket #{ticket_ids[1]}">Next Ticket')
    tc.follow("Back to Query")
    tc.assert_url(query_url, regexp=False)

    tc.follow("TestTicketQueryLinks1")
    tc.find(f'title="Ticket #{ticket_ids[0]}">Previous Ticket')
    tc.find(f'title="Ticket #{ticket_ids[2]}">Next Ticket')
    tc.follow("Next Ticket")

    tc.find(f'title="Ticket #{ticket_ids[1]}">Previous Ticket')
    tc.find('class="missing">Next Ticket &rarr;')


def test_ticket_query_links_query_module_disabled(tester, tc):
    """Ticket query links should not be present when the QueryModule
    is disabled."""

    def enable_query_module(enable):
        tc.go("/admin/general/plugin")
        sign = "+" if enable else "-"
        tc.submit(
            formname="edit-plugin-tracjo",
            enable=f"{sign}tracjo.tickets.query.QueryModule",
        )
        tc.find(
            "The following component has been {}:"
            r".*QueryModule.*\(tracjo\.tickets\.query\.\*\)".format(
                "enabled" if enable else "disabled"
            )
        )

    props = {
        "cc": "user1, user2",
        "component": "component1",
        "keywords": "kw1, kw2",
        "milestone": "milestone1",
        "owner": "user",
        "priority": "major",
        "reporter": "admin",
        "version": "2.0",
    }
    tid = tester.create_ticket(info=props)
    milestone_cell = (
        r'<td headers="h_milestone">\s*'
        r'<a class="milestone" href="/milestone/{milestone}" '
        r'title=".*">\s*{milestone}\s*</a>\s*</td>'
    ).format(milestone=props["milestone"])
    try:
        for field, value in props.items():
            if field != "milestone":
                links = r", ".join(
                    rf'<a[^>]+href="/query.*>{v.strip()}</a>' for v in value.split(",")
                )
                tc.find(
                    rf'<td( class="searchable")? headers="h_{field}">\s*{links}\s*</td>'
                )
            else:
                tc.find(milestone_cell)
        enable_query_module(False)
        tester.go_to_ticket(tid)
        for field, value in props.items():
            if field != "milestone":
                tc.find(
                    rf'<td( class="searchable")? headers="h_{field}">\s*{value}\s*</td>'
                )
            else:
                tc.find(milestone_cell)
    finally:
        enable_query_module(True)


def _set_custom_field(type, format):
    set_config("ticket-custom", "newfield", type)
    set_config("ticket-custom", "newfield.label", "Another Custom Field")
    set_config("ticket-custom", "newfield.format", format)


def test_ticket_custom_field_text_no_format(tester, tc):
    """Test custom text field with no format explicitly specified.
    Its contents should be rendered as plain text.
    """
    _set_custom_field("text", "")

    val = f"{random_unique_camel()} {random_word()}"
    tester.create_ticket(info={"newfield": val})
    tc.find(rf'<td headers="h_newfield">\s*{val}\s*</td>')


def test_ticket_custom_field_text_area_no_format(tester, tc):
    """Test custom textarea field with no format explicitly specified,
    its contents should be rendered as plain text.
    """
    _set_custom_field("textarea", "")

    val = f"{random_unique_camel()} {random_word()}"
    tester.create_ticket(info={"newfield": val})
    tc.find(rf'<td colspan="3" headers="h_newfield">\s*{val}\s*</td>')


def test_ticket_custom_field_text_wiki_format(tester, tc):
    """Test custom text field with `wiki` format.
    Its contents should through the wiki engine, wiki-links and all.
    Feature added in https://trac.edgewall.org/ticket/1791
    """
    _set_custom_field("text", "wiki")

    word1 = random_unique_camel()
    word2 = random_word()
    val = f"{word1} {word2}"
    tester.create_ticket(info={"newfield": val})
    wiki = rf"<a [^>]*>{word1}\??</a> {word2}"
    tc.find(rf'<td headers="h_newfield">\s*{wiki}\s*</td>')


def test_ticket_custom_field_text_area_wiki_format(tester, tc):
    """Test custom textarea field with no format explicitly specified,
    its contents should be rendered as plain text.
    """
    _set_custom_field("textarea", "wiki")

    word1 = random_unique_camel()
    word2 = random_word()
    val = f"{word1} {word2}"
    tester.create_ticket(info={"newfield": val})
    wiki = rf"<p>\s*<a [^>]*>{word1}\??</a> {word2}<br />\s*</p>"
    tc.find(rf'<td colspan="3" headers="h_newfield">\s*{wiki}\s*</td>')


def test_ticket_custom_field_text_reference_format(tester, tc):
    """Test custom text field with `reference` format.
    Its contents are treated as a single value
    and are rendered as an auto-query link.
    Feature added in https://trac.edgewall.org/ticket/10643
    """
    _set_custom_field("text", "reference")

    word1 = random_unique_camel()
    word2 = random_word()
    val = f"{word1} {word2}"
    tester.create_ticket(info={"newfield": val})
    query = rf"newfield={word1}\+{word2}&amp;status=!closed"
    querylink = rf'<a href="/query\?{query}">{val}</a>'
    tc.find(rf'<td headers="h_newfield">\s*{querylink}\s*</td>')


def test_ticket_custom_field_text_list_format(tester, tc):
    """Test custom text field with `list` format.
    Its contents are treated as a space-separated list of values
    and are rendered as separate auto-query links per word.
    Feature added in https://trac.edgewall.org/ticket/10643
    """
    _set_custom_field("text", "list")

    word1 = random_unique_camel()
    word2 = random_word()
    val = f"{word1} {word2}"
    tester.create_ticket(info={"newfield": val})
    query1 = f"newfield=~{word1}&amp;status=!closed"
    query2 = f"newfield=~{word2}&amp;status=!closed"
    querylink1 = rf'<a href="/query\?{query1}">{word1}</a>'
    querylink2 = rf'<a href="/query\?{query2}">{word2}</a>'
    querylinks = f"{querylink1} {querylink2}"
    tc.find(rf'<td headers="h_newfield">\s*{querylinks}\s*</td>')


def test_regression_ticket10828(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/10828
    Rendered property changes should be described as lists of added and
    removed items, even in the presence of comma and semicolon separators.
    """
    set_config("ticket-custom", "newfield", "text")
    set_config("ticket-custom", "newfield.label", "A Custom Field")
    set_config("ticket-custom", "newfield.format", "list")

    tester.create_ticket()

    word1 = random_unique_camel()
    word2 = random_word()
    val = f"{word1} {word2}"
    tc.submit("submit", "propertyform", **{"field-newfield": val})
    tc.find(f"{word1} {word2} added")

    word3 = random_unique_camel()
    word4 = random_unique_camel()
    val = f"{word2},  {word3}; {word4}"
    tc.submit("submit", "propertyform", **{"field-newfield": val})
    tc.find(f"{word3} {word4} added; {word1} removed")

    tc.submit("submit", "propertyform", **{"field-newfield": ""})
    tc.find(f"{word2} {word3} {word4} removed")

    val = f"{word1} {word2},{word3}"
    tc.submit("submit", "propertyform", **{"field-newfield": val})
    tc.find(f"{word1} {word2} {word3} added")
    query1 = f"newfield=~{word1}&amp;status=!closed"
    query2 = f"newfield=~{word2}&amp;status=!closed"
    query3 = f"newfield=~{word3}&amp;status=!closed"
    querylink1 = rf'<a href="/query\?{query1}">{word1}</a>'
    querylink2 = rf'<a href="/query\?{query2}">{word2}</a>'
    querylink3 = rf'<a href="/query\?{query3}">{word3}</a>'
    querylinks = f"{querylink1} {querylink2}, {querylink3}"
    tc.find(rf'<td headers="h_newfield">\s*{querylinks}\s*</td>')


def test_ticket_timeline(tester, tc):
    """Test ticket details on timeline"""
    set_config("timeline", "ticket_show_details", "yes")
    summary = random_sentence(5)
    ticketid = tester.create_ticket(summary)
    tester.add_comment(ticketid)

    tester.go_to_timeline()
    tc.submit(formname="prefs", ticket=True)
    tc.find(f"Ticket.*#{ticketid}.*created")
    tc.submit(formname="prefs", ticket_details=True)
    htmltags = "(<[^>]*>)*"
    tc.find(
        "Ticket "
        + htmltags
        + "#"
        + str(ticketid)
        + htmltags
        + " \\("
        + summary.split()[0]
        + " [^\\)]+\\) updated\\s+by\\s+"
        + htmltags
        + "admin",
        re.S,
    )


def test_regression_ticket4447(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/4447"""
    ticketid = tester.create_ticket("Hello World")
    set_config("ticket-custom", "newfield", "text")
    set_config("ticket-custom", "newfield.label", "Another Custom Field")

    tester.add_comment(ticketid)
    tc.notfind(
        '<strong class="trac-field-newfield">Another Custom Field'
        "</strong>[ \n]+<em></em>[ \n]+deleted"
    )
    tc.notfind(
        '<strong class="trac-field-newfield">Another Custom Field'
        "</strong>[ \n]*set to <em>"
    )


def _log_in_users(tester, users):
    """Make the users known by logging them in once, then log ``admin``
    in again."""
    tester.go_to_front()
    tester.logout()
    for user in users:
        tester.login(user)
        tester.go_to_front()
        tester.logout()
    tester.login("admin")


def test_regression_ticket4630a(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/4630 a"""
    set_config("ticket", "restrict_owner", "yes")
    # Make sure 'user' has logged in.
    _log_in_users(tester, ["user", "joe"])
    tester.create_ticket()
    tc.find("reassign_reassign_owner")
    tc.submit(
        "submit",
        "propertyform",
        action="reassign",
        action_reassign_reassign_owner="user",
    )
    tc.find(regex_owned_by("user"))  # not checked by Trac's scenario


def test_regression_ticket4630b(tester):
    """Test for regression of https://trac.edgewall.org/ticket/4630 b"""
    # NOTE: this must be run after RegressionTestTicket4630 (user must
    # have logged in)
    _log_in_users(tester, ["user", "joe"])
    perm = PermissionSystem()
    users = perm.get_users_with_permission("TRAC_ADMIN")
    assert users == ["admin"]
    users = perm.get_users_with_permission("TICKET_MODIFY")
    assert sorted(users) == ["admin", "joe", "user"]


def test_regression_ticket5022(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/5022"""
    summary = "RegressionTestTicket5022"
    ticket_id = tester.create_ticket(summary)
    tc.go(f"/newticket?id={ticket_id}")
    tc.notfind(summary)


TEST_USERS = ["alice", "bob", "jane", "john", "charlie", "alan", "zorro"]


def _setup_regression_ticket5394(tester):
    # set restrict_owner config
    set_config("ticket", "restrict_owner", "yes")
    _log_in_users(tester, TEST_USERS)


def test_regression_ticket5394a(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/5394 a
    Order user list alphabetically in (re)assign action
    """
    _setup_regression_ticket5394(tester)

    tester.create_ticket("regression test 5394a")

    options = 'name="action_reassign_reassign_owner">' + "".join(
        f"<option[^>]*>{user}</option>"
        for user in sorted([*TEST_USERS, "admin", "joe", "user"])
    )
    tc.find(options, re.S)


def test_regression_ticket5394b(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/5394 b
    Order user list alphabetically on new ticket page
    """
    # Must run after RegressionTestTicket5394a
    _setup_regression_ticket5394(tester)
    tester.go_to_front()
    tc.follow("New Ticket")
    tc.find("Create New Ticket")

    options = ".*".join(sorted([*TEST_USERS, "admin", "user"]))
    tc.find(options, re.S)


def test_regression_ticket5497prep(tc):
    """Test for regression of https://trac.edgewall.org/ticket/5497 prep
    When the component is changed, the owner should update to the
    default owner of the component.
    If component is changed and the owner is changed (reassigned action
    for open tickets in the basic workflow), the owner should be the
    specified owner, not the owner of the component.
    """
    # The default owner for the component we're using for this testcase
    # is 'user', and we'll manually assign to 'admin'.
    create_component(tc, "regression5497", "user")
    assert TicketComponent.fetch("regression5497").owner == "user"


@pytest.fixture
def regression5497_component():
    """What ``RegressionTestTicket5497prep`` creates (see
    `test_regression_ticket5497prep`): When the component is changed, the
    owner should update to the default owner of the component.
    If component is changed and the owner is changed (reassigned action
    for open tickets in the basic workflow), the owner should be the
    specified owner, not the owner of the component.
    """
    # The default owner for the component we're using for this testcase
    # is 'user', and we'll manually assign to 'admin'.
    component = TicketComponent()
    component.name = "regression5497"
    component.owner = "user"
    component.insert()


def test_regression_ticket5497a(tester, tc, regression5497_component):
    """Test for regression of https://trac.edgewall.org/ticket/5497 a
    Open ticket, component changed, owner not changed"""
    tester.create_ticket("regression test 5497a")
    tc.submit("submit", "propertyform", **{"field-component": "regression5497"})
    tc.find(regex_owned_by("user"))


def test_regression_ticket5497b(tester, tc, regression5497_component):
    """Test for regression of https://trac.edgewall.org/ticket/5497 b
    Open ticket, component changed, owner changed"""
    tester.create_ticket("regression test 5497b")
    tc.submit(
        "submit",
        "propertyform",
        **{
            "field-component": "regression5497",
            "action": "reassign",
            "action_reassign_reassign_owner": "admin",
        },
    )
    tc.notfind(regex_owned_by("user"))
    tc.find(regex_owned_by("admin"))


def test_regression_ticket5497c(tester, tc, regression5497_component):
    """Test for regression of https://trac.edgewall.org/ticket/5497 c
    New ticket, component changed, owner not changed"""
    tester.create_ticket("regression test 5497c", {"component": "regression5497"})
    tc.find(regex_owned_by("user"))


def test_regression_ticket5497d(tester, tc, regression5497_component):
    """Test for regression of https://trac.edgewall.org/ticket/5497 d
    New ticket, component changed, owner changed"""
    tester.create_ticket(
        "regression test 5497d", {"component": "regression5497", "owner": "admin"}
    )
    tc.find(regex_owned_by("admin"))


def test_regression_ticket5687(tester):
    """Test for regression of https://trac.edgewall.org/ticket/5687"""
    tester.go_to_front()
    tester.logout()
    tester.login("user")
    tester.create_ticket()
    tester.logout()
    tester.login("admin")


def test_regression_ticket6747(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/6747"""
    set_config("ticket-workflow", "resolve.operations", "set_resolution,set_owner")
    set_config("ticket-workflow", "resolve.set_owner", "a_specified_owner")

    tester.create_ticket("RegressionTestTicket6747")
    tc.find("a_specified_owner")
    tc.notfind("a_specified_owneras")


def test_regression_ticket6879a(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/6879 a

    Make sure that previewing a close does not make the available actions
    be those for the close status.
    """
    # create a ticket, then preview resolving the ticket twice
    tester.create_ticket("RegressionTestTicket6879 a")
    tc.submit(
        "preview",
        "propertyform",
        action="resolve",
        action_resolve_resolve_resolution="fixed",
    )
    tc.submit("preview", "propertyform", action="resolve")


def test_regression_ticket6879b(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/6879 a

    Make sure that previewing a close does not make the available actions
    be those for the close status.
    """
    # create a ticket, then preview resolving the ticket twice
    tester.create_ticket("RegressionTestTicket6879 b")
    tc.submit(
        "preview",
        "propertyform",
        action="resolve",
        action_resolve_resolve_resolution="fixed",
    )
    tc.submit("submit", "propertyform", action="resolve")


def test_regression_ticket9084(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/9084"""
    ticketid = tester.create_ticket()
    tester.add_comment(ticketid)
    tester.go_to_ticket(ticketid)
    tc.submit(formname="reply-to-comment-1")
    tc.submit("submit", "propertyform", comment=random_sentence(3))
    tc.notfind("AssertionError")


def test_regression_ticket9981(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/9981"""
    tid1 = tester.create_ticket()
    tester.add_comment(tid1)
    tc.submit("submit", "propertyform", action="resolve")
    tid2 = tester.create_ticket()
    comment = f"[comment:1:ticket:{tid1}]"
    tester.add_comment(tid2, comment)
    tester.go_to_ticket(tid2)
    tc.find(f'<a class="closed ticket"[ \t\n]+href="/ticket/{tid1}#comment:1"')


def test_regression_ticket10984(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/10984
    The milestone field should be hidden from the newticket, ticket
    and query forms when the user doesn't have MILESTONE_VIEW.
    """
    # Check that user with MILESTONE_VIEW can set and view the field
    tester.go_to_ticket()
    tc.find('<label for="field-milestone">Milestone:</label>')
    ticketid = tester.create_ticket(info={"milestone": "milestone1"})
    tester.go_to_ticket(ticketid)
    tc.find(r'<label for="field-milestone">Milestone:</label>')
    tc.find(r'<option selected="selected" value="milestone1">')

    # Check that anonymous user w/o MILESTONE_VIEW doesn't see the field
    perm = PermissionSystem()
    perm.revoke_permission("anonymous", "MILESTONE_VIEW")
    perm.grant_permission("anonymous", "TICKET_CREATE")
    perm.grant_permission("anonymous", "TICKET_MODIFY")
    tester.logout()
    tester.go_to_ticket()
    tc.notfind(r'<label for="field-milestone">Milestone:</label>')
    tc.notfind(r'<select id="field-milestone"')
    tester.go_to_ticket(ticketid)
    tc.notfind(r'<label for="field-milestone">Milestone:</label>')
    tc.notfind(r'<select id="field-milestone"')


def test_regression_ticket11996(tester, tc):
    """Field default value is only selected for new tickets.
    Test for regression https://trac.edgewall.org/ticket/11996
    """
    set_config("ticket", "default_milestone", "milestone3")
    tester.go_to_ticket()
    tc.find('<option selected="selected" value="milestone3">')
    tester.create_ticket(info={"milestone": ""})
    tc.find('<td headers="h_milestone">[ \n]*</td>')
    tc.notfind('<option value="milestone3" selected="selected">')


def test_regression_ticket12801(tester, tc):
    """Textarea fields with plain format preserve newlines.
    Test for regression https://trac.edgewall.org/ticket/12801
    """
    set_config("ticket-custom", "t12801_plain", "textarea")
    set_config("ticket-custom", "t12801_plain.format", "")
    set_config("ticket-custom", "t12801_wiki", "textarea")
    set_config("ticket-custom", "t12801_wiki.format", "wiki")

    tkt = tester.create_ticket(
        info={
            "description": "//**description field**//\n",
            "t12801_plain": "- //plain 1//\n- ~~plain 2~~\n",
            "t12801_wiki": "- ~~wiki 1~~\n- //wiki 2//\n",
        }
    )
    tc.find(r"<em><strong>description field</strong></em>")
    tc.find(
        r'<td colspan="3" headers="h_t12801_plain">\n'
        r"\s*- //plain 1//\n"
        r"\s*<br />\n"
        r"\s*- ~~plain 2~~\n"
        r"\s*</td>"
    )
    tc.find(r"<li><del>wiki 1</del>\s*</li><li><em>wiki 2</em>\s*</li>")

    tc.go(f"/query?id={tkt}&&row=description&row=t12801_plain&row=t12801_wiki")
    tc.find(r"<em><strong>description field</strong></em>")
    tc.find(
        r'<td class="trac-colspan" colspan="[0-9]+">\n'
        r"\s*- //plain 1//\n"
        r"\s*<br />\n"
        r"\s*- ~~plain 2~~\n"
        r"\s*</td>"
    )
    tc.find(r"<li><del>wiki 1</del>\s*</li><li><em>wiki 2</em>\s*</li>")


def test_tickets_are_created_in_the_database(tester):
    """The tickets the scenarios create through the pages are in the
    database (no counterpart in Trac's scenarios)."""
    tid = tester.create_ticket("A summary", {"component": "component2"})
    ticket = Ticket.fetch(tid)
    assert (ticket["summary"], ticket["component"], ticket["reporter"]) == (
        "A summary",
        "component2",
        "admin",
    )


def test_automatic_preview_leaves_no_warnings(tester, tc):
    """The warnings of the automatic preview, which the preview shows, are
    not shown again on the next page (no counterpart in Trac's scenarios:
    Trac forgets the warnings of a request when it ends, Tracjo's are
    Django messages)."""
    tester.go_to_ticket()
    form = tc.form("propertyform")
    data = dict(form.data("preview"))
    data["field_summary"] = ""
    response = tc.client.post(
        "/newticket", data, headers={"X-Requested-With": "XMLHttpRequest"}
    )
    assert "Tickets must contain a summary." in response.content.decode("utf-8")
    tester.go_to_ticket()
    tc.notfind("Tickets must contain a summary.")
