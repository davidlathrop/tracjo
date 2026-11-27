"""What the tests of the ticket pages share: requests given to the ticket
pages as Trac's tests give them to ``TicketModule``, and the browser of the
functional scenarios."""

import html
import re
import urllib.parse

from django.http import HttpResponseRedirect
from django.urls import resolve

from tracjo.accounts.models import User
from tracjo.core.config import config
from tracjo.perm.api import PermissionSystem
from tracjo.perm.apps import insert_default_permissions
from tracjo.tickets.apps import insert_default_data
from tracjo.tickets.web_ui import TicketModule
from tracjo.web.testing import MockPerm, MockRequest

# The browser of the wiki scenarios, which PORTING.md plans to move to
# tracjo/web/testing.py: until then it is taken from there.
from tracjo.wiki.tests.test_functional import Browser as _Browser
from tracjo.wiki.tests.test_functional import Form as _Form
from tracjo.wiki.tests.test_functional import (
    random_page,
    random_sentence,
    random_word,
)

__all__ = [
    "Browser",
    "FunctionalTester",
    "internal_error",
    "make_request",
    "process_request",
    "regex_owned_by",
    "render",
    "set_config",
    "setup_functional_environment",
]

#: What the error page of an internal error says.
internal_error = "Trac detected an internal error:"


def make_request(**kwargs):
    """Return a request by somebody who is allowed everything when no user
    is named, as the ``MockRequest`` of Trac's tests is."""
    request = MockRequest(**kwargs)
    if "authname" not in kwargs:
        request.perm = MockPerm()
    return request


def process_request(request):
    """Have the ticket pages handle `request`: through the view of its URL
    (Trac's ``match_request``, then ``process_request``), or directly when
    the URL is not one of theirs (Trac's tests often leave the default
    ``/`` and pass the ticket ``id`` as an argument).

    Returns the response.
    """
    match = resolve(request.path_info)
    if getattr(match.func, "handler", None) is TicketModule:
        return match.func(request, *match.args, **match.kwargs)
    return TicketModule().process_request(request)


def data_of(response):
    """The template data of a response, or `None` for a redirect (Trac's
    ``RequestDone``)."""
    if isinstance(response, HttpResponseRedirect):
        return None
    return response.context_data


def render(response):
    """The content of a response, rendered if it is a template response."""
    if hasattr(response, "render"):
        response.render()
    if response.streaming:
        return b"".join(response.streaming_content).decode("utf-8")
    return response.content.decode("utf-8")


def regex_owned_by(username):
    return f"(Owned by:(<[^>]*>|\\n| )*{username})"


class Form(_Form):
    """A form of the current page. A form sent with ``GET`` to an action
    with a fragment (``action="#comment"``) goes to the URL of the action
    with the query, then the fragment, as in a browser.

    As with twill's ``formvalue``, the value ``+value`` or ``-value`` given
    to a group of checkboxes checks or unchecks the one of that value and
    leaves the others as they are."""

    def __init__(self, browser, form):
        super().__init__(browser, form)
        self.toggles = {}

    def set(self, name, value):
        field = self.field(name)
        if (
            field.get("type") == "checkbox"
            and isinstance(value, str)
            and value[:1] in ("+", "-")
        ):
            self.toggles.setdefault(field["name"], {})[value[1:]] = value[0] == "+"
            return
        super().set(name, value)

    def data(self, button=None):
        if not self.toggles:
            return super().data(button)
        fields = []
        for field in self.fields:
            toggles = self.toggles.get(field.get("name"), {})
            checked = toggles.get(field.get("value", "on"))
            if field.get("type") == "checkbox" and checked is not None:
                field = dict(field)
                if checked:
                    field["checked"] = "checked"
                else:
                    field.pop("checked", None)
            fields.append(field)
        saved, self.fields = self.fields, fields
        try:
            return super().data(button)
        finally:
            self.fields = saved

    def submit(self, button=None):
        if self.attrs.get("method", "get").lower() == "post":
            return super().submit(button)
        data = self.data(button)
        action = urllib.parse.urljoin(
            self.browser.url, html.unescape(self.attrs.get("action") or "")
        )
        url, fragment = urllib.parse.urldefrag(action)
        url = url.partition("?")[0]
        if data:
            url += "?" + urllib.parse.urlencode(data)
        if fragment:
            url += "#" + fragment
        return self.browser.go(url)


class Browser(_Browser):
    """The browser of the wiki scenarios, with what the ticket scenarios
    ask of theirs:

    - the fragment of the URL is kept over a redirect to a URL without one,
      as browsers do: the form creating a ticket is sent to
      ``/newticket#ticket`` and the browser ends on ``/ticket/1#ticket``;
    - forms sent with ``GET`` keep the fragment of their action (`Form`);
    - links are found by their text or their URL (``tc.follow``);
    - the target of a link can be downloaded (``tc.download_link``).
    """

    def form(self, name):
        form = super().form(name)
        return Form(self, {"attrs": form.attrs, "fields": form.fields})

    def form_of(self, button):
        form = super().form_of(button)
        return Form(self, {"attrs": form.attrs, "fields": form.fields})

    def _load(self, response, url):
        fragment = urllib.parse.urldefrag(url).fragment
        redirected = response.status_code in (301, 302, 303)
        html = super()._load(response, url)
        if redirected and fragment and "#" not in self.url:
            self.url += "#" + fragment
        return html

    def _find_link(self, regex):
        pattern = re.compile(regex)
        for href, text in self._links:
            if href is not None and (pattern.search(text) or pattern.search(href)):
                return href
        raise AssertionError(f"no link matching {regex!r} on {self.url}")

    def follow(self, regex):
        """Follow the first link whose text or URL matches `regex`."""
        return self.go(urllib.parse.urljoin(self.url, self._find_link(regex)))

    def download_link(self, regex):
        """Download the target of the first link whose text or URL matches
        `regex`, without leaving the page: return the status code and the
        content."""
        url = urllib.parse.urljoin(self.url, self._find_link(regex))
        response = self.client.get(url, follow=True)
        if response.streaming:
            content = b"".join(response.streaming_content)
        else:
            content = response.content
        return response.status_code, content


# -- the functional scenarios


def set_config(section, name, value):
    """Change the configuration of the environment (the functional tests'
    ``env.config.set`` and ``env.config.save``)."""
    config.set(section, name, value)
    config.save()


def setup_functional_environment(settings, tmp_path):
    """A new environment, as Trac's functional tests create it: the ticket
    data and the permissions of a new environment, the basic workflow,
    Trac's default permission policies, and the users ``admin``, who has
    ``TRAC_ADMIN``, ``user`` and ``joe``.

    The workflow is the one loaded by the ``basic_workflow`` fixture: it is
    saved, as the requests of the browser read the configuration again.
    """
    settings.MEDIA_ROOT = tmp_path / "files"
    insert_default_data()
    insert_default_permissions()
    config.save()
    for username in ("admin", "user", "joe"):
        User.objects.get_or_create(username=username)
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")


class FunctionalTester:
    """The helpers of Trac's ``FunctionalTester`` that the ticket scenarios
    use, driving a `Browser`, under their names."""

    def __init__(self, tc):
        self.tc = tc
        self.ticketcount = 0

    def login(self, username):
        """Log in as `username`, whose account is created if needed."""
        self.tc.client.force_login(User.objects.get_or_create(username=username)[0])

    def logout(self):
        self.tc.client.logout()

    def go_to_front(self):
        """Surf to the front page."""
        self.tc.go("/")

    def go_to_url(self, url):
        self.tc.go(url)
        self.tc.assert_url(url, regexp=False)

    def go_to_ticket(self, ticketid=None):
        """Surf to the page for the given ticket ID, or to the NewTicket page
        if `ticketid` is not specified or is `None`. If `ticketid` is
        specified, it assumes the ticket exists."""
        if ticketid is not None:
            ticket_url = f"/ticket/{ticketid}"
        else:
            ticket_url = "/newticket"
        self.go_to_url(ticket_url)

    def go_to_timeline(self):
        """Surf to the timeline page."""
        self.tc.go("/timeline")

    def create_ticket(self, summary=None, info=None):
        """Create a new (random) ticket in the test environment.  Returns
        the new ticket number.

        :param summary:
            may optionally be set to the desired summary
        :param info:
            may optionally be set to a dictionary of field value pairs for
            populating the ticket.  ``info['summary']`` overrides summary.

        `summary` and `description` default to randomly-generated values.
        """
        info = dict(info or {})
        tc = self.tc
        self.go_to_front()
        tc.follow(r"\bNew Ticket\b")
        tc.notfind(internal_error)
        if summary is None:
            summary = random_sentence(5)
        form = tc.form("propertyform")
        form.set("field_summary", summary)
        form.set("field_description", random_page())
        if "owner" in info:
            form.set("action", "create_and_assign")
            form.set("action_create_and_assign_reassign_owner", info.pop("owner"))
        for field, value in info.items():
            form.set(f"field_{field}", value)
        form.submit("submit")
        tc.notfind(internal_error)
        # we should be looking at the newly created ticket
        tc.assert_url(f"/ticket/{self.ticketcount + 1}#ticket", regexp=False)
        # Increment self.ticketcount /after/ we've verified that the ticket
        # was created so a failure does not trigger spurious later
        # failures.
        self.ticketcount += 1

        return self.ticketcount

    def add_comment(self, ticketid, comment=None):
        """Adds a comment to the given ticket ID, assumes ticket exists."""
        self.go_to_ticket(ticketid)
        if comment is None:
            comment = random_sentence()
        self.tc.submit("submit", "propertyform", comment=comment)
        # Verify we're where we're supposed to be.
        self.tc.assert_url(f"/ticket/{ticketid}(?:#comment:.*)?$")
        return comment

    def attach_file_to_ticket(
        self, ticketid, data=None, filename=None, description=None, replace=False
    ):
        """Attaches a file to the given ticket id, with random data if none is
        provided.  Assumes the ticket exists.
        """
        tc = self.tc
        self.go_to_ticket(ticketid)
        # tc.toggle_foldable('#attachments .foldable'): folding is a script.
        if data is None:
            data = random_page()
        if description is None:
            description = random_sentence()
        if filename is None:
            filename = random_word()

        tc.submit("attachfilebutton", "attachfile")
        tc.assert_url(f"/attachment/ticket/{ticketid}/?action=new", regexp=False)
        form = tc.form("attachment")
        form.set_file("attachment", filename, data.encode("utf-8"))
        form.set("description", description)
        if replace:
            form.set("replace", True)
        form.submit()
        tc.assert_url(f"/attachment/ticket/{ticketid}/", regexp=False)

        return filename
