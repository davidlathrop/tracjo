"""Dates on other modules' pages link to the timeline, as in Trac."""

import pytest

from tracjo.perm.api import PermissionSystem
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db


def test_page_dates_link_to_the_timeline(client):
    page = WikiPage.fetch("SomePage")
    page.text = "Some text"
    page.save_changes("joe", "First version")
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    # As in Trac, whatever the permissions of the user
    html = client.get("/wiki/SomePage").content.decode()
    assert 'class="timeline" href="/timeline?from=' in html
    assert "See timeline at " in html
