"""Tests of the helpers of the version control pages (ported from
``trac/versioncontrol/web_ui/tests/util.py``)."""

from tracjo.versioncontrol.api import EmptyChangeset, NoSuchChangeset
from tracjo.versioncontrol.web_ui import util

from ..helpers import Mock

# -- UtilTestCase


def test_get_changes_raises_nosuchchangeset():
    def get_changeset(rev):
        raise NoSuchChangeset(rev)

    repos = Mock(get_changeset=lambda rev: get_changeset(rev))

    rev = 1
    changes = util.get_changes(repos, (rev,))

    assert len(changes) == 1
    assert isinstance(changes[rev], EmptyChangeset)
    assert changes[rev].rev == rev
    assert changes[rev].repos == repos
