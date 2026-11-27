"""Tests of the access to Git repositories (ported from
``tracopt/versioncontrol/git/tests/PyGIT.py``)."""

import logging
import os
import tempfile
from datetime import datetime

import pytest

from tracjo.contrib.versioncontrol.git.PyGIT import (
    GitCore,
    GitError,
    SizedDict,
    Storage,
    StorageFactory,
    parse_commit,
)
from tracjo.utils import create_file
from tracjo.versioncontrol.api import Changeset, DbRepositoryProvider, RepositoryManager

from .helpers import GIT_BIN, GitCommands, requires_git

pytestmark = pytest.mark.django_db

log = logging.getLogger("tracjo.test")

control_chars = pytest.mark.skipif(
    os.name == "nt", reason="Control characters cannot be used in filesystem on Windows"
)


# -- GitTestCase


def test_is_sha():
    assert not GitCore.is_sha(b"123")
    assert GitCore.is_sha(b"1a3f")
    assert GitCore.is_sha(b"f" * 40)
    assert not GitCore.is_sha(b"x" + b"f" * 39)
    assert not GitCore.is_sha(b"f" * 41)


@requires_git
def test_git_version():
    v = Storage.git_version()
    assert isinstance(v, dict)
    assert v["v_compatible"]
    assert isinstance(v["v_str"], str)
    assert len(v["v_tuple"]) >= 3
    assert isinstance(v["v_tuple"][0], int)
    assert isinstance(v["v_tuple"][1], int)
    assert isinstance(v["v_tuple"][2], int)


def test_git_version_with_vendor_suffix(monkeypatch):
    """Tracjo: the version of a vendor's build is followed by a comment,
    which Trac's parsing took for part of the third number."""
    monkeypatch.setattr(
        GitCore,
        "version",
        lambda self: b"git version 2.39.5 (Apple Git-154)\n",
        raising=False,  # git commands are attributes made on demand
    )
    v = Storage.git_version()
    assert v["v_str"] == "2.39.5 (Apple Git-154)"
    assert v["v_tuple"] == (2, 39, 5)
    assert v["v_compatible"]


# -- TestParseCommit

# The ''' ''' lines are intended to keep lines with trailing whitespace
commit2240a7b = (
    """\
tree b19535236cfb6c64b798745dd3917dafc27bcd0a
parent 30aaca4582eac20a52ac7b2ec35bdb908133e5b1
parent 5a0dc7365c240795bf190766eba7a27600be3b3e
author Linus Torvalds <torvalds@linux-foundation.org> 1323915958 -0800
committer Linus Torvalds <torvalds@linux-foundation.org> 1323915958 -0800
mergetag object 5a0dc7365c240795bf190766eba7a27600be3b3e
 type commit
 tag tytso-for-linus-20111214A
 tagger Theodore Ts'o <tytso@mit.edu> 1323890113 -0500
 """
    """
 tytso-for-linus-20111214
 -----BEGIN PGP SIGNATURE-----
 Version: GnuPG v1.4.10 (GNU/Linux)
 """
    """
 iQIcBAABCAAGBQJO6PXBAAoJENNvdpvBGATwpuEP/2RCxmdWYZ8/6Z6pmTh3hHN5
 fx6HckTdvLQOvbQs72wzVW0JKyc25QmW2mQc5z3MjSymjf/RbEKihPUITRNbHrTD
 T2sP/lWu09AKLioEg4ucAKn/A7Do3UDIkXTszvVVP/t2psVPzLeJ1njQKra14Nyz
 o0+gSlnwuGx9WaxfR+7MYNs2ikdSkXIeYsiFAOY4YOxwwC99J/lZ0YaNkbI7UBtC
 yu2XLIvPboa5JZXANq2G3VhVIETMmOyRTCC76OAXjqkdp9nLFWDG0ydqQh0vVZwL
 xQGOmAj+l3BNTE0QmMni1w7A0SBU3N6xBA5HN6Y49RlbsMYG27aN54Fy5K2R41I3
 QXVhBL53VD6b0KaITcoz7jIGIy6qk9Wx+2WcCYtQBSIjL2YwlaJq0PL07+vRamex
 sqHGDejcNY87i6AV0DP6SNuCFCi9xFYoAoMi9Wu5E9+T+Vck0okFzW/luk/FvsSP
 YA5Dh+vISyBeCnWQvcnBmsUQyf8d9MaNnejZ48ath+GiiMfY8USAZ29RAG4VuRtS
 9DAyTTIBA73dKpnvEV9u4i8Lwd8hRVMOnPyOO785NwEXk3Ng08pPSSbMklW6UfCY
 4nr5UNB13ZPbXx4uoAvATMpCpYxMaLEdxmeMvgXpkekl0hHBzpVDey1Vu9fb/a5n
 dQpo6WWG9HIJ23hOGAGR
 =n3Lm
 -----END PGP SIGNATURE-----

Merge tag 'tytso-for-linus-20111214' of git://git.kernel.org/pub/scm/linux/kernel/git/tytso/ext4

* tag 'tytso-for-linus-20111214' of git://git.kernel.org/pub/scm/linux/kernel/git/tytso/ext4:
  ext4: handle EOF correctly in ext4_bio_write_page()
  ext4: remove a wrong BUG_ON in ext4_ext_convert_to_initialized
  ext4: correctly handle pages w/o buffers in ext4_discard_partial_buffers()
  ext4: avoid potential hang in mpage_submit_io() when blocksize < pagesize
  ext4: avoid hangs in ext4_da_should_update_i_disksize()
  ext4: display the correct mount option in /proc/mounts for [no]init_itable
  ext4: Fix crash due to getting bogus eh_depth value on big-endian systems
  ext4: fix ext4_end_io_dio() racing against fsync()

.. using the new signed tag merge of git that now verifies the gpg
signature automatically.  Yay.  The branchname was just 'dev', which is
prettier.  I'll tell Ted to use nicer tag names for future cases.
"""
)


def test_parse():
    msg, props = parse_commit(commit2240a7b)
    assert msg
    assert props
    assert props["parent"] == [
        "30aaca4582eac20a52ac7b2ec35bdb908133e5b1",
        "5a0dc7365c240795bf190766eba7a27600be3b3e",
    ]
    assert props["author"] == [
        "Linus Torvalds <torvalds@linux-foundation.org> 1323915958 -0800"
    ]
    assert props["committer"] == props["author"]

    # Merge tag
    assert props["mergetag"] == [
        """\
object 5a0dc7365c240795bf190766eba7a27600be3b3e
type commit
tag tytso-for-linus-20111214A
tagger Theodore Ts\'o <tytso@mit.edu> 1323890113 -0500

tytso-for-linus-20111214
-----BEGIN PGP SIGNATURE-----
Version: GnuPG v1.4.10 (GNU/Linux)

iQIcBAABCAAGBQJO6PXBAAoJENNvdpvBGATwpuEP/2RCxmdWYZ8/6Z6pmTh3hHN5
fx6HckTdvLQOvbQs72wzVW0JKyc25QmW2mQc5z3MjSymjf/RbEKihPUITRNbHrTD
T2sP/lWu09AKLioEg4ucAKn/A7Do3UDIkXTszvVVP/t2psVPzLeJ1njQKra14Nyz
o0+gSlnwuGx9WaxfR+7MYNs2ikdSkXIeYsiFAOY4YOxwwC99J/lZ0YaNkbI7UBtC
yu2XLIvPboa5JZXANq2G3VhVIETMmOyRTCC76OAXjqkdp9nLFWDG0ydqQh0vVZwL
xQGOmAj+l3BNTE0QmMni1w7A0SBU3N6xBA5HN6Y49RlbsMYG27aN54Fy5K2R41I3
QXVhBL53VD6b0KaITcoz7jIGIy6qk9Wx+2WcCYtQBSIjL2YwlaJq0PL07+vRamex
sqHGDejcNY87i6AV0DP6SNuCFCi9xFYoAoMi9Wu5E9+T+Vck0okFzW/luk/FvsSP
YA5Dh+vISyBeCnWQvcnBmsUQyf8d9MaNnejZ48ath+GiiMfY8USAZ29RAG4VuRtS
9DAyTTIBA73dKpnvEV9u4i8Lwd8hRVMOnPyOO785NwEXk3Ng08pPSSbMklW6UfCY
4nr5UNB13ZPbXx4uoAvATMpCpYxMaLEdxmeMvgXpkekl0hHBzpVDey1Vu9fb/a5n
dQpo6WWG9HIJ23hOGAGR
=n3Lm
-----END PGP SIGNATURE-----"""
    ]

    # Message
    assert (
        msg
        == """Merge tag 'tytso-for-linus-20111214' of git://git.kernel.org/pub/scm/linux/kernel/git/tytso/ext4

* tag 'tytso-for-linus-20111214' of git://git.kernel.org/pub/scm/linux/kernel/git/tytso/ext4:
  ext4: handle EOF correctly in ext4_bio_write_page()
  ext4: remove a wrong BUG_ON in ext4_ext_convert_to_initialized
  ext4: correctly handle pages w/o buffers in ext4_discard_partial_buffers()
  ext4: avoid potential hang in mpage_submit_io() when blocksize < pagesize
  ext4: avoid hangs in ext4_da_should_update_i_disksize()
  ext4: display the correct mount option in /proc/mounts for [no]init_itable
  ext4: Fix crash due to getting bogus eh_depth value on big-endian systems
  ext4: fix ext4_end_io_dio() racing against fsync()

.. using the new signed tag merge of git that now verifies the gpg
signature automatically.  Yay.  The branchname was just 'dev', which is
prettier.  I'll tell Ted to use nicer tag names for future cases."""
    )


# -- NormalTestCase


@pytest.fixture
def repos_path(tmp_path):
    path = tmp_path / "repos"
    path.mkdir()
    return str(path)


@pytest.fixture
def normal(repos_path):
    """The repository of ``NormalTestCase``: a master branch with one
    commit."""
    git = GitCommands(repos_path)
    # create git repository and master branch
    git("init")
    git("config", "core.quotepath", "true")  # ticket:11198
    git("config", "user.name", "Joe")
    git("config", "user.email", "joe@example.com")
    create_file(os.path.join(repos_path, ".gitignore"))
    git("add", ".gitignore")
    git.commit("-a", "-m", "test", date=datetime(2013, 1, 1, 9, 4, 56))
    yield git
    RepositoryManager().reload_repositories()
    StorageFactory._clean()


def _factory(repos_path, weak, path=None):
    if path is None:
        path = os.path.join(repos_path, ".git")
    return StorageFactory(path, log, weak)


def _storage(repos_path, path=None):
    if path is None:
        path = os.path.join(repos_path, ".git")
    return Storage(path, log, GIT_BIN, "utf-8")


@requires_git
def test_control_files_detection(normal, repos_path):
    # Exception not raised when path points to ctrl file dir
    assert isinstance(_storage(repos_path).repo, GitCore)
    # Exception not raised when path points to parent of ctrl files dir
    assert isinstance(_storage(repos_path, repos_path).repo, GitCore)
    # Exception raised when path points to dir with no ctrl files
    path = tempfile.mkdtemp(dir=repos_path)
    with pytest.raises(GitError):
        _storage(repos_path, path)
    # Exception raised if a ctrl file is missing
    os.remove(os.path.join(repos_path, ".git", "HEAD"))
    with pytest.raises(GitError):
        _storage(repos_path, repos_path)


@requires_git
@control_chars
def test_get_branches_with_cr_in_commitlog(normal, repos_path):
    # regression test for #11598
    message = "message with carriage return".replace(" ", "\r")

    create_file(os.path.join(repos_path, "ticket11598.txt"))
    normal("add", "ticket11598.txt")
    normal.commit("-m", message, date=datetime(2013, 5, 9, 11, 5, 21))

    storage = _storage(repos_path)
    branches = sorted(storage.get_branches())
    assert branches[0][0] == "master"
    assert len(branches) == 1


@requires_git
def test_rev_is_anchestor_of(normal, repos_path):
    # regression test for #11215
    path = os.path.join(repos_path, ".git")
    DbRepositoryProvider().add_repository("gitrepos", path, "git")
    repos = RepositoryManager().get_repository("gitrepos")
    parent_rev = repos.youngest_rev

    create_file(os.path.join(repos_path, "ticket11215.txt"))
    normal("add", "ticket11215.txt")
    normal.commit("-m", "ticket11215", date=datetime(2013, 6, 27, 18, 26, 2))
    repos.sync()
    rev = repos.youngest_rev

    assert repos.normalize_rev(rev[:7]) == rev
    assert rev != parent_rev
    assert not repos.rev_older_than(None, None)
    assert not repos.rev_older_than(None, rev[:7])
    assert not repos.rev_older_than(rev[:7], None)
    assert repos.rev_older_than(parent_rev, rev)
    assert repos.rev_older_than(parent_rev[:7], rev[:7])
    assert not repos.rev_older_than(rev, parent_rev)
    assert not repos.rev_older_than(rev[:7], parent_rev[:7])


@requires_git
def test_node_get_history_with_empty_commit(normal, repos_path):
    # regression test for #11328
    path = os.path.join(repos_path, ".git")
    DbRepositoryProvider().add_repository("gitrepos", path, "git")
    repos = RepositoryManager().get_repository("gitrepos")
    parent_rev = repos.youngest_rev

    normal.commit(
        "-m", "ticket:11328", "--allow-empty", date=datetime(2013, 10, 15, 9, 46, 27)
    )
    repos.sync()
    rev = repos.youngest_rev

    node = repos.get_node("", rev)
    assert repos.git.last_change(rev, "") == rev
    history = list(node.get_history())
    assert history[0][0] == ""
    assert history[0][1] == rev
    assert history[0][2] == Changeset.EDIT
    assert history[1][0] == ""
    assert history[1][1] == parent_rev
    assert history[1][2] == Changeset.ADD
    assert len(history) == 2


@requires_git
def test_sync_after_removing_branch(normal, repos_path):
    normal("checkout", "-b", "b1", "master")
    normal("checkout", "master")
    create_file(os.path.join(repos_path, "newfile.txt"))
    normal("add", "newfile.txt")
    normal.commit(
        "-m", "added newfile.txt to master", date=datetime(2013, 12, 23, 6, 52, 23)
    )

    storage = _storage(repos_path)
    storage.sync()
    assert sorted(b[0] for b in storage.get_branches()) == ["b1", "master"]
    normal("branch", "-D", "b1")
    assert storage.sync()
    assert sorted(b[0] for b in storage.get_branches()) == ["master"]
    assert not storage.sync()


@requires_git
def test_turn_off_persistent_cache(normal, repos_path):
    # persistent_cache is enabled
    parent_rev = _factory(repos_path, False).getInstance().youngest_rev()

    create_file(os.path.join(repos_path, "newfile.txt"))
    normal("add", "newfile.txt")
    normal.commit(
        "-m", "test_turn_off_persistent_cache", date=datetime(2014, 1, 29, 13, 13, 25)
    )

    # persistent_cache is disabled
    rev = _factory(repos_path, True).getInstance().youngest_rev()
    assert rev != parent_rev


@requires_git
@control_chars
def test_ls_tree_with_control_chars(normal, repos_path):
    paths = ["normal-path.txt", '\a\b\t\n\v\f\r\x1b"\\.tx\\t']
    for path in paths:
        create_file(os.path.join(repos_path, path))
        normal("add", path)
    normal.commit("-m", "ticket:11180 and ticket:11198")

    storage = _storage(repos_path)
    rev = storage.head()
    entries = storage.ls_tree(rev, "/")
    assert [entry[4] for entry in entries] == [
        '\a\b\t\n\v\f\r\x1b"\\.tx\\t',
        ".gitignore",
        "normal-path.txt",
    ]


@requires_git
@control_chars
def test_get_historian_with_control_chars(normal, repos_path):
    paths = ["normal-path.txt", '\a\b\t\n\v\f\r\x1b"\\.tx\\t']

    for path in paths:
        create_file(os.path.join(repos_path, path))
        normal("add", path)
    normal.commit("-m", "ticket:11180 and ticket:11198")

    def validate(path, quotepath):
        normal("config", "core.quotepath", quotepath)
        storage = _storage(repos_path)
        rev = storage.head()
        with storage.get_historian("HEAD", path) as historian:
            hrev = storage.last_change("HEAD", path, historian)
            assert hrev == rev

    validate(paths[0], "true")
    validate(paths[0], "false")
    validate(paths[1], "true")
    validate(paths[1], "false")


@requires_git
def test_cat_file_with_large_files(normal, repos_path):
    # regression test for #13327
    path = os.path.join(repos_path, ".git")
    DbRepositoryProvider().add_repository("gitrepos", path, "git")
    repos = RepositoryManager().get_repository("gitrepos")

    # 32 MiB of data, significantly more than you would usually get for
    # one call to read(2).
    data = bytes(bytearray(range(256))) * (4 * 1024 * 32)
    create_file(os.path.join(repos_path, "ticket13327.txt"), data, "wb")
    normal("add", "ticket13327.txt")
    normal.commit("-m", "add ticket13327.txt", date=datetime(2020, 11, 3, 23, 41, 00))

    repos.sync()
    node = repos.get_node("ticket13327.txt")
    content = node.get_content().read()

    assert len(content) == 32 * 1024 * 1024
    assert type(content) is bytes
    assert content == data


# -- UnicodeNameTestCase


@pytest.fixture
def unicode_name(repos_path):
    """The repository of ``UnicodeNameTestCase``."""
    git = GitCommands(repos_path)
    # create git repository and master branch
    git("init")
    git("config", "core.quotepath", "true")  # ticket:11198
    git("config", "user.name", "Joé")  # passing utf-8 bytes
    git("config", "user.email", "joe@example.com")
    create_file(os.path.join(repos_path, ".gitignore"))
    git("add", ".gitignore")
    git.commit("-a", "-m", "test", date=datetime(2013, 1, 1, 9, 4, 57))
    return git


@requires_git
def test_unicode_verifyrev(unicode_name, repos_path):
    storage = _storage(repos_path)
    assert storage.verifyrev("master") is not None
    assert storage.verifyrev("tété") is None


@requires_git
def test_unicode_filename(unicode_name, repos_path):
    create_file(os.path.join(repos_path, "tickét.txt"))
    unicode_name("add", "tickét.txt")
    unicode_name.commit("-m", "unicode-filename", date="1359912600 +0100")
    storage = _storage(repos_path)
    filenames = sorted(
        fname for mode, type, sha, size, fname in storage.ls_tree("HEAD")
    )
    assert type(filenames[0]) is str
    assert type(filenames[1]) is str
    assert filenames[0] == ".gitignore"
    assert filenames[1] == "tickét.txt"
    # check commit author, for good measure
    assert (
        storage.read_commit(storage.head())[1]["author"][0]
        == "Joé <joe@example.com> 1359912600 +0100"
    )


@requires_git
def test_unicode_branches(unicode_name, repos_path):
    unicode_name("checkout", "-b", "tickɇt10980", "master")
    storage = _storage(repos_path)
    branches = sorted(storage.get_branches())
    assert type(branches[0][0]) is str
    assert type(branches[1][0]) is str
    assert branches[0][0] == "master"
    assert branches[1][0] == "tickɇt10980"

    contains = sorted(storage.get_branch_contains(branches[1][1], resolve=True))
    assert type(contains[0][0]) is str
    assert type(contains[1][0]) is str
    assert contains[0][0] == "master"
    assert contains[1][0] == "tickɇt10980"


@requires_git
def test_unicode_tags(unicode_name, repos_path):
    unicode_name("tag", "tɐg-t10980", "master")
    unicode_name.commit("-m", "blah", "--allow-empty")
    unicode_name("tag", "v0.42.1", "master")
    storage = _storage(repos_path)

    tags = storage.get_tags()
    assert type(tags[0]) is str
    assert tags == ["tɐg-t10980", "v0.42.1"]

    rev = storage.verifyrev("tɐg-t10980")
    assert rev is not None
    assert storage.get_tags(rev) == ["tɐg-t10980"]

    rev = storage.verifyrev("v0.42.1")
    assert rev is not None
    assert storage.get_tags(rev) == ["v0.42.1"]


@requires_git
def test_ls_tree_with_unicode_chars(unicode_name, repos_path):
    paths = ["normal-path.txt", "ŧïckét.txt"]
    for path in paths:
        create_file(os.path.join(repos_path, path))
        unicode_name("add", path)
    unicode_name.commit("-m", "ticket:11180 and ticket:11198")

    storage = _storage(repos_path)
    rev = storage.head()
    entries = storage.ls_tree(rev, "/")
    assert [entry[4] for entry in entries] == [
        ".gitignore",
        "normal-path.txt",
        "ŧïckét.txt",
    ]


@requires_git
def test_get_historian_with_unicode_chars(unicode_name, repos_path):
    paths = ["normal-path.txt", "ŧïckét.txt"]
    for path in paths:
        create_file(os.path.join(repos_path, path))
        unicode_name("add", path)
    unicode_name.commit("-m", "ticket:11180 and ticket:11198")

    def validate(path, quotepath):
        unicode_name("config", "core.quotepath", quotepath)
        storage = _storage(repos_path)
        rev = storage.head()
        with storage.get_historian("HEAD", path) as historian:
            hrev = storage.last_change("HEAD", path, historian)
            assert hrev == rev

    validate(paths[0], "true")
    validate(paths[0], "false")
    validate(paths[1], "true")
    validate(paths[1], "false")


# -- SizedDictTestCase


def test_setdefault_raises():
    """`setdefault` raises NotImplementedError."""
    with pytest.raises(NotImplementedError):
        SizedDict().setdefault()
