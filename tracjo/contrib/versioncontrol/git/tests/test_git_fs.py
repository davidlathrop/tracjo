"""Tests of the Git backend (ported from
``tracopt/versioncontrol/git/tests/git_fs.py``).

The tests of ``GitRepositoryTestCase`` run twice, as Trac's do: with the
repository as it is and wrapped in the cache (``GitCachedRepositoryTestCase``
inherits them). Those that drive the repository browser and the log
(chunk 12) are strict expected failures until those pages exist: the
backend part of the test runs first, and only a missing page is
expected.
"""

import io
import logging
import os
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from tracjo.contrib.versioncontrol.git.git_fs import (
    GitCachedRepository,
    GitRepository,
    GitwebProjectsRepositoryProvider,
)
from tracjo.core.exceptions import TracError
from tracjo.core.sysinfo import get_system_info
from tracjo.utils import create_file
from tracjo.utils.datefmt import utc
from tracjo.utils.text import to_utf8
from tracjo.versioncontrol.api import (
    Changeset,
    DbRepositoryProvider,
    InvalidRepository,
    Node,
    NoSuchChangeset,
    NoSuchNode,
    RepositoryManager,
)
from tracjo.versioncontrol.models import RepositoryAttribute, Revision
from tracjo.versioncontrol.tests.helpers import set_config
from tracjo.web.testing import MockRequest

from .helpers import GIT_BIN, GitCommands, requires_git

pytestmark = [pytest.mark.django_db, requires_git]

log = logging.getLogger("tracjo.test")

gitignore_content = b"*.py[co]\n\312\326\267\347\307\331.txt\n"

needs_browser = pytest.mark.xfail(
    strict=True,
    raises=ImportError,
    reason="needs the repository browser and log modules (chunk 12)",
)


class StopSync(Exception):
    pass


# -- BaseTestCase


@pytest.fixture
def repos_path(tmp_path):
    path = tmp_path / "gitrepos"
    path.mkdir()
    return str(path)


@pytest.fixture
def git(repos_path):
    return GitCommands(repos_path)


def _repomgr():
    return RepositoryManager()


def _dbrepoprov():
    return DbRepositoryProvider()


def _add_repository(repos_path, reponame="gitrepos", bare=False, path=None):
    if path is None:
        path = repos_path
    if not bare:
        path = os.path.join(path, ".git")
    _dbrepoprov().add_repository(reponame, path, "git")


def _git_init(git, data=True, bare=False, **kwargs):
    if bare:
        git("init", "--bare", **kwargs)
    else:
        git("init", **kwargs)
    if not bare and data:
        git("config", "user.name", "Joe", **kwargs)
        git("config", "user.email", "joe@example.com", **kwargs)
        create_file(os.path.join(git.repos_path, ".gitignore"), gitignore_content, "wb")
        git("add", ".gitignore", **kwargs)
        git.commit("-a", "-m", "test", date=datetime(2001, 1, 29, 16, 39, 56), **kwargs)


# -- SanityCheckingTestCase


def test_bare(git, repos_path):
    _git_init(git, bare=True)
    _dbrepoprov().add_repository("gitrepos", repos_path, "git")
    _repomgr().get_repository("gitrepos")


def test_non_bare(git, repos_path):
    _git_init(git, bare=False)
    _dbrepoprov().add_repository("gitrepos.1", os.path.join(repos_path, ".git"), "git")
    _repomgr().get_repository("gitrepos.1")
    _dbrepoprov().add_repository("gitrepos.2", repos_path, "git")
    _repomgr().get_repository("gitrepos.2")


def test_no_head_file(git, repos_path):
    _git_init(git, bare=True)
    os.unlink(os.path.join(repos_path, "HEAD"))
    _dbrepoprov().add_repository("gitrepos", repos_path, "git")
    with pytest.raises(TracError):
        _repomgr().get_repository("gitrepos")


def test_no_objects_dir(git, repos_path):
    _git_init(git, bare=True)
    shutil.rmtree(os.path.join(repos_path, "objects"))
    _dbrepoprov().add_repository("gitrepos", repos_path, "git")
    with pytest.raises(TracError):
        _repomgr().get_repository("gitrepos")


def test_no_refs_dir(git, repos_path):
    _git_init(git, bare=True)
    shutil.rmtree(os.path.join(repos_path, "refs"))
    _dbrepoprov().add_repository("gitrepos", repos_path, "git")
    with pytest.raises(TracError):
        _repomgr().get_repository("gitrepos")


# -- PersistentCacheTestCase


def _commit(git, date):
    gitignore = os.path.join(git.repos_path, ".gitignore")
    create_file(gitignore, date.isoformat())
    git.commit("-a", "-m", date.isoformat(), date=date)


def _repository():
    return _repomgr().get_repository("gitrepos")


def test_persistent(git, repos_path):
    set_config("git", "persistent_cache", "enabled")
    _git_init(git)
    _add_repository(repos_path)
    youngest = _repository().youngest_rev
    _repomgr().reload_repositories()  # clear repository cache

    _commit(git, datetime(2014, 1, 29, 16, 44, 54, 0, utc))
    assert _repository().youngest_rev == youngest
    _repository().sync()
    assert _repository().youngest_rev != youngest


def test_non_persistent(git, repos_path):
    set_config("git", "persistent_cache", "disabled")
    _git_init(git)
    _add_repository(repos_path)
    youngest = _repository().youngest_rev
    _repomgr().reload_repositories()  # clear repository cache

    _commit(git, datetime(2014, 1, 29, 16, 44, 54, 0, utc))
    youngest_2 = _repository().youngest_rev
    assert youngest_2 != youngest
    _repository().sync()
    assert _repository().youngest_rev != youngest
    assert _repository().youngest_rev == youngest_2


def test_persistent_cache_follows_the_repository_directory(git, repos_path, tmp_path):
    """Tracjo: the storage cached for all the requests of the process is
    replaced when the repository is given another directory, which Trac
    does by reloading the environment."""
    set_config("git", "persistent_cache", "enabled")
    _git_init(git)
    _add_repository(repos_path)
    youngest = _repository().youngest_rev

    other_path = tmp_path / "other"
    other_path.mkdir()
    other = GitCommands(other_path)
    _git_init(other)
    _commit(other, datetime(2014, 1, 29, 16, 44, 54, 0, utc))
    _dbrepoprov().modify_repository("gitrepos", {"dir": str(other_path / ".git")})
    head = subprocess.run(
        [GIT_BIN, "rev-parse", "HEAD"],
        cwd=other_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert head != youngest
    assert _repository().youngest_rev == head


# -- HistoryTimeRangeTestCase


def test_without_cache(git, repos_path):
    _test_timerange(git, repos_path, "disabled")


def test_with_cache(git, repos_path):
    _test_timerange(git, repos_path, "enabled")


def _test_timerange(git, repos_path, cached_repository):
    set_config("git", "cached_repository", cached_repository)

    _git_init(git)
    filename = os.path.join(repos_path, ".gitignore")
    start = datetime(2000, 1, 1, 0, 0, 0, 0, utc)
    ts = datetime(2014, 2, 5, 15, 24, 6, 0, utc)
    for idx in range(3):
        create_file(filename, f"commit-{idx}.txt")
        git.commit("-a", "-m", f"commit {idx}", date=ts)
    _add_repository(repos_path)
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    revs = [repos.youngest_rev]
    while True:
        parents = repos.parent_revs(revs[-1])
        if not parents:
            break
        revs.extend(parents)
    assert len(revs) == 4

    csets = list(repos.get_changesets(start, ts))
    assert len(csets) == 1
    assert csets[0].rev == revs[-1]  # is oldest rev

    csets = list(repos.get_changesets(start, ts + timedelta(seconds=1)))
    assert [cset.rev for cset in csets] == revs


# -- GitNormalTestCase


def test_get_node(git, repos_path):
    set_config("git", "persistent_cache", "false")
    set_config("git", "cached_repository", "false")

    _git_init(git)
    _add_repository(repos_path)
    repos = _repomgr().get_repository("gitrepos")
    rev = repos.youngest_rev
    assert isinstance(rev, str)
    assert len(rev) == 40

    assert repos.get_node("/").rev == rev
    assert repos.get_node("/", rev[:7]).rev == rev
    assert repos.get_node("/.gitignore").rev == rev
    assert repos.get_node("/.gitignore", rev[:7]).rev == rev
    assert repos.get_node("/.gitignore").get_content().read() == gitignore_content
    assert repos.get_node("/.gitignore").content_length == len(gitignore_content)

    with pytest.raises(NoSuchNode):
        repos.get_node("/non-existent")
    with pytest.raises(NoSuchNode):
        repos.get_node("/non-existent", rev[:7])
    with pytest.raises(NoSuchNode):
        repos.get_node("/non-existent", rev)
    with pytest.raises(NoSuchChangeset):
        repos.get_node("/", "invalid-revision")
    with pytest.raises(NoSuchChangeset):
        repos.get_node("/.gitignore", "invalid-revision")
    with pytest.raises(NoSuchChangeset):
        repos.get_node("/non-existent", "invalid-revision")

    git("branch", "tïckét10605", "master")
    repos.sync()
    assert repos.get_node("/", "tïckét10605").rev == rev
    assert repos.get_node("/.gitignore", "tïckét10605").rev == rev


def _test_on_empty_repos(git, repos_path, cached_repository):
    set_config("git", "persistent_cache", "false")
    set_config("git", "cached_repository", "true" if cached_repository else "false")

    _git_init(git, data=False, bare=True)
    _add_repository(repos_path, bare=True)
    repos = _repomgr().get_repository("gitrepos")
    if cached_repository:
        # call sync() thrice with empty repository (#11851)
        for _i in range(3):
            repos.sync()
            rows = RepositoryAttribute.objects.filter(
                id=repos.id, name="youngest_rev"
            ).values_list("value", flat=True)
            assert rows[0] == ""
    else:
        repos.sync()
    youngest_rev = repos.youngest_rev
    assert youngest_rev is None
    assert repos.oldest_rev is None
    assert repos.normalize_rev("") is None
    assert repos.normalize_rev(None) is None
    assert repos.display_rev("") is None
    assert repos.display_rev(None) is None
    assert repos.short_rev("") is None
    assert repos.short_rev(None) is None

    node = repos.get_node("/", youngest_rev)
    assert list(node.get_entries()) == []
    assert list(node.get_history()) == []
    with pytest.raises(NoSuchNode):
        repos.get_node("/path", youngest_rev)

    from tracjo.versioncontrol.web_ui.browser import BrowserModule
    from tracjo.versioncontrol.web_ui.log import LogModule

    req = MockRequest(path_info="/browser/gitrepos")
    browser_mod = BrowserModule()
    assert browser_mod.match_request(req)
    rv = browser_mod.process_request(req)
    assert rv[0] == "browser.html"
    assert rv[1]["rev"] is None

    req = MockRequest(path_info="/log/gitrepos")
    log_mod = LogModule()
    assert log_mod.match_request(req)
    rv = log_mod.process_request(req)
    assert rv[0] == "revisionlog.html"
    assert rv[1]["items"] == []


@needs_browser
def test_on_empty_and_cached_repos(git, repos_path):
    _test_on_empty_repos(git, repos_path, True)


@needs_browser
def test_on_empty_and_non_cached_repos(git, repos_path):
    _test_on_empty_repos(git, repos_path, False)


# -- GitRepositoryTestCase, and GitCachedRepositoryTestCase which inherits
# its tests


@pytest.fixture(params=["disabled", "enabled"], ids=["uncached", "cached"])
def cached_repository(request):
    set_config("git", "cached_repository", request.param)
    return request.param


def _create_merge_commit(git):
    for idx, branch in enumerate(("alpha", "beta")):
        git("checkout", "-b", branch, "master")
        for n in range(2):
            filename = f"file-{branch}-{n}.txt"
            create_file(os.path.join(git.repos_path, filename))
            git("add", filename)
            git.commit(
                "-a", "-m", filename, date=datetime(2014, 2, 2, 17, 12, n * 2 + idx)
            )
    git("checkout", "alpha")
    git("merge", "-m", 'Merge branch "beta" to "alpha"', "beta")


def test_invalid_path_raises(cached_repository):
    def try_init(reponame):
        params = {"name": reponame}
        with pytest.raises(InvalidRepository) as excinfo:
            GitRepository("/the/invalid/path", params, log)
        return excinfo.value

    e = try_init("")
    assert str(e) == '"(default)" is not readable or not a Git repository.'

    e = try_init("therepos")
    assert str(e) == '"therepos" is not readable or not a Git repository.'


def test_repository_instance(cached_repository, git, repos_path):
    _git_init(git)
    _add_repository(repos_path, "gitrepos")
    expected = GitCachedRepository if cached_repository == "enabled" else GitRepository
    assert type(_repomgr().get_repository("gitrepos")) is expected


def test_reset_head(cached_repository, git, repos_path):
    _git_init(git)
    create_file(os.path.join(repos_path, "file.txt"), "text")
    git("add", "file.txt")
    git.commit("-a", "-m", "test", date=datetime(2014, 2, 2, 17, 12, 18))
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()
    youngest_rev = repos.youngest_rev
    entries = list(repos.get_node("").get_history())
    assert len(entries) == 2
    assert entries[0][0] == ""
    assert entries[0][1] == youngest_rev
    assert entries[0][2] == Changeset.EDIT
    assert entries[1][0] == ""
    assert isinstance(entries[1][1], str)
    assert entries[1][2] == Changeset.ADD

    assert repos.previous_rev(youngest_rev, "") == entries[1][1]
    assert repos.next_rev(youngest_rev, "") is None
    assert repos.previous_rev(entries[1][1], "") is None
    assert repos.next_rev(entries[1][1], "") == youngest_rev

    git("reset", "--hard", "HEAD~")
    repos.sync()
    new_entries = list(repos.get_node("").get_history())
    assert len(new_entries) == 1
    assert new_entries[0] == entries[1]
    assert repos.youngest_rev != youngest_rev
    assert repos.youngest_rev == new_entries[0][1]
    assert repos.next_rev(repos.youngest_rev, "") is None
    assert repos.previous_rev(repos.youngest_rev, "") is None


def test_tags(cached_repository, git, repos_path):
    _git_init(git)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()
    assert _get_quickjump_names(repos) == ["master"]
    git("tag", "v1.0", "master")  # add tag
    repos.sync()
    assert _get_quickjump_names(repos) == ["master", "v1.0"]
    git("tag", "-d", "v1.0")  # delete tag
    repos.sync()
    assert _get_quickjump_names(repos) == ["master"]


def test_branchs(cached_repository, git, repos_path):
    _git_init(git)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()
    assert _get_quickjump_names(repos) == ["master"]
    git("branch", "alpha", "master")  # add branch
    repos.sync()
    assert _get_quickjump_names(repos) == ["master", "alpha"]
    git("branch", "-m", "alpha", "beta")  # rename branch
    repos.sync()
    assert _get_quickjump_names(repos) == ["master", "beta"]
    git("branch", "-D", "beta")  # delete branch
    repos.sync()
    assert _get_quickjump_names(repos) == ["master"]


def test_changeset_branches_tags(cached_repository, git, repos_path):
    _git_init(git)
    git("tag", "0.0.1", "master")
    git("tag", "-m", "Root commit", "initial", "master")
    git("branch", "root", "master")
    git("checkout", "-b", "dev", "master")
    git.commit("-m", "Summary", "--allow-empty")
    git("tag", "0.1.0dev", "dev")
    git("tag", "0.1.0a", "dev")
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    def get_branches(repos, rev):
        rev = repos.normalize_rev(rev)
        return list(repos.get_changeset(rev).get_branches())

    def get_tags(repos, rev):
        rev = repos.normalize_rev(rev)
        return list(repos.get_changeset(rev).get_tags())

    assert get_branches(repos, "0.0.1") == [
        ("dev", False),
        ("master", True),
        ("root", True),
    ]
    assert get_branches(repos, "0.1.0dev") == [("dev", True)]
    assert get_tags(repos, "0.0.1") == ["0.0.1", "initial"]
    assert get_tags(repos, "initial") == ["0.0.1", "initial"]
    assert get_tags(repos, "0.1.0dev") == ["0.1.0a", "0.1.0dev"]


def test_parent_child_revs(cached_repository, git, repos_path):
    _git_init(git)
    git("branch", "initial")  # root commit
    _create_merge_commit(git)
    git("branch", "latest")

    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    rev = repos.normalize_rev("initial")
    children = repos.child_revs(rev)
    assert len(children) == 2, f"child_revs: {children!r}"
    parents = repos.parent_revs(rev)
    assert len(parents) == 0, f"parent_revs: {parents!r}"
    assert len(repos.child_revs(children[0])) == 1
    assert len(repos.child_revs(children[1])) == 1
    assert sorted(repos.get_changeset(rev).get_changes()) == [
        (".gitignore", Node.FILE, Changeset.ADD, None, None)
    ]

    rev = repos.normalize_rev("latest")
    cset = repos.get_changeset(rev)
    children = repos.child_revs(rev)
    assert len(children) == 0, f"child_revs: {children!r}"
    parents = repos.parent_revs(rev)
    assert len(parents) == 2, f"parent_revs: {parents!r}"
    assert len(repos.parent_revs(parents[0])) == 1
    assert len(repos.parent_revs(parents[1])) == 1

    # check the differences against the first parent
    def fn_repos_changes(entry):
        old_node, new_node, kind, change = entry
        if old_node:
            old_path, old_rev = old_node.path, old_node.rev
        else:
            old_path, old_rev = None, None
        return new_node.path, kind, change, old_path, old_rev

    assert sorted(
        map(fn_repos_changes, repos.get_changes("/", parents[0], "/", rev))
    ) == sorted(cset.get_changes())


_data_annotations = b"""\
blob
mark :1
data 14
one
two
three

reset refs/heads/master
commit refs/heads/master
mark :2
author Joe <joe@example.com> 1467172510 +0000
committer Joe <joe@example.com> 1467172510 +0000
data 6
blame
M 100644 :1 test.txt

blob
mark :3
data 49
one
two
three
four
five
six
seven
eight
nine
ten

commit refs/heads/master
mark :4
author Joe <joe@example.com> 1467172511 +0000
committer Joe <joe@example.com> 1467172511 +0000
data 10
add lines
from :2
M 100644 :3 test.txt

blob
mark :5
data 40
one
two
3
four
five
6
seven
eight
9
ten

commit refs/heads/master
mark :6
author Joe <joe@example.com> 1467172512 +0000
committer Joe <joe@example.com> 1467172512 +0000
data 13
modify lines
from :4
M 100644 :5 test.txt

reset refs/heads/master
from :6

"""


def test_get_annotations(cached_repository, git, repos_path):
    _git_init(git, data=False)
    git.fast_import(_data_annotations)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    rev1 = "a7efe353630d02139f255220d71b76fa68eb7132"  # root commit
    rev2 = "f928d1b36b8bedf64bcf08667428fdcccf36b21b"
    rev3 = "279a097f111c7cb1ef0b9da39735188051fd4f69"  # HEAD

    assert repos.get_node("test.txt", rev1).get_annotations() == [rev1] * 3
    assert repos.get_node("test.txt", rev2).get_annotations() == (
        [rev1] * 3 + [rev2] * 7
    )

    expected = [rev1, rev1, rev3, rev2, rev2, rev3, rev2, rev2, rev3, rev2]
    assert repos.get_node("test.txt", rev3).get_annotations() == expected
    assert repos.get_node("test.txt", "HEAD").get_annotations() == expected
    assert repos.get_node("test.txt").get_annotations() == expected


# *   79dff4ccf842f8e2d2da2ee3e7a2149df63b099b Merge branch 'A'
# |\
# | *   86387120095e9e43573bce61b9da70a8c5d1c1b9 Merge branch 'B' into A
# | |\
# | | * 64e12f96b6b3040cd9edc225734ab2b26a03758b Changed a1
# | * | 67fdcf11e2d083b123b9a79be4fce0600f313f81 Changed a2
# * | | 42fbe758709b2a65aba33e56b2f53cd126c190e3 Changed b2
# | |/
# |/|
# * | 24d94dc08eb77438e4ead192b3f7d1c7bdf1a9e1 Changed b2
# * | 998bf23843c8fd982bbc23f88ec33c4d08114557 Changed b1
# |/
# * c5b01c74e125aa034a1d4ae31dc16f1897a73779 First commit
_data_iter_nodes = b"""\
blob
mark :1
data 2
a1
blob
mark :2
data 2
a2
blob
mark :3
data 2
b1
blob
mark :4
data 2
b2
reset refs/heads/A
commit refs/heads/A
mark :5
author Joe <joe@example.com> 1470744252 +0000
committer Joe <joe@example.com> 1470744252 +0000
data 13
First commit
M 100644 :1 A/a1.txt
M 100644 :2 A/a2.txt
M 100644 :3 B/b1.txt
M 100644 :4 B/b2.txt

blob
mark :6
data 4
b1-1
commit refs/heads/master
mark :7
author Joe <joe@example.com> 1470744253 +0000
committer Joe <joe@example.com> 1470744253 +0000
data 11
Changed b1
from :5
M 100644 :6 B/b1.txt

blob
mark :8
data 4
b2-1
commit refs/heads/master
mark :9
author Joe <joe@example.com> 1470744254 +0000
committer Joe <joe@example.com> 1470744254 +0000
data 11
Changed b2
from :7
M 100644 :8 B/b2.txt

blob
mark :10
data 4
b2-2
commit refs/heads/master
mark :11
author Joe <joe@example.com> 1470744255 +0000
committer Joe <joe@example.com> 1470744255 +0000
data 11
Changed b2
from :9
M 100644 :10 B/b2.txt

blob
mark :12
data 4
a2-1
commit refs/heads/A
mark :13
author Joe <joe@example.com> 1470744256 +0000
committer Joe <joe@example.com> 1470744256 +0000
data 11
Changed a2
from :5
M 100644 :12 A/a2.txt

blob
mark :14
data 4
a1-1
commit refs/heads/B
mark :15
author Joe <joe@example.com> 1470744257 +0000
committer Joe <joe@example.com> 1470744257 +0000
data 11
Changed a1
from :9
M 100644 :14 A/a1.txt

commit refs/heads/A
mark :16
author Joe <joe@example.com> 1470744258 +0000
committer Joe <joe@example.com> 1470744258 +0000
data 24
Merge branch 'B' into A
from :13
merge :15
M 100644 :14 A/a1.txt
M 100644 :6 B/b1.txt
M 100644 :8 B/b2.txt

commit refs/heads/master
mark :17
author Joe <joe@example.com> 1470744259 +0000
committer Joe <joe@example.com> 1470744259 +0000
data 17
Merge branch 'A'
from :11
merge :16
M 100644 :14 A/a1.txt
M 100644 :12 A/a2.txt

reset refs/heads/master
from :17

"""


@needs_browser
def test_iter_nodes(cached_repository, git, repos_path):
    _git_init(git, data=False)
    git.fast_import(_data_iter_nodes)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    from tracjo.versioncontrol.web_ui.browser import BrowserModule

    mod = BrowserModule()

    root_node = repos.get_node("")
    nodes = list(mod._iter_nodes(root_node))
    assert [node.rev for node in nodes] == [
        "79dff4ccf842f8e2d2da2ee3e7a2149df63b099b"
    ] * 7
    assert [(node.created_rev, node.path) for node in nodes] == [
        ("79dff4ccf842f8e2d2da2ee3e7a2149df63b099b", ""),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A"),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A/a1.txt"),
        ("67fdcf11e2d083b123b9a79be4fce0600f313f81", "A/a2.txt"),
        ("42fbe758709b2a65aba33e56b2f53cd126c190e3", "B"),
        ("998bf23843c8fd982bbc23f88ec33c4d08114557", "B/b1.txt"),
        ("42fbe758709b2a65aba33e56b2f53cd126c190e3", "B/b2.txt"),
    ]

    root_node = repos.get_node("", "86387120095e9e43573bce61b9da70a8c5d1c1b9")
    nodes = list(mod._iter_nodes(root_node))
    assert [node.rev for node in nodes] == [
        "86387120095e9e43573bce61b9da70a8c5d1c1b9"
    ] * 7
    assert [(node.created_rev, node.path) for node in nodes] == [
        ("86387120095e9e43573bce61b9da70a8c5d1c1b9", ""),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A"),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A/a1.txt"),
        ("67fdcf11e2d083b123b9a79be4fce0600f313f81", "A/a2.txt"),
        ("24d94dc08eb77438e4ead192b3f7d1c7bdf1a9e1", "B"),
        ("998bf23843c8fd982bbc23f88ec33c4d08114557", "B/b1.txt"),
        ("24d94dc08eb77438e4ead192b3f7d1c7bdf1a9e1", "B/b2.txt"),
    ]

    root_commit = "c5b01c74e125aa034a1d4ae31dc16f1897a73779"
    root_node = repos.get_node("", root_commit)
    nodes = list(mod._iter_nodes(root_node))
    assert [node.rev for node in nodes] == [root_commit] * 7
    assert [(node.created_rev, node.path) for node in nodes] == [
        (root_commit, ""),
        (root_commit, "A"),
        (root_commit, "A/a1.txt"),
        (root_commit, "A/a2.txt"),
        (root_commit, "B"),
        (root_commit, "B/b1.txt"),
        (root_commit, "B/b2.txt"),
    ]


def test_node_created_revs(cached_repository, git, repos_path):
    """Tracjo: the backend part of ``test_iter_nodes``, which walks the
    tree as the browser does, without the browser."""
    _git_init(git, data=False)
    git.fast_import(_data_iter_nodes)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    def iter_nodes(node):
        yield node
        if node.isdir:
            for child in sorted(node.get_entries(), key=lambda n: n.name):
                yield from iter_nodes(child)

    nodes = list(iter_nodes(repos.get_node("")))
    assert [(node.created_rev, node.path) for node in nodes] == [
        ("79dff4ccf842f8e2d2da2ee3e7a2149df63b099b", ""),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A"),
        ("64e12f96b6b3040cd9edc225734ab2b26a03758b", "A/a1.txt"),
        ("67fdcf11e2d083b123b9a79be4fce0600f313f81", "A/a2.txt"),
        ("42fbe758709b2a65aba33e56b2f53cd126c190e3", "B"),
        ("998bf23843c8fd982bbc23f88ec33c4d08114557", "B/b1.txt"),
        ("42fbe758709b2a65aba33e56b2f53cd126c190e3", "B/b2.txt"),
    ]


def test_colon_character_in_filename(cached_repository, git, repos_path):
    _git_init(git, data=False)
    git.fast_import(_data_colon_character_in_filename)
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()
    rev1 = "382e1e6b85ba20ce8a84af1a875eaa50b8e1e092"  # root commit
    rev2 = "d8001832aad079f85a39a54a388a8b15fe31093d"
    ADD = Changeset.ADD
    MOVE = Changeset.MOVE
    FILE = Node.FILE

    cset = repos.get_changeset(rev1)
    assert set(cset.get_changes()) == {
        ("0100644", FILE, ADD, None, None),
        ("0100644.txt", FILE, ADD, None, None),
        (":100644", FILE, ADD, None, None),
        (":100644.txt", FILE, ADD, None, None),
        ("a100644", FILE, ADD, None, None),
        ("a100644.txt", FILE, ADD, None, None),
    }

    cset = repos.get_changeset(rev2)
    assert set(cset.get_changes()) == {(":100666", FILE, MOVE, ":100644", rev1)}


_data_colon_character_in_filename = b"""\
blob
mark :1
data 0

blob
mark :2
data 16
...............

reset refs/heads/master
commit refs/heads/master
mark :3
author Joe <joe@example.com> 1491387182 +0000
committer Joe <joe@example.com> 1491387182 +0000
data 9
(#12758)
M 100644 :1 0100644.txt
M 100644 :1 0100644
M 100644 :1 :100644.txt
M 100644 :2 :100644
M 100644 :1 a100644.txt
M 100644 :1 a100644

commit refs/heads/master
mark :4
author Joe <joe@example.com> 1491387183 +0000
committer Joe <joe@example.com> 1491387183 +0000
data 16
(#12758) rename
from :3
D :100644
M 100644 :2 :100666

reset refs/heads/master
from :4
"""


def test_submodule(cached_repository, git, repos_path, tmp_path):
    subrepos_path = os.path.join(tmp_path, "subrepos")
    submodule_dir = os.path.join(repos_path, "sub")
    os.mkdir(subrepos_path)
    _git_init(git, data=False, bare=True, cwd=subrepos_path)
    git.fast_import(_data_submodule, cwd=subrepos_path)

    submodule_rev1 = "3e733d786b3529d750ee39edacea2f1c4daadca4"
    _git_init(git)
    git("submodule", "add", subrepos_path, "sub")
    git("checkout", submodule_rev1, cwd=submodule_dir)
    git("add", ".gitmodules")
    git.commit("-a", "-m", "init submodule")
    git("tag", "v1", "master")
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    ADD = Changeset.ADD
    EDIT = Changeset.EDIT
    FILE = Node.FILE
    DIRECTORY = Node.DIRECTORY

    rev1 = repos.normalize_rev("v1")
    cset1 = repos.get_changeset(rev1)
    assert sorted(cset1.get_changes()) == [
        (".gitmodules", FILE, ADD, None, None),
        ("sub", DIRECTORY, ADD, None, None),
    ]
    node1 = repos.get_node("sub", rev1)
    assert node1.get_content() is None
    assert node1.get_content_length() is None
    assert node1.kind == DIRECTORY
    assert node1.get_properties() == {"mode": "160000", "commit": submodule_rev1}
    assert list(node1.get_entries()) == []

    submodule_rev2 = "409058dc98500b5685c52a091cc9f44f3975113e"
    git("checkout", submodule_rev2, cwd=submodule_dir)
    git.commit("-a", "-m", "change rev of the submodule")
    git("tag", "v2", "master")
    repos.sync()
    rev2 = repos.normalize_rev("v2")
    cset2 = repos.get_changeset(rev2)
    assert sorted(cset2.get_changes()) == [("sub", DIRECTORY, EDIT, "sub", rev1)]
    node2 = repos.get_node("sub", rev2)
    assert node2.get_properties() == {"mode": "160000", "commit": submodule_rev2}


_data_submodule = b"""\
blob
mark :1
data 0

blob
mark :2
data 16
...............

# <= 3e733d786b3529d750ee39edacea2f1c4daadca4
reset refs/heads/master
commit refs/heads/master
mark :3
author Joe <joe@example.com> 1512643825 +0000
committer Joe <joe@example.com> 1512643825 +0000
data 12
root commit
M 100644 :1 001-001.txt
M 100644 :2 001-002.txt
M 100644 :2 001-003.txt

# <= 409058dc98500b5685c52a091cc9f44f3975113e
commit refs/heads/master
mark :4
author Joe <joe@example.com> 1512643826 +0000
committer Joe <joe@example.com> 1512643826 +0000
data 10
2nd commit
from :3
M 100644 :1 002-001.txt
M 100644 :2 002-002.txt

reset refs/heads/master
from :4
"""


def _get_quickjump_names(repos):
    return [name for type, name, path, rev in repos.get_quickjump_entries("HEAD")]


# -- GitCachedRepositoryTestCase


@pytest.fixture
def cached():
    set_config("git", "cached_repository", "enabled")


def test_sync(cached, git, repos_path):
    _git_init(git)
    for idx in range(3):
        filename = f"file{idx}.txt"
        create_file(os.path.join(repos_path, filename))
        git("add", filename)
        git.commit("-a", "-m", filename, date=datetime(2014, 2, 2, 17, 12, idx))
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    revs = [entry[1] for entry in repos.repos.get_node("").get_history()]
    revs.reverse()
    revs2 = []

    def feedback(rev):
        revs2.append(rev)

    repos.sync(feedback=feedback)
    assert revs2 == revs
    assert len(revs2) == 4

    revs2 = []

    def feedback_1(rev):
        revs2.append(rev)
        if len(revs2) == 2:
            raise StopSync

    def feedback_2(rev):
        revs2.append(rev)

    try:
        repos.sync(feedback=feedback_1, clean=True)
    except StopSync:
        assert revs2 == revs[:2]
        repos.sync(feedback=feedback_2)  # restart sync
    assert revs2 == revs


def test_sync_file_with_invalid_byte_sequence(cached, git, repos_path):
    _git_init(git, data=False)
    git.fast_import(
        b"""\
blob
mark :1
data 0

reset refs/heads/master
commit refs/heads/master
mark :2
author Ryan Ollos <rjollos@edgewall.com> 1463639119 +0200
committer Ryan Ollos <rjollos@edgewall.com> 1463639119 +0200
data 9
(#12322)
M 100644 :1 "\\312\\326\\267\\347\\307\\331.txt"

reset refs/heads/master
from :2

"""
    )
    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")

    revs = []

    def feedback(rev):
        revs.append(rev)

    repos.sync(feedback=feedback)

    changes = list(repos.repos.get_changeset(revs[0]).get_changes())
    assert len(changes) == 1
    assert changes[0][0] == "\ufffd\u05b7\ufffd\ufffd\ufffd.txt"


def test_sync_merge(cached, git, repos_path):
    _git_init(git)
    _create_merge_commit(git)

    _add_repository(repos_path, "gitrepos")
    repos = _repomgr().get_repository("gitrepos")
    youngest_rev = repos.repos.youngest_rev
    oldest_rev = repos.repos.oldest_rev

    revs = []

    def feedback(rev):
        revs.append(rev)

    repos.sync(feedback=feedback)
    assert len(revs) == 6
    assert revs[-1] == youngest_rev
    assert revs[0] == oldest_rev

    revs2 = []

    def feedback_1(rev):
        revs2.append(rev)
        if len(revs2) == 3:
            raise StopSync

    def feedback_2(rev):
        revs2.append(rev)

    try:
        repos.sync(feedback=feedback_1, clean=True)
    except StopSync:
        assert revs2 == revs[:3]
        repos.sync(feedback=feedback_2)  # restart sync
    assert revs2 == revs


def test_sync_too_many_merges(cached, git, repos_path):
    n_merges = 2000
    data = _generate_data_many_merges(n_merges)
    _git_init(git, data=False, bare=True)
    git.fast_import(data)
    _add_repository(repos_path, "gitrepos", bare=True)
    repos = _repomgr().get_repository("gitrepos")
    repos.sync()

    assert Revision.objects.filter(repos=repos.id).count() == n_merges * 2 + 2


def _generate_data_many_merges(n, timestamp=1400000000):
    init = b"""\
blob
mark :1
data 0

reset refs/heads/dev
commit refs/heads/dev
mark :2
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 5
root
M 100644 :1 .gitignore

commit refs/heads/master
mark :3
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 7
master
from :2
M 100644 :1 master.txt

"""
    merge = b"""\
commit refs/heads/dev
mark :%(dev)d
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 4
dev
from :2
M 100644 :1 dev%(dev)08d.txt

commit refs/heads/master
mark :%(merge)d
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 19
Merge branch 'dev'
from :%(from)d
merge :%(dev)d
M 100644 :1 dev%(dev)08d.txt

"""
    data = io.BytesIO()
    data.write(init % {b"timestamp": timestamp})
    for idx in range(n):
        data.write(
            merge
            % {
                b"timestamp": timestamp,
                b"dev": 4 + idx * 2,
                b"merge": 5 + idx * 2,
                b"from": 3 + idx * 2,
            }
        )
    return data.getvalue()


def test_sync_many_refs(cached, git, repos_path):
    n_refs = 1500
    data = _generate_data_many_refs(n_refs)
    _git_init(git, data=False, bare=True)
    git.fast_import(data)
    _add_repository(repos_path, "gitrepos", bare=True)
    repos = _repomgr().get_repository("gitrepos")

    revs = []

    def feedback(rev):
        revs.append(rev)

    repos.sync(feedback)  # create cache
    assert len(revs) == n_refs + 1

    revs[:] = ()
    repos.sync(feedback)  # check whether all refs are cached
    assert len(revs) == 0

    assert Revision.objects.filter(repos=repos.id).count() == n_refs + 1


def _generate_data_many_refs(n, timestamp=1400000000):
    root_commit = """\
blob
mark :1
data 0

reset refs/heads/master
commit refs/heads/master
mark :2
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 12
root commit
M 100644 :1 .gitignore
"""
    ref_commit = """
commit refs/heads/ref-%(ref)08d
mark :%(mark)d
author Joe <joe@example.com> %(timestamp)d +0000
committer Joe <joe@example.com> %(timestamp)d +0000
data 13
ref-%(ref)08d
from :2
"""
    data = io.BytesIO()
    data.write(to_utf8(root_commit % {"timestamp": timestamp}))
    for idx in range(n):
        data.write(
            to_utf8(
                ref_commit % {"timestamp": timestamp + idx, "mark": idx + 3, "ref": idx}
            )
        )
    return data.getvalue()


# -- GitwebProjectsRepositoryProviderTestCase


@pytest.fixture
def projects(tmp_path):
    projects_base = str(tmp_path)
    projects_list = os.path.join(projects_base, "projects_list")
    with open(projects_list, "w", encoding="utf-8") as f:
        f.write(
            """
            repos1 user1
            repos2.git user+2+<user@example.com>

            repos3
            """
        )
    set_config("gitweb-repositories", "projects_list", projects_list)
    set_config("gitweb-repositories", "projects_base", projects_base)
    set_config("gitweb-repositories", "projects_url", "https://example.com/%s")
    return projects_base, projects_list


def test_project_list_path_not_found(projects):
    """Warning is logged when projects_list file is not found, but
    exception is not raised.
    """
    os.remove(projects[1])
    provider = GitwebProjectsRepositoryProvider()
    repositories = list(provider.get_repositories())

    assert repositories == []


def test_get_repositories(projects):
    projects_base = projects[0]
    provider = GitwebProjectsRepositoryProvider()
    repositories = list(provider.get_repositories())

    assert len(repositories) == 3
    assert repositories[0][0] == "repos1"
    assert repositories[0][1]["type"] == "git"
    assert repositories[0][1]["dir"] == os.path.join(projects_base, "repos1")
    assert repositories[0][1]["url"] == "https://example.com/repos1"
    assert repositories[1][0] == "repos2"
    assert repositories[1][1]["type"] == "git"
    assert repositories[1][1]["dir"] == os.path.join(projects_base, "repos2.git")
    assert repositories[1][1]["url"] == "https://example.com/repos2"
    assert repositories[2][0] == "repos3"
    assert repositories[2][1]["type"] == "git"
    assert repositories[2][1]["dir"] == os.path.join(projects_base, "repos3")
    assert repositories[2][1]["url"] == "https://example.com/repos3"


# -- GitConnectorTestCase


def _git_version_from_system_info():
    git_version = None
    for name, version in get_system_info():
        if name == "GIT":
            git_version = version
    return git_version


def test_get_system_info():
    assert _git_version_from_system_info() is not None


# -- Tracjo: the wiki syntax of GitConnector


def test_sha_links(git, repos_path):
    from tracjo.core.resource import Resource
    from tracjo.web.chrome import web_context
    from tracjo.wiki.formatter import format_to_oneliner

    _git_init(git)
    _add_repository(repos_path, "")  # the default repository
    rev = _repomgr().get_repository("").youngest_rev
    context = web_context(MockRequest(), Resource("wiki", "WikiStart"))

    html = str(format_to_oneliner(context, f"See {rev}, sha:{rev[:7]} and !{rev}"))

    # the URL of a changeset of the default repository ends with a slash,
    # as in Trac
    link = f'<a class="changeset" href="/changeset/{rev}/" title="test">'
    assert html.count(link) == 2
    assert f"{link}{rev}</a>" in html
    assert f"{link}sha:{rev[:7]}</a>" in html
    assert html.endswith(f" and {rev}")

    html = str(format_to_oneliner(context, "sha:0123456"))
    assert 'class="missing changeset"' in html
    assert 'rel="nofollow"' in html
