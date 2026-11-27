"""Tests of the dump writer of the functional tests (`helpers.revision_dump`),
which run where ``svnadmin`` is missing: what it writes is checked against
what ``svnadmin dump`` wrote in ``svnrepos.dump``."""

from datetime import UTC, datetime

from .helpers import DUMP_PATH, read_dump, revision_dump, svn_date


def _dump_revisions(first, last):
    """The bytes of the revisions `first` to `last` of svnrepos.dump."""
    with open(DUMP_PATH, "rb") as f:
        data = f.read()
    start = data.index(b"Revision-number: %d\n" % first)
    end = data.index(b"Revision-number: %d\n" % (last + 1))
    return data[start:end]


def test_revision_dump_of_directories():
    dump = revision_dump(
        1,
        [
            ("svn:date", "2005-04-01T10:00:52.353248Z"),
            ("svn:log", "Initial directory layout."),
            ("svn:author", "john"),
        ],
        [("branches", "dir", None), ("tags", "dir", None), ("tête", "dir", None)],
        header=False,
    )
    assert dump == _dump_revisions(1, 1)


def test_revision_dump_of_file():
    dump = revision_dump(
        2,
        [
            ("svn:log", "Added README."),
            ("svn:author", "john"),
            ("svn:date", "2005-04-01T13:12:18.216267Z"),
        ],
        [("tête/README.txt", "file", "A text.\n")],
        header=False,
    )
    assert dump == _dump_revisions(2, 2)


def test_revision_dump_read_back(tmp_path):
    path = tmp_path / "test.dump"
    path.write_bytes(
        revision_dump(0, [("svn:date", "2005-04-01T09:57:41.312767Z")], [])
        + revision_dump(
            1,
            [
                ("svn:log", ""),
                ("svn:author", "admin"),
                ("svn:date", svn_date(datetime.now(UTC))),
            ],
            [("a", "dir", None), ("a/é.txt", "file", "données\n")],
            header=False,
        )
    )
    revisions = read_dump(path)
    assert [r.number for r in revisions] == [0, 1]
    assert revisions[1].props[b"svn:log"] == b""
    assert revisions[1].props[b"svn:author"] == b"admin"
    assert revisions[1].tree["a"].kind == "dir"
    assert revisions[1].tree["a/é.txt"].text == "données\n".encode()


def test_svn_date():
    date = datetime(2005, 4, 1, 12, 0, 52, 353248, UTC)
    assert svn_date(date) == "2005-04-01T12:00:52.353248Z"
