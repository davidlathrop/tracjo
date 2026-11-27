"""What the functional tests of the roadmap, the milestones and the ticket
administration share: the test browser and the helpers of Trac's
``FunctionalTester`` they use.

`Browser` and `Form` are those of ``tracjo/wiki/tests/test_functional.py``
(which PORTING.md plans to move to ``tracjo/web/testing.py``), without its
handling of known differences, and with several values for a checkbox
(`Form.set` with a list): the browser loads a page, fills in one of
its forms and submits it as a browser does, with the CSRF token of the
form (the client enforces the checks), and follows the redirects.

Tickets are created with the models (`create_ticket`), which keeps these
scenarios independent of the ticket pages (being ported at the same time
as them): Trac's tester creates them through ``/newticket`` and leaves the
browser on the ticket page, which the scenarios here visit with
`go_to_ticket` where they check it. `go_to_ticket` and `go_to_newticket`
raise `NeedsTicketPages` while those pages don't exist, and
`require_query_module` raises `NeedsQueryModule` before a scenario follows
a link to a query: such scenarios are strict expected failures for that
exception (`needs_ticket_pages`, `needs_query_module`) while the pages are
not there, and ordinary tests once they are: remove the markers then.
"""

import html
import itertools
import random
import re
import urllib.parse
from html.parser import HTMLParser

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import Resolver404, resolve

from tracjo.accounts.models import User
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.tickets import models
from tracjo.tickets.testing import insert_ticket


def permission_policies():
    """Trac's default ``[trac] permission_policies``, less the policy of the
    ticket pages while it is not there."""
    policies = [
        "DefaultWikiPolicy",
        "DefaultPermissionPolicy",
        "LegacyAttachmentPolicy",
    ]
    if any(cls.__name__ == "DefaultTicketPolicy" for cls in registry.components):
        policies.insert(1, "DefaultTicketPolicy")
    return ", ".join(policies)


#: What Trac's functional tests look for when a page is an internal error.
INTERNAL_ERROR = "<h1>Error: Internal Error</h1>"


# -- pages that are not ported yet


class NeedsTicketPages(AssertionError):
    """The scenario goes on with the ticket pages, which are not ported
    yet (chunk 6)."""


class NeedsQueryModule(AssertionError):
    """The scenario goes on with a link to the query module, which is not
    ported yet (chunk 7)."""


def _resolves(path):
    try:
        resolve(path)
    except Resolver404:
        return False
    return True


#: Whether the ticket pages and the query module are there.
TICKET_PAGES = _resolves("/newticket") and _resolves("/ticket/1")
QUERY_MODULE = _resolves("/query")

needs_ticket_pages = pytest.mark.xfail(
    not TICKET_PAGES,
    reason="the scenario goes on with the ticket pages (chunk 6), not ported yet",
    raises=NeedsTicketPages,
    strict=True,
)

needs_query_module = pytest.mark.xfail(
    not QUERY_MODULE,
    reason="the scenario follows a link to the query module (chunk 7), not ported yet",
    raises=NeedsQueryModule,
    strict=True,
)

needs_ticket_pages_and_query_module = pytest.mark.xfail(
    not (TICKET_PAGES and QUERY_MODULE),
    reason="the scenario goes on with the ticket pages (chunk 6) and their links "
    "to the query module (chunk 7), not ported yet",
    raises=(NeedsTicketPages, NeedsQueryModule),
    strict=True,
)


def require_query_module():
    """Raise `NeedsQueryModule` if the query module is not there."""
    if not QUERY_MODULE:
        raise NeedsQueryModule("/query")


# -- the browser


class _PageParser(HTMLParser):
    """Collect the forms of a page, with their fields, and the links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.links = []
        self._form = None
        self._textarea = None
        self._select = None
        self._option = None
        self._link = None

    def handle_starttag(self, tag, attrs):
        attrs = {name: "" if value is None else value for name, value in attrs}
        if tag == "form":
            self._form = {"attrs": attrs, "fields": []}
            self.forms.append(self._form)
        elif tag == "a":
            self._link = [attrs.get("href"), ""]
            self.links.append(self._link)
        elif self._form is None:
            return
        elif tag == "input":
            self._form["fields"].append({"tag": "input", **attrs})
        elif tag == "textarea":
            self._textarea = {"tag": "textarea", **attrs, "value": ""}
            self._form["fields"].append(self._textarea)
        elif tag == "select":
            self._select = {"tag": "select", **attrs, "options": []}
            self._form["fields"].append(self._select)
        elif tag == "option" and self._select is not None:
            self._option = {**attrs, "text": ""}
            self._select["options"].append(self._option)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "a":
            self._link = None
        elif tag == "textarea" and self._textarea is not None:
            # A browser drops the line break that follows <textarea>.
            value = self._textarea["value"]
            self._textarea["value"] = value.removeprefix("\n")
            self._textarea = None
        elif tag == "select":
            self._select = None
        elif tag == "option":
            self._option = None

    def handle_data(self, data):
        if self._textarea is not None:
            self._textarea["value"] += data
        if self._option is not None:
            self._option["text"] += data
        if self._link is not None:
            self._link[1] += data


class Form:
    """A form of the current page, filled in as in a browser."""

    def __init__(self, browser, form):
        self.browser = browser
        self.attrs = form["attrs"]
        self.fields = form["fields"]
        self.values = {}
        self.files = {}

    def field(self, name):
        """The field whose name or id is `name`."""
        for field in self.fields:
            if name in (field.get("name"), field.get("id")):
                return field
        raise AssertionError(f"no field {name!r} in the form {self.attrs}")

    def set(self, name, value):
        """Set the value of a field: a string, or a boolean for a checkbox
        (``tc.formvalue``)."""
        self.values[self.field(name)["name"]] = value

    def set_file(self, name, filename, content):
        """Choose the file of a file field (``tc.formfile``)."""
        self.files[self.field(name)["name"]] = SimpleUploadedFile(filename, content)

    def data(self, button=None):
        """The name-value pairs that a browser sends, in the order of the
        page, when `button` (a name or an id) is clicked, by default the
        first submit button that is enabled."""
        if button is not None:
            clicked = self.field(button)
            assert "disabled" not in clicked, f"{button!r} is disabled"
        else:
            clicked = next(
                (
                    field
                    for field in self.fields
                    if field.get("type") == "submit" and "disabled" not in field
                ),
                None,
            )
        data = []
        for field in self.fields:
            name = field.get("name")
            if not name or "disabled" in field:
                continue
            kind = field.get("type", "text") if field["tag"] == "input" else None
            if field["tag"] == "select":
                options = field["options"]
                chosen = [o for o in options if "selected" in o] or options[:1]
                value = chosen[0].get("value", chosen[0]["text"]) if chosen else None
                value = self.values.get(name, value)
                if value is not None:
                    data.append((name, value))
            elif kind in ("submit", "image", "button", "reset"):
                if field is clicked:
                    data.append((name, field.get("value", "")))
            elif kind in ("checkbox", "radio"):
                value = field.get("value", "on")
                if name in self.values:
                    wanted = self.values[name]
                    checked = wanted is True or wanted == value
                    if kind == "checkbox" and isinstance(wanted, list):
                        checked = value in wanted
                else:
                    checked = "checked" in field
                if checked:
                    data.append((name, value))
            elif kind != "file":
                data.append((name, self.values.get(name, field.get("value", ""))))
        return data

    def submit(self, button=None):
        """Submit the form, with a click on `button` if given, and load
        the page that the browser ends on."""
        data = self.data(button)
        method = self.attrs.get("method", "get").lower()
        action = urllib.parse.urljoin(
            self.browser.url, html.unescape(self.attrs.get("action") or "")
        )
        if method == "post":
            post = {}
            for name, value in data:
                post.setdefault(name, []).append(value)
            post.update(self.files)
            return self.browser._load(self.browser.client.post(action, post), action)
        path = action.partition("?")[0]
        return self.browser.go(
            path + ("?" + urllib.parse.urlencode(data) if data else "")
        )


class Browser:
    """What Trac's functional tests ask of their browser: the current page,
    its forms and its links."""

    def __init__(self, client):
        self.client = client
        self.url = None
        self.html = ""
        self.response = None
        self._forms = []
        self._links = []

    def go(self, url):
        """Load the page at `url` (``tc.go``)."""
        return self._load(self.client.get(url), url)

    def reload(self):
        """Load the current page again (``tc.reload``)."""
        return self.go(self.url)

    def _load(self, response, url):
        while response.status_code in (301, 302, 303):
            url = response.url
            response = self.client.get(url)
        self.response = response
        self.url = url
        if response.streaming:
            content = b"".join(response.streaming_content)
        else:
            content = response.content
        self.html = content.decode("utf-8")
        parser = _PageParser()
        parser.feed(self.html)
        self._forms = parser.forms
        self._links = parser.links
        return self.html

    @property
    def status_code(self):
        return self.response.status_code

    def find(self, regex, flags=0):
        """Check that the page matches `regex` (``tc.find``)."""
        if not re.search(regex, self.html, flags):
            raise AssertionError(f"{regex!r} not found on {self.url}")

    def notfind(self, regex, flags=0):
        """Check that the page doesn't match `regex` (``tc.notfind``)."""
        assert not re.search(regex, self.html, flags), (regex, self.url)

    def assert_url(self, url, regexp=True):
        """Check the URL of the page (``tc.url``)."""
        if regexp:
            assert re.match(url, self.url), (url, self.url)
        else:
            assert self.url == url, (url, self.url)

    def follow(self, regex):
        """Follow the first link whose text matches `regex` (``tc.follow``)."""
        for href, text in self._links:
            if href is not None and re.search(regex, text):
                return self.go(urllib.parse.urljoin(self.url, href))
        raise AssertionError(f"no link matching {regex!r} on {self.url}")

    def form(self, name):
        """The form whose id or name is `name`."""
        for form in self._forms:
            if name in (form["attrs"].get("id"), form["attrs"].get("name")):
                return Form(self, form)
        raise AssertionError(f"no form {name!r} on {self.url}")

    def form_of(self, button):
        """The form that holds the field `button`."""
        for form in self._forms:
            for field in form["fields"]:
                if button in (field.get("name"), field.get("id")):
                    return Form(self, form)
        raise AssertionError(f"no field {button!r} on {self.url}")

    def submit(self, button=None, formname=None, **values):
        """Fill in fields and submit a form (``tc.formvalue`` and
        ``tc.submit``): the form `formname`, or the one holding `button`,
        with a click on `button`."""
        form = self.form(formname) if formname else self.form_of(button)
        for name, value in values.items():
            form.set(name, value)
        return form.submit(button)


# -- content (``trac.tests.contentgen``)

WORDS = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
    "quebec",
    "romeo",
    "sierra",
    "tango",
    "uniform",
    "victor",
    "whiskey",
    "xray",
    "yankee",
    "zulu",
]
_used_names = set()
_counter = itertools.count()


def random_word():
    return random.choice(WORDS)


def random_unique_camel():
    """Return a CamelCase name that has not been returned before."""
    while True:
        name = "".join(word.capitalize() for word in random.sample(WORDS, 3))
        if name not in _used_names:
            _used_names.add(name)
            return name


def random_sentence(words=8):
    return " ".join(random_word() for _ in range(words)).capitalize() + "."


def random_page(paragraphs=3):
    """Return wiki text, different every time."""
    text = "\n\n".join(
        " ".join(random_sentence() for _ in range(3)) for _ in range(paragraphs)
    )
    return f"{text} {next(_counter)}"


# -- the environment (``FunctionalTestEnvironment``)


def set_config(section, name, value):
    config.set(section, name, value)
    config.save()


def remove_config(section, name):
    config.remove(section, name)
    config.save()


def get_config(section, name):
    return config.get(section, name)


def grant_perm(username, *actions):
    for action in actions:
        PermissionSystem().grant_permission(username, action)


def revoke_perm(username, *actions):
    for action in actions:
        PermissionSystem().revoke_permission(username, action)


def make_browser():
    """The browser of a scenario, with a client enforcing the CSRF
    checks."""
    from django.test import Client

    return Browser(Client(enforce_csrf_checks=True))


def login(tc, username):
    tc.client.force_login(User.objects.get_or_create(username=username)[0])


def logout(tc):
    tc.client.logout()


def add_component(name=None, owner=None):
    name = name or random_unique_camel()
    component = models.Component()
    component.name = name
    component.owner = owner
    component.insert()
    return name


def add_milestone(name=None, due=None):
    name = name or random_unique_camel()
    milestone = models.Milestone()
    milestone.name = name
    milestone.due = due
    milestone.insert()
    return name


def _add_enum(cls, name=None):
    name = name or random_unique_camel()
    enum = cls()
    enum.name = name
    enum.insert()
    return name


def add_priority(name=None):
    return _add_enum(models.Priority, name)


def add_resolution(name=None):
    return _add_enum(models.Resolution, name)


def add_severity(name=None):
    return _add_enum(models.Severity, name)


def add_ticket_type(name=None):
    return _add_enum(models.Type, name)


def add_version(name=None, time=None):
    name = name or random_unique_camel()
    version = models.Version()
    version.name = name
    version.time = time
    version.insert()
    return name


# -- the tester (``FunctionalTester``)


def go_to_front(tc):
    """Surf to the front page."""
    tc.go("/")


def go_to_admin(tc, panel_label=None):
    """Surf to the webadmin page. Continue surfing to a specific
    admin page if `panel_label` is specified."""
    go_to_front(tc)
    tc.follow(r"\bAdmin\b")
    tc.assert_url("/admin", regexp=False)
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


def go_to_roadmap(tc):
    """Surf to the roadmap page."""
    go_to_front(tc)
    tc.follow(r"\bRoadmap\b")
    tc.assert_url("/roadmap", regexp=False)


def go_to_milestone(tc, name):
    """Surf to the specified milestone page. Assumes milestone exists."""
    go_to_roadmap(tc)
    tc.follow(rf"\bMilestone:\s+{name}\b")
    tc.assert_url(f"/milestone/{name}", regexp=False)


def go_to_ticket(tc, ticket_id=None):
    """Surf to the page for the given ticket ID, or to the "New Ticket"
    page if `ticket_id` is not specified."""
    if ticket_id is None:
        return go_to_newticket(tc)
    url = f"/ticket/{ticket_id}"
    if not _resolves(url):
        raise NeedsTicketPages(url)
    tc.go(url)
    tc.assert_url(url, regexp=False)


def go_to_newticket(tc):
    """Surf to the "New Ticket" page."""
    if not _resolves("/newticket"):
        raise NeedsTicketPages("/newticket")
    tc.go("/newticket")


def create_ticket(summary=None, info=None):
    """Create a ticket with the models, with a random summary if none is
    given, and return its number. See the module documentation."""
    values = {"reporter": "admin", "summary": summary or random_sentence(5)}
    values.update(info or {})
    return insert_ticket(**values).id


def close_ticket(ticket_id, resolution="fixed", author="admin"):
    """Resolve a ticket with the models, as the ``resolve`` action of the
    ticket page does."""
    ticket = models.Ticket.fetch(ticket_id)
    ticket["status"] = "closed"
    ticket["resolution"] = resolution
    ticket.save_changes(author)


def create_milestone(tc, name=None, due=None):
    """Creates the specified milestone, with a random name if none is
    provided.  Returns the name of the milestone.
    """
    if name is None:
        name = random_unique_camel()
    milestone_url = "/admin/ticket/milestones"
    tc.go(milestone_url)
    values = {"name": name}
    if due:
        values["duedate"] = due
    tc.submit(formname="addmilestone", **values)
    tc.notfind(INTERNAL_ERROR)
    tc.notfind("Milestone .* already exists")
    tc.assert_url(milestone_url, regexp=False)
    tc.find(name)

    return name


def attach_file_to_milestone(
    tc, name, data=None, filename=None, description=None, replace=False
):
    """Attaches a file to the given milestone, with random content if none
    is provided.  Assumes the milestone exists.
    """
    go_to_milestone(tc, name)
    if data is None:
        data = random_page()
    if description is None:
        description = random_sentence()
    if filename is None:
        filename = random_word()

    tc.submit("attachfilebutton", "attachfile")
    tc.assert_url(f"/attachment/milestone/{name}/?action=new", regexp=False)
    form = tc.form("attachment")
    form.set_file("attachment", filename, data.encode("utf-8"))
    form.set("description", description)
    if replace:
        form.set("replace", True)
    form.submit()
    tc.assert_url(f"/attachment/milestone/{name}/", regexp=False)

    return filename


def create_component(tc, name=None, owner=None, description=None):
    """Creates the specified component, with a random camel-cased name if
    none is provided.  Returns the name."""
    if name is None:
        name = random_unique_camel()
    component_url = "/admin/ticket/components"
    tc.go(component_url)
    values = {"name": name}
    if owner is not None:
        values["owner"] = owner
    tc.submit(formname="addcomponent", **values)
    # Verify the component appears in the component list
    tc.assert_url(re.escape(component_url) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    if description is not None:
        tc.follow(rf"\b{name}\b")
        tc.submit("save", "edit", description=description)
        tc.assert_url(re.escape(component_url) + "#?$")
        tc.find("Your changes have been saved.")
        tc.notfind(INTERNAL_ERROR)
    return name


def create_enum(tc, kind, name=None):
    """Helper to create the specified enum (used for ``priority``,
    ``severity``, etc). If no name is given, a unique random word is used.
    The name is returned.
    """
    if name is None:
        name = random_unique_camel()
    enum_url = "/admin/ticket/" + kind
    tc.go(enum_url)
    tc.submit(formname="addenum", name=name)
    tc.assert_url(re.escape(enum_url) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    return name


def create_priority(tc, name=None):
    """Create a new priority enum"""
    return create_enum(tc, "priority", name)


def create_resolution(tc, name=None):
    """Create a new resolution enum"""
    return create_enum(tc, "resolution", name)


def create_severity(tc, name=None):
    """Create a new severity enum"""
    return create_enum(tc, "severity", name)


def create_type(tc, name=None):
    """Create a new ticket type enum"""
    return create_enum(tc, "type", name)


def create_version(tc, name=None, releasetime=None):
    """Create a new version.  The name defaults to a random camel-cased
    word if not provided."""
    version_admin = "/admin/ticket/versions"
    if name is None:
        name = random_unique_camel()
    tc.go(version_admin)
    values = {"name": name}
    if releasetime is not None:
        values["time"] = releasetime
    tc.submit(formname="addversion", **values)
    tc.assert_url(re.escape(version_admin) + "#?$")
    tc.find(name)
    tc.notfind(INTERNAL_ERROR)
    return name
