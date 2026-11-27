"""Tests of the revision log (ported from
``trac/versioncontrol/web_ui/tests/log.py``).

The repository is the mock repository of Trac's test (`MockRepository`),
opened by a connector which the tests enable. The requests go to the view
of the log, as given by the URL configuration, where Trac's tests call
``match_request`` and ``process_request``; they have Trac's script name,
``/trac.cgi``.
"""

from datetime import datetime, timedelta

import pytest
from django.urls import resolve

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource
from tracjo.perm.api import IPermissionPolicy
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    IRepositoryConnector,
    Node,
    NoSuchChangeset,
    Repository,
    RepositoryManager,
)
from tracjo.web.api import parse_arg_list
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockPerm, MockRequest
from tracjo.wiki.formatter import format_to_html

pytestmark = pytest.mark.django_db

mock_repotype = "mock:" + __name__


class MockRepository(Repository):
    has_linear_changesets = True

    def get_youngest_rev(self):
        return 100

    def normalize_path(self, path):
        return path.strip("/") if path else ""

    def normalize_rev(self, rev):
        if rev is None or rev == "":
            return self.youngest_rev
        try:
            nrev = int(rev)
        except Exception:
            raise NoSuchChangeset(rev) from None
        else:
            if not (1 <= nrev <= self.youngest_rev) or nrev % 3 != 1:
                raise NoSuchChangeset(rev)
            return nrev

    def get_node(self, path, rev):
        assert rev % 3 == 1  # allow only 3n + 1
        assert path in ("file", "file-old")
        return MockNode(self, path, rev, Node.FILE)

    def get_changeset(self, rev):
        assert rev % 3 == 1  # allow only 3n + 1
        return MockChangeset(
            self,
            rev,
            f"message-{rev}",
            f"author-{rev}",
            datetime(2001, 1, 1, tzinfo=utc) + timedelta(seconds=rev),
        )

    def previous_rev(self, rev, path=""):
        assert rev % 3 == 1  # allow only 3n + 1
        return rev - 3 if rev > 0 else None

    def get_path_history(self, path, rev=None, limit=None):
        histories = [
            (path, 100, Changeset.DELETE),
            (path, 40, Changeset.MOVE),
            (path + "-old", 1, Changeset.ADD),
        ]
        for history in histories:
            if limit is not None and limit <= 0:
                break
            if rev is None or rev >= history[1]:
                yield history
                if limit is not None:
                    limit -= 1

    def rev_older_than(self, rev1, rev2):
        return self.normalize_rev(rev1) < self.normalize_rev(rev2)

    def close(self):
        pass

    def _not_implemented(self, *args, **kwargs):
        raise NotImplementedError

    get_changes = _not_implemented
    get_oldest_rev = _not_implemented
    next_rev = _not_implemented


class MockChangeset(Changeset):
    def get_changes(self):
        return iter(())


class MockNode(Node):
    def __init__(self, repos, path, rev, kind):
        super().__init__(repos, path, rev, kind)
        self.created_path = path
        self.created_rev = rev

    def get_history(self, limit=None):
        youngest_rev = self.repos.youngest_rev
        rev = self.rev
        path = self.path
        while rev > 0:
            if limit is not None:
                if limit <= 0:
                    return
                limit -= 1
            if rev == 1:
                change = Changeset.ADD
            elif rev == 40:
                change = Changeset.MOVE
            elif rev == youngest_rev:
                change = Changeset.DELETE
            else:
                change = Changeset.EDIT
            yield path, rev, change
            if rev == 40:
                path += "-old"
            rev -= 3

    def _not_implemented(self, *args, **kwargs):
        raise NotImplementedError

    get_annotations = _not_implemented
    get_content = _not_implemented
    get_content_length = _not_implemented
    get_content_type = _not_implemented
    get_entries = _not_implemented
    get_last_modified = _not_implemented
    get_properties = _not_implemented


def make_request(**kwargs):
    """Return a request with Trac's script name; without `authname`, made
    by somebody who is allowed everything, as Trac's ``MockRequest`` is."""
    kwargs.setdefault("script_name", "/trac.cgi")
    req = MockRequest(**kwargs)
    if "authname" not in kwargs:
        req.perm = MockPerm()
    return req


def process_request(req):
    """Give the request to the view its URL leads to (Trac:
    ``match_request``, then ``process_request``)."""
    match = resolve(req.path_info)
    return match.func(req, *match.args, **match.kwargs)


@pytest.fixture(autouse=True)
def environment():
    class MockRepositoryConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield mock_repotype, 8

        def get_repository(self, repos_type, repos_dir, params):
            return MockRepository("mock:" + repos_dir, params, self.log)

    registry.enable_component(MockRepositoryConnector)
    provider = DbRepositoryProvider()
    provider.add_repository("mock", "/", mock_repotype)
    yield
    RepositoryManager().reload_repositories()


# -- LogModuleTestCase


def test_default_repository_not_configured():
    """Test for regression of https://trac.edgewall.org/ticket/11599."""
    req = make_request(path_info="/log/", args={"new_path": "/"})
    with pytest.raises(TracError):
        process_request(req)


def test_without_rev():
    req = make_request(path_info="/log/mock/file", args={"limit": "4"})
    rv = process_request(req)
    assert rv.template_name == "revisionlog.html"
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [100, 97, 94, 91, 88]
    assert [item["change"] for item in items] == ["delete"] + ["edit"] * 3 + [None]
    links = req.chrome["links"]["next"]
    assert (
        links[0]["href"] == "/trac.cgi/log/mock/file?limit=4&mode=stop_on_copy&rev=88"
    )
    assert len(links) == 1


def test_with_rev():
    req = make_request(path_info="/log/mock/file", args={"rev": "49"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [49, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 4 + ["file-old"]
    assert [item["change"] for item in items] == ["edit"] * 3 + ["move", "edit"]
    assert "next" not in req.chrome["links"]


def test_with_rev_and_limit():
    req = make_request(path_info="/log/mock/file", args={"rev": "49", "limit": "4"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [49, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 4 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 4 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 4 + ["file-old"]
    assert [item["change"] for item in items] == ["edit"] * 3 + ["move", None]
    links = req.chrome["links"]["next"]
    assert (
        links[0]["href"]
        == "/trac.cgi/log/mock/file-old?limit=4&mode=stop_on_copy&rev=37"
    )
    assert len(links) == 1


def test_with_rev_on_start():
    req = make_request(path_info="/log/mock/file-old", args={"rev": "10"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 4
    assert [item["rev"] for item in items] == [10, 7, 4, 1]
    assert [item["path"] for item in items] == ["file-old"] * 4
    assert [item["depth"] for item in items] == [1] * 4
    assert [item.get("copyfrom_path") for item in items] == [None] * 4
    assert [item["change"] for item in items] == ["edit"] * 3 + ["add"]
    assert "next" not in req.chrome["links"]


def test_with_rev_and_limit_on_start():
    req = make_request(path_info="/log/mock/file-old", args={"rev": "10", "limit": "4"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 4
    assert [item["rev"] for item in items] == [10, 7, 4, 1]
    assert [item["path"] for item in items] == ["file-old"] * 4
    assert [item["depth"] for item in items] == [1] * 4
    assert [item.get("copyfrom_path") for item in items] == [None] * 4
    assert [item["change"] for item in items] == ["edit"] * 3 + ["add"]
    assert "next" not in req.chrome["links"]


def test_with_invalid_rev():
    def fn(message, **kwargs):
        req = make_request(path_info="/log/mock/file", **kwargs)
        with pytest.raises(NoSuchChangeset) as excinfo:
            process_request(req)
        assert str(excinfo.value) == message

    fn("No changeset 101 in the repository", args={"rev": "101"})
    fn("No changeset 0 in the repository", args={"rev": "0"})
    fn("No changeset 43-46 in the repository", args={"rev": "43-46"})


def test_revranges_1():
    req = make_request(path_info="/log/mock/file", args={"revs": "70,79-82,94-100"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 9
    assert [item["rev"] for item in items] == [100, 97, 94, 91, 82, 79, 76, 70, 67]
    assert [item["path"] for item in items] == ["file"] * 9
    assert [item["depth"] for item in items] == [1] * 9
    assert [item.get("copyfrom_path") for item in items] == [None] * 9
    assert [item["change"] for item in items] == [
        "delete",
        "edit",
        "edit",
        None,
        "edit",
        "edit",
        None,
        "edit",
        None,
    ]
    assert "next" not in req.chrome["links"]


def test_revranges_2():
    req = make_request(path_info="/log/mock/file", args={"revs": "22-49"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [49, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 4 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 4 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 4 + ["file-old"]
    assert [item["change"] for item in items] == ["edit"] * 3 + ["move", "edit"]
    assert "next" not in req.chrome["links"]


def test_revranges_3():
    req = make_request(path_info="/log/mock/file", args={"revs": "22-46,55-61"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 8
    assert [item["rev"] for item in items] == [61, 58, 55, 52, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 7 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 7 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 7 + ["file-old"]
    assert [item["change"] for item in items] == [
        "edit",
        "edit",
        "edit",
        None,
        "edit",
        "edit",
        "move",
        "edit",
    ]
    assert "next" not in req.chrome["links"]


def test_revranges_4():
    req = make_request(path_info="/log/mock/file", args={"revs": "40-46,55-61"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 8
    assert [item["rev"] for item in items] == [61, 58, 55, 52, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 7 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 7 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 7 + ["file-old"]
    assert [item["change"] for item in items] == [
        "edit",
        "edit",
        "edit",
        None,
        "edit",
        "edit",
        "move",
        None,
    ]
    assert "next" not in req.chrome["links"]


def test_revranges_1_with_limit():
    req = make_request(
        path_info="/log/mock/file", args={"revs": "70,79-82,94-100", "limit": "4"}
    )
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 6
    assert [item["rev"] for item in items] == [100, 97, 94, 91, 82, 79]
    assert [item["path"] for item in items] == ["file"] * 6
    assert [item["depth"] for item in items] == [1] * 6
    assert [item.get("copyfrom_path") for item in items] == [None] * 6
    assert [item["change"] for item in items] == [
        "delete",
        "edit",
        "edit",
        None,
        "edit",
        None,
    ]
    assert "next" in req.chrome["links"]
    links = req.chrome["links"]["next"]
    assert (
        links[0]["href"] == "/trac.cgi/log/mock/file?limit=4&mode=stop_on_copy&"
        "rev=79&revs=70%2C79"
    )
    assert len(links) == 1


def test_revranges_1_next_link_with_limits():
    def next_link_args(limit):
        req = make_request(
            path_info="/log/mock/file",
            args={"revs": "70,79-82,94-100", "limit": str(limit)},
        )
        process_request(req)
        links = req.chrome["links"]
        if "next" in links:
            link = links["next"][0]["href"]
            _path_info, query_string = link.split("?", 1)
            return dict(parse_arg_list(query_string))
        else:
            return None

    assert next_link_args(1) == {
        "limit": "1",
        "rev": "97",
        "revs": "70,79-82,94-97",
        "mode": "stop_on_copy",
    }
    assert next_link_args(2) == {
        "limit": "2",
        "rev": "94",
        "revs": "70,79-82,94",
        "mode": "stop_on_copy",
    }
    assert next_link_args(3) == {
        "limit": "3",
        "rev": "91",
        "revs": "70,79-82",
        "mode": "stop_on_copy",
    }
    assert next_link_args(4) == {
        "limit": "4",
        "rev": "79",
        "revs": "70,79",
        "mode": "stop_on_copy",
    }
    assert next_link_args(5) == {
        "limit": "5",
        "rev": "76",
        "revs": "70",
        "mode": "stop_on_copy",
    }
    assert next_link_args(6) is None


def test_revranges_2_with_limit():
    req = make_request(path_info="/log/mock/file", args={"revs": "22-49", "limit": "4"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [49, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 4 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 4 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 4 + ["file-old"]
    assert [item["change"] for item in items] == ["edit"] * 3 + ["move", None]
    assert "next" in req.chrome["links"]
    links = req.chrome["links"]["next"]
    assert (
        links[0]["href"] == "/trac.cgi/log/mock/file-old?limit=4&mode="
        "stop_on_copy&rev=37&revs=22-37"
    )
    assert len(links) == 1


def test_revranges_3_with_limit():
    req = make_request(
        path_info="/log/mock/file", args={"revs": "22-46,55-61", "limit": "7"}
    )
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 8
    assert [item["rev"] for item in items] == [61, 58, 55, 52, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 7 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 7 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 7 + ["file-old"]
    assert [item["change"] for item in items] == [
        "edit",
        "edit",
        "edit",
        None,
        "edit",
        "edit",
        "move",
        "edit",
    ]
    assert "next" not in req.chrome["links"]


def test_revranges_4_with_limit():
    req = make_request(
        path_info="/log/mock/file", args={"revs": "40-46,55-61", "limit": "7"}
    )
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 8
    assert [item["rev"] for item in items] == [61, 58, 55, 52, 46, 43, 40, 37]
    assert [item["path"] for item in items] == ["file"] * 7 + ["file-old"]
    assert [item["depth"] for item in items] == [1] * 7 + [2]
    assert [item.get("copyfrom_path") for item in items] == [None] * 7 + ["file-old"]
    assert [item["change"] for item in items] == [
        "edit",
        "edit",
        "edit",
        None,
        "edit",
        "edit",
        "move",
        None,
    ]
    assert "next" not in req.chrome["links"]


def test_invalid_revranges():
    def fn(message, **kwargs):
        req = make_request(path_info="/log/mock/file", **kwargs)
        with pytest.raises(NoSuchChangeset) as excinfo:
            process_request(req)
        assert str(excinfo.value) == message

    fn("No changeset 101 in the repository", args={"revs": "101"})
    fn("No changeset 0 in the repository", args={"revs": "0"})
    fn("No changeset 0 in the repository", args={"revs": "0-43"})
    fn("No changeset 101 in the repository", args={"revs": "43-101"})
    fn("No changeset 43-46-49 in the repository", args={"revs": "43-46-49"})
    fn("No changeset 50 in the repository", args={"revs": "43-46,50,52-55"})


def test_follow_copy():
    req = make_request(
        path_info="/log/mock/file",
        args={"rev": "43", "limit": "4", "mode": "follow_copy"},
    )
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 5
    assert [item["rev"] for item in items] == [43, 40, 37, 34, 31]
    assert [item["path"] for item in items] == [
        "file",
        "file",
        "file-old",
        "file-old",
        "file-old",
    ]
    assert [item["depth"] for item in items] == [1, 1, 2, 2, 2]
    assert [item.get("copyfrom_path") for item in items] == [
        None,
        None,
        "file-old",
        None,
        None,
    ]
    assert [item["change"] for item in items] == ["edit", "move", "edit", "edit", None]
    links = req.chrome["links"]["next"]
    assert (
        links[0]["href"]
        == "/trac.cgi/log/mock/file-old?limit=4&mode=follow_copy&rev=31"
    )
    assert len(links) == 1


def test_path_history():
    req = make_request(path_info="/log/mock/file", args={"mode": "path_history"})
    rv = process_request(req)
    items = rv.context_data["items"]
    assert len(items) == 3
    assert [item["change"] for item in items] == ["delete", "move", "add"]
    assert "next" not in req.chrome["links"]


def _format_to_html(authname, wiki):
    resource = Resource("wiki", "WikiStart")
    req = make_request(authname=authname)
    return str(format_to_html(web_context(req, resource), wiki))


def test_log_link_checking_repository_resource():
    class LogModulePermissionPolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if action == "LOG_VIEW":
                if resource.realm != "source":
                    raise AssertionError(f"Invalid realm {resource.realm!r}")
                if resource.id == "deny" or resource.id.endswith("/deny"):
                    return False
                if resource.id == "allow" or resource.id.endswith("/allow"):
                    return True
                return username != "anonymous"
            return None

    registry.enable_component(LogModulePermissionPolicy)
    config.set(
        "trac",
        "permission_policies",
        "LogModulePermissionPolicy, DefaultPermissionPolicy",
    )

    assert ' title="No permission to view change log"' in _format_to_html(
        "anonymous", "log:mock@42-43"
    )
    assert ' href="/trac.cgi/log/mock/allow?revs=42-43"' in _format_to_html(
        "anonymous", "log:mock/allow@42-43"
    )
    assert ' href="/trac.cgi/log/mock/?revs=42-43"' in _format_to_html(
        "blah", "log:mock@42-43"
    )
    assert ' title="No permission to view change log"' in _format_to_html(
        "blah", "log:mock/deny"
    )
