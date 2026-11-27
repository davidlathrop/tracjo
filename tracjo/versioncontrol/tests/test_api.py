"""Tests of the version control API (ported from
``trac/versioncontrol/tests/api.py``), and of what Tracjo adds: the change
signals and the caches following the ``repository`` table."""

import logging
from datetime import datetime

import pytest

from tracjo.core.components import Component, registry
from tracjo.core.exceptions import TracError
from tracjo.core.href import Href
from tracjo.core.resource import Resource, get_resource_description, get_resource_url
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol import signals
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    EmptyChangeset,
    IRepositoryConnector,
    Node,
    NoSuchChangeset,
    Repository,
    RepositoryManager,
)
from tracjo.versioncontrol.models import RepositoryAttribute
from tracjo.web.testing import MockRequest

from .helpers import Mock, set_config

pytestmark = pytest.mark.django_db

log = logging.getLogger("tracjo.test")


# -- ApiTestCase


def test_changeset_raises():
    """Abstract base class raises a TypeError when instantiated
    directly."""
    with pytest.raises(TypeError):
        Node()


def test_node_raises():
    """Abstract base class raises a TypeError when instantiated
    directly."""
    with pytest.raises(TypeError):
        Changeset()


def test_repository_raises():
    """Abstract base class raises a TypeError when instantiated
    directly."""
    with pytest.raises(TypeError):
        Repository()


def test_empty_changeset():
    repos = Mock()
    changeset = EmptyChangeset(repos, 1)

    assert changeset.repos == repos
    assert changeset.rev == 1
    assert changeset.author == ""
    assert changeset.message == ""
    assert changeset.date == datetime(1970, 1, 1, tzinfo=utc)
    assert list(changeset.get_changes()) == []


def test_repository_repr():
    repos = Mock(Repository, "testrepo", {"name": "testrepo", "id": 1}, None)
    assert repr(repos) == "<Mock 1 'testrepo' '/'>"


def test_node_repr():
    repos = Mock(Repository, "testrepo", {"name": "testrepo", "id": 1}, None)
    node1 = Mock(Node, repos, "/trunk", None, Node.DIRECTORY)
    node2 = Mock(Node, repos, "/trunk", 1, Node.DIRECTORY)
    assert repr(node1) == "<Mock 'testrepo:/trunk'>"
    assert repr(node2) == "<Mock 'testrepo:/trunk@1'>"


def test_changeset_repr():
    repo = Mock(Repository, "testrepo", {"name": "testrepo", "id": 1}, None)
    changeset = Mock(Changeset, repo, 1, "Test commit", "user@example.com", None)
    assert repr(changeset) == "<Mock 'testrepo@1'>"


# -- ResourceManagerTestCase

href = Href("/trac.cgi")


def test_resource_changeset():
    res = Resource("changeset", "42")
    assert get_resource_description(res) == "Changeset 42"
    assert get_resource_url(res, href) == "/trac.cgi/changeset/42"

    repo = Resource("repository", "repo")
    res = Resource("changeset", "42", parent=repo)
    assert get_resource_description(res) == "Changeset 42 in repo"
    assert get_resource_url(res, href) == "/trac.cgi/changeset/42/repo"


def test_resource_source():
    res = Resource("source", "/trunk/src")
    assert get_resource_description(res) == "path /trunk/src"
    assert get_resource_url(res, href) == "/trac.cgi/browser/trunk/src"

    repo = Resource("repository", "repo")
    res = Resource("source", "/trunk/src", parent=repo)
    assert get_resource_description(res) == "path /trunk/src in repo"
    assert get_resource_url(res, href) == "/trac.cgi/browser/repo/trunk/src"

    repo = Resource("repository", "repo")
    res = Resource("source", "/trunk/src", version=42, parent=repo)
    assert get_resource_description(res) == "path /trunk/src@42 in repo"
    assert get_resource_url(res, href) == "/trac.cgi/browser/repo/trunk/src?rev=42"


def test_resource_repository():
    res = Resource("repository", "testrepo")
    assert get_resource_description(res) == "Repository testrepo"
    assert get_resource_url(res, href) == "/trac.cgi/browser/testrepo"

    res = Resource("repository", "")  # default repository
    assert get_resource_description(res) == "Default repository"
    assert get_resource_url(res, href) == "/trac.cgi/browser"


# -- DbRepositoryProviderTestCase


@pytest.fixture
def db_provider():
    return DbRepositoryProvider()


def verify_raises(exc, message, func, *args, **kwargs):
    with pytest.raises(exc) as excinfo:
        func(*args, **kwargs)
    assert str(excinfo.value) == message


def do_remove(db_provider, reponame, message):
    verify_raises(TracError, message, db_provider.remove_repository, reponame)


def do_modify(db_provider, reponame, changes, message):
    verify_raises(TracError, message, db_provider.modify_repository, reponame, changes)


def do_alias(db_provider, reponame, target, message):
    verify_raises(TracError, message, db_provider.add_alias, reponame, target)


def test_add_alias(db_provider):
    db_provider.add_repository("", "/path/to/repos")
    db_provider.add_repository("target", "/path/to/repos")
    db_provider.add_alias("blah1", "")
    db_provider.add_alias("blah2", "(default)")
    db_provider.add_alias("blah3", "target")
    repositories = RepositoryManager().get_all_repositories()
    assert sorted(repositories) == ["", "blah1", "blah2", "blah3", "target"]
    assert repositories["blah1"]["alias"] == ""
    assert repositories["blah2"]["alias"] == ""
    assert repositories["blah3"]["alias"] == "target"


def test_add_alias_to_non_existent_repository(db_provider):
    do_alias(db_provider, "", "", 'Repository "(default)" doesn\'t exist')
    do_alias(db_provider, "", "(default)", 'Repository "(default)" doesn\'t exist')
    do_alias(db_provider, "blah", "", 'Repository "(default)" doesn\'t exist')
    do_alias(db_provider, "blah", "(default)", 'Repository "(default)" doesn\'t exist')
    do_alias(db_provider, "blah", "blah", 'Repository "blah" doesn\'t exist')
    do_alias(db_provider, "", "blah", 'Repository "blah" doesn\'t exist')
    do_alias(db_provider, "(default)", "blah", 'Repository "blah" doesn\'t exist')


def test_add_alias_to_repository_in_tracini(db_provider):
    set_config("repositories", ".dir", "/path/to/repos")
    set_config("repositories", ".type", "")
    set_config("repositories", "target.dir", "/path/to/repos")
    set_config("repositories", "target.type", "")
    set_config("repositories", "alias-default.alias", "")
    set_config("repositories", "alias-target.alias", "target")
    db_provider.add_alias("blah1", "")
    db_provider.add_alias("blah2", "target")
    with pytest.raises(TracError):
        db_provider.add_alias("blah3", "notfound")
    repositories = RepositoryManager().get_all_repositories()
    assert sorted(repositories) == [
        "",
        "alias-default",
        "alias-target",
        "blah1",
        "blah2",
        "target",
    ]
    assert repositories["blah1"]["alias"] == ""
    assert repositories["blah2"]["alias"] == "target"


def test_add_alias_to_alias(db_provider):
    set_config("repositories", "target.dir", "/path/to/repos")
    set_config("repositories", "target.type", "")
    set_config("repositories", ".alias", "target")
    set_config("repositories", "alias.alias", "target")
    do_alias(db_provider, "blah", "", 'Cannot create an alias to the alias "(default)"')
    do_alias(
        db_provider,
        "blah",
        "(default)",
        'Cannot create an alias to the alias "(default)"',
    )
    do_alias(
        db_provider, "blah", "alias", 'Cannot create an alias to the alias "alias"'
    )


def test_remove_repository_used_in_aliases(db_provider):
    db_provider.add_repository("", "/path/to/repos")
    db_provider.add_repository("blah", "/path/to/repos")
    db_provider.add_alias("alias-blah", "blah")
    db_provider.add_alias("alias-default", "")
    do_remove(
        db_provider, "", 'Cannot remove the repository "(default)" used in aliases'
    )
    do_remove(
        db_provider,
        "(default)",
        'Cannot remove the repository "(default)" used in aliases',
    )
    do_remove(
        db_provider, "blah", 'Cannot remove the repository "blah" used in aliases'
    )


def test_modify_repository_used_in_aliases(db_provider):
    db_provider.add_repository("", "/path/to/repos")
    db_provider.add_repository("blah", "/path/to/repos")
    db_provider.add_alias("alias-blah", "blah")
    db_provider.add_alias("alias-default", "")
    do_modify(
        db_provider,
        "",
        {"name": "new-name"},
        'Cannot rename the repository "(default)" used in aliases',
    )
    do_modify(
        db_provider,
        "(default)",
        {"name": "new-name"},
        'Cannot rename the repository "(default)" used in aliases',
    )
    do_modify(
        db_provider,
        "blah",
        {"name": "new-name"},
        'Cannot rename the repository "blah" used in aliases',
    )
    db_provider.modify_repository("", {"dir": "/path/to/new-path"})


# -- RepositoryManagerTestCase


def test_pre_process_request_sync_skipped_for_invalid_connector():
    """Repository synchronization is skipped for an invalid connector."""
    set_config("repositories", "repos.dir", "/some/path")
    set_config("repositories", "repos.type", "invalid")
    set_config("repositories", "repos.sync_per_request", True)
    req = MockRequest()
    handler = Mock()
    repos_manager = RepositoryManager()

    repos_manager.pre_process_request(req, handler)

    assert "invalid" not in repos_manager.get_supported_types()
    assert req.chrome["warnings"] == []


# -- Tracjo: the signals of RepositoryManager.notify


@pytest.fixture
def connector():
    """A connector of the type ``mock_type``, whose repositories are made
    of the changesets in the dict returned, by revision. Their ``sync``
    and ``sync_changeset`` are recorded in the list ``synced``."""
    changesets = {}
    synced = []

    class MockConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "mock_type", 8

        def get_repository(self, repos_type, repos_dir, params):
            def get_changeset(rev):
                if rev not in changesets:
                    raise NoSuchChangeset(rev)
                message, author = changesets[rev]
                return Mock(
                    Changeset,
                    repos,
                    rev,
                    message,
                    author,
                    datetime(2001, 1, 1, tzinfo=utc),
                )

            def sync_changeset(rev):
                synced.append(("sync_changeset", rev))
                return get_changeset(rev) if rev in changesets else None

            repos = Mock(
                Repository,
                params["name"],
                params,
                log,
                get_changeset=get_changeset,
                sync=lambda *args, **kwargs: synced.append(("sync",)),
                sync_changeset=sync_changeset,
            )
            return repos

    registry.enable_component(MockConnector)
    DbRepositoryProvider().add_repository("mock", "/", "mock_type")
    connector = MockConnector()
    connector.changesets = changesets
    connector.synced = synced
    return connector


@pytest.fixture
def received():
    """The calls of the receivers of the change signals."""
    calls = []

    def changeset_added(sender, repos, changeset, **kwargs):
        calls.append(("added", sender, repos.reponame, changeset.rev, kwargs))

    def changeset_modified(sender, repos, changeset, old_changeset, **kwargs):
        calls.append(("modified", repos.reponame, changeset.rev, old_changeset))

    signals.changeset_added.connect(changeset_added)
    signals.changeset_modified.connect(changeset_modified)
    yield calls
    signals.changeset_added.disconnect(changeset_added)
    signals.changeset_modified.disconnect(changeset_modified)


def test_notify_changeset_added_sends_signal(connector, received):
    connector.changesets.update({"1": ("First", "joe"), "2": ("Second", "jane")})
    errors = RepositoryManager().notify("changeset_added", "mock", ["1", "2"])

    assert errors == []
    assert [call[:4] for call in received] == [
        ("added", type(RepositoryManager().get_repository("mock")), "mock", "1"),
        ("added", type(RepositoryManager().get_repository("mock")), "mock", "2"),
    ]
    # the repository is synchronized before the receivers are called
    assert connector.synced[0] == ("sync",)
    assert received[0][4] == {"signal": signals.changeset_added}


def test_notify_changeset_modified_passes_old_changeset(connector, received):
    connector.changesets["1"] = ("First", "joe")
    errors = RepositoryManager().notify("changeset_modified", "mock", ["1"])

    assert errors == []
    assert len(received) == 1
    kind, reponame, rev, old_changeset = received[0]
    assert (kind, reponame, rev) == ("modified", "mock", "1")
    assert old_changeset.message == "First"
    assert ("sync_changeset", "1") in connector.synced


def test_notify_skips_missing_changesets(connector, received):
    connector.changesets["2"] = ("Second", "jane")
    errors = RepositoryManager().notify("changeset_added", "mock", ["1", "2"])

    assert errors == ["NoSuchChangeset: No changeset 1 in the repository"]
    assert [call[3] for call in received] == ["2"]


def test_notify_unknown_repository(connector, received):
    errors = RepositoryManager().notify("changeset_added", "unknown", ["1"])

    assert errors == ["Repository 'unknown' not found"]
    assert received == []


def test_notify_receiver_error_reaches_the_caller(connector):
    """As in Trac, an error in a receiver is not caught."""
    connector.changesets.update({"1": ("First", "joe"), "2": ("Second", "jane")})
    revs = []

    def failing(sender, changeset, **kwargs):
        revs.append(changeset.rev)
        raise ValueError("boom")

    signals.changeset_added.connect(failing)
    try:
        with pytest.raises(ValueError, match="boom"):
            RepositoryManager().notify("changeset_added", "mock", ["1", "2"])
    finally:
        signals.changeset_added.disconnect(failing)
    assert revs == ["1"]


# -- Tracjo: the caches follow the repository table


def test_repositories_follow_rows_saved_one_by_one(db_provider):
    db_provider.add_repository("repos", "/path/to/repos")
    rm = RepositoryManager()
    info = rm.get_all_repositories()["repos"]
    assert info["dir"] == "/path/to/repos"

    # as the Django admin or the shell would do it
    row = RepositoryAttribute.objects.get(id=info["id"], name="dir")
    row.value = "/other/path"
    row.save()
    assert rm.get_all_repositories()["repos"]["dir"] == "/other/path"

    RepositoryAttribute.objects.create(id=info["id"], name="hidden", value="1")
    assert rm.get_all_repositories()["repos"]["hidden"] == "1"

    RepositoryAttribute.objects.get(id=info["id"], name="name").delete()
    assert "repos" not in rm.get_all_repositories()


def test_repositories_follow_configuration():
    rm = RepositoryManager()
    assert rm.get_all_repositories() == {}
    set_config("repositories", "repos.dir", "/path/to/repos")
    assert list(RepositoryManager().get_all_repositories()) == ["repos"]


def test_repositories_reloaded_in_other_processes(db_provider):
    """Another process sees the changes made in bulk by the provider: the
    instance cache depends on a value cached for all processes."""
    rm = RepositoryManager()
    assert rm.get_all_repositories() == {}
    token = rm._repositories_token
    db_provider.add_repository("repos", "/path/to/repos")
    assert rm._repositories_token is not token
    assert list(rm.get_all_repositories()) == ["repos"]


def test_get_repository_id_reuses_and_creates_ids():
    rm = RepositoryManager()
    first = rm.get_repository_id("first")
    second = rm.get_repository_id("second")
    assert second == first + 1
    assert rm.get_repository_id("first") == first
    assert RepositoryAttribute.objects.filter(name="name").count() == 2


def test_remove_repository_removes_its_rows(db_provider):
    from tracjo.versioncontrol.models import NodeChange, Revision

    db_provider.add_repository("repos", "/path/to/repos")
    id = RepositoryManager().get_all_repositories()["repos"]["id"]
    Revision.objects.create(repos=id, rev="1")
    NodeChange.objects.create(repos=id, rev="1", path="trunk")
    db_provider.remove_repository("repos")
    assert not RepositoryAttribute.objects.filter(id=id).exists()
    assert not Revision.objects.filter(repos=id).exists()
    assert not NodeChange.objects.filter(repos=id).exists()
    assert "repos" not in RepositoryManager().get_all_repositories()


def test_sync_per_request(connector, db_provider):
    db_provider.modify_repository("mock", {"sync_per_request": "1"})
    rm = RepositoryManager()
    req = MockRequest()

    assert rm.pre_process_request(req, None) is None  # static files
    assert connector.synced == []
    handler = Mock()
    assert rm.pre_process_request(req, handler) is handler
    assert connector.synced == [("sync",)]
    assert req.chrome["warnings"] == []


def test_repositories_closed_at_the_end_of_requests(connector):
    import threading

    from django.core.signals import request_finished

    rm = RepositoryManager()
    repos = rm.get_repository("mock")
    assert rm.get_repository("mock") is repos  # cached for the thread
    closed = []
    repos.close = lambda: closed.append(repos.reponame)

    request_finished.send(sender=None)

    assert closed == ["mock"]
    assert threading.get_ident() not in rm._cache
    assert rm.get_repository("mock") is not repos
