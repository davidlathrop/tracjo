"""The scenarios of ``trac/versioncontrol/tests/functional.py`` that drive
the repository browser, the changeset and log pages, the timeline and the
search, played with Django's test client and the form-filling browser of
the wiki's functional tests.

Trac's functional environment has a Subversion repository, to which the
scenarios commit with ``svn``. Here the default repository is a Git
repository created in a temporary directory, cached and synchronized on
every request (``sync_per_request``, in place of the hooks of Trac's test
environment), and the scenarios commit with ``git``, as ``admin``.

Deviations from Trac's scenarios, which follow from Git:

- Revisions are hashes: the pages show the abbreviated hash (``@a1b2c3d``)
  where they show ``@3`` for Subversion, and revision ranges are written
  ``<hash>:<hash>`` (``/log?revs=<rev>:<rev>`` in
  ``RegressionTestTicket11346`` and ``log:@<rev>:HEAD`` in
  ``RegressionTestTicket11438``, where Trac writes ``/log?revs=1-2`` and
  ``log:@<rev>:head``).
- Git has no empty directories: ``TestRepoCreation`` and
  ``RegressionTestTicket5819`` create directories holding a file where
  Trac's create empty ones (``svn mkdir``).
- ``TestEmptySvnRepo``: the "Last Change" link of an empty Git repository
  has no revision, ``/changeset/``. Trac finds no handler for it; Tracjo
  redirects it to ``/changeset`` (as any URL whose trailing slash makes it
  unknown), and the changeset page of an empty repository is the error
  "No such changeset" (Git has no revision 0, Subversion has an empty
  one).

``RegressionTestTicket11584`` is in `test_functional`, with the scenarios
of the repository administration.
- ``RegressionTestTicket11777`` checks that the search results show the
  abbreviated hash, where Trac checks that they do not show the revision
  number padded with zeroes as stored in the cache.
"""

import re
from datetime import datetime, timedelta

import pytest
from django.test import Client

from tracjo.accounts.models import User
from tracjo.contrib.versioncontrol.git.tests.helpers import GIT_BIN
from tracjo.perm.api import PermissionSystem
from tracjo.perm.apps import insert_default_permissions
from tracjo.utils.datefmt import utc
from tracjo.wiki.admin import WikiAdmin
from tracjo.wiki.tests.test_functional import Browser, random_page

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(GIT_BIN is None, reason="git not found"),
]

internal_error = "<h1>Oops…</h1>"

_counter = iter(range(1, 10000))


def random_word():
    return f"word{next(_counter)}"


def login(client, username):
    client.force_login(User.objects.get_or_create(username=username)[0])


@pytest.fixture(autouse=True)
def environment(settings, tmp_path, git_environment):
    """A new environment, as Trac's functional tests create it, with the
    Git connector, and ``admin``, who has ``TRAC_ADMIN``. The scenarios
    take the `repository` fixture, the default repository."""
    settings.MEDIA_ROOT = tmp_path / "files"
    insert_default_permissions()
    WikiAdmin().environment_created()
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")


@pytest.fixture
def tc():
    """The browser, logged in as ``admin``."""
    browser = Browser(Client(enforce_csrf_checks=True))
    login(browser.client, "admin")
    return browser


def go_to_url(tc, url):
    tc.go(url)
    tc.notfind(internal_error)


def quickjump(tc, search):
    """Do a quick search to jump to a page."""
    tc.go("/search?" + "q=" + search)
    tc.notfind(internal_error)


def go_to_timeline(tc):
    tc.go("/timeline")
    tc.assert_url("/timeline", regexp=False)


# -- the scenarios


def test_empty_svn_repo(tc, repository):
    """Check empty repository"""
    go_to_url(tc, "/browser")
    # This tests the current behavior; I'm not sure it's the best
    # behavior.
    tc.follow("Last Change")
    tc.find("Error: No such changeset")
    tc.go("/browser")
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
    rev = repository.mkdir(directories, commit_message)

    go_to_url(tc, "/browser")
    tc.find("component1")
    tc.find("component2")
    tc.follow("Last Change")
    tc.assert_url(f"/changeset/{rev}/", regexp=False)
    tc.find(commit_message)
    for directory in directories:
        tc.find(directory)
    tc.go("/browser")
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
    repository.mkdir(["component1/trunk"], "Create component1/trunk")
    # Add a file to the repository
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
    tc.find(f"Changeset {repository.short(revision)}")
    tc.find("admin")
    tc.find(f"Add {fulltempfilename}")
    tc.find("1 added")
    tc.follow("Timeline")
    tc.find(f"Add {fulltempfilename}")


def test_new_file_log(tc, repository):
    """Verify browser log for a new file"""
    repository.mkdir(["component1/trunk"], "Create component1/trunk")
    tempfilename = random_word() + "_new.txt"
    fulltempfilename = "component1/trunk/" + tempfilename
    revision = repository.add(fulltempfilename, "")
    tc.go("/log/" + fulltempfilename)
    tc.find(f"@{repository.short(revision)}")
    tc.find(f"Add {fulltempfilename}")


def test_regression_ticket5819(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/5819
    Events with identical dates are reversed in timeline
    """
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


def test_regression_rev5877(tc, repository):
    """Test for regression of the source browser fix in r5877"""
    repository.add("README", "readme")
    tc.go("/browser?range_min_secs=1")
    tc.notfind(internal_error)


def test_regression_ticket11346(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11346
    fix for log: link with revision ranges included oldest wrongly
    showing HEAD revision
    """
    # create new 3 revisions
    revs = [repository.mkdir(["ticket11346"], "")]
    for i in (1, 2):
        revs.append(repository.add(f"ticket11346/file{i}.txt", ""))
    short = [repository.short(rev) for rev in revs]
    tc.go(f"/log?revs={short[0]}:{short[1]}")
    tc.find(f"@{short[0]}")
    tc.find(f"@{short[1]}")
    tc.notfind(f"@{short[2]}")


def test_regression_ticket11438(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11438
    fix for log: link with revision ranges included "head" keyword
    """
    revs = [repository.mkdir(["ticket11438"], "")]
    revs.append(repository.add("ticket11438/file1.txt", ""))
    revs.append(repository.add("ticket11438/file2.txt", ""))
    short = [repository.short(rev) for rev in revs]
    tc.go(f"/intertrac/log:@{short[1]}:HEAD")
    tc.assert_url(f"/log/?revs={short[1]}%3AHEAD", regexp=False)
    tc.find(f"@{short[2]}")
    tc.find(f"@{short[1]}")
    tc.notfind(f"@{short[0]}")


def test_regression_ticket11777(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/11777
    fix for raw revisions in search results.
    """
    repository.mkdir(["ticket11777"], "")
    rev = repository.add("ticket11777/file1.txt", "data", "ticket-11777")
    tc.go("/search?q=ticket-11777&noquickjump=1&changeset=on")
    tc.notfind(rf">\[{rev}\]: ")
    tc.find(rf">\[{repository.short(rev)}\]: ")
    tc.find(f' href="/changeset/{rev}"')


def test_regression_ticket13401(tc, repository):
    """Test for regression of https://trac.edgewall.org/ticket/13401
    fix crash in apr pool when accessing non-existent file in repository
    browser.
    """
    rev = repository.add("README", "readme")
    go_to_url(tc, "/browser/missing.txt")
    tc.find(r"No node missing.txt at revision\b")
    go_to_url(tc, f"/export/{rev}/missing.txt")
    tc.find(rf"No node missing.txt at revision {rev}\b")
