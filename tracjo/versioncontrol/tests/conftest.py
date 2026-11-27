"""Fixtures of the tests of the version control pages that need a real
repository: a Git repository created in a temporary directory, which the
tests commit to (`WorkingCopy`)."""

import os
from datetime import datetime, timedelta

import pytest

from tracjo.contrib.versioncontrol.git.tests.helpers import GIT_BIN, GitCommands
from tracjo.core.components import registry
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol.api import DbRepositoryProvider, RepositoryManager

from .helpers import set_config


class WorkingCopy:
    """A Git repository with a working tree, and the commands of Trac's
    functional test environment that commit to it (``svn_add``,
    ``svn_mkdir``). The commits are made by ``admin``."""

    def __init__(self, path):
        self.path = str(path)
        self.git = GitCommands(self.path)
        # The commits are a day old, in the period the timeline shows.
        self.date = datetime.now(utc).replace(microsecond=0) - timedelta(days=1)

    def init(self):
        os.makedirs(self.path, exist_ok=True)
        self.git("init")
        self.git("config", "user.name", "admin")
        self.git("config", "user.email", "admin@example.org")

    def commit(self, message, date=None):
        """Commit what was added, a second after the previous commit unless
        `date` is given, and return the hash of the commit."""
        if date is None:
            self.date += timedelta(seconds=1)
            date = self.date
        self.git.commit("--allow-empty-message", "-m", message, date=date)
        return self.head()

    def head(self):
        with self.git.spawn("rev-parse", "HEAD") as proc:
            stdout, _stderr = proc.communicate()
        return stdout.decode().strip()

    def write(self, filename, data):
        """Write a file of the working tree and add it to the index."""
        path = os.path.join(self.path, filename)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode) as f:
            f.write(data)
        self.git("add", filename)

    def add(self, filename, data, msg=None, date=None):
        """Add or change a file and commit (``svn_add``)."""
        self.write(filename, data)
        if msg is None:
            msg = f"Add {filename}"
        return self.commit(msg, date)

    def mkdir(self, paths, msg, date=None):
        """Create directories and commit (``svn_mkdir``): Git keeping no
        empty directory, each one holds a ``.keep`` file."""
        for path in paths:
            self.write(os.path.join(path, ".keep"), "")
        return self.commit(msg, date)

    def short(self, rev):
        """The abbreviated hash shown by the pages."""
        return rev[:7]


@pytest.fixture
def git_environment(monkeypatch):
    """``git``, run without the configuration of the user or of the
    system, the Git connector enabled, its repositories cached, and Git
    the default repository type. Afterwards, the repositories are
    closed."""
    if GIT_BIN is None:
        pytest.skip("git not found")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in list(os.environ):
        if name.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_")) or name in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "EMAIL",
        ):
            monkeypatch.delenv(name)
    registry.enable_component("tracjo.contrib.versioncontrol.git.git_fs.GitConnector")
    registry.enable_component(
        "tracjo.contrib.versioncontrol.git.git_fs.CsetPropertyRenderer"
    )
    set_config("git", "git_bin", GIT_BIN)
    set_config("git", "cached_repository", "enabled")
    set_config("versioncontrol", "default_repository_type", "git")
    yield
    from tracjo.contrib.versioncontrol.git.PyGIT import StorageFactory

    rm = RepositoryManager()
    if rm._all_repositories:
        for repos in rm.get_real_repositories():
            repos.close()
    rm.reload_repositories()
    StorageFactory._clean()


def add_git_repository(path, reponame="(default)"):
    """Create a Git repository in `path` and register it under
    `reponame`, synchronized on every request (in place of the hooks
    calling ``changeset added``). Returns its `WorkingCopy`."""
    wc = WorkingCopy(path)
    wc.init()
    provider = DbRepositoryProvider()
    provider.add_repository(reponame, os.path.join(wc.path, ".git"), "git")
    provider.modify_repository(reponame, {"sync_per_request": "1"})
    return wc


@pytest.fixture
def repository(git_environment, tmp_path):
    """The default repository, created empty: a `WorkingCopy`."""
    return add_git_repository(tmp_path / "repos")
