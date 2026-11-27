"""The Subversion scenarios of ``trac/versioncontrol/tests/functional.py``,
played with Django's test client and the form-filling browser of the
wiki's functional tests, on Subversion repositories, with Trac's
expectations (numbered revisions, ``/log?revs=1-2``, the revision 0 of an
empty repository). They need the bindings and ``svnadmin``, and are
skipped without them.

Trac's functional environment has one Subversion repository, to which the
scenarios commit with the ``svn`` client, one after the other. Here each
scenario has a new default repository (`SvnRepository`), created with
``svnadmin create``, defined in the ``[repositories]`` section and
synchronized on every request (``.sync_per_request``) as Trac's is; the
commits are revisions loaded with ``svnadmin load``, made by ``admin``.
So:

- revision numbers start from 1 in each scenario, and the scenarios that
  rely on directories created by an earlier scenario
  (``component1/trunk``) or on an earlier revision (``RegressionTestTicket
  13401`` exports revision 2) create them first;
- ``TestEmptySvnRepo`` and the other scenarios go back to a page by
  loading it again, where Trac's go back in the history of the browser.

The scenarios about the repository administration panel that do not
depend on the type of the repositories are in
``tracjo/versioncontrol/tests/test_functional.py``.
"""

import os
import re
import subprocess
from datetime import datetime, timedelta

import pytest

pytest.importorskip("svn.core", reason="no Subversion bindings")

from django.core.management import call_command
from django.test import Client

from tracjo.accounts.models import User
from tracjo.perm.api import PermissionSystem
from tracjo.perm.apps import insert_default_permissions
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol.tests.helpers import set_config
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.tests.test_functional import Browser, random_page

from .helpers import SVNADMIN, revision_dump, svn_date

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(SVNADMIN is None, reason="svnadmin not found"),
]

internal_error = "<h1>Oops…</h1>"

_counter = iter(range(1, 10000))


def random_word():
    return f"word{next(_counter)}"


class SvnRepository:
    """A Subversion repository, and the commands of Trac's functional test
    environment that commit to it (``svn_mkdir``, ``svn_add``), as
    revisions loaded with ``svnadmin load``."""

    def __init__(self, path):
        self.path = str(path)
        self.youngest = 0
        # The commits are a day old, in the period the timeline shows.
        self.date = datetime.now(utc).replace(microsecond=0) - timedelta(days=1)

    def create(self):
        """Create the repository (``svnadmin_create``)."""
        subprocess.run([SVNADMIN, "create", self.path], check=True, capture_output=True)
        return self.path

    def commit(self, nodes, msg, date=None, username="admin"):
        """Commit a revision adding `nodes` (see `revision_dump`), a second
        after the previous one unless `date` is given, and return its
        number."""
        if date is None:
            self.date += timedelta(seconds=1)
            date = self.date
        self.youngest += 1
        dump = revision_dump(
            self.youngest,
            [("svn:log", msg), ("svn:author", username), ("svn:date", svn_date(date))],
            nodes,
        )
        subprocess.run(
            [SVNADMIN, "load", "--quiet", self.path],
            input=dump,
            check=True,
            capture_output=True,
        )
        return self.youngest

    def mkdir(self, paths, msg, date=None):
        """Create directories (``svn_mkdir``)."""
        return self.commit([(path, "dir", None) for path in paths], msg, date)

    def add(self, filename, data, msg=None, date=None):
        """Add a file (``svn_add``)."""
        if msg is None:
            msg = f"Add {filename}"
        return self.commit([(filename, "file", data)], msg, date)


@pytest.fixture(autouse=True)
def environment(settings, tmp_path):
    """A new environment, as Trac's functional tests create it, and
    ``admin``, who has ``TRAC_ADMIN``. The Subversion components are
    enabled (see ``conftest.py``) and ``svn`` is the default repository
    type."""
    settings.MEDIA_ROOT = tmp_path / "files"
    insert_default_permissions()
    WikiAdmin().environment_created()
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    set_config("versioncontrol", "default_repository_type", "svn")


@pytest.fixture
def repository(tmp_path):
    """The default repository, created empty: a `SvnRepository`."""
    repos = SvnRepository(tmp_path / "repo")
    repos.create()
    set_config("repositories", ".dir", repos.path)
    set_config("repositories", ".type", "svn")
    set_config("repositories", ".sync_per_request", "1")
    return repos


def login(client, username):
    client.force_login(User.objects.get_or_create(username=username)[0])


@pytest.fixture
def tc():
    """The browser, logged in as ``admin``."""
    browser = Browser(Client(enforce_csrf_checks=True))
    login(browser.client, "admin")
    return browser


def go_to_url(tc, url):
    tc.go(url)
    tc.notfind(internal_error)


def go_to_admin(tc, panel_label=None):
    tc.go("/admin")
    tc.assert_url("/admin", regexp=False)
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


def quickjump(tc, search):
    """Do a quick search to jump to a page."""
    tc.go("/search?" + "q=" + search)
    tc.notfind(internal_error)


def go_to_timeline(tc):
    tc.go("/timeline")
    tc.assert_url("/timeline", regexp=False)


# -- the scenarios


def test_admin_invalid_repository(tc, repository):
    """Repository with an invalid path is rendered with an error
    message on the repository admin page.
    """
    go_to_admin(tc, "Repositories")
    tc.submit(formname="trac-addrepos", name="InvalidRepos", dir="/the/invalid/path")
    tc.find('<span class="missing" title="[^"]*">/the/\u200binvalid/\u200bpath</span>')


def test_empty_svn_repo(tc, repository):
    """Check empty repository"""
    go_to_url(tc, "/browser")
    # This tests the current behavior; I'm not sure it's the best
    # behavior.
    tc.follow("Last Change")
    tc.find("Error: No such changeset")
    go_to_url(tc, "/browser")
    tc.follow("Revision Log")
    tc.notfind("Error: Nonexistent path")


def test_repo_creation(tc, repository):
    """Create a directory tree in the repository"""
    directories = []
    for component in ("component1", "component2"):
        directories.append(component)
        for subdir in ("branches", "tags", "trunk"):
            directories.append("/".join([component, subdir]))
    commit_message = "Create component trees."
    repository.mkdir(directories, commit_message)

    go_to_url(tc, "/browser")
    tc.find("component1")
    tc.find("component2")
    tc.follow("Last Change")
    tc.assert_url("/changeset/1/", regexp=False)
    tc.find(commit_message)
    for directory in directories:
        tc.find(directory)
    go_to_url(tc, "/browser")
    tc.follow("Revision Log")
    # (Note that our commit log message is short enough to avoid
    # truncation.)
    tc.find(commit_message)
    tc.follow("Timeline")
    # (Note that our commit log message is short enough to avoid
    # truncation.)
    tc.find(commit_message)
    form = tc.form("prefs")
    for name in ("ticket", "milestone", "wiki"):
        if any(field.get("name") == name for field in form.fields):
            form.set(name, False)
    form.submit()
    tc.find("by.*admin")
    # (Note that our commit log message is short enough to avoid
    # truncation.)
    tc.find(commit_message)


def test_repo_browse(tc, repository):
    """Add a file to the repository and verify it is in the browser"""
    repository.mkdir(["component1", "component1/trunk"], "Create component1/trunk")
    # Add a file to Subversion
    tempfilename = random_word() + "_repo_browse.txt"
    fulltempfilename = "component1/trunk/" + tempfilename
    revision = repository.add(fulltempfilename, random_page())

    # Verify that it appears in the browser view:
    go_to_url(tc, "/browser")
    tc.find("component1")
    tc.follow("component1")
    tc.follow("trunk")
    tc.follow(tempfilename)
    quickjump(tc, f"[{revision}]")
    tc.find(f"Changeset {revision}")
    tc.find("admin")
    tc.find(f"Add {fulltempfilename}")
    tc.find("1 added")
    tc.follow("Timeline")
    tc.find(f"Add {fulltempfilename}")


def test_new_file_log(tc, repository):
    """Verify browser log for a new file"""
    repository.mkdir(["component1", "component1/trunk"], "Create component1/trunk")
    tempfilename = random_word() + "_new.txt"
    fulltempfilename = "component1/trunk/" + tempfilename
    revision = repository.add(fulltempfilename, "")
    tc.go("/log/" + fulltempfilename)
    tc.find(f"@{revision}")
    tc.find(f"Add {fulltempfilename}")


def test_regression_ticket5819(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/5819
    Events with identical dates are reversed in timeline
    """
    repository.mkdir(["component1", "component1/trunk"], "Create component1/trunk")
    # Multiple events very close together
    files = ["a", "b", "c", "d"]
    date = datetime.now(utc).replace(microsecond=0) - timedelta(hours=1)
    for filename in files:
        # We do a mkdir because it's easy.
        repository.mkdir(
            ["component1/trunk/" + filename],
            f"Create component1/{filename}",
            date=date,
        )
    go_to_timeline(tc)
    # They are supposed to show up in d, c, b, a order.
    components = ".*".join(f"Create component1/{f}" for f in reversed(files))
    tc.find(components, re.DOTALL)


def test_regression_ticket11346(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11346
    fix for log: link with revision ranges included oldest wrongly
    showing HEAD revision
    """
    # create new 3 revisions
    repository.mkdir(["ticket11346"], "")
    for i in (1, 2):
        rev = repository.add(f"ticket11346/file{i}.txt", "")
    tc.go("/log?revs=1-2")
    tc.find("@1")
    tc.find("@2")
    tc.notfind("@3")
    tc.notfind(f"@{rev}")


def test_regression_ticket11438(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11438
    fix for log: link with revision ranges included "head" keyword
    """
    rev = repository.mkdir(["ticket11438"], "")
    rev = repository.add("ticket11438/file1.txt", "")
    rev = repository.add("ticket11438/file2.txt", "")
    tc.go(f"/intertrac/log:@{rev - 1}:head")
    tc.assert_url(f"/log/?revs={rev - 1}-head", regexp=False)
    tc.notfind(f"@{rev + 1}")
    tc.find(f"@{rev}")
    tc.find(f"@{rev - 1}")
    tc.notfind(f"@{rev - 2}")


def test_regression_ticket11584(tc, repository, tmp_path):
    """Test for regression of https://trac.edgewall.org/ticket/11584
    don't raise NoSuchChangeset for empty repository if no "rev" parameter
    """
    repo_path = SvnRepository(tmp_path / "repo-t11584").create()

    go_to_admin(tc)
    tc.follow("\\bRepositories\\b")
    tc.assert_url("/admin/versioncontrol/repository", regexp=False)

    tc.submit(formname="trac-addrepos", name="t11584", dir=repo_path)
    tc.notfind(internal_error)
    with open(os.devnull, "w") as devnull:
        call_command("repository", "sync", "t11584", stdout=devnull)

    go_to_url(tc, "/browser/t11584")
    tc.notfind("Error: No such changeset")


def test_regression_ticket11777(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11777
    fix for raw revisions in search results.
    """
    repository.mkdir(["ticket11777"], "")
    rev = repository.add("ticket11777/file1.txt", "data", "ticket-11777")
    tc.go("/search?q=ticket-11777&noquickjump=1&changeset=on")
    tc.notfind(rf">\[{rev:010d}\]: ")
    tc.find(rf">\[{rev}\]: ")
    tc.find(f' href="/changeset/{rev}"')


def test_regression_ticket13401(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/13401
    fix crash in apr pool when accessing non-existent file in repository
    browser.
    """
    repository.mkdir(["ticket13401"], "")
    repository.add("ticket13401/README", "readme")
    go_to_url(tc, "/browser/missing.txt")
    tc.find(r"No node missing.txt at revision\b")
    go_to_url(tc, "/export/2/missing.txt")
    tc.find(r"No node missing.txt at revision 2\b")


def test_regression_rev5877(tc, repository):
    """Test for regression of the source browser fix in r5877"""
    tc.go("/browser?range_min_secs=1")
    tc.notfind(internal_error)
