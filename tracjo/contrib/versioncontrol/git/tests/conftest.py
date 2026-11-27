import os

import pytest

from tracjo.core.components import registry
from tracjo.core.config import config

from .helpers import GIT_BIN


@pytest.fixture(autouse=True)
def git_environment(monkeypatch):
    """What the Git tests need: ``git``, run without the configuration of
    the user or of the system (the tests set what they need in the
    configuration of their repositories), and the components of
    ``tracjo.contrib.versioncontrol`` enabled, as ``EnvironmentStub``
    enables those of ``tracopt.versioncontrol``.

    Afterwards, the repositories are closed and the storages of the
    repositories forgotten."""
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
    registry.enable_component("tracjo.contrib.versioncontrol")
    if GIT_BIN:
        config.set("git", "git_bin", GIT_BIN)
    yield
    from tracjo.contrib.versioncontrol.git.PyGIT import StorageFactory
    from tracjo.versioncontrol.api import RepositoryManager

    rm = RepositoryManager()
    if rm._all_repositories:
        for repos in rm.get_real_repositories():
            repos.close()
    rm.reload_repositories()
    StorageFactory._clean()
