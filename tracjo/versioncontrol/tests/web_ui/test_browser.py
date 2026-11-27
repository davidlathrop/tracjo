"""Tests of the repository browser (ported from
``trac/versioncontrol/web_ui/tests/browser.py``).

The repositories are mock repositories, as in Trac's tests, built with
`Mock` by a connector which the tests enable. Trac's tests use
``AuthzPolicy`` (``tracopt.perm.authz_policy``, chunk 13) with the rules of
`AUTHZ_POLICY`; here a stand-in applies the same rules
(`authz_policy_stub`).

The requests go to the view of the browser, as given by the URL
configuration, where Trac's tests call ``match_request`` and
``process_request``; the template and the data of Trac's result are the
``template_name`` and the ``context_data`` of the response.
"""

import io
import posixpath
import zipfile
from datetime import datetime

import pytest
from django.urls import resolve

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import ResourceNotFound
from tracjo.perm.api import PermissionDenied, PermissionSystem
from tracjo.utils.datefmt import utc
from tracjo.utils.text import to_utf8
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    IRepositoryConnector,
    Node,
    NoSuchNode,
    Repository,
    RepositoryManager,
)
from tracjo.versioncontrol.web_ui.browser import BrowserModule, IPropertyRenderer
from tracjo.web.testing import MockPerm, MockRequest

from ..helpers import Mock, authz_policy_stub

pytestmark = pytest.mark.django_db


AUTHZ_POLICY = """\
[repository:*allow*@*/source:*deny*]
anonymous = !BROWSER_VIEW, !FILE_VIEW

[repository:*deny*@*/source:*allow*]
anonymous = BROWSER_VIEW, FILE_VIEW

[repository:*allow*@*]
anonymous = BROWSER_VIEW, FILE_VIEW

[repository:*deny*@*]
anonymous = !BROWSER_VIEW, !FILE_VIEW

"""


def make_request(**kwargs):
    """Return a request; without `authname`, made by somebody who is
    allowed everything, as Trac's ``MockRequest`` is."""
    req = MockRequest(**kwargs)
    if "authname" not in kwargs:
        req.perm = MockPerm()
    return req


def process_request(req):
    """Give the request to the view its URL leads to (Trac:
    ``match_request``, then ``process_request``)."""
    match = resolve(req.path_info)
    return match.func(req, *match.args, **match.kwargs)


def grant_perm(username, *actions):
    for action in actions:
        PermissionSystem().grant_permission(username, action)


def get_navigation_items(req):
    return BrowserModule().get_navigation_items(req)


@pytest.fixture(autouse=True)
def environment():
    """The mock connector and the property renderer of Trac's test, the
    permission policies with the authz rules, and the repositories."""

    class MockRepositoryConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "mock", 8

        def get_repository(self, repos_type, repos_dir, params):
            t = datetime(2017, 3, 31, 12, 34, 56, tzinfo=utc)

            def get_changeset(rev):
                return Mock(Changeset, repos, rev, "message", "author", t)

            def get_node(path, rev):
                if "missing" in path:
                    raise NoSuchNode(path, rev)
                basename = posixpath.basename(path)
                if "file" in basename:
                    kind = Node.FILE
                    entries = ()
                else:
                    kind = Node.DIRECTORY
                    if "dir" in basename:
                        entries = ["file.txt"]
                    else:
                        entries = ["dir1", "dir2"]
                    entries = [posixpath.join(path, entry) for entry in entries]
                content = b"Contents for %s" % to_utf8(path)
                properties = {}
                if "properties" in path:
                    properties["mock-1"] = 1
                    properties["mock-9"] = 9
                node = Mock(
                    Node,
                    repos,
                    path,
                    rev,
                    kind,
                    created_path=path,
                    created_rev=rev,
                    get_entries=lambda: iter(get_node(entry, rev) for entry in entries),
                    get_properties=lambda: properties,
                    get_content=lambda: io.BytesIO(content),
                    get_content_length=lambda: len(content),
                    get_content_type=lambda: "application/octet-stream",
                    get_last_modified=lambda: t,
                )
                return node

            if params["name"] == "raise":
                raise TracError("")
            else:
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

    class MockPropertyRenderer(Component, IPropertyRenderer):
        def match_property(self, name, mode):
            if name.startswith("mock-"):
                return int(name[5:])
            return 0

        def render_property(self, name, mode, context, props):
            return f"<name={name!r}, mode={mode!r}>"

    registry.enable_component(MockRepositoryConnector)
    registry.enable_component(MockPropertyRenderer)
    registry.enable_component(authz_policy_stub(AUTHZ_POLICY))
    config.set(
        "trac", "permission_policies", "AuthzPolicyStub, DefaultPermissionPolicy"
    )
    provider = DbRepositoryProvider()
    provider.add_repository("(default)", "/", "mock")
    provider.add_repository("allow", "/", "mock")
    provider.add_repository("deny", "/", "mock")
    provider.add_repository("raise", "/", "mock")
    yield
    RepositoryManager().reload_repositories()


# -- BrowserModulePermissionsTestCase


def test_get_navigation_items_with_browser_view():
    grant_perm("anonymous", "BROWSER_VIEW")
    provider = DbRepositoryProvider()
    req = make_request(path_info="/")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("allow")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("deny")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("(default)")
    assert list(get_navigation_items(req)) == []


def test_get_navigation_items_without_browser_view():
    provider = DbRepositoryProvider()
    req = make_request(path_info="/")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("(default)")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("deny")
    assert next(get_navigation_items(req))[1] == "browser"

    provider.remove_repository("allow")
    assert list(get_navigation_items(req)) == []


def test_repository_with_browser_view():
    grant_perm("anonymous", "BROWSER_VIEW")

    req = make_request(authname="anonymous", path_info="/browser/")
    rv = process_request(req)
    assert rv.context_data["repos"].name == ""

    req = make_request(authname="anonymous", path_info="/browser/allow")
    rv = process_request(req)
    assert rv.context_data["repos"].name == "allow"

    req = make_request(authname="anonymous", path_info="/browser/deny")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    e = excinfo.value
    assert e.action == "BROWSER_VIEW"
    assert e.resource.realm == "source"
    assert e.resource.id == "/"
    assert e.resource.parent.realm == "repository"
    assert e.resource.parent.id == "deny"

    DbRepositoryProvider().remove_repository("(default)")
    req = make_request(path_info="/browser/")
    rv = process_request(req)
    assert rv.context_data["repos"] is None

    req = make_request(path_info="/browser/blah-blah-file")
    with pytest.raises(ResourceNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No node blah-blah-file"


def test_repository_without_browser_view():
    req = make_request(authname="anonymous", path_info="/browser/")
    rv = process_request(req)
    # cannot view default repository but don't raise PermissionError
    assert rv.context_data["repos"] is None

    req = make_request(path_info="/browser/allow")
    rv = process_request(req)
    assert rv.context_data["repos"].name == "allow"

    req = make_request(authname="anonymous", path_info="/browser/deny")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    e = excinfo.value
    assert e.action == "BROWSER_VIEW"
    assert e.resource.realm == "source"
    assert e.resource.id == "/"
    assert e.resource.parent.realm == "repository"
    assert e.resource.parent.id == "deny"

    DbRepositoryProvider().remove_repository("(default)")
    req = make_request(path_info="/browser/")
    rv = process_request(req)
    assert rv.context_data["repos"] is None

    req = make_request(authname="anonymous", path_info="/browser/blah-blah-file")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    assert excinfo.value.action == "BROWSER_VIEW"
    assert excinfo.value.resource is None


def test_node_with_file_view():
    grant_perm("anonymous", "BROWSER_VIEW", "FILE_VIEW")

    req = make_request(authname="anonymous", path_info="/browser/file")
    rv = process_request(req)
    assert rv.context_data["repos"].name == ""
    assert rv.context_data["path"] == "file"

    req = make_request(authname="anonymous", path_info="/browser/allow-file")
    rv = process_request(req)
    assert rv.context_data["repos"].name == ""
    assert rv.context_data["path"] == "allow-file"

    req = make_request(authname="anonymous", path_info="/browser/deny-file")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    e = excinfo.value
    assert e.action == "FILE_VIEW"
    assert e.resource.realm == "source"
    assert e.resource.id == "deny-file"
    assert e.resource.parent.realm == "repository"
    assert e.resource.parent.id == ""


def test_node_in_allowed_repos_with_file_view():
    grant_perm("anonymous", "BROWSER_VIEW", "FILE_VIEW")

    req = make_request(authname="anonymous", path_info="/browser/allow/file")
    rv = process_request(req)
    assert rv.context_data["repos"].name == "allow"
    assert rv.context_data["path"] == "file"

    req = make_request(authname="anonymous", path_info="/browser/allow/allow-file")
    rv = process_request(req)
    assert rv.context_data["repos"].name == "allow"
    assert rv.context_data["path"] == "allow-file"

    req = make_request(authname="anonymous", path_info="/browser/allow/deny-file")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    e = excinfo.value
    assert e.action == "FILE_VIEW"
    assert e.resource.realm == "source"
    assert e.resource.id == "deny-file"
    assert e.resource.parent.realm == "repository"
    assert e.resource.parent.id == "allow"


def test_node_in_denied_repos_with_file_view():
    grant_perm("anonymous", "BROWSER_VIEW", "FILE_VIEW")

    req = make_request(authname="anonymous", path_info="/browser/deny/allow-file")
    rv = process_request(req)
    assert rv.context_data["repos"].name == "deny"
    assert rv.context_data["path"] == "allow-file"

    for path in ("file", "deny-file"):
        req = make_request(authname="anonymous", path_info="/browser/deny/" + path)
        with pytest.raises(PermissionDenied) as excinfo:
            process_request(req)
        e = excinfo.value
        assert e.action == "FILE_VIEW", path
        assert e.resource.realm == "source"
        assert e.resource.id == path
        assert e.resource.parent.realm == "repository"
        assert e.resource.parent.id == "deny"


def test_missing_node_with_browser_view():
    grant_perm("anonymous", "BROWSER_VIEW")
    req = make_request(path_info="/browser/allow/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)
    req = make_request(path_info="/browser/deny/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)
    req = make_request(path_info="/browser/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)


def test_missing_node_without_browser_view():
    req = make_request(path_info="/browser/allow/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)
    req = make_request(path_info="/browser/deny/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)
    req = make_request(path_info="/browser/missing")
    with pytest.raises(ResourceNotFound):
        process_request(req)


def test_repository_index_with_hidden_default_repos():
    grant_perm("anonymous", "BROWSER_VIEW", "FILE_VIEW")
    provider = DbRepositoryProvider()
    provider.modify_repository("(default)", {"hidden": "enabled"})
    req = make_request(authname="anonymous", path_info="/browser/")
    rv = process_request(req)
    data = rv.context_data
    assert data["repos"] is None
    repo_data = data["repo"]  # for repository index
    assert repo_data["repositories"][0][0] == "allow"
    assert repo_data["repositories"][1][0] == "raise"
    assert len(repo_data["repositories"]) == 2


def test_node_in_hidden_default_repos():
    grant_perm("anonymous", "BROWSER_VIEW", "FILE_VIEW")
    provider = DbRepositoryProvider()
    provider.modify_repository("(default)", {"hidden": "enabled"})
    req = make_request(path_info="/browser/blah-blah-file")
    rv = process_request(req)
    data = rv.context_data
    assert data["reponame"] == ""
    assert data["path"] == "blah-blah-file"


def test_no_viewable_repositories_with_browser_view():
    grant_perm("anonymous", "BROWSER_VIEW")
    provider = DbRepositoryProvider()

    provider.remove_repository("allow")
    provider.remove_repository("(default)")
    provider.remove_repository("raise")

    req = make_request(authname="anonymous", path_info="/browser/")
    with pytest.raises(ResourceNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No viewable repositories"
    req = make_request(path_info="/browser/allow/")
    with pytest.raises(ResourceNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No node allow"
    req = make_request(authname="anonymous", path_info="/browser/deny/")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    e = excinfo.value
    assert e.action == "BROWSER_VIEW"
    assert e.resource.realm == "source"
    assert e.resource.id == "/"
    assert e.resource.parent.realm == "repository"
    assert e.resource.parent.id == "deny"

    provider.remove_repository("deny")
    req = make_request(path_info="/browser/")
    with pytest.raises(ResourceNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No viewable repositories"
    req = make_request(path_info="/browser/deny/")
    with pytest.raises(ResourceNotFound) as excinfo:
        process_request(req)
    assert str(excinfo.value) == "No node deny"


def test_no_viewable_repositories_without_browser_view():
    provider = DbRepositoryProvider()
    provider.remove_repository("allow")
    req = make_request(authname="anonymous", path_info="/browser/")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    assert excinfo.value.action == "BROWSER_VIEW"
    assert excinfo.value.resource is None
    provider.remove_repository("deny")
    provider.remove_repository("(default)")
    req = make_request(authname="anonymous", path_info="/browser/")
    with pytest.raises(PermissionDenied) as excinfo:
        process_request(req)
    assert excinfo.value.action == "BROWSER_VIEW"
    assert excinfo.value.resource is None


def test_zip_archive():
    req = make_request(path_info="/browser/trunk", args={"format": "zip"})
    response = process_request(req)

    z = zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content)), "r")
    assert sorted(i.filename for i in z.infolist()) == [
        "trunk/dir1/",
        "trunk/dir1/file.txt",
        "trunk/dir2/",
        "trunk/dir2/file.txt",
    ]

    zi = z.getinfo("trunk/dir1/")
    assert zi.external_attr == (0o40755 << 16) | 0x10

    zi = z.getinfo("trunk/dir1/file.txt")
    assert zi.external_attr == 0o644 << 16
    assert z.read("trunk/dir1/file.txt") == b"Contents for trunk/dir1/file.txt"
    assert zi.date_time == (2017, 3, 31, 12, 34, 56)

    zi = z.getinfo("trunk/dir2/file.txt")
    assert zi.external_attr == 0o644 << 16
    assert z.read("trunk/dir2/file.txt") == b"Contents for trunk/dir2/file.txt"
    assert zi.date_time == (2017, 3, 31, 12, 34, 56)


def test_properties_with_property_renderer():
    req = make_request(path_info="/browser/properties/file.txt")
    rv = process_request(req)
    assert rv.context_data["properties"] == [
        {
            "name": "mock-1",
            "rendered": None,
            "value": "<name='mock-1', mode='browser'>",
        },
        {
            "name": "mock-9",
            "rendered": None,
            "value": "<name='mock-9', mode='browser'>",
        },
    ]
