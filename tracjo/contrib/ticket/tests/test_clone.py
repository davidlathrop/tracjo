"""Tests of the *Clone* buttons (`TicketCloneButton`, ported from
``tracopt.ticket.clone``). Trac has no tests of the component, and its
functional tests have a ``clone_ticket`` helper that no scenario uses; the
buttons are made by a script, which Django's test client does not run:
`test_clone_ticket` sends what the script sends."""

import json
import re

import pytest
from django.contrib.staticfiles import finders
from django.test import Client

from tracjo.accounts.prefs import UserPreferences
from tracjo.contrib.ticket.clone import TicketCloneButton
from tracjo.core.components import registry
from tracjo.tickets.models import Ticket
from tracjo.tickets.testing import insert_ticket
from tracjo.tickets.tests.web_ui_helpers import setup_functional_environment
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db

SCRIPT = '<script src="/chrome/ticketopt/ticketclone.js"></script>'


@pytest.fixture
def clone_button():
    registry.enable_component(TicketCloneButton)
    return TicketCloneButton()


@pytest.fixture
def environment(settings, tmp_path):
    """The environment of Trac's functional tests: ``admin`` has
    ``TRAC_ADMIN``."""
    setup_functional_environment(settings, tmp_path)


@pytest.fixture
def admin(environment):
    client = Client(enforce_csrf_checks=True)
    client.force_login(UserPreferences("admin")._user)
    return client


def script_data(html):
    """The global variables the page gives its scripts."""
    return {
        name: json.loads(value)
        for name, value in re.findall(r"^\s*var (\w+)=(.*);$", html, re.MULTILINE)
    }


# -- the request filter


def scripts(req):
    return [script["attrs"]["src"] for script in req.chrome.get("scripts", [])]


def test_post_process_request(clone_button):
    ticket = insert_ticket(summary="The summary")
    req = MockRequest()
    before = scripts(req)
    data = {"ticket": ticket}
    assert clone_button.post_process_request(req, "ticket.html", data, {}) == (
        "ticket.html",
        data,
        {},
    )
    assert scripts(req) == [*before, "/chrome/ticketopt/ticketclone.js"]
    assert req.chrome["script_data"] == {
        "newticket_href": "/newticket",
        "ui": {"use_symbols": None},
    }


def test_post_process_request_use_symbols(clone_button):
    ticket = insert_ticket(summary="The summary")
    req = MockRequest(authname="joe")
    req.prefs["ui.use_symbols"] = "1"
    clone_button.post_process_request(req, "ticket.html", {"ticket": ticket}, {})
    assert req.chrome["script_data"]["ui"] == {"use_symbols": "1"}


@pytest.mark.parametrize(
    ("template", "data"),
    [
        ("ticket.html", {"ticket": Ticket()}),  # the new ticket form
        ("ticket.html", {}),
        ("ticket_preview.html", "ticket"),
        ("wiki_view.html", "ticket"),
        (None, None),  # the view failed
    ],
)
def test_post_process_request_other_pages(clone_button, template, data):
    if data == "ticket":
        data = {"ticket": insert_ticket(summary="The summary")}
    req = MockRequest()
    before = scripts(req), dict(req.chrome.get("script_data", {}))
    assert clone_button.post_process_request(req, template, data, {}) == (
        template,
        data,
        {},
    )
    assert (scripts(req), req.chrome.get("script_data", {})) == before


# -- the pages


def test_ticket_page(environment, admin, clone_button):
    insert_ticket(summary="The summary", reporter="joe")
    html = admin.get("/ticket/1").content.decode("utf-8")
    assert SCRIPT in html
    data = script_data(html)
    assert data["newticket_href"] == "/newticket"
    assert data["ui"] == {"use_symbols": None}
    # What the script reads from the ticket page.
    assert data["old_values"]["summary"] == "The summary"
    assert data["form_token"]
    assert "changes" in data
    assert "function insertNearReplyToDescription(" in html
    assert "function insertNearReplyToComment(" in html


def test_new_ticket_page(environment, admin, clone_button):
    html = admin.get("/newticket").content.decode("utf-8")
    assert "ticketclone.js" not in html


def test_disabled_by_default(environment, admin):
    insert_ticket(summary="The summary", reporter="joe")
    assert not registry.is_enabled(TicketCloneButton)
    html = admin.get("/ticket/1").content.decode("utf-8")
    assert "ticketclone.js" not in html


def test_static_file():
    """The script is a static file of the ``tracjo.contrib`` app, served
    under Trac's prefix; it sends Django's CSRF token."""
    path = finders.find("ticketopt/ticketclone.js")
    assert path is not None
    assert path.replace("\\", "/").endswith(
        "tracjo/contrib/static/ticketopt/ticketclone.js"
    )
    response = Client().get("/chrome/ticketopt/ticketclone.js")
    assert response.status_code == 200
    content = b"".join(response.streaming_content).decode("utf-8")
    assert 'name=\\"csrfmiddlewaretoken\\" value=\\"" + form_token + "\\"' in content
    assert "__FORM_TOKEN" not in content


def test_clone_ticket(environment, admin, clone_button):
    """What the *Clone* button of the description posts: the fields of the
    ticket, but the summary and the description, which say where the clone
    comes from; the new ticket form shows them in a preview."""
    insert_ticket(
        summary="The summary",
        reporter="joe",
        description="The description.\nOn two lines.",
        keywords="alpha beta",
    )
    html = admin.get("/ticket/1").content.decode("utf-8")
    data = script_data(html)
    old_values = data["old_values"]
    post = {
        f"field_{name}": "" if value is None else value
        for name, value in old_values.items()
        if name
        not in ("id", "summary", "description", "status", "resolution", "reporter")
    }
    post.update(
        {
            "clone": "+ Clone",
            "csrfmiddlewaretoken": data["form_token"],
            "preview": "",
            "field_summary": "The summary (cloned)",
            "field_description": (
                "Cloned from #1:\n> The description.\n> On two lines.\n"
            ),
        }
    )
    response = admin.post(data["newticket_href"], post)
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "<h1>Create New Ticket" in html
    assert '<span class="summary">The summary (cloned)</span>' in html
    assert 'name="field_keywords" value="alpha beta"' in html
    assert "Cloned from #1:\n&gt; The description.\n&gt; On two lines.\n" in html
    assert Ticket.objects.count() == 1
