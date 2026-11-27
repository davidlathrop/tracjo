# ruff: noqa: E501 - the test data is kept as it is in Trac
"""Tests of the commit ticket updater (ported from
``tracopt/ticket/tests/commit_updater.py``).

Trac's tests call the listener methods of the component with mock
repositories and changesets; so do the ported ones. The tests after
``test_commands_refs`` and after the macro cases have no counterpart in
Trac: they check the signals, the commands, the permission checks, the
notifications, and the whole path from a commit in a Git repository
(through the ``changeset added`` command of the hooks) to the ticket page.
"""

import io
import logging
import textwrap
from datetime import datetime

import pytest
from django.core.management import call_command
from django.test import Client

from tracjo.contrib.ticket.commit_updater import (
    CommitTicketReferenceMacro,
    CommitTicketUpdater,
)
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.notification.api import NotificationSystem
from tracjo.notification.testing import Outbox, parse_smtp_message
from tracjo.perm.api import PermissionSystem
from tracjo.tickets.apps import insert_default_data
from tracjo.tickets.models import Ticket
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol.api import Repository, RepositoryManager
from tracjo.versioncontrol.signals import changeset_added, changeset_modified
from tracjo.versioncontrol.tests.conftest import (  # noqa: F401 - a fixture
    add_git_repository,
    git_environment,
)
from tracjo.versioncontrol.tests.helpers import Mock
from tracjo.wiki.testing import run_wikisyntax_test, wikisyntax_test_cases
from tracjo.wiki.tests.test_functional import random_sentence

pytestmark = pytest.mark.django_db

log = logging.getLogger("tracjo.test")
smtpd = Outbox()


@pytest.fixture
def commit_updater():
    """The components of the module enabled, as Trac's ``EnvironmentStub``
    enables ``tracopt.ticket.commit_updater.*``."""
    registry.enable_component("tracjo.contrib.ticket.commit_updater")


# -- CommitTicketUpdaterTestCase


@pytest.fixture
def env(commit_updater):
    config.set("ticket", "commit_ticket_update_check_perms", False)


@pytest.fixture
def repos():
    return Mock(
        Repository,
        "repos1",
        {"name": "repos1", "id": 1},
        log,
        normalize_rev=lambda rev: 1,
    )


@pytest.fixture
def updater(env):
    return CommitTicketUpdater()


def make_tickets(num):
    return [
        insert_ticket(reporter="someone", summary=random_sentence()) for _ in range(num)
    ]


def make_changeset(repos, message, rev=1, author="joe", date=None):
    if date is None:
        date = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    return Mock(repos=repos, rev=rev, message=message, author=author, date=date)


def test_changeset_added(repos, updater):
    tickets = make_tickets(1)
    message = "This is the first comment. Refs #1."
    chgset = make_changeset(repos, message)
    updater.changeset_added(repos, chgset)
    changes = tickets[0].get_change(cnum=1)
    assert changes["fields"]["comment"]["new"] == textwrap.dedent(
        """\
        In [changeset:"1/repos1" 1/repos1]:
        {{{#!CommitTicketReference repository="repos1" revision="1"
        This is the first comment. Refs #1.
        }}}"""
    )


def test_changeset_added_multiline_comment(repos, updater):
    tickets = make_tickets(1)
    message = "This is a multiline comment.\n\nIt is multiline.\n\nRefs #1."
    chgset = make_changeset(repos, message)
    updater.changeset_added(repos, chgset)
    changes = tickets[0].get_change(cnum=1)
    assert changes["fields"]["comment"]["new"] == textwrap.dedent(
        """\
        In [changeset:"1/repos1" 1/repos1]:
        {{{#!CommitTicketReference repository="repos1" revision="1"
        This is a multiline comment.

        It is multiline.

        Refs #1.
        }}}"""
    )


def test_changeset_modified(repos, updater):
    tickets = make_tickets(2)
    message = "This is the first comment. Refs #1."
    old_chgset = make_changeset(repos, message)
    message = "This is the first comment after an edit. Refs #1, #2."
    new_chgset = make_changeset(
        repos, message, date=datetime(2001, 1, 2, 1, 1, 1, 0, utc)
    )
    updater.changeset_added(repos, old_chgset)
    updater.changeset_modified(repos, new_chgset, old_chgset)
    changes = tickets[0].get_change(cnum=1)
    assert changes["fields"]["comment"]["new"] == textwrap.dedent(
        """\
        In [changeset:"1/repos1" 1/repos1]:
        {{{#!CommitTicketReference repository="repos1" revision="1"
        This is the first comment. Refs #1.
        }}}"""
    )
    changes = tickets[1].get_change(cnum=1)
    assert changes["fields"]["comment"]["new"] == textwrap.dedent(
        """\
        In [changeset:"1/repos1" 1/repos1]:
        {{{#!CommitTicketReference repository="repos1" revision="1"
        This is the first comment after an edit. Refs #1, #2.
        }}}"""
    )


def test_commands_refs(repos, updater):
    commands = {
        (1,): "Refs #1",
        (2,): "refs #2",
        (3,): "refs ticket:3#comment:1",
        (4, 5): "refs ticket:4#comment:description and ticket:5#comment:1",
    }
    tickets = make_tickets(5)

    for rev, (tkts, cmd) in enumerate(commands.items(), start=1):
        message = f"This is the first comment. {cmd}."
        chgset = make_changeset(repos, message, rev=rev)

        updater.changeset_added(repos, chgset)
        comment = updater.make_ticket_comment(repos, chgset)

        for tkt in tkts:
            change = tickets[tkt - 1].get_change(cnum=1)
            assert change["fields"]["comment"]["new"] == comment


# -- The macro (Trac's MACRO_TICKET_TEST_CASES and MACRO_NEWTICKET_TEST_CASES)


def macro_setup(tc):
    insert_ticket(summary="the summary", status="new")

    def _get_repository(reponame):
        return Mock(get_changeset=_get_changeset, resource=None)

    def _get_changeset(rev=None):
        return Mock(message="the message. refs #1.  ", rev=rev)

    RepositoryManager().get_repository = _get_repository


MACRO_TICKET_TEST_CASES = """\
============================== No arguments
[[CommitTicketReference]]
------------------------------
<p>
</p><div class="message"><p>
the message. refs <a class="new ticket" href="/ticket/1" title="#1: the summary (new)">#1</a>.  <br />
</p>
</div><p>
</p>
------------------------------
"""


MACRO_NEWTICKET_TEST_CASES = """\
============================== No arguments
[[CommitTicketReference]]
------------------------------
<p>
<p class="hint">(The changeset message doesn't reference this ticket)</p>
</p>
------------------------------
"""


@pytest.mark.parametrize(
    "case",
    wikisyntax_test_cases(
        MACRO_TICKET_TEST_CASES, macro_setup, __file__, context=("ticket", 1)
    ),
)
def test_macro_ticket(commit_updater, case):
    run_wikisyntax_test(case)


@pytest.mark.parametrize(
    "case",
    wikisyntax_test_cases(
        MACRO_NEWTICKET_TEST_CASES, macro_setup, __file__, context=("ticket", None)
    ),
)
def test_macro_newticket(commit_updater, case):
    run_wikisyntax_test(case)


# -- Not in Trac's tests


def test_macro_without_wiki_formatting(commit_updater):
    """With ``[changeset] wiki_format_messages`` disabled, the message is
    shown as preformatted text."""
    from tracjo.web.chrome import web_context
    from tracjo.web.testing import MockPerm, MockRequest
    from tracjo.wiki.formatter import format_to_html

    insert_ticket(summary="the summary")
    config.set("changeset", "wiki_format_messages", False)
    req = MockRequest()
    req.perm = MockPerm()
    context = web_context(req, "ticket", 1)
    html = str(
        format_to_html(
            context,
            '{{{#!CommitTicketReference repository="nothere" revision="1"\n'
            "The <message>, refs #1.\n}}}",
        )
    )
    # No such repository: the content of the processor is the message.
    assert '<pre class="message">The &lt;message&gt;, refs #1.\n</pre>' in html


def test_macro_description(commit_updater):
    macro = CommitTicketReferenceMacro()
    assert list(macro.get_macros()) == ["CommitTicketReference"]
    domain, description = macro.get_macro_description("CommitTicketReference")
    assert domain == "messages"
    assert description.startswith("Insert a changeset message into the output.")


def test_signals(repos, updater):
    """The component receives the signals of the version control app, and
    only when it is enabled."""
    tickets = make_tickets(2)
    chgset = make_changeset(repos, "Refs #1.")
    changeset_added.send(sender=type(repos), repos=repos, changeset=chgset)
    assert tickets[0].get_change(cnum=1) is not None

    new_chgset = make_changeset(repos, "Refs #1 and #2.", rev=2)
    changeset_modified.send(
        sender=type(repos), repos=repos, changeset=new_chgset, old_changeset=chgset
    )
    assert tickets[0].get_change(cnum=2) is None
    assert tickets[1].get_change(cnum=1) is not None

    registry.disable_component(CommitTicketUpdater)
    changeset_added.send(
        sender=type(repos), repos=repos, changeset=make_changeset(repos, "Refs #2.", 3)
    )
    assert tickets[1].get_change(cnum=2) is None


def test_disabled_by_default(repos):
    tickets = make_tickets(1)
    assert not registry.is_enabled(CommitTicketUpdater)
    changeset_added.send(
        sender=type(repos), repos=repos, changeset=make_changeset(repos, "Refs #1.")
    )
    assert tickets[0].get_change(cnum=1) is None


@pytest.fixture
def default_data(db):
    """The ticket data of a new environment (the resolutions, without
    which a ticket has no resolution field)."""
    insert_default_data()


def test_commands_close(repos, updater, default_data):
    """The tickets are closed as fixed, owned by the author of the
    changeset if they had no owner."""
    insert_ticket(reporter="someone", owner="")
    insert_ticket(reporter="someone", owner="jane")
    chgset = make_changeset(repos, "Fixes #1 and closes #2, see #2.")
    updater.changeset_added(repos, chgset)
    ticket = Ticket.fetch(1)
    assert ticket["status"] == "closed"
    assert ticket["resolution"] == "fixed"
    assert ticket["owner"] == "joe"
    change = ticket.get_change(cnum=1)
    assert change["author"] == "joe"
    assert change["fields"]["status"]["new"] == "closed"
    ticket = Ticket.fetch(2)
    assert ticket["status"] == "closed"
    assert ticket["owner"] == "jane"
    # One change for the two commands.
    assert ticket.get_change(cnum=2) is None


def test_parse_message(updater):
    parse = updater._parse_message
    close, refs = updater.cmd_close, updater.cmd_refs
    assert parse("Fixes #10 and #12, and refs #12.") == {
        10: [close],
        12: [close, refs],
    }
    assert parse("closed issue:3 & bug 4, re ticket:5") == {
        3: [close],
        4: [close],
        5: [refs],
    }
    assert parse("Fixed #1, #2 and #3") == {1: [close], 2: [close], 3: [close]}
    assert parse("This mentions #1.") == {}
    assert parse("unknown #1") == {}


def test_envelope(updater):
    config.set("ticket", "commit_ticket_update_envelope", "[]")
    assert updater._parse_message("closes #1, [refs #2] and [fixes #3]") == {
        2: [updater.cmd_refs],
        3: [updater.cmd_close],
    }


def test_commands_refs_all(updater):
    config.set("ticket", "commit_ticket_update_commands.refs", "<ALL>")
    assert updater._parse_message("This mentions #1 and fixes #2.") == {
        1: [updater.cmd_refs],
        2: [updater.cmd_close],
    }


def test_custom_commands(updater):
    config.set("ticket", "commit_ticket_update_commands.close", "done")
    config.set("ticket", "commit_ticket_update_commands.refs", "touches")
    assert updater._parse_message("Fixes #1, done #2, touches #3") == {
        2: [updater.cmd_close],
        3: [updater.cmd_refs],
    }


def test_duplicate_changeset(repos, updater):
    """A changeset notified twice in a row (scoped repositories sharing a
    base) updates the tickets once."""
    tickets = make_tickets(1)
    chgset = make_changeset(repos, "Refs #1.")
    updater.changeset_added(repos, chgset)
    updater.changeset_added(repos, make_changeset(repos, "Refs #1."))
    assert tickets[0].get_change(cnum=1) is not None
    assert tickets[0].get_change(cnum=2) is None


def test_check_perms(repos, commit_updater):
    """With ``commit_ticket_update_check_perms`` (the default), closing
    takes ``TICKET_MODIFY`` and referencing ``TICKET_APPEND``; a ticket
    whose commands are all refused is not changed."""
    make_tickets(3)
    updater = CommitTicketUpdater()
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("joe", "TICKET_APPEND")
    chgset = make_changeset(repos, "Fixes #1, refs #2.")
    updater.changeset_added(repos, chgset)
    ticket = Ticket.fetch(1)
    assert ticket["status"] == "new"
    assert ticket.get_change(cnum=1) is None
    assert Ticket.fetch(2).get_change(cnum=1) is not None

    perm_sys.grant_permission("joe", "TICKET_MODIFY")
    chgset = make_changeset(repos, "Fixes #3.", rev=2)
    updater.changeset_added(repos, chgset)
    assert Ticket.fetch(3)["status"] == "closed"


def test_close_is_a_reference_without_permission(repos, commit_updater):
    """A close command refused for lack of ``TICKET_MODIFY`` still lets a
    reference to the same ticket add the comment."""
    make_tickets(1)
    PermissionSystem().grant_permission("joe", "TICKET_APPEND")
    updater = CommitTicketUpdater()
    updater.changeset_added(repos, make_changeset(repos, "Fixes #1, see #1."))
    ticket = Ticket.fetch(1)
    assert ticket["status"] == "new"
    assert ticket.get_change(cnum=1) is not None


def test_ignore_auth_case(repos, updater):
    config.set("trac", "ignore_auth_case", True)
    insert_ticket(reporter="someone", owner="")
    updater.changeset_added(repos, make_changeset(repos, "Fixes #1.", author="Joe"))
    ticket = Ticket.fetch(1)
    assert ticket["owner"] == "joe"
    assert ticket.get_change(cnum=1)["author"] == "joe"


def test_unknown_ticket(repos, updater, caplog):
    """An error on a ticket is logged and doesn't stop the others."""
    make_tickets(1)
    with caplog.at_level(logging.ERROR):
        updater.changeset_added(repos, make_changeset(repos, "Refs #2, #1."))
    assert Ticket.fetch(1).get_change(cnum=1) is not None
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == [
        "Unexpected error while processing ticket #2: "
        "ResourceNotFound: Ticket 2 does not exist."
    ]


@pytest.fixture
def notifications(repos):
    smtpd.cleanup()
    config.set("project", "name", "TracTest")
    config.set("trac", "base_url", "http://example.org/trac")
    config.set("notification", "smtp_enabled", "true")
    config.set(
        "notification-subscriber", "always_notify_reporter", "TicketReporterSubscriber"
    )
    del NotificationSystem().subscriber_defaults
    yield
    smtpd.cleanup()


def test_notification(repos, updater, notifications):
    """The change is notified as a change made through the ticket pages
    is, by the author of the changeset."""
    insert_ticket(reporter="someone@example.org", summary="The summary")
    updater.changeset_added(repos, make_changeset(repos, "Fixes #1."))
    assert smtpd.get_recipients() == ["someone@example.org"]
    headers, body = parse_smtp_message(smtpd.get_message())
    assert headers["Subject"] == "Re: [TracTest] #1: The summary"
    assert "Changes (by joe):" in body
    assert "Fixes #1." in body
    assert " * status:  new => closed" in body


def test_no_notification(repos, updater, notifications):
    config.set("ticket", "commit_ticket_update_notify", False)
    insert_ticket(reporter="someone@example.org", summary="The summary")
    updater.changeset_added(repos, make_changeset(repos, "Fixes #1."))
    assert Ticket.fetch(1)["status"] == "closed"
    assert smtpd.get_messages() == []


def test_notification_failure(repos, updater, notifications, monkeypatch, caplog):
    """A failing notification is logged; the change is saved."""

    def notify(self, event):
        raise RuntimeError("no mail today")

    monkeypatch.setattr(NotificationSystem, "notify", notify)
    insert_ticket(reporter="someone@example.org", summary="The summary")
    with caplog.at_level(logging.ERROR):
        updater.changeset_added(repos, make_changeset(repos, "Fixes #1."))
    assert Ticket.fetch(1)["status"] == "closed"
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == [
        "Failure sending notification on change to ticket #1: "
        "RuntimeError: no mail today"
    ]


@pytest.mark.usefixtures("git_environment")
def test_commit_hook(commit_updater, tmp_path):
    """A commit in a Git repository, notified by the hook with ``tracjo-admin
    changeset added``, closes the ticket; the ticket page shows the commit
    message with the macro.

    The author of a Git commit is ``name <email>``, which is the user the
    permissions are checked for."""
    wc = add_git_repository(tmp_path / "repos")
    insert_ticket(reporter="someone", summary="The summary", owner="")
    PermissionSystem().grant_permission("admin <admin@example.org>", "TICKET_MODIFY")
    for action in ("TICKET_VIEW", "BROWSER_VIEW", "CHANGESET_VIEW"):
        PermissionSystem().grant_permission("anonymous", action)
    rev = wc.add("README", "Some text.\n", msg="Add a README.\n\nFixes #1.")
    out = io.StringIO()
    call_command("changeset", "added", "(default)", rev, stdout=out, stderr=out)
    assert out.getvalue() == ""

    ticket = Ticket.fetch(1)
    assert ticket["status"] == "closed"
    assert ticket["owner"] == "admin <admin@example.org>"
    change = ticket.get_change(cnum=1)
    assert change["author"] == "admin <admin@example.org>"
    assert change["fields"]["comment"]["new"] == (
        f'In [changeset:"{rev}" {wc.short(rev)}]:\n'
        f'{{{{{{#!CommitTicketReference repository="" revision="{rev}"\n'
        "Add a README.\n\nFixes #1.\n}}}"
    )

    response = Client().get("/ticket/1")
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert (
        '<div class="comment searchable">\n  <p>\n'
        f'In <a class="changeset" href="/changeset/{rev}" '
        f'title="Add a README.\n\nFixes #1.">{wc.short(rev)}</a>:<br />\n</p>\n'
        '<div class="message"><p>\nAdd a README.<br />\n</p>\n<p>\n'
        'Fixes <a class="closed ticket" href="/ticket/1" '
        'title="#1: The summary (closed: fixed)">#1</a>.<br />\n</p>\n</div>\n'
    ) in html
