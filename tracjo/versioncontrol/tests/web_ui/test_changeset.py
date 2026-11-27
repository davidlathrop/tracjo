"""Tests of the changeset module (ported from
``trac/versioncontrol/web_ui/tests/changeset.py``)."""

import pytest

from tracjo.core.exceptions import TracError
from tracjo.versioncontrol.web_ui.changeset import ChangesetModule
from tracjo.web.testing import MockPerm, MockRequest

pytestmark = pytest.mark.django_db


# -- ChangesetModuleTestCase


def test_default_repository_not_configured():
    """Test for regression of https://trac.edgewall.org/ticket/11599."""
    req = MockRequest(args={"new_path": "/"})
    req.perm = MockPerm()
    with pytest.raises(TracError):
        ChangesetModule().process_request(req)
