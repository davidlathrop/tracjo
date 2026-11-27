import threading

import pytest

from tracjo.core.components import registry


@pytest.fixture(autouse=True)
def svn_components():
    """The components of ``tracjo.contrib.versioncontrol.svn`` enabled, as
    ``EnvironmentStub`` enables those of ``tracopt.versioncontrol``.
    Afterwards, the repositories opened by the test are closed (Subversion
    repositories hold pools of the bindings)."""
    registry.enable_component("tracjo.contrib.versioncontrol.svn")
    yield
    from tracjo.versioncontrol.api import shutdown_repositories

    shutdown_repositories(threading.get_ident())
