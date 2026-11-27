"""The scenario of ``trac/mimeview/tests/functional.py``, played with the
browser of `tracjo.web.testing` (Django's test client, real CSRF checks).

``prefs_pygments.html`` writes the ``value`` attribute of the selected
style before ``selected``, where Trac's template sorts the attributes
(``selected="selected" value="emacs"``): the scenario is a
`known_difference` for this, and makes all its other checks.
"""

import pytest

from tracjo.accounts.models import User
from tracjo.perm.api import PermissionSystem
from tracjo.web.testing import Browser, KnownDifference, known_difference

pytestmark = pytest.mark.django_db

ATTRIBUTE_ORDER = (
    "prefs_pygments.html writes the attributes of the selected style as "
    '<option value="emacs" selected="selected">, Trac\'s template sorts them: '
    '<option selected="selected" value="emacs">'
)

#: What Trac's scenario looks for, and what Tracjo's page has in its place.
KNOWN_DIFFERENCES = {
    '<option selected="selected" value="emacs">': (
        '<option value="emacs" selected="selected">',
        ATTRIBUTE_ORDER,
    ),
    '<option selected="selected" value="': (
        '<option value="[^"]*" selected="selected"',
        ATTRIBUTE_ORDER,
    ),
}


@pytest.fixture
def tc(request):
    """The browser, logged in as ``admin``, who has ``TRAC_ADMIN``."""
    browser = Browser(known_differences=KNOWN_DIFFERENCES)
    marker = request.node.get_closest_marker("xfail")
    browser.allow_differences = bool(
        marker and marker.kwargs.get("raises") is KnownDifference
    )
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    browser.client.force_login(User.objects.create(username="admin"))
    return browser


def go_to_preferences(tc, panel_label=None):
    """Surf to the preferences page, and to the panel `panel_label`."""
    tc.go("/prefs")
    if panel_label is not None:
        tc.follow(rf"\b{panel_label}\b")


@known_difference(ATTRIBUTE_ORDER)
def test_syntax_highlighting_preferences(tc):
    """Set preferences for syntax highlighting."""
    pytest.importorskip("pygments")
    go_to_preferences(tc, "Syntax Highlighting")
    tc.find('<option value="">Default: Trac</option>')
    tc.notfind('<option selected="selected" value="')
    tc.submit(formname="userprefs", style="emacs")
    tc.find('<option selected="selected" value="emacs">')
    tc.check_differences()
