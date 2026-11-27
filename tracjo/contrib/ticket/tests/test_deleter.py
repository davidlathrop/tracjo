"""Tests of the deletion of tickets and comments (`TicketDeleter`, ported
from ``tracopt.ticket.deleter``). Trac has no tests of the component and
no functional scenario using it; these drive its pages with the browser of
the ticket scenarios (real CSRF checks, forms filled in as a browser
does).

The *Delete* buttons are made by a script that the test client does not
run: the scenarios load the URLs the buttons go to. `TicketDeleter` takes
those requests over from the ticket page with its request filter; the
middleware then lets it serve them, as Trac's dispatcher does.
"""

import re

import pytest
from django.contrib.staticfiles import finders
from django.template.loader import get_template
from django.test import Client

from tracjo.accounts.prefs import UserPreferences
from tracjo.attachments.models import Attachment
from tracjo.contrib.ticket.deleter import TicketDeleter
from tracjo.core.components import registry
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.models import Ticket, TicketChange
from tracjo.tickets.testing import insert_ticket
from tracjo.tickets.tests.web_ui_helpers import (
    Browser,
    FunctionalTester,
    internal_error,
    setup_functional_environment,
)
from tracjo.tickets.web_ui import TicketModule
from tracjo.utils.datefmt import to_utimestamp
from tracjo.web.testing import MockRequest
from tracjo.wiki.web_ui import WikiModule

pytestmark = pytest.mark.django_db

SCRIPT = '<script src="/chrome/ticketopt/ticketdeleter.js"></script>'


@pytest.fixture
def deleter():
    registry.enable_component(TicketDeleter)
    return TicketDeleter()


@pytest.fixture
def environment(settings, tmp_path):
    """The environment of Trac's functional tests: ``admin`` has
    ``TRAC_ADMIN``, ``user`` and ``joe`` exist."""
    setup_functional_environment(settings, tmp_path)


@pytest.fixture
def tester(environment):
    """The tester, with its browser logged in as ``admin``."""
    tester = FunctionalTester(Browser(Client(enforce_csrf_checks=True)))
    tester.login("admin")
    return tester


@pytest.fixture
def tc(tester):
    return tester.tc


def scripts(req):
    return [script["attrs"]["src"] for script in req.chrome.get("scripts", [])]


# -- the request filter


@pytest.mark.parametrize("action", ["delete", "delete-comment"])
def test_pre_process_request_takes_over(deleter, action):
    req = MockRequest(args={"action": action})
    assert deleter.pre_process_request(req, TicketModule()) is deleter


@pytest.mark.parametrize("args", [{}, {"action": "view"}, {"action": "history"}])
def test_pre_process_request_other_actions(deleter, args):
    req = MockRequest(args=args)
    handler = TicketModule()
    assert deleter.pre_process_request(req, handler) is handler


def test_pre_process_request_other_handlers(deleter):
    req = MockRequest(args={"action": "delete"})
    handler = WikiModule()
    assert deleter.pre_process_request(req, handler) is handler
    assert deleter.pre_process_request(req, None) is None


@pytest.mark.parametrize("template", ["ticket.html", "ticket_preview.html"])
def test_post_process_request(environment, deleter, template):
    ticket = insert_ticket(summary="The summary")
    req = MockRequest(authname="admin")
    before = scripts(req)
    data = {"ticket": ticket}
    assert deleter.post_process_request(req, template, data, {}) == (
        template,
        data,
        {},
    )
    assert scripts(req) == [*before, "/chrome/ticketopt/ticketdeleter.js"]
    assert req.chrome["script_data"]["ui"] == {"use_symbols": None}


def test_post_process_request_without_ticket_admin(environment, deleter):
    PermissionSystem().grant_permission("joe", "TICKET_MODIFY")
    ticket = insert_ticket(summary="The summary")
    req = MockRequest(authname="joe")
    before = scripts(req)
    deleter.post_process_request(req, "ticket.html", {"ticket": ticket}, {})
    assert scripts(req) == before


@pytest.mark.parametrize(
    ("template", "data"),
    [
        ("ticket.html", {"ticket": Ticket()}),  # the new ticket form
        ("ticket.html", {}),
        ("wiki_view.html", "ticket"),
        (None, None),  # the view failed
    ],
)
def test_post_process_request_other_pages(environment, deleter, template, data):
    if data == "ticket":
        data = {"ticket": insert_ticket(summary="The summary")}
    req = MockRequest(authname="admin")
    before = scripts(req)
    assert deleter.post_process_request(req, template, data, {}) == (
        template,
        data,
        {},
    )
    assert scripts(req) == before


# -- the template and the static files


def test_template():
    """``ticket_delete.html`` is a template of the ``tracjo.contrib`` app."""
    origin = get_template("ticket_delete.html").origin.name
    assert origin.replace("\\", "/").endswith(
        "tracjo/contrib/templates/ticket_delete.html"
    )


def test_static_file():
    path = finders.find("ticketopt/ticketdeleter.js")
    assert path is not None
    assert path.replace("\\", "/").endswith(
        "tracjo/contrib/static/ticketopt/ticketdeleter.js"
    )
    response = Client().get("/chrome/ticketopt/ticketdeleter.js")
    assert response.status_code == 200
    content = b"".join(response.streaming_content).decode("utf-8")
    assert '<input type=\\"hidden\\" name=\\"action\\" value=\\"delete\\">' in content
    assert "–" in content  # the symbol of the button, in UTF-8


# -- the pages


def test_ticket_page(tester, tc, deleter):
    """The ticket page loads the script making the buttons for those who
    have ``TICKET_ADMIN``."""
    tester.create_ticket()
    tester.go_to_ticket(1)
    tc.find(re.escape(SCRIPT))
    tc.find("function insertNearReplyToDescription")
    tc.find("function insertNearReplyToComment")
    PermissionSystem().grant_permission("user", "TICKET_MODIFY")
    tester.logout()
    tester.login("user")
    tester.go_to_ticket(1)
    tc.notfind("ticketdeleter.js")


def test_disabled_by_default(tester, tc):
    tester.create_ticket(summary="The summary")
    assert not registry.is_enabled(TicketDeleter)
    tester.go_to_ticket(1)
    tc.notfind("ticketdeleter.js")
    tc.go("/ticket/1?action=delete")
    tc.notfind("Delete Ticket #1")
    tc.find('<span class="summary">The summary</span>')


def test_delete_ticket(tester, tc, deleter):
    """Delete a ticket, its comments and its attachments, after a
    confirmation."""
    summary = "The summary"
    tester.create_ticket(summary)
    tester.add_comment(1, "The first comment.")
    filename = tester.attach_file_to_ticket(1)
    tester.create_ticket()

    tc.go("/ticket/1?action=delete")
    assert tc.status_code == 200
    tc.find(r"<title>\s*Delete Ticket #1 – My Project</title>")
    tc.find(r'<h1>\s*Delete <a href="/ticket/1">Ticket #1</a>\s*')
    tc.find(r'<span class="status">\(new defect\)</span>')
    tc.find(f'<span class="summary">{summary}</span>')
    tc.find(r"\(comments: 1, attachments: 1\)")
    tc.find("The following attachments will also be deleted:")
    tc.find(
        f'<a href="/attachment/ticket/1/{filename}"\\s+'
        f'title="View attachment">{filename}</a>'
    )
    # The box shows no reply button.
    tc.notfind('id="addreply"')

    tc.submit("cancel", "delete-confirm")
    tc.assert_url("/ticket/1", regexp=False)
    assert Ticket.objects.filter(id=1).exists()

    tc.go("/ticket/1?action=delete")
    tc.submit(formname="delete-confirm")
    assert not Ticket.objects.filter(id=1).exists()
    assert not TicketChange.objects.filter(ticket_id=1).exists()
    assert list(Attachment.select("ticket", 1)) == []
    assert Ticket.objects.filter(id=2).exists()
    # The browser ends on the query.
    tc.assert_url("/query", regexp=False)
    tc.find("Ticket #1 and all associated data removed.")


def test_delete_ticket_back_to_query(tester, tc, deleter):
    """When the ticket is one of the results of the last query, the
    browser goes back to that query."""
    tester.create_ticket()
    prefs = UserPreferences("admin")
    prefs["query_tickets"] = "1 2"
    prefs["query_href"] = "/query?status=new"
    prefs.save()
    client = tc.client
    page = client.get("/ticket/1?action=delete")
    token = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()
    ).group(1)
    response = client.post(
        "/ticket/1?action=delete",
        {"csrfmiddlewaretoken": token, "action": "delete"},
    )
    assert response.status_code == 302
    assert response.url == "/query?status=new"
    assert not Ticket.objects.filter(id=1).exists()


def test_delete_comment(tester, tc, deleter):
    """Delete a comment, after a confirmation; the changes of the fields
    it recorded are undone."""
    tester.create_ticket()
    first = tester.add_comment(1, "The first comment.")
    tester.add_comment(1, "The second comment.")
    ticket = Ticket.fetch(1)
    change = ticket.get_change(cnum=1)
    cdate = to_utimestamp(change["date"])

    tc.go(f"/ticket/1?action=delete-comment&cnum=1&cdate={cdate}")
    assert tc.status_code == 200
    tc.find(r"<title>\s*Delete comment 1 on Ticket #1 – My Project</title>")
    tc.find(r"<h1>Delete comment 1 on Ticket #1</h1>")
    tc.find(re.escape(first))
    tc.find("Are you sure you want to delete this ticket comment?")
    # The comment is shown without its buttons.
    tc.notfind('id="reply-to-comment-1"')

    tc.submit("cancel", "edit")
    tc.assert_url("/ticket/1#comment:1", regexp=False)
    assert ticket.get_change(cnum=1) is not None

    tc.go(f"/ticket/1?action=delete-comment&cnum=1&cdate={cdate}")
    tc.submit(formname="edit")
    tc.assert_url("/ticket/1", regexp=False)
    tc.find("The ticket comment 1 on ticket #1 has been deleted.")
    tc.notfind(re.escape(first))
    tc.find("The second comment.")
    assert Ticket.fetch(1).get_change(cnum=1) is None
    assert Ticket.fetch(1).get_change(cnum=2) is not None


def test_delete_comment_not_found(tester, tc, deleter):
    tester.create_ticket()
    tester.add_comment(1)
    tc.go("/ticket/1?action=delete-comment&cnum=2&cdate=1")
    assert tc.status_code == 500
    tc.find("Comment 2 not found")
    tc.notfind(internal_error)


def test_delete_requires_ticket_admin(tester, tc, deleter):
    tester.create_ticket()
    tester.add_comment(1)
    cdate = to_utimestamp(Ticket.fetch(1).get_change(cnum=1)["date"])
    PermissionSystem().grant_permission("user", "TICKET_MODIFY")
    tester.logout()
    tester.login("user")
    for url in (
        "/ticket/1?action=delete",
        f"/ticket/1?action=delete-comment&cnum=1&cdate={cdate}",
    ):
        tc.go(url)
        assert tc.status_code == 403
        tc.find("TICKET_ADMIN privileges are required to perform this operation")
    assert Ticket.fetch(1).get_change(cnum=1) is not None


def test_other_actions_go_to_the_ticket_page(tester, tc, deleter):
    tester.create_ticket(summary="The summary")
    tc.go("/ticket/1?action=history")
    tc.find("Ticket History")
    tester.go_to_ticket(1)
    tc.find('<span class="summary">The summary</span>')


def test_ticket_page_hook(tester, tc, deleter):
    """With the site's URLs, the ticket page lets the deleter serve the
    deletion requests."""
    tester.create_ticket()
    tc.go("/ticket/1?action=delete")
    tc.find(r"<title>\s*Delete Ticket #1 – My Project</title>")
