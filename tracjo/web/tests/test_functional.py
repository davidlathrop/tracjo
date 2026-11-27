"""The scenarios of ``trac/tests/functional/testcases.py``, played with the
browser of `tracjo.web.testing` (Django's test client, real CSRF checks,
forms filled in and sent as a browser does).

The environment is that of Trac's functional tests (see
`setup_functional_environment`): ``admin``, who has ``TRAC_ADMIN``, is
logged in, and the log is written to ``log/trac.log`` at the ``INFO``
level.

Elsewhere: ``TestAboutPage`` is `tracjo.web.tests.test_views.test_about_page`,
``TestAttachmentNonexistentParent`` is in `tracjo.wiki.tests.test_functional`.

Deviations from Trac's scenarios:

- The views raising errors (``RaiseExceptionPlugin`` in Trac, a plugin file
  written to the environment) are served by the URLconf of this module.
- ``TestErrorPage`` does not look for the forms that report an internal
  error on trac.edgewall.org or on trac-hacks.org: Tracjo does not offer to
  file errors there (docs/PORTING.md, notes). ``RegressionTestTicket11434``,
  which checks only the trac-hacks.org form of a plugin's error, is not
  ported for the same reason.
- ``RegressionTestTicket5572`` is empty in Trac (a reminder to test the
  configuration of the progress bars): there is nothing to port.
- ``RegressionTestTicket3663`` is not ported: Trac answers 404 "Invalid
  URL encoding" to a path that is not UTF-8, which it decodes itself.
  Django's request decodes the path: it percent-encodes the invalid bytes
  again (``/wiki/%E9t%E9`` is the page ``%E9t%E9``, as ``/wiki/%25E9t%25E9``
  is) and does not keep the bytes the server received, so the two cannot be
  told apart. Its second request, an invalid ``SCRIPT_NAME``, is about
  Trac's multi-project setup.
- Users log in with the login form, where Trac's tester uses HTTP
  authentication.
- Django writes ``'`` as ``&#x27;`` in HTML, where Trac writes ``&#39;``.
"""

import logging

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import include, path

from tracjo.accounts.models import User
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.log import LOGGER_NAME, reset_log
from tracjo.tickets.default_workflow import load_workflow_config_snippet
from tracjo.tickets.tests.web_ui_helpers import (
    FunctionalTester,
    internal_error,
    setup_functional_environment,
)
from tracjo.utils.html import tag
from tracjo.web.testing import Browser, random_page, random_sentence, random_word

pytestmark = pytest.mark.django_db


# -- the views of Trac's ``RaiseExceptionPlugin``


def raise_exception(request):
    if request.args.get("type") == "tracerror":
        if request.args.get("div"):
            raise TracError(tag.div("The message in a div", class_="message"))
        elif request.args.get("p"):
            raise TracError(tag.p("The message in a p", class_="message"))
        elif request.args.get("i"):
            raise TracError(
                tag("The message with ", tag.span("inline span"), " element")
            )
        else:
            raise TracError("The plaintext message")
    else:
        raise Exception


# Django looks for the error handlers in the root URLconf only.
from tracjo.conf.urls import (  # noqa: E402, F401
    handler400,
    handler403,
    handler404,
    handler500,
)

urlpatterns = [
    path("raise-exception", raise_exception),
    path("", include("tracjo.conf.urls")),
]


# -- the environment and the tester


@pytest.fixture(autouse=True)
def environment(settings, tmp_path):
    """A new environment, as Trac's functional tests create it, logging to
    ``log/trac.log`` at the ``INFO`` level."""
    load_workflow_config_snippet(config, "basic-workflow.ini")
    setup_functional_environment(settings, tmp_path)
    settings.TRACJO_ENV_DIR = tmp_path
    (tmp_path / "log").mkdir()
    config.set("logging", "log_type", "file")
    config.set("logging", "log_level", "INFO")
    config.save()
    logger = logging.getLogger(LOGGER_NAME)
    level, handlers = logger.level, logger.handlers[:]
    yield
    reset_log()
    assert (logger.level, logger.handlers) == (level, handlers)


class GeneralTester(FunctionalTester):
    """Trac's ``FunctionalTester``: the helpers of the ticket scenarios,
    and those of the scenarios here."""

    def login(self, username):
        """Log in as `username` with the login form; the account is
        created if needed, with the user name as password."""
        user = User.objects.get_or_create(username=username)[0]
        if not user.check_password(username):
            user.set_password(username)
            user.save()
        self.tc.go("/login")
        self.tc.submit(formname="trac-login", username=username, password=username)
        assert self.tc.client.session.get("_auth_user_id") == str(user.pk)

    def logout(self):
        self.tc.submit(formname="logout")

    def attach_file_to_ticket(
        self,
        ticketid,
        data=None,
        filename=None,
        description=None,
        replace=False,
        content_type=None,
    ):
        """Attaches a file to the given ticket id, with random data if none is
        provided.  Assumes the ticket exists.
        """
        tc = self.tc
        self.go_to_ticket(ticketid)
        if data is None:
            data = random_page()
        if description is None:
            description = random_sentence()
        if filename is None:
            filename = random_word()

        tc.submit("attachfilebutton", "attachfile")
        tc.assert_url(f"/attachment/ticket/{ticketid}/?action=new", regexp=False)
        form = tc.form("attachment")
        form.files["attachment"] = SimpleUploadedFile(
            filename, data.encode("utf-8"), content_type or "text/plain"
        )
        form.set("description", description)
        if replace:
            form.set("replace", True)
        form.submit()
        tc.assert_url(f"/attachment/ticket/{ticketid}/", regexp=False)

        return filename


@pytest.fixture
def tc():
    """The browser; internal errors are shown, not raised."""
    return Browser(Client(enforce_csrf_checks=True, raise_request_exception=False))


@pytest.fixture
def tester(tc):
    """The tester, with its browser logged in as ``admin``."""
    tester = GeneralTester(tc)
    tester.login("admin")
    return tester


# -- the scenarios


@pytest.mark.urls(__name__)
def test_error_page(tester, tc):
    """Validate the error page."""
    tc.go("/raise-exception")
    tc.find(internal_error)

    tc.go("/raise-exception?type=tracerror&div=true")
    tc.notfind(internal_error)
    tc.find(
        '<h1>Trac Error</h1>[ \t\n]+<div class="message">The message in a div</div>'
    )

    tc.go("/raise-exception?type=tracerror&p=true")
    tc.notfind(internal_error)
    tc.find('<h1>Trac Error</h1>[ \t\n]+<p class="message">The message in a p</p>')

    tc.go("/raise-exception?type=tracerror&i=true")
    tc.notfind(internal_error)
    tc.find(
        "<h1>Trac Error</h1>[ \t\n]+"
        '<p class="message">The message with '
        "<span>inline span</span> element</p>"
    )

    tc.go("/raise-exception?type=tracerror")
    tc.find('<h1>Trac Error</h1>[ \t\n]+<p class="message">The plaintext message</p>')


def test_regression_ticket3833(tester, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/3833"""
    trac_log = tmp_path / "log" / "trac.log"
    log = logging.getLogger(LOGGER_NAME)

    def get_trac_environment():
        # A request applies the configuration saved since the last one.
        tester.go_to_front()
        assert trac_log.is_file()

    def read_log_file(offset):
        for handler in log.handlers:
            handler.flush()
        with open(trac_log, "rb") as fd:
            fd.seek(offset)
            return str(fd.read(), "utf-8")

    # Verify that file logging is enabled as info level.
    get_trac_environment()
    log_size = trac_log.stat().st_size
    log.info("RegressionTestTicket3833 info1")
    info1 = "RegressionTestTicket3833 info1"
    log_content = read_log_file(log_size)
    assert config.get("logging", "log_level") == "INFO"
    assert info1 in log_content

    # Verify that info level is not logged at warning level.
    config.set("logging", "log_level", "WARNING")
    config.save()
    get_trac_environment()
    log_size = trac_log.stat().st_size
    info2 = "RegressionTestTicket3833 info2"
    warn2 = "RegressionTestTicket3833 warn2"
    log.info(info2)
    log.warning(warn2)
    log_content = read_log_file(log_size)
    assert config.get("logging", "log_level") == "WARNING"
    assert info2 not in log_content
    assert warn2 in log_content

    # Revert to info level logging.
    config.set("logging", "log_level", "INFO")
    config.save()
    get_trac_environment()
    log_size = trac_log.stat().st_size
    info3 = "RegressionTestTicket3833 info3"
    warn3 = "RegressionTestTicket3833 warn3"
    log.info(info3)
    log.warning(warn3)
    log_content = read_log_file(log_size)
    assert config.get("logging", "log_level") == "INFO"
    assert info3 in log_content
    assert warn3 in log_content


def test_regression_ticket7209(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/7209"""
    ticketid = tester.create_ticket()
    tester.create_ticket()
    tester.add_comment(ticketid)
    tester.attach_file_to_ticket(
        ticketid, filename="hello.txt", description="Preserved Descr"
    )
    tester.go_to_ticket(ticketid)
    tc.find("Preserved Descr")
    # Now replace the existing attachment, and the description should come
    # through.
    tester.attach_file_to_ticket(
        ticketid, filename="hello.txt", description="", replace=True
    )
    tester.go_to_ticket(ticketid)
    tc.find("Preserved Descr")

    tester.attach_file_to_ticket(
        ticketid, filename="blah.txt", description="Second Attachment"
    )
    tester.go_to_ticket(ticketid)
    tc.find("Second Attachment")

    # This one should get a new description when it's replaced
    # (Second->Other)
    tester.attach_file_to_ticket(
        ticketid, filename="blah.txt", description="Other Attachment", replace=True
    )
    tester.go_to_ticket(ticketid)
    tc.find("Other Attachment")
    tc.notfind("Second Attachment")


def test_regression_ticket9880(tester):
    """Test for regression of https://trac.edgewall.org/ticket/9880

    Upload of a file which the browsers associates a Content-Type
    of multipart/related (e.g. an .mht file) should succeed.
    """
    ticketid = tester.create_ticket()
    tester.create_ticket()
    tester.attach_file_to_ticket(
        ticketid,
        filename="hello.mht",
        content_type="multipart/related",
        data="""
Well, the actual content of the file doesn't matter, the problem is
related to the "multipart/..." content_type associated to the file.
See also http://bugs.python.org/issue15564.
""",
    )


def test_regression_ticket6318(tester, tc):
    """Regression test for non-ascii usernames (#6318)"""
    # first do a logout, otherwise we might end up logged in as
    # admin again, as this is the first thing the tester does.
    # ... but even before that we need to make sure we're coming
    # from a valid URL, which is not the case if we're just coming
    # from the above test! ('/wiki/\xE9t\xE9')
    tester.go_to_front()
    tester.logout()
    # also test a regular ascii user name
    tester.login("user")
    tester.go_to_front()
    tester.logout()
    # now test utf-8 user name
    tester.login("joé")
    tester.go_to_front()
    # when failed to retrieve session, FakeSession() and FakePerm()
    # are used and the req.perm has no permissions.
    tc.notfind(internal_error)
    tc.notfind("You don&#x27;t have the required permissions")
    tester.logout()
    # finally restore expected 'admin' login
    tester.login("admin")


def test_regression_ticket11503a(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/11503 a"""
    tc.go("/notf%C5%91und/")
    tc.notfind(internal_error)
    tc.assert_url("/notf%C5%91und", regexp=False)

    tc.go("/notf%C5%91und/?type=def%C3%A9ct")
    tc.notfind(internal_error)
    tc.assert_url("/notf%C5%91und?type=def%C3%A9ct", regexp=False)

    tc.go("/notf%C5%91und/%252F/?type=%252F")
    tc.notfind(internal_error)
    tc.assert_url("/notf%C5%91und/%252F?type=%252F", regexp=False)


def test_regression_ticket11503b(tester, tc):
    """Test for regression of https://trac.edgewall.org/ticket/11503 b"""
    config.set("mainnav", "wiki.href", "/wiki/SändBõx?action=history&blah=%252F")
    config.save()

    tester.go_to_front()
    tc.notfind(internal_error)
    tc.find(r' href="/wiki/S%C3%A4ndB%C3%B5x\?action=history&amp;blah=%252F"')
