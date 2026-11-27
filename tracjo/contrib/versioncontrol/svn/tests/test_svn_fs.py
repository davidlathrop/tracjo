"""Tests of the Subversion backend on the repository of Trac's tests
(ported from ``tracopt/versioncontrol/svn/tests/svn_fs.py``).

They need the Subversion bindings, which load ``svnrepos.dump`` into a
repository, and are skipped without them.

As in Trac, each class runs its tests on a `SubversionRepository`
(``direct-svnfs``) and on a `SvnCachedRepository` (``svn``, synchronized
first), the repository being the whole test repository or a scope of it;
the tests Trac turns into no-ops for the cached repository are skipped.
Deviations:

- ``ExternalsPropertyTests`` need no repository: they are in
  `test_svn_prop`, which runs without the bindings.
- The keyword substitution and end-of-line tests and the merge property
  renderer tests call the tests of `test_util` and `test_svn_prop`,
  which have Trac's expectations and run there on the contents of the
  dump and on a mock repository, with the real repository.
"""

# ruff: noqa: E402 - the bindings are required before the imports

import io
import logging
import os
from datetime import datetime

import pytest

core = pytest.importorskip("svn.core", reason="no Subversion bindings")
repos = pytest.importorskip("svn.repos", reason="no Subversion bindings")

from tracjo.contrib.versioncontrol.svn import svn_fs
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource, resource_exists
from tracjo.core.sysinfo import get_system_info
from tracjo.utils.datefmt import utc
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    InvalidRepository,
    Node,
    NoSuchChangeset,
    RepositoryManager,
)

from . import test_svn_prop, test_util
from .helpers import DUMP_PATH

pytestmark = pytest.mark.django_db

REPOS_NAME = "repo"
REPOS_UUID = "92ea810a-adf3-0310-b540-bef912dcf5ba"
URL = "svn://test"

HEAD = 31
TETE = 26

log = logging.getLogger("tracjo.test")


def _normalize_repos_path(path):
    if os.name == "nt":
        drive, tail = os.path.splitdrive(path)
        path = drive.upper() + tail.replace("\\", "/")
    return path


@pytest.fixture(scope="module")
def repos_path(tmp_path_factory):
    """The repository loaded from svnrepos.dump (Trac's
    ``SubversionRepositoryTestSetup``)."""
    path = str(tmp_path_factory.mktemp("svn") / "repos")
    dumpfile = open(DUMP_PATH, "rb")  # noqa: SIM115

    svn_fs._import_svn()
    core.apr_initialize()
    pool = core.svn_pool_create(None)
    dumpstream = None
    try:
        r = repos.svn_repos_create(path, "", "", None, None, pool)
        if hasattr(repos, "svn_repos_load_fs2"):
            repos.svn_repos_load_fs2(
                r,
                dumpfile,
                io.BytesIO(),
                repos.svn_repos_load_uuid_default,
                "",
                0,
                0,
                None,
                pool,
            )
        else:
            dumpstream = core.svn_stream_from_aprfile(dumpfile, pool)
            repos.svn_repos_load_fs(
                r,
                dumpstream,
                None,
                repos.svn_repos_load_uuid_default,
                "",
                None,
                None,
                pool,
            )
    finally:
        dumpfile.close()
        if dumpstream:
            core.svn_stream_close(dumpstream)
        core.svn_pool_destroy(pool)
        core.apr_terminate()
    yield path
    repos.svn_repos_delete(path)


@pytest.fixture(
    params=["direct-svnfs", "svn"],
    ids=["SubversionRepository", "SvnCachedRepository"],
)
def repos_type(request):
    return request.param


class RepositoryTestCase:
    """Base of the test classes (Trac's ``SubversionRepositoryTestCase``
    and ``SvnCachedRepositoryTestCase``): `self.repos` is the repository
    `scope` of the test repository, named ``repo``."""

    scope = ""

    #: The tests Trac skips for the `SvnCachedRepository`.
    skipped_cached = ()

    @pytest.fixture(autouse=True)
    def _repository(self, request, repos_path, repos_type):
        if repos_type == "svn" and request.function.__name__ in self.skipped_cached:
            pytest.skip("does not apply to SvnCachedRepository (as in Trac)")
        self.repos_path = repos_path
        self.path = repos_path + self.scope
        dbprovider = DbRepositoryProvider()
        dbprovider.add_repository(REPOS_NAME, self.path, repos_type)
        dbprovider.modify_repository(REPOS_NAME, {"url": URL})
        self.repos = RepositoryManager().get_repository(REPOS_NAME)
        if repos_type == "svn":
            self.repos.sync()
        yield
        self.repos.close()
        self.repos = None
        # clear cached repositories to avoid TypeError on termination (#11505)
        RepositoryManager().reload_repositories()


class TestNormal(RepositoryTestCase):
    """Trac's ``NormalTests``."""

    skipped_cached = ("test_repos_properties", "test_changeset_repos_creation")

    def test_repos_properties(self):
        repos_path = _normalize_repos_path(self.repos_path)
        assert self.repos.uuid == REPOS_UUID
        assert self.repos.base == f"svn:{REPOS_UUID}:{repos_path}"
        assert self.repos.name == self.repos.base

    def test_invalid_path_raises(self):
        with pytest.raises(InvalidRepository):
            svn_fs.SubversionRepository("/the/invalid/path", [], log)

    def test_resource_exists(self):
        resource = Resource("repository", REPOS_NAME)
        assert resource_exists(resource)
        assert not resource_exists(resource(id="xxx"))
        node = resource.child("source", "tête")
        assert resource_exists(node)
        assert not resource_exists(node(id="xxx"))
        cset = resource.child("changeset", HEAD)
        assert resource_exists(cset)
        assert not resource_exists(cset(id=123456))

    def test_repos_normalize_path(self):
        assert self.repos.normalize_path("/") == "/"
        assert self.repos.normalize_path("") == "/"
        assert self.repos.normalize_path(None) == "/"
        assert self.repos.normalize_path("tête") == "tête"
        assert self.repos.normalize_path("/tête") == "tête"
        assert self.repos.normalize_path("tête/") == "tête"
        assert self.repos.normalize_path("/tête/") == "tête"

    def test_repos_normalize_rev(self):
        assert self.repos.normalize_rev("latest") == HEAD
        assert self.repos.normalize_rev("head") == HEAD
        assert self.repos.normalize_rev("") == HEAD
        with pytest.raises(NoSuchChangeset):
            self.repos.normalize_rev("something else")
        assert self.repos.normalize_rev(None) == HEAD
        assert self.repos.normalize_rev("11") == 11
        assert self.repos.normalize_rev(11) == 11
        with pytest.raises(NoSuchChangeset):
            self.repos.normalize_rev(-1)
        with pytest.raises(NoSuchChangeset):
            self.repos.normalize_rev(-42)

    def test_repos_display_rev(self):
        assert self.repos.display_rev("latest") == str(HEAD)
        assert self.repos.display_rev("head") == str(HEAD)
        assert self.repos.display_rev("") == str(HEAD)
        with pytest.raises(NoSuchChangeset):
            self.repos.display_rev("something else")
        assert self.repos.display_rev(None) == str(HEAD)
        assert self.repos.display_rev("11") == "11"
        assert self.repos.display_rev(11) == "11"

    def test_repos_short_rev(self):
        assert self.repos.short_rev("latest") == str(HEAD)
        assert self.repos.short_rev("head") == str(HEAD)
        assert self.repos.short_rev("") == str(HEAD)
        with pytest.raises(NoSuchChangeset):
            self.repos.short_rev("something else")
        assert self.repos.short_rev(None) == str(HEAD)
        assert self.repos.short_rev("11") == "11"
        assert self.repos.short_rev(11) == "11"

    def test_rev_navigation(self):
        assert self.repos.oldest_rev == 1
        assert self.repos.previous_rev(0) is None
        assert self.repos.previous_rev(1) is None
        assert self.repos.youngest_rev == HEAD
        assert self.repos.next_rev(5) == 6
        assert self.repos.next_rev(6) == 7
        # ...
        assert self.repos.next_rev(HEAD) is None
        with pytest.raises(NoSuchChangeset):
            self.repos.normalize_rev(HEAD + 1)

    def test_rev_path_navigation(self):
        assert self.repos.oldest_rev == 1
        assert self.repos.previous_rev(0, "tête") is None
        assert self.repos.previous_rev(1, "tête") is None
        assert self.repos.youngest_rev == HEAD
        assert self.repos.next_rev(5, "tête") == 6
        assert self.repos.next_rev(6, "tête") == 13
        # ...
        assert self.repos.next_rev(HEAD, "tête") is None
        # test accentuated characters
        assert self.repos.previous_rev(17, "tête/R\xe9sum\xe9.txt") is None
        assert self.repos.next_rev(16, "tête/R\xe9sum\xe9.txt") == 17

    def test_has_node(self):
        assert not self.repos.has_node("/tête/dir1", 3)
        assert self.repos.has_node("/tête/dir1", 4)
        assert self.repos.has_node("/tête/dir1")

    def test_get_node(self):
        node = self.repos.get_node("/")
        assert node.name == ""
        assert node.path == "/"
        assert node.kind == Node.DIRECTORY
        assert node.rev == HEAD
        assert node.created_rev == HEAD
        assert node.last_modified == datetime(2017, 1, 9, 6, 12, 33, 247657, utc)
        with pytest.raises(NoSuchChangeset):
            self.repos.get_node("/", -1)
        node = self.repos.get_node("/tête")
        assert node.name == "tête"
        assert node.path == "/tête"
        assert node.kind == Node.DIRECTORY
        assert node.rev == HEAD
        assert node.created_rev == TETE
        assert node.last_modified == datetime(2013, 4, 28, 5, 36, 6, 29637, utc)
        node = self.repos.get_node("/tête/README.txt")
        assert node.name == "README.txt"
        assert node.path == "/tête/README.txt"
        assert node.kind == Node.FILE
        assert node.rev == HEAD
        assert node.created_rev == 3
        assert node.last_modified == datetime(2005, 4, 1, 13, 24, 58, 234643, utc)

    def test_get_node_specific_rev(self):
        node = self.repos.get_node("/tête", 1)
        assert node.name == "tête"
        assert node.path == "/tête"
        assert node.kind == Node.DIRECTORY
        assert node.rev == 1
        assert node.last_modified == datetime(2005, 4, 1, 10, 0, 52, 353248, utc)
        node = self.repos.get_node("/tête/README.txt", 2)
        assert node.name == "README.txt"
        assert node.path == "/tête/README.txt"
        assert node.kind == Node.FILE
        assert node.rev == 2
        assert node.last_modified == datetime(2005, 4, 1, 13, 12, 18, 216267, utc)

    def test_get_dir_entries(self):
        node = self.repos.get_node("/tête")
        entries = node.get_entries()
        names = sorted(entry.name for entry in entries)
        assert names == [
            "README.txt",
            "README3.txt",
            "R\xe9sum\xe9.txt",
            "dir1",
            "mpp_proc",
            "v2",
        ]

    def test_get_file_entries(self):
        node = self.repos.get_node("/tête/README.txt")
        entries = node.get_entries()
        with pytest.raises(StopIteration):
            next(entries)

    def test_get_dir_content(self):
        node = self.repos.get_node("/tête")
        assert node.content_length is None
        assert node.content_type is None
        assert node.get_content() is None

    def test_get_file_content(self):
        node = self.repos.get_node("/tête/README.txt")
        assert node.content_length == 8
        assert node.content_type == "text/plain"
        assert node.get_content().read() == b"A test.\n"

    def test_get_dir_properties(self):
        f = self.repos.get_node("/tête")
        props = f.get_properties()
        assert props == {"svn:ignore": "*.pyc\n"}

    def test_get_file_properties(self):
        f = self.repos.get_node("/tête/README.txt")
        assert f.get_properties() == {
            "svn:eol-style": "native",
            "svn:mime-type": "text/plain",
        }

    def test_get_file_content_without_native_eol_style(self):
        test_util.test_get_file_content_without_native_eol_style(self.repos)

    def test_get_file_content_with_native_eol_style(self):
        test_util.test_get_file_content_with_native_eol_style(self.repos)

    def test_get_file_content_with_native_eol_style_and_no_keywords_28(self):
        test_util.test_get_file_content_with_native_eol_style_and_no_keywords_28(
            self.repos
        )

    def test_get_file_content_with_keyword_substitution_23(self):
        test_util.test_get_file_content_with_keyword_substitution_23(self.repos)

    def test_get_file_content_with_keyword_substitution_24(self):
        test_util.test_get_file_content_with_keyword_substitution_24(self.repos)

    def test_get_file_content_with_keyword_substitution_25(self):
        test_util.test_get_file_content_with_keyword_substitution_25(self.repos)

    def test_get_file_content_with_keyword_substitution_30(self):
        test_util.test_get_file_content_with_keyword_substitution_30(self.repos)

    def test_get_file_content_with_keyword_substitution_31(self):
        """$Author$ is is the last user to change this file in the repository.
        Regression test for #12655.
        """
        assert self.repos.get_changeset(31).author == "john"
        assert self.repos.get_changeset(26).author == "jomae"
        test_util.test_get_file_content_with_keyword_substitution_31(self.repos)

    def test_created_path_rev(self):
        node = self.repos.get_node("/tête/README3.txt", 15)
        assert node.rev == 15
        assert node.path == "/tête/README3.txt"
        assert node.created_rev == 14
        assert node.created_path == "tête/README3.txt"

    def test_created_path_rev_parent_copy(self):
        node = self.repos.get_node("/tags/v1/README.txt", 15)
        assert node.rev == 15
        assert node.path == "/tags/v1/README.txt"
        assert node.created_rev == 3
        assert node.created_path == "tête/README.txt"

    def test_get_annotations(self):
        # svn_client_blame2() requires a canonical uri since Subversion 1.7.
        # If the uri is not canonical, assertion raises (#11167).
        node = self.repos.get_node("/tête/R\xe9sum\xe9.txt", 25)
        assert node.get_annotations() == [
            23,
            23,
            23,
            25,
            24,
            23,
            23,
            23,
            23,
            23,
            24,
            23,
            20,
        ]

    @pytest.mark.skipif(os.name != "nt", reason="Drive letter is available on Windows")
    def test_get_annotations_lower_drive_letter(self):
        # If the drive letter in the uri is lower case on Windows, a
        # SubversionException raises (#10514).
        drive, tail = os.path.splitdrive(self.repos_path)
        repos_path = drive.lower() + tail
        DbRepositoryProvider().add_repository("lowercase", repos_path, "direct-svnfs")
        repos = RepositoryManager().get_repository("lowercase")
        node = repos.get_node("/tête/R\xe9sum\xe9.txt", 25)
        assert node.get_annotations() == [
            23,
            23,
            23,
            25,
            24,
            23,
            23,
            23,
            23,
            23,
            24,
            23,
            20,
        ]

    def test_get_annotations_with_urlencoded_percent_sign(self):
        node = self.repos.get_node("/branches/t10386/READ%25ME.txt")
        assert node.get_annotations() == [14]

    def test_get_path_url(self):
        assert self.repos.get_path_url("", 42) == "svn://test"
        assert self.repos.get_path_url("/", 42) == "svn://test"
        assert (
            self.repos.get_path_url("path/to/file.txt", 42)
            == "svn://test/path/to/file.txt"
        )
        assert (
            self.repos.get_path_url("/path/to/file.txt", 42)
            == "svn://test/path/to/file.txt"
        )
        assert (
            self.repos.get_path_url("trunk%/Resume%.txt", 42)
            == "svn://test/trunk%25/Resume%25.txt"
        )
        assert (
            self.repos.get_path_url("trunk#/Resume#.txt", 42)
            == "svn://test/trunk%23/Resume%23.txt"
        )
        assert (
            self.repos.get_path_url("trunk?/Resume?.txt", 42)
            == "svn://test/trunk%3F/Resume%3F.txt"
        )
        assert (
            self.repos.get_path_url("trunk@/Resume.txt@42", 42)
            == "svn://test/trunk%40/Resume.txt%4042"
        )
        assert (
            self.repos.get_path_url("trünk/Résumé.txt", 42)
            == "svn://test/tr%C3%BCnk/R%C3%A9sum%C3%A9.txt"
        )

    # Revision Log / node history

    def test_get_node_history(self):
        node = self.repos.get_node("/tête/README3.txt")
        history = node.get_history()
        assert next(history) == ("tête/README3.txt", 14, "copy")
        assert next(history) == ("tête/README2.txt", 6, "copy")
        assert next(history) == ("tête/README.txt", 3, "edit")
        assert next(history) == ("tête/README.txt", 2, "add")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_node_history_limit(self):
        node = self.repos.get_node("/tête/README3.txt")
        history = node.get_history(2)
        assert next(history) == ("tête/README3.txt", 14, "copy")
        assert next(history) == ("tête/README2.txt", 6, "copy")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_node_history_follow_copy(self):
        node = self.repos.get_node("/tags/v1/README.txt")
        history = node.get_history()
        assert next(history) == ("tags/v1/README.txt", 7, "copy")
        assert next(history) == ("tête/README.txt", 3, "edit")
        assert next(history) == ("tête/README.txt", 2, "add")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_copy_ancestry(self):
        node = self.repos.get_node("/tags/v1/README.txt")
        ancestry = node.get_copy_ancestry()
        assert ancestry == [("tête/README.txt", 6)]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

        node = self.repos.get_node("/tête/README3.txt")
        ancestry = node.get_copy_ancestry()
        assert ancestry == [("tête/README2.txt", 13), ("tête/README.txt", 3)]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

        node = self.repos.get_node("/branches/v1x")
        ancestry = node.get_copy_ancestry()
        assert ancestry == [
            ("tags/v1.1", 11),
            ("branches/v1x", 9),
            ("tags/v1", 7),
            ("tête", 6),
        ]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

    def test_get_copy_ancestry_for_move(self):
        node = self.repos.get_node("/tête/dir1/dir2", 5)
        ancestry = node.get_copy_ancestry()
        assert ancestry == [("tête/dir2", 4)]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

    def test_get_branch_origin(self):
        node = self.repos.get_node("/tags/v1/README.txt")
        assert node.get_branch_origin() == 7
        node = self.repos.get_node("/tête/README3.txt")
        assert node.get_branch_origin() == 14
        node = self.repos.get_node("/branches/v1x")
        assert node.get_branch_origin() == 12
        node = self.repos.get_node("/tête/dir1/dir2", 5)
        assert node.get_branch_origin() == 5

    # Revision Log / path history

    def test_get_path_history(self):
        history = self.repos.get_path_history("/tête/README2.txt", None)
        assert next(history) == ("tête/README2.txt", 14, "delete")
        assert next(history) == ("tête/README2.txt", 6, "copy")
        assert next(history) == ("tête/README.txt", 3, "unknown")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_path_history_copied_file(self):
        history = self.repos.get_path_history("/tags/v1/README.txt", None)
        assert next(history) == ("tags/v1/README.txt", 7, "copy")
        assert next(history) == ("tête/README.txt", 3, "unknown")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_path_history_copied_dir(self):
        history = self.repos.get_path_history("/branches/v1x", None)
        assert next(history) == ("branches/v1x", 12, "copy")
        assert next(history) == ("tags/v1.1", 10, "unknown")
        assert next(history) == ("branches/v1x", 11, "delete")
        assert next(history) == ("branches/v1x", 9, "edit")
        assert next(history) == ("branches/v1x", 8, "copy")
        assert next(history) == ("tags/v1", 7, "unknown")
        with pytest.raises(StopIteration):
            next(history)

    # Diffs

    def _cmp_diff(self, expected, got):
        if expected[0]:
            old = self.repos.get_node(*expected[0])
            assert (got[0].path, got[0].rev) == (old.path, old.rev)
        if expected[1]:
            new = self.repos.get_node(*expected[1])
            assert (got[1].path, got[1].rev) == (new.path, new.rev)
        assert (got[2], got[3]) == expected[2]

    def test_diff_file_different_revs(self):
        diffs = self.repos.get_changes("tête/README.txt", 2, "tête/README.txt", 3)
        self._cmp_diff(
            (
                ("tête/README.txt", 2),
                ("tête/README.txt", 3),
                (Node.FILE, Changeset.EDIT),
            ),
            next(diffs),
        )
        with pytest.raises(StopIteration):
            next(diffs)

    def test_diff_file_different_files(self):
        diffs = self.repos.get_changes(
            "branches/v1x/README.txt", 12, "branches/v1x/README2.txt", 12
        )
        self._cmp_diff(
            (
                ("branches/v1x/README.txt", 12),
                ("branches/v1x/README2.txt", 12),
                (Node.FILE, Changeset.EDIT),
            ),
            next(diffs),
        )
        with pytest.raises(StopIteration):
            next(diffs)

    def test_diff_file_no_change(self):
        diffs = self.repos.get_changes("tête/README.txt", 7, "tags/v1/README.txt", 7)
        with pytest.raises(StopIteration):
            next(diffs)

    def test_diff_dir_different_revs(self):
        diffs = self.repos.get_changes("tête", 4, "tête", 8)
        self._cmp_diff(
            (None, ("tête/README2.txt", 8), (Node.FILE, Changeset.ADD)), next(diffs)
        )
        self._cmp_diff(
            (None, ("tête/dir1/dir2", 8), (Node.DIRECTORY, Changeset.ADD)), next(diffs)
        )
        self._cmp_diff(
            (None, ("tête/dir1/dir3", 8), (Node.DIRECTORY, Changeset.ADD)), next(diffs)
        )
        self._cmp_diff(
            (("tête/dir2", 4), None, (Node.DIRECTORY, Changeset.DELETE)), next(diffs)
        )
        self._cmp_diff(
            (("tête/dir3", 4), None, (Node.DIRECTORY, Changeset.DELETE)), next(diffs)
        )
        with pytest.raises(StopIteration):
            next(diffs)

    def test_diff_dir_different_dirs(self):
        diffs = self.repos.get_changes("tête", 1, "branches/v1x", 12)
        self._cmp_diff(
            (None, ("branches/v1x/README.txt", 12), (Node.FILE, Changeset.ADD)),
            next(diffs),
        )
        self._cmp_diff(
            (None, ("branches/v1x/README2.txt", 12), (Node.FILE, Changeset.ADD)),
            next(diffs),
        )
        self._cmp_diff(
            (None, ("branches/v1x/dir1", 12), (Node.DIRECTORY, Changeset.ADD)),
            next(diffs),
        )
        self._cmp_diff(
            (None, ("branches/v1x/dir1/dir2", 12), (Node.DIRECTORY, Changeset.ADD)),
            next(diffs),
        )
        self._cmp_diff(
            (None, ("branches/v1x/dir1/dir3", 12), (Node.DIRECTORY, Changeset.ADD)),
            next(diffs),
        )
        with pytest.raises(StopIteration):
            next(diffs)

    def test_diff_dir_no_change(self):
        diffs = self.repos.get_changes("tête", 7, "tags/v1", 7)
        with pytest.raises(StopIteration):
            next(diffs)

    # Changesets

    def test_changeset_repos_creation(self):
        chgset = self.repos.get_changeset(0)
        assert chgset.rev == 0
        assert chgset.message == ""
        assert chgset.author == ""
        assert chgset.date == datetime(2005, 4, 1, 9, 57, 41, 312767, utc)
        with pytest.raises(StopIteration):
            next(chgset.get_changes())

    def test_changeset_added_dirs(self):
        chgset = self.repos.get_changeset(1)
        assert chgset.rev == 1
        assert chgset.message == "Initial directory layout."
        assert chgset.author == "john"
        assert chgset.date == datetime(2005, 4, 1, 10, 0, 52, 353248, utc)

        changes = chgset.get_changes()
        assert next(changes) == ("branches", Node.DIRECTORY, Changeset.ADD, None, -1)
        assert next(changes) == ("tags", Node.DIRECTORY, Changeset.ADD, None, -1)
        assert next(changes) == ("tête", Node.DIRECTORY, Changeset.ADD, None, -1)
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_file_edit(self):
        chgset = self.repos.get_changeset(3)
        assert chgset.rev == 3
        assert chgset.message == "Fixed README.\n"
        assert chgset.author == "kate"
        assert chgset.date == datetime(2005, 4, 1, 13, 24, 58, 234643, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "tête/README.txt",
            Node.FILE,
            Changeset.EDIT,
            "tête/README.txt",
            2,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_dir_moves(self):
        chgset = self.repos.get_changeset(5)
        assert chgset.rev == 5
        assert chgset.message == "Moved directories."
        assert chgset.author == "kate"
        assert chgset.date == datetime(2005, 4, 1, 16, 25, 39, 658099, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "tête/dir1/dir2",
            Node.DIRECTORY,
            Changeset.MOVE,
            "tête/dir2",
            4,
        )
        assert next(changes) == (
            "tête/dir1/dir3",
            Node.DIRECTORY,
            Changeset.MOVE,
            "tête/dir3",
            4,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_file_copy(self):
        chgset = self.repos.get_changeset(6)
        assert chgset.rev == 6
        assert chgset.message == "More things to read"
        assert chgset.author == "john"
        assert chgset.date == datetime(2005, 4, 1, 18, 56, 46, 985846, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "tête/README2.txt",
            Node.FILE,
            Changeset.COPY,
            "tête/README.txt",
            3,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_root_propset(self):
        chgset = self.repos.get_changeset(13)
        assert chgset.rev == 13
        assert chgset.message == "Setting property on the repository_dir root"
        changes = chgset.get_changes()
        assert next(changes) == ("/", Node.DIRECTORY, Changeset.EDIT, "/", 12)
        assert next(changes) == ("tête", Node.DIRECTORY, Changeset.EDIT, "tête", 6)
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_base_path_rev(self):
        chgset = self.repos.get_changeset(9)
        assert chgset.rev == 9
        changes = chgset.get_changes()
        assert next(changes) == (
            "branches/v1x/README.txt",
            Node.FILE,
            Changeset.EDIT,
            "tête/README.txt",
            3,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_rename_and_edit(self):
        chgset = self.repos.get_changeset(14)
        assert chgset.rev == 14
        changes = chgset.get_changes()
        assert next(changes) == (
            "tête/README3.txt",
            Node.FILE,
            Changeset.MOVE,
            "tête/README2.txt",
            13,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_edit_after_wc2wc_copy__original_deleted(self):
        chgset = self.repos.get_changeset(16)
        assert chgset.rev == 16
        changes = chgset.get_changes()
        assert next(changes) == (
            "branches/v2",
            Node.DIRECTORY,
            Changeset.COPY,
            "tags/v1.1",
            14,
        )
        assert next(changes) == (
            "branches/v2/README2.txt",
            Node.FILE,
            Changeset.EDIT,
            "tête/README2.txt",
            6,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_fancy_rename_double_delete(self):
        chgset = self.repos.get_changeset(19)
        assert chgset.rev == 19
        changes = list(chgset.get_changes())
        assert changes[0] == (
            "tête/mpp_proc",
            Node.DIRECTORY,
            changes[0][2],
            "tête/Xprimary_proc",
            18,
        )
        assert changes[1] == (
            "tête/mpp_proc/Xprimary_pkg.vhd",
            Node.FILE,
            Changeset.DELETE,
            "tête/Xprimary_proc/Xprimary_pkg.vhd",
            18,
        )
        assert changes[2] == (
            "tête/mpp_proc/Xprimary_proc",
            Node.DIRECTORY,
            changes[2][2],
            "tête/Xprimary_proc",
            18,
        )
        assert changes[3] == (
            "tête/mpp_proc/Xprimary_proc/Xprimary_pkg.vhd",
            Node.FILE,
            Changeset.DELETE,
            "tête/Xprimary_proc/Xprimary_pkg.vhd",
            18,
        )
        assert {changes[0][2], changes[2][2]} == {Changeset.COPY, Changeset.MOVE}
        assert len(changes) == 4

    def test_copy_with_deletions_below_copy(self):
        """Regression test for #4900."""
        chgset = self.repos.get_changeset(22)
        assert chgset.rev == 22
        changes = chgset.get_changes()
        expected = [
            ("branches/v3", "dir", "copy", "tête", 21),
            ("branches/v3/dir1", "dir", "delete", "tête/dir1", 21),
            ("branches/v3/mpp_proc", "dir", "delete", "tête/mpp_proc", 21),
            ("branches/v3/v2", "dir", "delete", "tête/v2", 21),
        ]
        assert list(changes) == expected

    def test_changeset_utf_8(self):
        chgset = self.repos.get_changeset(20)
        assert chgset.rev == 20
        assert chgset.message == "Chez moi ça marche\n"
        assert chgset.author == "Jonas Borgström"

    @pytest.mark.skipif(os.name != "posix", reason="posix")
    def test_canonical_repos_path(self):
        # Assertion `svn_dirent_is_canonical` with leading double slashes
        # in repository path if os.name == 'posix' (#10390)
        DbRepositoryProvider().add_repository(
            "canonical-path", "//" + self.repos_path.lstrip("/"), "direct-svnfs"
        )
        repos = RepositoryManager().get_repository("canonical-path")
        assert repos.path == self.repos_path

    def test_merge_prop_renderer_without_deleted_branches(self):
        test_svn_prop.test_merge_prop_renderer_without_deleted_branches(self.repos)

    def test_merge_prop_renderer_with_deleted_branches(self):
        test_svn_prop.test_merge_prop_renderer_with_deleted_branches(self.repos)

    def test_merge_prop_diff_renderer_added(self):
        test_svn_prop.test_merge_prop_diff_renderer_added(self.repos)

    def test_merge_prop_diff_renderer_wrong_mergeinfo(self):
        test_svn_prop.test_merge_prop_diff_renderer_wrong_mergeinfo(self.repos)

    def test_merge_prop_diff_renderer_added_svnmerge_integrated(self):
        test_svn_prop.test_merge_prop_diff_renderer_added_svnmerge_integrated(
            self.repos
        )

    def test_render_needslock(self):
        test_svn_prop.test_render_needslock(self.repos)


class TestScoped(RepositoryTestCase):
    """Trac's ``ScopedTests``."""

    scope = "/tête"
    skipped_cached = (
        "test_repos_properties",
        "test_changeset_repos_creation",
        "test_rev_navigation",
    )

    def test_repos_properties(self):
        repos_path = _normalize_repos_path(self.repos_path)
        assert self.repos.uuid == REPOS_UUID
        assert self.repos.base == f"svn:{REPOS_UUID}:{repos_path}"
        assert self.repos.name == f"svn:{REPOS_UUID}:{repos_path}/tête"

    def test_repos_normalize_path(self):
        assert self.repos.normalize_path("/") == "/"
        assert self.repos.normalize_path("") == "/"
        assert self.repos.normalize_path(None) == "/"
        assert self.repos.normalize_path("dir1") == "dir1"
        assert self.repos.normalize_path("/dir1") == "dir1"
        assert self.repos.normalize_path("dir1/") == "dir1"
        assert self.repos.normalize_path("/dir1/") == "dir1"

    def test_repos_normalize_rev(self):
        assert self.repos.normalize_rev("latest") == TETE
        assert self.repos.normalize_rev("head") == TETE
        assert self.repos.normalize_rev("") == TETE
        assert self.repos.normalize_rev(None) == TETE
        assert self.repos.normalize_rev("5") == 5
        assert self.repos.normalize_rev(5) == 5

    def test_rev_navigation(self):
        assert self.repos.oldest_rev == 1
        assert self.repos.previous_rev(0) is None
        assert self.repos.previous_rev(2) == 1
        assert self.repos.youngest_rev == TETE
        assert self.repos.next_rev(1) == 2
        assert self.repos.next_rev(2) == 3
        # ...
        assert self.repos.next_rev(TETE) is None

    def test_has_node(self):
        assert not self.repos.has_node("/dir1", 3)
        assert self.repos.has_node("/dir1", 4)

    def test_get_node(self):
        node = self.repos.get_node("/dir1")
        assert node.name == "dir1"
        assert node.path == "/dir1"
        assert node.kind == Node.DIRECTORY
        assert node.rev == TETE
        assert node.created_rev == 5
        assert node.last_modified == datetime(2005, 4, 1, 16, 25, 39, 658099, utc)
        node = self.repos.get_node("/README.txt")
        assert node.name == "README.txt"
        assert node.path == "/README.txt"
        assert node.kind == Node.FILE
        assert node.rev == TETE
        assert node.created_rev == 3
        assert node.last_modified == datetime(2005, 4, 1, 13, 24, 58, 234643, utc)

    def test_get_node_specific_rev(self):
        node = self.repos.get_node("/dir1", 4)
        assert node.name == "dir1"
        assert node.path == "/dir1"
        assert node.kind == Node.DIRECTORY
        assert node.rev == 4
        assert node.last_modified == datetime(2005, 4, 1, 15, 42, 35, 450595, utc)
        node = self.repos.get_node("/README.txt", 2)
        assert node.name == "README.txt"
        assert node.path == "/README.txt"
        assert node.kind == Node.FILE
        assert node.rev == 2
        assert node.last_modified == datetime(2005, 4, 1, 13, 12, 18, 216267, utc)

    def test_get_dir_entries(self):
        node = self.repos.get_node("/")
        entries = node.get_entries()
        names = sorted(entry.name for entry in entries)
        assert names == [
            "README.txt",
            "README3.txt",
            "R\xe9sum\xe9.txt",
            "dir1",
            "mpp_proc",
            "v2",
        ]

    def test_get_file_entries(self):
        node = self.repos.get_node("/README.txt")
        entries = node.get_entries()
        with pytest.raises(StopIteration):
            next(entries)

    def test_get_dir_content(self):
        node = self.repos.get_node("/dir1")
        assert node.content_length is None
        assert node.content_type is None
        assert node.get_content() is None

    def test_get_file_content(self):
        node = self.repos.get_node("/README.txt")
        assert node.content_length == 8
        assert node.content_type == "text/plain"
        assert node.get_content().read() == b"A test.\n"
        node = self.repos.get_node("/Résumé.txt")
        assert node.content_type is None

    def test_get_dir_properties(self):
        f = self.repos.get_node("/dir1")
        assert f.get_properties() == {}

    def test_get_file_properties(self):
        f = self.repos.get_node("/README.txt")
        props = f.get_properties()
        assert props["svn:eol-style"] == "native"
        assert props["svn:mime-type"] == "text/plain"

    # Revision Log / node history

    def test_get_history_scope(self):
        """Regression test for #9504"""
        node = self.repos.get_node("/")
        history = list(node.get_history())
        assert history[-1] == ("/", 1, "add")
        initial_cset = self.repos.get_changeset(history[-1][1])
        assert initial_cset.rev == 1

    def test_get_node_history(self):
        node = self.repos.get_node("/README3.txt")
        history = node.get_history()
        assert next(history) == ("README3.txt", 14, "copy")
        assert next(history) == ("README2.txt", 6, "copy")
        assert next(history) == ("README.txt", 3, "edit")
        assert next(history) == ("README.txt", 2, "add")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_node_history_follow_copy(self):
        node = self.repos.get_node("dir1/dir3")
        history = node.get_history()
        assert next(history) == ("dir1/dir3", 5, "copy")
        assert next(history) == ("dir3", 4, "add")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_copy_ancestry(self):
        node = self.repos.get_node("/README3.txt")
        ancestry = node.get_copy_ancestry()
        assert ancestry == [("README2.txt", 13), ("README.txt", 3)]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

    def test_get_copy_ancestry_for_move(self):
        node = self.repos.get_node("/dir1/dir2", 5)
        ancestry = node.get_copy_ancestry()
        assert ancestry == [("dir2", 4)]
        for path, rev in ancestry:
            self.repos.get_node(path, rev)  # shouldn't raise NoSuchNode

    def test_get_branch_origin(self):
        node = self.repos.get_node("/README3.txt")
        assert node.get_branch_origin() == 14
        node = self.repos.get_node("/dir1/dir2", 5)
        assert node.get_branch_origin() == 5

    # Revision Log / path history

    def test_get_path_history(self):
        history = self.repos.get_path_history("dir3", None)
        assert next(history) == ("dir3", 5, "delete")
        assert next(history) == ("dir3", 4, "add")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_path_history_copied_file(self):
        history = self.repos.get_path_history("README3.txt", None)
        assert next(history) == ("README3.txt", 14, "copy")
        assert next(history) == ("README2.txt", 6, "unknown")
        with pytest.raises(StopIteration):
            next(history)

    def test_get_path_history_copied_dir(self):
        history = self.repos.get_path_history("dir1/dir3", None)
        assert next(history) == ("dir1/dir3", 5, "copy")
        assert next(history) == ("dir3", 4, "unknown")
        with pytest.raises(StopIteration):
            next(history)

    def test_changeset_repos_creation(self):
        chgset = self.repos.get_changeset(0)
        assert chgset.rev == 0
        assert chgset.message == ""
        assert chgset.author == ""
        assert chgset.date == datetime(2005, 4, 1, 9, 57, 41, 312767, utc)
        with pytest.raises(StopIteration):
            next(chgset.get_changes())

    def test_changeset_added_dirs(self):
        chgset = self.repos.get_changeset(4)
        assert chgset.rev == 4
        assert chgset.message == "More directories."
        assert chgset.author == "john"
        assert chgset.date == datetime(2005, 4, 1, 15, 42, 35, 450595, utc)

        changes = chgset.get_changes()
        assert next(changes) == ("dir1", Node.DIRECTORY, "add", None, -1)
        assert next(changes) == ("dir2", Node.DIRECTORY, "add", None, -1)
        assert next(changes) == ("dir3", Node.DIRECTORY, "add", None, -1)
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_file_edit(self):
        chgset = self.repos.get_changeset(3)
        assert chgset.rev == 3
        assert chgset.message == "Fixed README.\n"
        assert chgset.author == "kate"
        assert chgset.date == datetime(2005, 4, 1, 13, 24, 58, 234643, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "README.txt",
            Node.FILE,
            Changeset.EDIT,
            "README.txt",
            2,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_dir_moves(self):
        chgset = self.repos.get_changeset(5)
        assert chgset.rev == 5
        assert chgset.message == "Moved directories."
        assert chgset.author == "kate"
        assert chgset.date == datetime(2005, 4, 1, 16, 25, 39, 658099, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "dir1/dir2",
            Node.DIRECTORY,
            Changeset.MOVE,
            "dir2",
            4,
        )
        assert next(changes) == (
            "dir1/dir3",
            Node.DIRECTORY,
            Changeset.MOVE,
            "dir3",
            4,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_file_copy(self):
        chgset = self.repos.get_changeset(6)
        assert chgset.rev == 6
        assert chgset.message == "More things to read"
        assert chgset.author == "john"
        assert chgset.date == datetime(2005, 4, 1, 18, 56, 46, 985846, utc)

        changes = chgset.get_changes()
        assert next(changes) == (
            "README2.txt",
            Node.FILE,
            Changeset.COPY,
            "README.txt",
            3,
        )
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_root_propset(self):
        chgset = self.repos.get_changeset(13)
        assert chgset.rev == 13
        assert chgset.message == "Setting property on the repository_dir root"
        changes = chgset.get_changes()
        assert next(changes) == ("/", Node.DIRECTORY, Changeset.EDIT, "/", 6)
        with pytest.raises(StopIteration):
            next(changes)

    def test_changeset_copy_from_outside_and_delete(self):
        chgset = self.repos.get_changeset(21)
        assert chgset.rev == 21
        assert chgset.message == "copy from outside of the scope + delete"
        changes = chgset.get_changes()
        assert next(changes) == ("v2", Node.DIRECTORY, Changeset.ADD, None, -1)
        assert next(changes) == (
            "v2/README2.txt",
            Node.FILE,
            Changeset.DELETE,
            None,
            -1,
        )
        assert next(changes) == ("v2/dir1", Node.DIRECTORY, Changeset.DELETE, None, -1)
        with pytest.raises(StopIteration):
            next(changes)


class TestRecentPathScoped(RepositoryTestCase):
    """Trac's ``RecentPathScopedTests``."""

    scope = "/tête/dir1"

    def test_rev_navigation(self):
        assert not self.repos.has_node("/", 1)
        assert not self.repos.has_node("/", 2)
        assert not self.repos.has_node("/", 3)
        assert self.repos.has_node("/", 4)
        # We can't make this work anymore because of #5213.
        # assert self.repos.oldest_rev == 4
        assert self.repos.oldest_rev == 1  # should really be 4...
        assert self.repos.previous_rev(4) is None


class TestNonSelfContainedScoped(RepositoryTestCase):
    """Trac's ``NonSelfContainedScopedTests``."""

    scope = "/tags/v1"

    def test_mixed_changeset(self):
        chgset = self.repos.get_changeset(7)
        assert chgset.rev == 7
        changes = chgset.get_changes()
        assert next(changes) == ("/", Node.DIRECTORY, Changeset.ADD, None, -1)
        with pytest.raises(TracError):
            self.repos.get_node(None, 6)


class TestAnotherNonSelfContainedScoped(RepositoryTestCase):
    """Trac's ``AnotherNonSelfContainedScopedTests``."""

    scope = "/branches"

    def test_mixed_changeset_with_edit(self):
        chgset = self.repos.get_changeset(9)
        assert chgset.rev == 9
        changes = chgset.get_changes()
        assert next(changes) == (
            "v1x/README.txt",
            Node.FILE,
            Changeset.EDIT,
            "v1x/README.txt",
            8,
        )


# -- SubversionConnectorTestCase


@pytest.fixture
def empty_repos_path(tmp_path):
    path = str(tmp_path / "repos")
    pool = core.svn_pool_create(None)
    repos.svn_repos_create(path, "", "", None, None, pool)
    DbRepositoryProvider().add_repository(REPOS_NAME, path, "svn")
    yield path
    # clear cached repositories to avoid TypeError on termination (#11505)
    RepositoryManager().reload_repositories()
    repos.svn_repos_delete(path)


def _svn_version_from_system_info():
    svn_version = None
    for name, version in get_system_info():
        if name == "Subversion":
            svn_version = version
    return svn_version


def test_get_system_info(empty_repos_path):
    assert _svn_version_from_system_info() is not None
