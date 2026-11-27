"""The ``changeset`` and ``repository`` commands of ``tracjo-admin``.

The ``changeset`` cases are ``TracAdminTestCase`` of
``trac/versioncontrol/tests/console.py``, checked against the output that
Trac's tests expect from ``trac-admin``: ``console-tests.txt`` is Trac's
file, unchanged.

`execute` runs a subcommand the way Trac's tests run ``trac-admin``: the
standard output and error go to the same buffer, and it returns 0, or 2
when the command fails. Where the command printed its errors itself, as
``trac-admin`` does (`ErrorsReported`), nothing is added; for the other
errors, ``Error: <message>`` is (a ``CommandError`` that ``tracjo-admin``
reports as ``AdminCommandError: <message>``, with exit status 1).
"""

import datetime
import inspect
import io
import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.core.components import Component, registry
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol import signals
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    IRepositoryConnector,
    NoSuchChangeset,
    Repository,
    RepositoryManager,
)
from tracjo.versioncontrol.cache import CachedRepository
from tracjo.versioncontrol.management.base import ErrorsReported
from tracjo.versioncontrol.models import Revision

from .helpers import Mock, set_config

pytestmark = pytest.mark.django_db

HERE = Path(__file__).resolve().parent

STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)

log = logging.getLogger("tracjo.test")


def load_expected_results(file, pattern):
    """Reads the file, named file, which contains test results separated
    by the regular expression pattern.

    The test results are returned as a dictionary.
    """
    expected = {}
    compiled_pattern = re.compile(pattern)
    with open(file, encoding="utf-8") as f:
        test = None
        for line in f:
            line = line.rstrip()
            match = compiled_pattern.search(line)
            if match:
                test = match.groups()[0]
                expected[test] = ""
            else:
                expected[test] += line + "\n"
    return expected


EXPECTED_RESULTS = load_expected_results(
    HERE / "console-tests.txt", r"===== (test_[^ ]+) ====="
)


def execute(command, *args):
    out = io.StringIO()
    try:
        call_command(command, *args, stdout=out, stderr=out)
    except ErrorsReported:
        rv, output = 2, out.getvalue()
    except CommandError as e:
        rv, output = 2, f"{out.getvalue()}Error: {e}\n"
    else:
        rv, output = 0, out.getvalue()
    return rv, STRIP_TRAILING_SPACE.sub("", output)


def assert_expected_result(output, args=None):
    test_name = inspect.stack()[1].function
    expected_result = EXPECTED_RESULTS[test_name]
    if args is not None:
        expected_result %= args
    assert output == expected_result


@pytest.fixture(autouse=True)
def mock_repository():
    """What ``TracAdminTestCase.setUp`` prepares: the repository ``mock``,
    served by a connector of the type ``mock_type``."""

    class MockRepositoryConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "mock_type", 8

        def get_repository(self, repos_type, repos_dir, params):
            def get_changeset(rev):
                if rev == "invalid":
                    raise NoSuchChangeset(rev)
                return Mock(
                    Changeset,
                    repos,
                    rev,
                    "message",
                    "author",
                    datetime.datetime(2001, 1, 1, tzinfo=utc),
                )

            def get_node(path, rev):
                pass

            repos = Mock(
                Repository,
                params["name"],
                params,
                self.log,
                get_youngest_rev=lambda: 1,
                get_changeset=get_changeset,
                get_node=get_node,
                previous_rev=lambda rev, path="": None,
                next_rev=lambda rev, path="": None,
            )
            return repos

    registry.enable_component(MockRepositoryConnector)
    provider = DbRepositoryProvider()
    provider.add_repository("mock", "/", "mock_type")
    return MockRepositoryConnector


# -- TracAdminTestCase


def test_changeset_add_no_repository_revision():
    rv, output = execute("changeset", "added")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_add_no_revision():
    rv, output = execute("changeset", "added", "mock")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_modify_no_repository_revision():
    rv, output = execute("changeset", "modified")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_modify_no_revision():
    rv, output = execute("changeset", "modified", "mock")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_add_invalid_repository():
    rv, output = execute("changeset", "added", "invalid", "123")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_modify_invalid_repository():
    rv, output = execute("changeset", "modified", "invalid", "123")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_add_invalid_changeset():
    rv, output = execute("changeset", "added", "mock", "invalid")
    assert rv == 2, output
    assert_expected_result(output)


def test_changeset_modify_invalid_changeset():
    rv, output = execute("changeset", "modified", "mock", "invalid")
    assert rv == 2, output
    assert_expected_result(output)


# -- Tracjo: the changeset command


def test_changeset_added_sends_the_signal():
    received = []

    def receiver(sender, repos, changeset, **kwargs):
        received.append((repos.reponame, changeset.rev))

    signals.changeset_added.connect(receiver)
    try:
        rv, output = execute("changeset", "added", "mock", "1", "2")
    finally:
        signals.changeset_added.disconnect(receiver)
    assert (rv, output) == (0, "")
    assert received == [("mock", "1"), ("mock", "2")]


def test_changeset_added_reports_failing_receiver():
    def receiver(sender, **kwargs):
        raise ValueError("boom")

    signals.changeset_added.connect(receiver)
    try:
        rv, output = execute("changeset", "added", "mock", "1")
    finally:
        signals.changeset_added.disconnect(receiver)
    assert (rv, output) == (2, "ValueError: boom\n")


def test_changeset_added_default_repository():
    rv, output = execute("changeset", "added", "(default)", "1")
    assert (rv, output) == (2, "Repository '(default)' not found\n")


def test_changeset_command_line_exit_status(tmp_path):
    """Run from the command line, the command exits with status 2 after
    printing its errors, as trac-admin does."""
    script = (
        "import os, sys\n"
        "os.environ['DJANGO_SETTINGS_MODULE'] = 'tracjo.conf.test_settings'\n"
        "import django\n"
        "django.setup()\n"
        "from django.core.management import call_command\n"
        "call_command('migrate', verbosity=0)\n"
        "from tracjo.console import main\n"
        "main(['tracjo-admin', 'changeset', 'added', 'invalid', '123'])\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env={"TRACJO_ENV_DIR": str(tmp_path), **_child_environ()},
        cwd=str(HERE.parents[2]),
        check=False,
    )
    assert proc.returncode == 2, proc.stderr
    assert proc.stdout == ""
    # The last line; the log messages may precede it, depending on the
    # LOGGING setting.
    assert proc.stderr.splitlines()[-1] == "Repository 'invalid' not found"
    assert "AdminCommandError" not in proc.stderr


def _child_environ():
    import os

    return {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}


# -- Tracjo: the repository command


def test_repository_add_list_alias_set_remove(tmp_path):
    rv, output = execute("repository", "add", "repos", "/srv/repos", "mock_type")
    assert (rv, output) == (0, "")
    rv, output = execute("repository", "alias", "other", "repos")
    assert (rv, output) == (0, "")
    set_config("repositories", "conf.dir", "/conf/repos")
    set_config("repositories", "conf.type", "svn")

    rv, output = execute("repository", "list")
    assert rv == 0
    assert output == (
        "\n"
        "Name   Type       Alias  Directory\n"
        "------------------------------------\n"
        "conf   svn               /conf/repos\n"
        "mock   mock_type         /\n"
        "other             repos\n"
        "repos  mock_type         /srv/repos\n"
        "\n"
    )

    rv, output = execute("repository", "set", "repos", "dir", str(tmp_path / "new"))
    assert (rv, output) == (0, 'You should now run "repository resync repos".\n')
    assert RepositoryManager().get_all_repositories()["repos"]["dir"] == str(
        tmp_path / "new"
    )
    rv, output = execute("repository", "set", "repos", "type", "mock_type")
    assert (rv, output) == (0, 'You may have to run "repository resync repos".\n')
    rv, output = execute("repository", "set", "repos", "hidden", "true")
    assert (rv, output) == (0, "")
    assert RepositoryManager().get_all_repositories()["repos"]["hidden"] == "1"
    rv, output = execute("repository", "set", "repos", "colour", "blue")
    assert (rv, output) == (2, 'Error: Invalid key "colour"\n')

    rv, output = execute("repository", "remove", "repos")
    assert (rv, output) == (
        2,
        'Error: Cannot remove the repository "repos" used in aliases\n',
    )
    execute("repository", "remove", "other")
    rv, output = execute("repository", "remove", "repos")
    assert (rv, output) == (0, "")
    assert sorted(RepositoryManager().get_all_repositories()) == ["conf", "mock"]


def test_repository_list_table():
    rv, output = execute("repository", "list")
    assert rv == 0
    assert output == (
        "\n"
        "Name  Type       Alias  Directory\n"
        "---------------------------------\n"
        "mock  mock_type         /\n"
        "\n"
    )


def test_repository_add_relative_dir_is_made_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    execute("repository", "add", "rel", "some/dir")
    assert RepositoryManager().get_all_repositories()["rel"]["dir"] == str(
        tmp_path / "some" / "dir"
    )


def test_repository_add_unsupported_type():
    rv, output = execute("repository", "add", "r", "/r", "nope")
    assert (rv, output) == (2, "Error: The repository type 'nope' is not supported\n")


def test_repository_sync_unknown_repository():
    rv, output = execute("repository", "sync", "unknown")
    assert (rv, output) == (2, 'Error: Repository "unknown" doesn\'t exist\n')
    rv, output = execute("repository", "resync", "*", "42")
    assert (rv, output) == (
        2,
        "Error: Cannot synchronize a single revision on multiple repositories\n",
    )


@pytest.fixture
def cached_repository(mock_repository):
    """Make the repositories of the mock connector cached ones, with the
    revisions 0 to 2."""
    t = datetime.datetime(2001, 1, 1, tzinfo=utc)

    def get_repository(self, repos_type, repos_dir, params):
        def get_changeset(rev):
            rev = int(rev)
            if not 0 <= rev <= 2:
                raise NoSuchChangeset(rev)
            return Mock(
                Changeset, repos, rev, f"r{rev}", "joe", t, get_changes=lambda: []
            )

        repos = Mock(
            Repository,
            params["name"],
            params,
            log,
            get_changeset=get_changeset,
            get_oldest_rev=lambda: 0,
            get_youngest_rev=lambda: 2,
            normalize_rev=lambda rev: get_changeset(rev).rev,
            next_rev=lambda rev, path="": int(rev) + 1 if int(rev) < 2 else None,
        )
        return CachedRepository(repos, log)

    mock_repository.get_repository = get_repository
    RepositoryManager().reload_repositories()


def test_repository_resync_and_sync(cached_repository):
    rv, output = execute("repository", "resync", "mock")
    assert rv == 0
    assert output == (
        "Resyncing repository history for mock...\n"
        " [0]\r [1]\r [2]\r\033[K3 revisions cached.\n"
        "Done.\n"
    )
    id = RepositoryManager().get_repository("mock").id
    assert Revision.objects.filter(repos=id).count() == 3

    rv, output = execute("repository", "sync", "*")
    assert rv == 0
    assert output == (
        "Resyncing repository history for mock...\n\033[K3 revisions cached.\nDone.\n"
    )

    Revision.objects.filter(repos=id, rev="1").update(message="old")
    rv, output = execute("repository", "sync", "(default)")
    assert rv == 2
    rv, output = execute("repository", "resync", "mock", "1")
    assert (rv, output) == (0, "1 resynced on mock.\nDone.\n")
    assert Revision.objects.get(repos=id, rev="1").message == "r1"


def test_changeset_modified_with_cached_repository(cached_repository):
    execute("repository", "resync", "mock")
    received = []

    def receiver(sender, repos, changeset, old_changeset, **kwargs):
        received.append((changeset.rev, changeset.message, old_changeset.message))

    id = RepositoryManager().get_repository("mock").id
    Revision.objects.filter(repos=id, rev="1").update(message="old")
    signals.changeset_modified.connect(receiver)
    try:
        rv, output = execute("changeset", "modified", "mock", "1")
    finally:
        signals.changeset_modified.disconnect(receiver)
    assert (rv, output) == (0, "")
    assert received == [(1, "r1", "old")]
