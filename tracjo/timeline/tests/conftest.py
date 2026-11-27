import pytest

from tracjo.accounts.models import User
from tracjo.core.components import Component, registry
from tracjo.perm.api import PermissionSystem
from tracjo.timeline.api import ITimelineEventProvider


def only_provider(*components):
    """Enable the given event providers and disable all the others, so
    that a test sees the events it defines and nothing else."""
    for cls in registry.implementations(ITimelineEventProvider):
        if cls not in components:
            registry.disable_component(cls)
    for cls in components:
        registry.enable_component(cls)


@pytest.fixture
def provider():
    """An event provider with a ``test`` filter, the only one enabled. A
    test sets the ``events`` of the class; the data of an event renders
    it: either an object with a ``render(context, field, event)`` method
    or a dict of the fields.
    """

    class TimelineEventProvider(Component, ITimelineEventProvider):
        # On the class: the instance does not survive a change of the
        # configuration.
        events = ()
        filters = (("test", "Test"),)
        calls = []

        def get_timeline_filters(self, req):
            yield from self.filters

        def get_timeline_events(self, req, start, stop, filters):
            self.calls.append((start, stop, list(filters)))
            return iter(self.events or ())

        def render_timeline_event(self, context, field, event):
            data = event[3]
            if isinstance(data, dict):
                return data.get(field)
            return data.render(context, field, event)

    only_provider(TimelineEventProvider)
    return TimelineEventProvider


@pytest.fixture
def admin(client):
    """Log the test client in as an administrator."""
    user = User.objects.create(username="admin")
    PermissionSystem().grant_permission("admin", "TRAC_ADMIN")
    client.force_login(user)
    return user
