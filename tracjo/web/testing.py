"""Helpers for tests of the web pages.

- `MockRequest` and `MockPerm` give requests to views and components as
  Trac's tests give them (Trac's ``MockRequest`` and ``MockPerm``).
- `Browser` plays Trac's functional scenarios with Django's test client,
  filling in and submitting forms as a browser does; `random_page` and
  the other text generators are those of the scenarios
  (``trac.tests.contentgen``).
"""

import html
import itertools
import random
import re
import urllib.parse
from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory
from django.urls import set_script_prefix

from tracjo.accounts.prefs import RequestPreferences
from tracjo.core.testing import reset_static_storage
from tracjo.perm.api import PermissionCache

from .main import RequestDispatcher
from .middleware import TracRequestMiddleware

__all__ = [
    "Browser",
    "Form",
    "KnownDifference",
    "MockPerm",
    "MockRequest",
    "known_difference",
    "random_page",
    "random_sentence",
    "random_unique_camel",
    "random_word",
]


class MockPerm:
    """Fake permission cache granting everything (Trac's ``MockPerm``):
    ``request.perm = MockPerm()``."""

    username = ""

    #: Django templates call callable variables; this object is one, but
    #: must be used as is.
    do_not_call_in_templates = True

    def has_permission(self, action, realm_or_resource=None, id=False, version=False):
        return True

    __contains__ = has_permission

    def __call__(self, realm_or_resource, id=False, version=False):
        return self

    def require(
        self, action, realm_or_resource=None, id=False, version=False, message=None
    ):
        pass

    assert_permission = require


def MockRequest(
    authname="anonymous",
    args=None,
    arg_list=None,
    path_info="/",
    method="GET",
    language=None,
    lc_time=None,
    tz=None,
    remote_addr="127.0.0.1",
    headers=None,
    script_name="",
):
    """Return a request prepared as the middleware prepares real ones,
    with ``authname``, ``perm``, ``prefs``, ``href``, ``args``, ``chrome``,
    ``locale``, ``lc_time`` and ``tz``.

    :param authname: the user making the request; the account is created
        if needed (which requires database access)
    :param args: the request parameters, as a dict (values may be lists)
    :param arg_list: the request parameters, as a list of pairs
    :param language, lc_time, tz: user preferences to set beforehand
    """
    data = []
    for name, value in (args or {}).items():
        values = value if isinstance(value, (list, tuple)) else [value]
        data.extend((name, v) for v in values)
    data.extend(arg_list or [])
    params = {}
    for name, value in data:
        params.setdefault(name, []).append(value)

    factory = RequestFactory(REMOTE_ADDR=remote_addr, headers=headers)
    if script_name:
        factory.defaults["SCRIPT_NAME"] = script_name
    # What Django's handlers do for a real request. The test suite resets
    # the prefix after each test (see `tracjo.core.testing`).
    set_script_prefix(script_name.rstrip("/") + "/")
    reset_static_storage()
    make = getattr(factory, method.lower())
    request = make(path_info, params)

    request.session = SessionStore()
    request._messages = FallbackStorage(request)
    if authname and authname != "anonymous":
        request.user, _created = get_user_model().objects.get_or_create(
            username=authname
        )
    else:
        request.user = AnonymousUser()
    request.authname = authname or "anonymous"
    request.perm = PermissionCache(request.authname)
    request.prefs = RequestPreferences(request)
    for key, value in (("language", language), ("lc_time", lc_time), ("tz", tz)):
        if value:
            request.prefs[key] = value

    TracRequestMiddleware.prepare(request, RequestDispatcher())
    return request


# -- the browser of the functional scenarios


class KnownDifference(AssertionError):
    """A page is what a functional scenario of Trac expects, but for
    differences whose cause is outside the code the scenario tests (see
    `Browser.known_differences`)."""


def known_difference(*reasons, condition=True):
    """Mark a scenario that ends with `KnownDifference`: a strict expected
    failure for the `reasons` given (``@known_difference(REASON)``)."""
    import pytest

    return pytest.mark.xfail(
        condition, reason="; ".join(reasons), raises=KnownDifference, strict=True
    )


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
    """A form of the current page, filled in as in a browser (`Browser.form`
    and `Browser.form_of` return them)."""

    def __init__(self, browser, form):
        self.browser = browser
        self.attrs = form["attrs"]
        self.fields = form["fields"]
        self.values = {}
        self.toggles = {}
        self.files = {}

    def field(self, name):
        """The field whose name or id is `name`."""
        for field in self.fields:
            if name in (field.get("name"), field.get("id")):
                return field
        raise AssertionError(f"no field {name!r} in the form {self.attrs}")

    def set(self, name, value):
        """Set the value of a field (``tc.formvalue``): a string, or for a
        checkbox a boolean, the value of the box to check, or a list of
        values to check in a group of boxes.

        As with twill's ``formvalue``, ``+value`` or ``-value`` given to a
        group of checkboxes checks or unchecks the box of that value and
        leaves the others as they are.
        """
        field = self.field(name)
        if (
            field.get("type") == "checkbox"
            and isinstance(value, str)
            and value[:1] in ("+", "-")
        ):
            self.toggles.setdefault(field["name"], {})[value[1:]] = value[0] == "+"
            return
        self.values[field["name"]] = value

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
                toggled = None
                if kind == "checkbox":
                    toggled = self.toggles.get(name, {}).get(value)
                if name in self.values:
                    wanted = self.values[name]
                    checked = wanted is True or wanted == value
                    if kind == "checkbox" and isinstance(wanted, list):
                        checked = value in wanted
                elif toggled is not None:
                    checked = toggled
                else:
                    checked = "checked" in field
                if checked:
                    data.append((name, value))
            elif kind != "file":
                data.append((name, self.values.get(name, field.get("value", ""))))
        return data

    def submit(self, button=None):
        """Submit the form, with a click on `button` if given, and load
        the page that the browser ends on. A form sent with ``GET`` to an
        action with a fragment (``action="#comment"``) goes to the URL of
        the action with the query, then the fragment, as in a browser."""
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
        url, fragment = urllib.parse.urldefrag(action)
        url = url.partition("?")[0]
        if data:
            url += "?" + urllib.parse.urlencode(data)
        if fragment:
            url += "#" + fragment
        return self.browser.go(url)


class Browser:
    """The browser of Trac's functional scenarios (twill's ``tc``), on
    Django's test client: it loads a page, fills in one of its forms and
    submits it as a browser does, with the CSRF token of the form (the
    client enforces the checks unless another client is given), and
    follows the redirects. Its methods are the twill commands of the
    scenarios::

        tc = Browser()
        tc.client.force_login(User.objects.get(username="admin"))
        tc.go("/wiki/SandBox")
        tc.submit(formname="modifypage")
        tc.submit("save", "edit", text="Some text", comment="A comment")
        tc.assert_url("/wiki/SandBox", regexp=False)
        tc.find("Some text")

    As in a browser, the fragment of a URL is kept over a redirect to a URL
    without one: the form creating a ticket is sent to
    ``/newticket#ticket`` and the browser ends on ``/ticket/1#ticket``.

    `known_differences` maps what a scenario looks for (a regular
    expression given to `find`) to ``(substitute, reason)``: what the page
    has in its place, and why. When `allow_differences` is set (for a
    scenario marked with `known_difference`), `find` accepts the substitute
    and records the reason, and `check_differences`, at the end of the
    scenario, raises `KnownDifference`; `notfind` always checks that the
    substitute is not there either.
    """

    def __init__(self, client=None, known_differences=None):
        self.client = client or Client(enforce_csrf_checks=True)
        self.url = None
        self.html = ""
        self.response = None
        self.known_differences = known_differences or {}
        #: Whether `find` may accept the `known_differences`.
        self.allow_differences = False
        self.differences = []
        self._forms = []
        self._links = []

    def go(self, url):
        """Load the page at `url` (``tc.go``)."""
        return self._load(self.client.get(url), url)

    def reload(self):
        """Load the current page again (``tc.reload``)."""
        return self.go(self.url)

    def _load(self, response, url):
        fragment = urllib.parse.urldefrag(url).fragment
        redirected = False
        while response.status_code in (301, 302, 303):
            redirected = True
            url = response.url
            response = self.client.get(url)
        if redirected and fragment and "#" not in url:
            url += "#" + fragment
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
        if re.search(regex, self.html, flags):
            return
        if self.allow_differences and regex in self.known_differences:
            substitute, reason = self.known_differences[regex]
            if re.search(substitute, self.html, flags):
                self.known_difference(reason)
                return
        raise AssertionError(f"{regex!r} not found on {self.url}")

    def notfind(self, regex, flags=0):
        """Check that the page doesn't match `regex` (``tc.notfind``)."""
        assert not re.search(regex, self.html, flags), (regex, self.url)
        if regex in self.known_differences:
            substitute, _reason = self.known_differences[regex]
            assert not re.search(substitute, self.html, flags), (regex, self.url)

    def known_difference(self, reason):
        """Record a difference with Trac's page, for `check_differences`."""
        assert self.allow_differences, "the scenario must be a known_difference"
        if reason not in self.differences:
            self.differences.append(reason)

    def check_differences(self):
        """Raise `KnownDifference` if differences were recorded."""
        if self.differences:
            raise KnownDifference("; ".join(self.differences))

    def assert_url(self, url, regexp=True):
        """Check the URL of the page (``tc.url``)."""
        if regexp:
            assert re.match(url, self.url), (url, self.url)
        else:
            assert self.url == url, (url, self.url)

    def _find_link(self, regex):
        pattern = re.compile(regex)
        for href, text in self._links:
            if href is not None and (pattern.search(text) or pattern.search(href)):
                return href
        raise AssertionError(f"no link matching {regex!r} on {self.url}")

    def follow(self, regex):
        """Follow the first link whose text or URL matches `regex`
        (``tc.follow``)."""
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
