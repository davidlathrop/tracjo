"""The scenario of ``trac/mimeview/tests/functional.py``, played with the
browser of `tracjo.web.testing` (Django's test client, real CSRF checks).
"""

import pytest

from tracjo.accounts.models import User
from tracjo.perm.api import PermissionSystem
from tracjo.web.testing import Browser

pytestmark = pytest.mark.django_db


@pytest.fixture
def tc():
    browser = Browser()
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    browser.client.force_login(User.objects.create(username="admin"))
    return browser


def go_to_preferences(tc, panel_label=None):
    """Surf to the preferences page, and to the panel `panel_label`."""
    tc.go("/prefs")
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


def test_syntax_highlighting_preferences(tc):
    """Set preferences for syntax highlighting."""
    pytest.importorskip("pygments")
    go_to_preferences(tc, "Syntax Highlighting")
    tc.find('<option value="">Default: Trac</option>')
    tc.notfind('<option selected="selected" value="')
    tc.submit(formname="userprefs", style="emacs")
    tc.find('<option selected="selected" value="emacs">')
