"""The scenarios of ``trac/search/tests/functional.py``, driven through the
Django test client."""

import re

import pytest

from tracjo.perm.api import PermissionSystem

pytestmark = pytest.mark.django_db

FILTERS = ["milestone", "changeset", "ticket", "wiki"]


def checked_filters(response):
    """Return the filters whose checkbox is checked on the search page."""
    assert response.status_code == 200
    html = response.content.decode()
    return [
        name
        for name in FILTERS
        if re.search(rf'id="{name}"[^>]*\s+checked="checked"', html)
    ]


def submit(client, checked):
    """Submit the search form of the page with the given filters checked."""
    params = {"q": "anything...", "noquickjump": "1"}
    params.update((name, "on") for name, on in zip(FILTERS, checked, strict=True) if on)
    return client.get("/search", params)


def test_search_filter_selection(client, source):
    """Check persistence of search filters in session (#11292)."""
    PermissionSystem().grant_permission("anonymous", "SEARCH_VIEW")

    # First sequence:
    seq_a = [True, False, True, False]
    expected_a = [name for name, on in zip(FILTERS, seq_a, strict=True) if on]
    # In the result page, the filters checkboxes reflect what's been selected
    assert checked_filters(submit(client, seq_a)) == expected_a
    # Now, this selection also persists after resetting the search page
    assert checked_filters(client.get("/search")) == expected_a

    # Second sequence:
    seq_b = [False, True, False, True]
    expected_b = [name for name, on in zip(FILTERS, seq_b, strict=True) if on]
    assert checked_filters(submit(client, seq_b)) == expected_b
    assert checked_filters(client.get("/search")) == expected_b
