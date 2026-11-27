import pytest

from tracjo.accounts.models import User
from tracjo.core.components import Component, registry
from tracjo.perm.api import PermissionSystem
from tracjo.search.api import ISearchSource, shorten_result


@pytest.fixture
def source():
    """A search source, the only one enabled, with the filters of Trac's
    own sources. A test adds what there is to find to the ``items`` of
    the class: ``(filter, path, title, date, author, text)`` tuples, where
    `path` is the path of the result below the site.
    """

    class SearchSource(Component, ISearchSource):
        # On the class: the instance does not survive a change of the
        # configuration.
        filters = (
            ("ticket", "Tickets"),
            ("wiki", "Wiki"),
            ("milestone", "Milestones"),
            ("changeset", "Changesets"),
        )
        items = []
        calls = []

        def get_search_filters(self, req):
            yield from self.filters

        def get_search_results(self, req, terms, filters):
            self.calls.append((list(terms), list(filters)))
            for filter_, path, title, date, author, text in self.items:
                if filter_ in filters and all(
                    term.lower() in text.lower() for term in terms
                ):
                    yield (
                        req.href(path),
                        title,
                        date,
                        author,
                        shorten_result(text, terms),
                    )

    for cls in registry.implementations(ISearchSource):
        registry.disable_component(cls)
    registry.enable_component(SearchSource)
    return SearchSource


@pytest.fixture
def admin(client):
    """Log the test client in as an administrator."""
    user = User.objects.create(username="admin")
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    client.force_login(user)
    return user
