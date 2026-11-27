"""Tests of `SubversionConnector` and `SvnCachedRepository` that need no
binding, and of the loading of `svn_fs` without them.

Without the bindings, ``svn_fs`` cannot be imported: ``tracjo.contrib``
skips it and logs why (`test_svn_fs_needs_the_bindings`,
`test_contrib_logs_missing_bindings`, which only run where the bindings
are missing).

The other tests import ``svn_fs`` against stand-ins of the binding modules
(`stub_bindings`), which have only what the module and the connector use
when they are loaded: the constants of the node kinds and the version of
Subversion. They check what does not touch a repository: the system
information and the repository types the connector reports, as Trac's
does, when the bindings work, when they are missing by the time the
connector is created (the stand-ins removed) and when they are too old,
and how the connector hands its options to the repositories (with a
stand-in of `SubversionRepository`).
"""

import importlib
import importlib.util
import logging
import sys
import types

import pytest
from django.apps import apps

from tracjo.core.components import registry
from tracjo.core.config import ConfigSection, ConfigurationError, Option, config
from tracjo.core.sysinfo import get_system_info
from tracjo.versioncontrol.api import (
    InvalidConnector,
    RepositoryManager,
)
from tracjo.versioncontrol.cache import CachedRepository

pytestmark = pytest.mark.django_db

SVN_FS = "tracjo.contrib.versioncontrol.svn.svn_fs"

has_svn = importlib.util.find_spec("svn") is not None


# -- without the bindings


@pytest.mark.skipif(has_svn, reason="the Subversion bindings are installed")
def test_svn_fs_loads_without_the_bindings():
    """As in Trac, the bindings are imported when the connector is created:
    without them, the module loads and the connector says why Subversion
    is not supported."""
    module = importlib.import_module(SVN_FS)
    names = {f"{c.__module__}.{c.__name__}" for c in registry.components}
    assert f"{SVN_FS}.SubversionConnector" in names
    registry.enable_component(module.SubversionConnector)
    connector = module.SubversionConnector()
    assert isinstance(connector.error, ImportError)
    assert "No module named 'svn'" in str(connector.error)
    assert all(prio < 0 for _type, prio in connector.get_supported_types())


@pytest.mark.skipif(has_svn, reason="the Subversion bindings are installed")
def test_contrib_loads_svn_modules_without_the_bindings(caplog):
    """``tracjo.contrib`` loads ``svn_fs`` and ``svn_prop`` without the
    bindings: neither imports them when it is loaded."""
    with caplog.at_level(logging.INFO, logger="tracjo.contrib.apps"):
        apps.get_app_config("contrib").ready()
    assert not [
        message
        for logger, _level, message in caplog.record_tuples
        if logger == "tracjo.contrib.apps" and "svn" in message
    ]
    names = {f"{c.__module__}.{c.__name__}" for c in registry.components}
    assert f"{SVN_FS}.SubversionConnector" in names
    assert "tracjo.contrib.versioncontrol.svn.svn_prop.SubversionPropertyRenderer" in (
        names
    )


# -- with stand-ins of the bindings


def _binding_modules(version, tag):
    svn = types.ModuleType("svn")
    svn.__path__ = []
    core = types.ModuleType("svn.core")
    core.svn_node_none, core.svn_node_file, core.svn_node_dir = 0, 1, 2
    core.SVN_VER_MAJOR, core.SVN_VER_MINOR, core.SVN_VER_MICRO = version
    core.SVN_VER_TAG = tag
    modules = {"svn": svn, "svn.core": core}
    for name in ("delta", "fs", "repos"):
        modules[f"svn.{name}"] = types.ModuleType(f"svn.{name}")
    for name, module in modules.items():
        if name != "svn":
            setattr(svn, name.split(".")[1], module)
    return modules


@pytest.fixture
def stub_bindings(monkeypatch):
    """Return a function importing ``svn_fs`` against stand-ins of the
    bindings of the given Subversion `version` and `tag`, and returning
    it. Afterwards, everything is as before: the modules, the components
    and the registered options."""
    package = importlib.import_module("tracjo.contrib.versioncontrol.svn")
    real_svn_fs = sys.modules.get(SVN_FS)
    if real_svn_fs is not None:  # the bindings are installed
        registry.deregister(real_svn_fs.SubversionConnector)
    options = dict(Option.registry)
    sections = dict(ConfigSection.registry)
    monkeypatch.delitem(sys.modules, SVN_FS, raising=False)

    def load(version=(1, 14, 2), tag=b""):
        for name, module in _binding_modules(version, tag).items():
            monkeypatch.setitem(sys.modules, name, module)
        return importlib.import_module(SVN_FS)

    yield load
    if real_svn_fs is not None:
        package.svn_fs = real_svn_fs
    elif hasattr(package, "svn_fs"):
        del package.svn_fs
    Option.registry.clear()
    Option.registry.update(options)
    ConfigSection.registry.clear()
    ConfigSection.registry.update(sections)


def _remove_bindings(monkeypatch):
    """Make ``import svn`` fail from now on."""
    monkeypatch.setitem(sys.modules, "svn", None)


def _set_repository(**options):
    """Define the default repository in the ``[repositories]`` section."""
    for name, value in options.items():
        config.set("repositories", f".{name}", value)


def test_get_system_info(stub_bindings):
    stub_bindings((1, 14, 2), b" (r1886195)")
    assert ("Subversion", "1.14.2 (r1886195)") in get_system_info()


def test_get_supported_types(stub_bindings):
    svn_fs = stub_bindings()
    connector = svn_fs.SubversionConnector()
    assert connector.error is None
    assert list(connector.get_system_info()) == [("Subversion", "1.14.2")]
    assert list(connector.get_supported_types()) == [
        ("direct-svnfs", 4),
        ("svnfs", 4),
        ("svn", 2),
    ]
    assert {"direct-svnfs", "svnfs", "svn"} <= set(
        RepositoryManager().get_supported_types()
    )


def test_bindings_missing(stub_bindings, monkeypatch, caplog, tmp_path):
    """The connector reports that the bindings can't be loaded, as Trac's
    does: no system information, negative priorities, and the error in the
    message of the repositories of its types."""
    svn_fs = stub_bindings()
    _remove_bindings(monkeypatch)
    with caplog.at_level(logging.INFO, logger=SVN_FS):
        connector = svn_fs.SubversionConnector()
    assert isinstance(connector.error, ImportError)
    assert (SVN_FS, logging.INFO, "Failed to load Subversion bindings") in (
        caplog.record_tuples
    )
    assert list(connector.get_system_info()) == []
    assert "Subversion" not in dict(get_system_info())
    assert list(connector.get_supported_types()) == [
        ("direct-svnfs", -4),
        ("svnfs", -4),
        ("svn", -2),
    ]
    assert not {"direct-svnfs", "svnfs", "svn"} & set(
        RepositoryManager().get_supported_types()
    )

    _set_repository(dir=str(tmp_path), type="svn")
    with pytest.raises(InvalidConnector) as excinfo:
        RepositoryManager().get_repository("")
    assert str(excinfo.value) == (
        f'Unsupported version control system "svn": {connector.error}'
    )


def test_bindings_too_old(stub_bindings, tmp_path):
    svn_fs = stub_bindings((0, 9, 0))
    connector = svn_fs.SubversionConnector()
    assert connector.error == "Subversion >= 1.0 required, found 0.9.0"
    assert list(connector.get_system_info()) == [("Subversion", "0.9.0")]
    assert [prio for type_, prio in connector.get_supported_types()] == [-4, -4, -2]

    _set_repository(dir=str(tmp_path), type="direct-svnfs")
    with pytest.raises(InvalidConnector) as excinfo:
        RepositoryManager().get_repository("")
    assert str(excinfo.value) == (
        'Unsupported version control system "direct-svnfs": '
        "Subversion >= 1.0 required, found 0.9.0"
    )


@pytest.fixture
def svn_fs(stub_bindings, monkeypatch):
    """``svn_fs``, its `SubversionRepository` replaced by a stand-in that
    keeps the arguments it is given."""
    svn_fs = stub_bindings()

    class SubversionRepositoryStandIn:
        scope = "/"

        def __init__(self, path, params, log):
            self.path = path
            self.params = params
            self.log = log
            self.name = f"svn:uuid:{path}"
            self.id = params["id"]
            self.reponame = params["name"]

        def normalize_rev(self, rev):
            return int(rev or 31)

        def close(self):
            pass

    monkeypatch.setattr(svn_fs, "SubversionRepository", SubversionRepositoryStandIn)
    svn_fs.SubversionRepositoryStandIn = SubversionRepositoryStandIn
    return svn_fs


def test_options():
    """The options of ``[svn]``, with Trac's names, defaults and
    documentation, whether or not the bindings are installed."""
    if not has_svn:
        pytest.skip("svn_fs, which declares the options, needs the bindings")
    _check_options()


def test_options_with_stub_bindings(svn_fs):
    _check_options()


def _check_options():
    branches = Option.registry[("svn", "branches")]
    assert branches.default == "trunk,branches/*"
    assert branches.get() == ["trunk", "branches/*"]
    assert branches.doc.startswith("Comma separated list of paths categorized as")
    assert "`/trunk, /branches/*, /projectAlpha/trunk, /sandbox/*`" in branches.doc
    tags = Option.registry[("svn", "tags")]
    assert tags.get() == ["tags/*"]
    assert "`/tags/*, /projectAlpha/tags/A-1.0, /projectAlpha/tags/A-v1.1`" in tags.doc
    eol_style = Option.registry[("svn", "eol_style")]
    assert eol_style.get() == "native"
    assert eol_style.choices == ["native", "LF", "CRLF", "CR"]
    assert eol_style.doc.startswith(
        "End-of-Line character sequences when `svn:eol-style` property is\n`native`."
    )


def test_get_repository_with_default_options(svn_fs, tmp_path):
    _set_repository(dir=str(tmp_path), type="svn")
    repos = RepositoryManager().get_repository("")
    assert type(repos) is svn_fs.SvnCachedRepository
    real = repos.repos
    assert isinstance(real, svn_fs.SubversionRepositoryStandIn)
    assert real.path == str(tmp_path)
    assert real.params["branches"] == ["trunk", "branches/*"]
    assert real.params["tags"] == ["tags/*"]
    assert real.params["eol_style"] == "native"
    assert real.log is svn_fs.SubversionConnector().log


def test_get_repository_with_options(svn_fs, tmp_path):
    config.set("svn", "branches", "/trunk, /branches/*, /sandbox/*")
    config.set("svn", "tags", "/tags/*, /projectAlpha/tags/A-1.0")
    config.set("svn", "eol_style", "CRLF")
    _set_repository(dir=str(tmp_path), type="svnfs")
    repos = RepositoryManager().get_repository("")
    assert type(repos) is svn_fs.SvnCachedRepository
    params = repos.repos.params
    assert params["branches"] == ["/trunk", "/branches/*", "/sandbox/*"]
    assert params["tags"] == ["/tags/*", "/projectAlpha/tags/A-1.0"]
    assert params["eol_style"] == "CRLF"


def test_get_repository_eol_style_of_repository(svn_fs, tmp_path):
    """An ``eol_style`` attribute of the repository wins over ``[svn]
    eol_style``; ``[svn] branches`` and ``tags`` win over the attributes."""
    config.set("svn", "eol_style", "CRLF")
    _set_repository(
        dir=str(tmp_path), type="direct-svnfs", eol_style="CR", branches="mine/*"
    )
    repos = RepositoryManager().get_repository("")
    assert type(repos) is svn_fs.SubversionRepositoryStandIn
    assert repos.params["eol_style"] == "CR"
    assert repos.params["branches"] == ["trunk", "branches/*"]


def test_invalid_eol_style(svn_fs):
    config.set("svn", "eol_style", "LFCR")
    with pytest.raises(ConfigurationError, match=r"\[svn\] eol_style"):
        svn_fs.SubversionConnector().eol_style  # noqa: B018


def test_svn_cached_repository(svn_fs, tmp_path):
    _set_repository(dir=str(tmp_path), type="svn")
    repos = RepositoryManager().get_repository("")
    assert isinstance(repos, CachedRepository)
    assert repos.has_linear_changesets is True
    assert repos.db_rev(5) == "0000000005"
    assert repos.db_rev(1234567890) == "1234567890"
    assert repos.rev_db("0000000005") == 5
    assert repos.rev_db(None) == 0
    assert repos.rev_db("") == 0
    assert repos.normalize_rev("12") == 12
    assert repos.normalize_rev(None) == 31
