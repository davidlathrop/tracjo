"""Tests of the renderers of the Subversion properties
(`tracjo.contrib.versioncontrol.svn.svn_prop`), which need no binding.

``ExternalsPropertyTests`` of Trac's ``tracopt/versioncontrol/svn/tests/
svn_fs.py`` need no repository and are here. The tests of the merge
property renderers (``test_merge_prop_*`` and ``test_render_needslock`` of
``NormalTests``) run on Trac's test repository in `test_svn_fs`, where the
bindings are installed; here they run on `MockSvnRepository`, which
answers what the renderers ask (nodes, copy ancestry, branch origins,
changed revisions) as the repository loaded from ``svnrepos.dump`` does,
with the same expectations.
"""

import textwrap

import pytest

from tracjo.contrib.versioncontrol.svn import svn_prop
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.resource import Resource
from tracjo.utils.html import Fragment
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    IRepositoryConnector,
    Node,
    NoSuchNode,
    Repository,
)
from tracjo.web.chrome import web_context
from tracjo.web.context import RenderingContext
from tracjo.web.testing import MockRequest

from .helpers import create_context, row_col

pytestmark = pytest.mark.django_db

REPOS_NAME = "repo"
HEAD = 31

# -- what the merge property renderers ask of the repository of Trac's
#    tests (svnrepos.dump), at the revisions they ask it


def _revs(first, last, path):
    return [(path, rev) for rev in range(first, last + 1)]


#: The revisions at which a path exists.
EXISTENCE = {
    "tête": range(1, HEAD + 1),
    "branches/v1x": [*range(8, 11), *range(12, HEAD + 1)],
    "branches/v2": range(16, HEAD + 1),
    "branches/v3": range(22, HEAD + 1),
}

#: The history of a path at HEAD (`SubversionNode.get_history`), most
#: recent first, up to the copy it comes from.
HISTORY = {
    "tête": [
        *(
            ("tête", rev, Changeset.EDIT)
            for rev in (26, 25, 24, 23, 21, 20, 19, 18, 17, 14, 13, 6, 5, 4, 3, 2)
        ),
        ("tête", 1, Changeset.ADD),
    ],
    "branches/v1x": [
        ("branches/v1x", 12, Changeset.COPY),
        ("tags/v1.1", 10, Changeset.COPY),
        ("branches/v1x", 9, Changeset.EDIT),
        ("branches/v1x", 8, Changeset.COPY),
        ("tags/v1", 7, Changeset.COPY),
    ],
    "branches/v2": [
        ("branches/v2", 16, Changeset.COPY),
        ("tags/v1.1", 15, Changeset.EDIT),
    ],
    "branches/v3": [
        ("branches/v3", 22, Changeset.COPY),
        ("tête", 21, Changeset.EDIT),
    ],
}

#: `SubversionNode.get_copy_ancestry` at HEAD.
COPY_ANCESTRY = {
    "tête": [],
    "branches/v1x": [
        ("tags/v1.1", 11),
        ("branches/v1x", 9),
        ("tags/v1", 7),
        ("tête", 6),
    ],
    "branches/v2": [("tags/v1.1", 14)],
    "branches/v3": [("tête", 21)],
}

#: `SubversionNode.get_branch_origin`.
BRANCH_ORIGIN = {"tête": None, "branches/v1x": 12, "branches/v2": 16, "branches/v3": 22}


class MockSvnNode(Node):
    def __init__(self, repos, path, rev):
        super().__init__(repos, path, rev, Node.DIRECTORY)

    def get_history(self, limit=None):
        history = [entry for entry in HISTORY[self.path] if entry[1] <= self.rev]
        return iter(history[:limit] if limit else history)

    def get_copy_ancestry(self):
        return [(path, rev) for path, rev in COPY_ANCESTRY[self.path] if rev < self.rev]

    def get_branch_origin(self):
        return BRANCH_ORIGIN[self.path]

    def _not_implemented(self, *args, **kwargs):
        raise NotImplementedError

    get_annotations = _not_implemented
    get_content = _not_implemented
    get_content_length = _not_implemented
    get_content_type = _not_implemented
    get_entries = _not_implemented
    get_last_modified = _not_implemented
    get_properties = _not_implemented


class MockSvnRepository(Repository):
    """The repository of Trac's tests, as the merge property renderers
    see it."""

    has_linear_changesets = True

    def __init__(self, params, scope="/"):
        super().__init__("svn:mock", params, None)
        self.scope = scope

    def get_node(self, path, rev=None):
        rev = HEAD if rev is None else rev
        if rev not in EXISTENCE.get(path, ()):
            raise NoSuchNode(path, rev)
        return MockSvnNode(self, path, rev)

    def _get_changed_revs(self, node_infos):
        # SubversionRepository._get_changed_revs
        path_revs = {}
        for node, first in node_infos:
            path = node.path
            revs = []
            for p, r, _chg in node.get_history():
                if p != path or r < first:
                    break
                revs.append(r)
            path_revs[path] = revs
        return path_revs

    def get_youngest_rev(self):
        return HEAD

    def get_oldest_rev(self):
        return 1

    def normalize_rev(self, rev):
        return HEAD if rev in (None, "") else int(rev)

    def normalize_path(self, path):
        return (path and path.strip("/")) or "/"

    def _not_implemented(self, *args, **kwargs):
        raise NotImplementedError

    close = lambda self: None  # noqa: E731
    get_changeset = _not_implemented
    get_changes = _not_implemented
    get_path_history = _not_implemented
    next_rev = _not_implemented
    previous_rev = _not_implemented
    rev_older_than = _not_implemented


@pytest.fixture
def scope():
    """The scope of the repository: change it with ``@pytest.mark.parametrize
    ("scope", ...)``."""
    return "/"


@pytest.fixture
def repos(scope):
    """The repository named ``repo``, a `MockSvnRepository`."""

    class MockSvnConnector(Component, IRepositoryConnector):
        def get_supported_types(self):
            yield "svn-mock", 8

        def get_repository(self, repos_type, repos_dir, params):
            return MockSvnRepository(params, scope)

    registry.enable_component(MockSvnConnector)
    DbRepositoryProvider().add_repository(REPOS_NAME, "/svn/repos", "svn-mock")
    from tracjo.versioncontrol.api import RepositoryManager

    return RepositoryManager().get_repository(REPOS_NAME)


# -- NormalTests (merge properties and svn:needs-lock)


def test_merge_prop_renderer_without_deleted_branches(repos):
    context = create_context()
    context = context(repos.get_node("branches/v1x", HEAD).resource)
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {
        "svn:mergeinfo": textwrap.dedent(
            """\
            /tête:1-20,23-26
            /branches/v3:22
            /branches/v2:16
            """
        )
    }
    result = renderer.render_property("svn:mergeinfo", "browser", context, props)

    node = row_col(result, 1, 1)
    assert f' href="/trac.cgi/browser/repo/branches/v2?rev={HEAD}"' in node
    assert ">/branches/v2</a>" in node
    node = row_col(result, 1, 2)
    assert ' title="16"' in node
    assert ">merged</a>" in node
    node = row_col(result, 1, 3)
    assert ' title="No revisions"' in node
    assert ">eligible</span>" in node

    node = row_col(result, 3, 1)
    assert ' href="/trac.cgi/browser/repo/{}?rev={}"'.format("t%C3%AAte", HEAD) in node
    assert ">/tête</a>" in node
    node = row_col(result, 3, 2)
    assert ' title="1-20, 23-26"' in node
    assert ' href="/trac.cgi/log/repo/t%C3%AAte?revs=1-20%2C23-26"' in node
    assert ">merged</a>" in node
    node = row_col(result, 3, 3)
    assert ' title="21"' in node
    assert ' href="/trac.cgi/changeset/21/repo/t%C3%AAte"' in node
    assert ">eligible</a>" in node

    assert "(toggle deleted branches)" not in str(result)
    assert "False" not in str(result)  # See #12125


def test_merge_prop_renderer_with_deleted_branches(repos):
    context = create_context()
    context = context(repos.get_node("branches/v1x", HEAD).resource)
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {
        "svn:mergeinfo": textwrap.dedent(
            """\
            /tête:19
            /branches/v3:22
            /branches/deleted:1,3-5,22
            """
        )
    }
    result = renderer.render_property("svn:mergeinfo", "browser", context, props)

    node = row_col(result, 1, 1)
    assert f' href="/trac.cgi/browser/repo/branches/v3?rev={HEAD}"' in node
    assert ">/branches/v3</a>" in node
    node = row_col(result, 1, 2)
    assert ' title="22"' in node
    assert ">merged</a>" in node
    node = row_col(result, 1, 3)
    assert ' title="No revisions"' in node
    assert ">eligible</span>" in node

    node = row_col(result, 2, 1)
    assert ' href="/trac.cgi/browser/repo/{}?rev={}"'.format("t%C3%AAte", HEAD) in node
    assert ">/tête</a>" in node
    node = row_col(result, 2, 2)
    assert ' title="19"' in node
    assert ' href="/trac.cgi/changeset/19/repo/t%C3%AAte"' in node
    assert ">merged</a>" in node
    node = row_col(result, 2, 3)
    assert ' title="13-14, 17-18, 20-21, 23-26"' in node
    assert (
        ' href="/trac.cgi/log/repo/t%C3%AAte?revs=13-14%2C17-18%2C20-21%2C23-26"'
        in node
    )
    assert ">eligible</a>" in node

    assert "(toggle deleted branches)" in str(result)
    assert "<td>/branches/deleted</td>" in row_col(result, 3, 1)
    assert '<td colspan="2">1,\u200b3-5,\u200b22</td>' in row_col(result, 3, 2)


def test_merge_prop_diff_renderer_added(repos):
    context = create_context()
    old_context = context(repos.get_node("tête", 20).resource)
    old_props = {
        "svn:mergeinfo": textwrap.dedent(
            """\
            /branches/v2:1,8-9,12-15
            /branches/v1x:12
            /branches/deleted:1,3-5,22
            """
        )
    }
    new_context = context(repos.get_node("tête", 21).resource)
    new_props = {
        "svn:mergeinfo": textwrap.dedent(
            """\
            /branches/v2:1,8-9,12-16
            /branches/v1x:12
            /branches/deleted:1,3-5,22
            """
        )
    }
    options = {}
    renderer = svn_prop.SubversionMergePropertyDiffRenderer()
    result = renderer.render_property_diff(
        "svn:mergeinfo", old_context, old_props, new_context, new_props, options
    )

    node = row_col(result, 1, 1)
    assert ' href="/trac.cgi/browser/repo/branches/v2?rev=21"' in node
    assert ">/branches/v2</a>" in node
    node = row_col(result, 1, 2)
    assert ' title="16"' in node
    assert ' href="/trac.cgi/changeset/16/repo/branches/v2"' in node


def test_merge_prop_diff_renderer_wrong_mergeinfo(repos):
    rev = HEAD
    context = create_context()
    old_context = context(repos.get_node("tête", rev - 1).resource)
    old_mergeinfo = "/missing:12\n"
    new_context = context(repos.get_node("tête", rev).resource)
    new_mergeinfo = "/missing:12-15\n"
    renderer = svn_prop.SubversionMergePropertyDiffRenderer()
    result = renderer.render_property_diff(
        "svn:mergeinfo",
        old_context,
        {"svn:mergeinfo": old_mergeinfo},
        new_context,
        {"svn:mergeinfo": new_mergeinfo},
        {},
    )

    node = row_col(result, 1, 1)
    assert f' href="/trac.cgi/browser/repo/missing?rev={rev}"' in node
    assert ">/missing</a>" in node
    node = row_col(result, 1, 2)
    assert ' title="13-15"' in node
    assert ' href="/trac.cgi/log/repo/missing?revs=13-15"' in node


def test_merge_prop_diff_renderer_added_svnmerge_integrated(repos):
    """Property diff of svnmerge-integrated property (from
    svnmerge.py, used prior to svn 1.5) is rendered correctly.
    """
    context = create_context()
    old_context = context(repos.get_node("tête", 20).resource)
    old_props = {
        "svnmerge-integrated": """\
        /branches/v2:1,8-9,12-15 /branches/v1x:12 /branches/deleted:1,3-5,22
        """
    }
    new_context = context(repos.get_node("tête", 21).resource)
    new_props = {
        "svnmerge-integrated": """\
        /branches/v2:1,8-9,12-16 /branches/v1x:12 /branches/deleted:1,3-5,22
        """
    }

    renderer = svn_prop.SubversionMergePropertyDiffRenderer()
    result = renderer.render_property_diff(
        "svnmerge-integrated", old_context, old_props, new_context, new_props, {}
    )

    node = row_col(result, 1, 1)
    assert ' href="/trac.cgi/browser/repo/branches/v2?rev=21"' in node
    assert ">/branches/v2</a>" in node
    node = row_col(result, 1, 2)
    assert ' title="16"' in node
    assert ' href="/trac.cgi/changeset/16/repo/branches/v2"' in node


def test_render_needslock(repos):
    htdocs_location = "http://assets.example.org/common"
    config.set("trac", "htdocs_location", htdocs_location)
    context = create_context()
    context.req.chrome["htdocs_location"] = htdocs_location
    context = context(repos.get_node("tête", HEAD).resource)
    renderer = svn_prop.SubversionPropertyRenderer()
    result = renderer.render_property(
        "svn:needs-lock", None, context, {"svn:needs-lock": "*"}
    )
    assert 'src="http://assets.example.org/common/lock-locked.png"' in str(result)


# -- ExternalsPropertyTests


def _set_tracini_externals(*values):
    for idx, value in enumerate(values):
        config.set("svn:externals", str(idx), value)


def _render(*values):
    props = {"svn:externals": "\n".join(values)}
    renderer = svn_prop.SubversionPropertyRenderer()
    context = RenderingContext(
        Resource("repository", REPOS_NAME).child("source", "build/posix", 42)
    )
    return renderer.render_property("svn:externals", None, context, props)


def _parse_result(ul):
    items = []
    for li in ul.children:
        if li.tag != "li":
            continue
        for a in li.children:
            if a.tag != "a":
                continue
            href = a.attrib.get("href")
            title = a.attrib.get("title")
            text = Fragment.__str__(a)
            items.append({"text()": text, "@href": href, "@title": title})
    return items


def test_match_property():
    renderer = svn_prop.SubversionPropertyRenderer()
    rv = renderer.match_property("svn:externals", None)
    assert 1 <= rv < 10000


def test_render_property_without_tracini():
    result = _parse_result(
        _render("blah svn://server/repos1", "vendor http://example.org/svn/eng-soft")
    )
    assert result[0] == {
        "text()": "blah",
        "@href": None,
        "@title": "No svn:externals configured in trac.ini",
    }
    assert result[1] == {
        "text()": "vendor",
        "@href": "http://example.org/svn/eng-soft",
        # XXX           v should be "//"
        "@title": "http:/example.org/svn/eng-soft",
    }
    assert len(result) == 2


def test_render_property_non_absolute_url():
    externals = [
        "blah1 ../src",
        "blah2 ^/src",
        "blah3 /svn/trunk",
        "blah4 //localhost/svn",
    ]
    result = _parse_result(_render(*externals))
    assert result == [
        {"text()": externals[0], "@href": None, "@title": ""},
        {"text()": externals[1], "@href": None, "@title": ""},
        {"text()": externals[2], "@href": None, "@title": ""},
        {"text()": externals[3], "@href": None, "@title": ""},
    ]


def test_render_property_comment():
    result = _parse_result(
        _render(
            "   # For blah",
            "blah svn://server/repos1",
            "",
            "   # path rev url .....",
            "vendor http://example.org/svn/eng-soft",
        )
    )
    assert result[0] == {"text()": "   # For blah", "@href": None, "@title": ""}
    assert result[1]["text()"] == "blah"
    assert result[2] == {
        "text()": "   # path rev url .....",
        "@href": None,
        "@title": "",
    }
    assert result[3]["text()"] == "vendor"
    assert len(result) == 4


def test_render_property_with_tracini():
    _set_tracini_externals(
        "svn://server/repos1 http://trac/proj1/browser/$path?rev=$rev",
        "http://example.org/svn/eng-soft "
        "http://example.org/trac/eng-soft/browser/$path?rev=$rev",
    )
    result = _parse_result(
        _render(
            "blah          svn://server/repos1",
            "blah-doc      svn://server/repos1/doc",
            "blah-r42 -r42 svn://server/repos1/branches/1.0-stable",
            "vendor        http://example.org/svn/eng-soft",
        )
    )
    assert result[0] == {
        "text()": "blah in svn://server/repos1",
        "@href": "http://trac/proj1/browser/?rev=",
        "@title": " in svn://server/repos1",
    }
    assert result[1] == {
        "text()": "blah-doc in svn://server/repos1",
        "@href": "http://trac/proj1/browser/doc?rev=",
        "@title": "doc in svn://server/repos1",
    }
    assert result[2] == {
        "text()": "blah-r42 at revision 42 in svn://server/repos1",
        "@href": "http://trac/proj1/browser/branches/1.0-stable?rev=42",
        "@title": "branches/1.0-stable at revision 42 in svn://server/repos1",
    }
    assert result[3] == {
        "text()": "vendor in http://example.org/svn/eng-soft",
        "@href": "http://example.org/trac/eng-soft/browser/?rev=",
        "@title": " in http://example.org/svn/eng-soft",
    }
    assert len(result) == 4


# -- Tracjo: more of the renderers


def test_render_property_with_invalid_tracini_entry(caplog):
    _set_tracini_externals(
        "svn://server/repos1",
        "svn://server/repos2 http://trac/proj2/browser/$path?rev=$rev",
    )
    result = _parse_result(_render("blah svn://server/repos2/trunk"))
    assert result == [
        {
            "text()": "blah in svn://server/repos2",
            "@href": "http://trac/proj2/browser/trunk?rev=",
            "@title": "trunk in svn://server/repos2",
        }
    ]
    assert (
        "svn:externals entry 0 doesn't contain a space-separated key value pair, "
        "skipping." in caplog.text
    )


def test_match_properties():
    renderer = svn_prop.SubversionPropertyRenderer()
    assert renderer.match_property("svn:externals", "browser") == 4
    assert renderer.match_property("svn:needs-lock", "changeset") == 4
    for name in ("svn:mergeinfo", "svnmerge-blocked", "svnmerge-integrated"):
        assert renderer.match_property(name, "browser") == 2
        assert svn_prop.SubversionMergePropertyRenderer().match_property(
            name, "browser"
        ) == 4  # fmt: skip
        assert svn_prop.SubversionMergePropertyDiffRenderer().match_property_diff(
            name
        ) == 4  # fmt: skip
    assert renderer.match_property("svn:eol-style", "browser") == 0
    assert svn_prop.SubversionMergePropertyRenderer().match_property("x", None) == 0
    assert svn_prop.SubversionMergePropertyDiffRenderer().match_property_diff("x") == 0


def test_render_mergeinfo_without_merge_renderer():
    """Without `SubversionMergePropertyRenderer`, the merge properties are
    rendered as a table of their lines."""
    renderer = svn_prop.SubversionPropertyRenderer()
    props = {"svn:mergeinfo": "/tête:1-20,23-26\nnot a source"}
    result = renderer.render_property("svn:mergeinfo", "browser", None, props)
    assert str(result) == (
        '<table class="props"><tbody>'
        "<tr><td>/tête</td><td>1-20,\u200b23-26</td></tr>"
        '<tr><td colspan="2">not a source</td></tr>'
        "</tbody></table>"
    )


def test_merge_prop_renderer_non_inheritable(repos):
    context = create_context()
    context = context(repos.get_node("branches/v1x", HEAD).resource)
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {"svn:mergeinfo": "/tête:1-20,23-26*\n"}
    result = renderer.render_property("svn:mergeinfo", "browser", context, props)
    node = row_col(result, 1, 2)
    assert ' title="1-20"' in node
    assert ">merged</a>" in node
    node = row_col(result, 1, 3)
    assert ' title="merged on the directory itself but not below: 23-26"' in node
    assert ' href="/trac.cgi/log/repo/t%C3%AAte?revs=23-26"' in node
    assert ">non-inheritable</a>" in node
    node = row_col(result, 1, 4)
    # 23-26 are not merged below the directory: eligible
    assert ' title="21, 23-26"' in node
    assert ">eligible</a>" in node


def test_merge_prop_renderer_svnmerge_blocked_revisions(repos):
    context = create_context()
    context = context(repos.get_node("branches/v1x", HEAD).resource)
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {
        "svnmerge-integrated": "/tête:1-20,23-25 /branches/v3:22",
        "svnmerge-blocked": "/tête:21\n",
    }
    result = renderer.render_property("svnmerge-integrated", "browser", context, props)
    node = row_col(result, 2, 3)  # tête, after branches/v3
    assert ' title="26"' in node
    assert ' href="/trac.cgi/changeset/26/repo/t%C3%AAte"' in node

    result = renderer.render_property("svnmerge-blocked", "browser", context, props)
    assert row_col(result, 1, 1).startswith('<td><a href="/trac.cgi/browser/repo/')
    node = row_col(result, 1, 2)
    assert ' title="21"' in node
    assert ">blocked</a>" in node
    assert row_col(result, 1, 3) is None  # no "eligible" column


def test_merge_prop_renderer_without_log_view(repos):
    """Without ``LOG_VIEW``, the sources are not links."""
    req = MockRequest(script_name="/trac.cgi", authname="anonymous")
    from tracjo.perm.api import PermissionSystem

    PermissionSystem().revoke_permission("anonymous", "LOG_VIEW")
    context = web_context(req)(repos.get_node("branches/v1x", HEAD).resource)
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {"svn:mergeinfo": "/tête:1-20,23-26\n"}
    result = renderer.render_property("svn:mergeinfo", "browser", context, props)
    assert row_col(result, 1, 1) == "<td>/tête</td>"
    assert row_col(result, 1, 2) == '<td colspan="2">1-20,\u200b23-26</td>'
    assert "toggle deleted branches" not in str(result)


@pytest.mark.parametrize("scope", ["/branches/"])
def test_merge_prop_renderer_scoped(repos):
    """The merge sources outside the scope of the repository are left
    out."""
    context = create_context()
    context = context(Resource("repository", REPOS_NAME).child("source", "v1x", HEAD))
    renderer = svn_prop.SubversionMergePropertyRenderer()
    props = {"svnmerge-blocked": "/tête:19 /tags/v1:7"}
    assert (
        renderer.render_property("svnmerge-blocked", "browser", context, props) is None
    )


def test_merge_prop_diff_renderer_removed_source(repos):
    context = create_context()
    old_context = context(repos.get_node("tête", 20).resource)
    new_context = context(repos.get_node("tête", 21).resource)
    renderer = svn_prop.SubversionMergePropertyDiffRenderer()
    result = renderer.render_property_diff(
        "svn:mergeinfo",
        old_context,
        {"svn:mergeinfo": "/branches/v2:16\n/branches/v1x:12"},
        new_context,
        {"svn:mergeinfo": "/branches/v2:16"},
        {},
    )
    assert str(result).startswith("<li>Property <strong>svn:mergeinfo</strong> changed")
    assert ' href="/trac.cgi/browser/repo/branches/v1x?rev=20"' in row_col(result, 1, 1)
    assert row_col(result, 1, 2) == '<td colspan="4">removed</td>'


def test_merge_prop_diff_renderer_without_effect(repos):
    context = create_context()
    old_context = context(repos.get_node("tête", 20).resource)
    new_context = context(repos.get_node("tête", 21).resource)
    renderer = svn_prop.SubversionMergePropertyDiffRenderer()
    result = renderer.render_property_diff(
        "svn:mergeinfo",
        old_context,
        {"svn:mergeinfo": "/branches/v2:16"},
        new_context,
        {"svn:mergeinfo": "/branches/v2:16\n"},
        {},
    )
    assert str(result) == (
        "<li>Property <strong>svn:mergeinfo</strong> changed"
        "<em> (with no actual effect on merging)</em></li>"
    )
