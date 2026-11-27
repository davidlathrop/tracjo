"""Tests of the repository cache (ported from
``trac/versioncontrol/tests/cache.py``).

The rows are read with SQL written for Trac's schema, as Trac's tests do,
which also checks that the tables keep Trac's columns and timestamps.
"""

import logging
from datetime import datetime

import pytest

from tracjo.utils.datefmt import to_utimestamp, utc
from tracjo.versioncontrol.api import Changeset, Node, NoSuchChangeset, Repository
from tracjo.versioncontrol.cache import CachedRepository
from tracjo.versioncontrol.models import NodeChange, RepositoryAttribute, Revision

from .helpers import Mock, db_query

pytestmark = pytest.mark.django_db

log = logging.getLogger("tracjo.test")


@pytest.fixture(autouse=True)
def repository():
    RepositoryAttribute.objects.bulk_create(
        [
            RepositoryAttribute(id=1, name="name", value="test-repos"),
            RepositoryAttribute(id=1, name="youngest_rev", value=""),
        ]
    )


# Helpers


def get_repos(get_changeset=None, youngest_rev=1):
    if get_changeset is None:

        def no_changeset(rev):
            raise NoSuchChangeset(rev)

        get_changeset = no_changeset
    return Mock(
        Repository,
        "test-repos",
        {"name": "test-repos", "id": 1},
        log,
        get_changeset=get_changeset,
        get_oldest_rev=lambda: 0,
        get_youngest_rev=lambda: youngest_rev,
        normalize_rev=lambda x: get_changeset(x).rev,
        next_rev=(lambda x: (int(x) < youngest_rev and x + 1) or None),
    )


def preset_cache(*args):
    """Each arg is a (rev tuple, changes list of tuples) pair."""
    for rev, changes in args:
        rev_, time, author, message = rev
        Revision.objects.create(
            repos=1, rev=rev_, time=time, author=author, message=message
        )
        NodeChange.objects.bulk_create(
            NodeChange(
                repos=1,
                rev=rev_,
                path=path,
                node_type=node_type,
                change_type=change_type,
                base_path=base_path,
                base_rev=base_rev,
            )
            for path, node_type, change_type, base_path, base_rev in changes
        )
    RepositoryAttribute.objects.filter(id=1, name="youngest_rev").update(
        value=args[-1][0][0]
    )


# Tests


def test_repr():
    repos = get_repos()
    cache = CachedRepository(repos, log)
    assert repr(cache) == "<CachedRepository 1 'test-repos' '/'>"


def test_initial_sync_with_empty_repos():
    repos = get_repos()
    cache = CachedRepository(repos, log)
    cache.sync()

    assert db_query("SELECT rev, time, author, message FROM revision") == []
    assert db_query("SELECT COUNT(*) FROM node_change")[0][0] == 0


def test_initial_sync():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=1)
    changes = [
        ("trunk", Node.DIRECTORY, Changeset.ADD, None, None),
        ("trunk/README", Node.FILE, Changeset.ADD, None, None),
    ]
    changesets = [
        Mock(Changeset, repos, 0, "", "", t1, get_changes=lambda: []),
        Mock(
            Changeset, repos, 1, "Import", "joe", t2, get_changes=lambda: iter(changes)
        ),
    ]
    cache = CachedRepository(repos, log)
    cache.sync()

    rows = db_query("SELECT rev, time, author, message FROM revision")
    assert len(rows) == 2
    assert rows[0] == ("0", to_utimestamp(t1), "", "")
    assert rows[1] == ("1", to_utimestamp(t2), "joe", "Import")
    rows = db_query(
        "SELECT rev, path, node_type, change_type, base_path, base_rev FROM node_change"
    )
    assert len(rows) == 2
    assert rows[0] == ("1", "trunk", "D", "A", None, None)
    assert rows[1] == ("1", "trunk/README", "F", "A", None, None)


def test_update_sync():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    t3 = datetime(2003, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0", to_utimestamp(t1), "", ""), []),
        (
            ("1", to_utimestamp(t2), "joe", "Import"),
            [
                ("trunk", "D", "A", None, None),
                ("trunk/README", "F", "A", None, None),
            ],
        ),
    )
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=2)
    changes = [("trunk/README", Node.FILE, Changeset.EDIT, "trunk/README", 1)]
    changesets = [
        None,
        Mock(Changeset, repos, 1, "", "", t2, get_changes=lambda: []),
        Mock(
            Changeset, repos, 2, "Update", "joe", t3, get_changes=lambda: iter(changes)
        ),
    ]
    cache = CachedRepository(repos, log)
    cache.sync()

    assert db_query("SELECT time, author, message FROM revision WHERE rev='2'") == [
        (to_utimestamp(t3), "joe", "Update")
    ]
    assert db_query(
        "SELECT path, node_type, change_type, base_path, base_rev "
        "FROM node_change WHERE rev='2'"
    ) == [("trunk/README", "F", "E", "trunk/README", "1")]


def test_clean_sync():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    t3 = datetime(2003, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0", to_utimestamp(t1), "", ""), []),
        (
            ("1", to_utimestamp(t2), "joe", "Import"),
            [
                ("trunk", "D", "A", None, None),
                ("trunk/README", "F", "A", None, None),
            ],
        ),
    )
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=2)
    changes1 = [
        ("trunk", Node.DIRECTORY, Changeset.ADD, None, None),
        ("trunk/README", Node.FILE, Changeset.ADD, None, None),
    ]
    changes2 = [("trunk/README", Node.FILE, Changeset.EDIT, "trunk/README", 1)]
    changesets = [
        Mock(Changeset, repos, 0, "**empty**", "joe", t1, get_changes=lambda: []),
        Mock(
            Changeset,
            repos,
            1,
            "Initial Import",
            "joe",
            t2,
            get_changes=lambda: iter(changes1),
        ),
        Mock(
            Changeset, repos, 2, "Update", "joe", t3, get_changes=lambda: iter(changes2)
        ),
    ]
    cache = CachedRepository(repos, log)
    cache.sync(clean=True)

    rows = db_query("SELECT time, author, message FROM revision ORDER BY rev")
    assert len(rows) == 3
    assert rows[0] == (to_utimestamp(t1), "joe", "**empty**")
    assert rows[1] == (to_utimestamp(t2), "joe", "Initial Import")
    assert rows[2] == (to_utimestamp(t3), "joe", "Update")

    rows = db_query(
        "SELECT rev, path, node_type, change_type, base_path, base_rev "
        "FROM node_change ORDER BY rev, path"
    )
    assert len(rows) == 3
    assert rows[0] == ("1", "trunk", "D", "A", None, None)
    assert rows[1] == ("1", "trunk/README", "F", "A", None, None)
    assert rows[2] == ("2", "trunk/README", "F", "E", "trunk/README", "1")


def test_sync_changeset():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0", to_utimestamp(t1), "", ""), []),
        (
            ("1", to_utimestamp(t2), "joe", "Import"),
            [
                ("trunk", "D", "A", None, None),
                ("trunk/README", "F", "A", None, None),
            ],
        ),
    )
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=1)
    changes1 = [
        ("trunk", Node.DIRECTORY, Changeset.ADD, None, None),
        ("trunk/README", Node.FILE, Changeset.ADD, None, None),
    ]
    changesets = [
        Mock(Changeset, repos, 0, "**empty**", "joe", t1, get_changes=lambda: []),
        Mock(
            Changeset,
            repos,
            1,
            "Initial Import",
            "joe",
            t2,
            get_changes=lambda: iter(changes1),
        ),
    ]
    cache = CachedRepository(repos, log)
    cache.sync_changeset(0)

    rows = db_query("SELECT time, author, message FROM revision ORDER BY rev")
    assert len(rows) == 2
    assert rows[0] == (to_utimestamp(t1), "joe", "**empty**")
    assert rows[1] == (to_utimestamp(t2), "joe", "Import")


def test_sync_changeset_if_not_exists():
    t = [
        datetime(2001, 1, 1, 1, 1, 1, 0, utc),  # r0
        datetime(2002, 1, 1, 1, 1, 1, 0, utc),  # r1
        datetime(2003, 1, 1, 1, 1, 1, 0, utc),  # r2
        datetime(2004, 1, 1, 1, 1, 1, 0, utc),  # r3
    ]
    preset_cache(
        (("0", to_utimestamp(t[0]), "joe", "**empty**"), []),
        (
            ("1", to_utimestamp(t[1]), "joe", "Import"),
            [
                ("trunk", "D", "A", None, None),
                ("trunk/README", "F", "A", None, None),
            ],
        ),
        # not exists r2
        (
            ("3", to_utimestamp(t[3]), "joe", "Add COPYING"),
            [("trunk/COPYING", "F", "A", None, None)],
        ),
    )
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=3)
    changes = [
        None,  # r0
        [
            ("trunk", Node.DIRECTORY, Changeset.ADD, None, None),  # r1
            ("trunk/README", Node.FILE, Changeset.ADD, None, None),
        ],
        [
            ("branches", Node.DIRECTORY, Changeset.ADD, None, None),  # r2
            ("tags", Node.DIRECTORY, Changeset.ADD, None, None),
        ],
        [("trunk/COPYING", Node.FILE, Changeset.ADD, None, None)],  # r3
    ]
    changesets = [
        Mock(Changeset, repos, 0, "**empty**", "joe", t[0], get_changes=lambda: []),
        Mock(
            Changeset,
            repos,
            1,
            "Initial Import",
            "joe",
            t[1],
            get_changes=lambda: iter(changes[1]),
        ),
        Mock(
            Changeset,
            repos,
            2,
            "Created directories",
            "john",
            t[2],
            get_changes=lambda: iter(changes[2]),
        ),
        Mock(
            Changeset,
            repos,
            3,
            "Add COPYING",
            "joe",
            t[3],
            get_changes=lambda: iter(changes[3]),
        ),
    ]
    cache = CachedRepository(repos, log)
    with pytest.raises(NoSuchChangeset):
        cache.get_changeset(2)
    cache.sync()
    with pytest.raises(NoSuchChangeset):
        cache.get_changeset(2)

    assert cache.sync_changeset(2) is None
    cset = cache.get_changeset(2)
    assert cset.author == "john"
    assert cset.message == "Created directories"
    assert cset.date == t[2]
    cset_changes = cset.get_changes()
    assert next(cset_changes) == ("branches", Node.DIRECTORY, Changeset.ADD, None, None)
    assert next(cset_changes) == ("tags", Node.DIRECTORY, Changeset.ADD, None, None)
    with pytest.raises(StopIteration):
        next(cset_changes)

    rows = db_query("SELECT time,author,message FROM revision ORDER BY rev")
    assert len(rows) == 4
    assert rows[0] == (to_utimestamp(t[0]), "joe", "**empty**")
    assert rows[1] == (to_utimestamp(t[1]), "joe", "Import")
    assert rows[2] == (to_utimestamp(t[2]), "john", "Created directories")
    assert rows[3] == (to_utimestamp(t[3]), "joe", "Add COPYING")


def test_sync_changeset_with_string_rev():  # ticket:11660
    class MockCachedRepository(CachedRepository):
        def db_rev(self, rev):
            return f"{rev:010d}"

    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    repos = get_repos(get_changeset=lambda x: changesets[int(x)], youngest_rev=1)
    changesets = [
        Mock(Changeset, repos, 0, "empty", "joe", t1, get_changes=lambda: []),
        Mock(Changeset, repos, 1, "first", "joe", t2, get_changes=lambda: []),
    ]
    cache = MockCachedRepository(repos, log)

    cache.sync_changeset("0")  # not cached yet
    cache.sync_changeset("1")  # not cached yet
    rows = db_query("SELECT rev,author FROM revision ORDER BY rev")
    assert len(rows) == 2
    assert rows[0] == ("0000000000", "joe")
    assert rows[1] == ("0000000001", "joe")

    cache.sync_changeset("0")  # cached
    cache.sync_changeset("1")  # cached
    rows = db_query("SELECT rev,author FROM revision ORDER BY rev")
    assert len(rows) == 2
    assert rows[0] == ("0000000000", "joe")
    assert rows[1] == ("0000000001", "joe")


def test_get_changes():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0", to_utimestamp(t1), "", ""), []),
        (
            ("1", to_utimestamp(t2), "joe", "Import"),
            [
                ("trunk", "D", "A", None, None),
                ("trunk/RDME", "F", "A", None, None),
            ],
        ),
    )
    repos = get_repos()
    cache = CachedRepository(repos, log)
    assert cache.youngest_rev == "1"
    changeset = cache.get_changeset(1)
    assert changeset.author == "joe"
    assert changeset.message == "Import"
    assert changeset.date == t2
    changes = changeset.get_changes()
    assert next(changes) == ("trunk", Node.DIRECTORY, Changeset.ADD, None, None)
    assert next(changes) == ("trunk/RDME", Node.FILE, Changeset.ADD, None, None)
    with pytest.raises(StopIteration):
        next(changes)


# -- Tracjo: the metadata follow the rows, the queries of the browser


def test_metadata_follow_rows_saved_one_by_one():
    repos = get_repos()
    cache = CachedRepository(repos, log)
    assert cache.youngest_rev == ""
    row = RepositoryAttribute.objects.get(id=1, name="youngest_rev")
    row.value = "42"
    row.save()
    assert cache.youngest_rev == "42"


class _LinearRepository(CachedRepository):
    has_linear_changesets = True

    def db_rev(self, rev):
        return f"{int(rev):010d}"

    def rev_db(self, rev):
        return int(rev or 0)


def _linear_cache():
    """A cache of the history of a Subversion-like repository: revisions
    are numbers, stored padded as Trac's Subversion backend does."""
    t = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0000000001", to_utimestamp(t), "joe", "Import"),
         [("trunk", "D", "A", None, None), ("trunk/a", "F", "A", None, None)]),
        (("0000000002", to_utimestamp(t), "joe", "Edit"),
         [("trunk/a", "F", "E", "trunk/a", "1")]),
        (("0000000003", to_utimestamp(t), "joe", "Branch"),
         [("branches/b", "D", "C", "trunk", "2")]),
        (("0000000004", to_utimestamp(t), "joe", "Edit again"),
         [("trunk/a", "F", "E", "trunk/a", "2"), ("trunk/A", "F", "A", None, None)]),
        (("0000000005", to_utimestamp(t), "joe", "Remove"),
         [("trunk", "D", "D", "trunk", "4")]),
    )  # fmt: skip
    nodes = {}

    def get_node(path, rev):
        return nodes.setdefault((path, rev), Mock(path=path, rev=rev))

    repos = get_repos(youngest_rev=5)
    repos.get_node = get_node
    return _LinearRepository(repos, log)


def test_next_prev_rev_with_linear_changesets():
    cache = _linear_cache()
    assert cache.youngest_rev == 5
    assert cache.next_rev(1) == 2
    assert cache.next_rev(5) is None
    assert cache._next_prev_rev("<", 3) == 2
    # changes on the path, below it and deletions of its parents
    assert cache.next_rev(2, "trunk/a") == 4
    assert cache.next_rev(4, "trunk/a") == 5
    assert cache._next_prev_rev("<", 4, "trunk/a") == 2
    assert cache._next_prev_rev("<", 2, "branches") is None


def test_get_node_revs():
    cache = _linear_cache()
    assert cache._get_node_revs("trunk", 4) == [1, 2, 4]
    assert cache._get_node_revs("trunk/a", 4) == [1, 2, 4]
    assert cache._get_node_revs("trunk/a", 4, 2) == [2, 4]


def test_get_changed_revs():
    """The revisions changing each node (the entries of a directory) or
    what is below it, between a first revision and the node's."""
    cache = _linear_cache()
    trunk = Mock(path="trunk", rev=4)
    branch = Mock(path="branches/b", rev=5)
    revs = cache._get_changed_revs([(trunk, 2), (branch, 1)])
    assert {path: sorted(revs) for path, revs in revs.items()} == {
        "trunk": [2, 4],
        "branches/b": [3],
    }
    file_ = Mock(path="trunk/a", rev=3)
    assert cache._get_changed_revs([(file_, 1)]) == {"trunk/a": [1, 2]}
    assert cache._get_changed_revs([]) == {}


def test_get_changesets():
    t1 = datetime(2001, 1, 1, 1, 1, 1, 0, utc)
    t2 = datetime(2002, 1, 1, 1, 1, 1, 0, utc)
    t3 = datetime(2003, 1, 1, 1, 1, 1, 0, utc)
    preset_cache(
        (("0", to_utimestamp(t1), "", ""), []),
        (("1", to_utimestamp(t2), "joe", "Import"), []),
        (("2", to_utimestamp(t3), "joe", "Update"), []),
    )
    cache = CachedRepository(get_repos(youngest_rev=2), log)
    csets = list(cache.get_changesets(t1, t3))
    assert [cset.rev for cset in csets] == [1, 0]
