import pytest

from tracjo.core.components import Component, registry
from tracjo.core.resource import IResourceManager, ResourceSystem


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """Every test keeps its attachments in a directory of its own."""
    settings.MEDIA_ROOT = tmp_path / "files"
    return settings.MEDIA_ROOT


def _take_over(realm, stub):
    """Disable the other resource managers of `realm`, so that `stub` is
    the one in charge of it."""
    for manager in ResourceSystem().resource_managers:
        if type(manager) is not stub and realm in (manager.get_resource_realms() or ()):
            registry.disable_component(type(manager))
    registry.enable_component(stub)


@pytest.fixture
def parent_realm():
    """The ``ResourceManagerStub`` of Trac's tests: a realm of which
    ``parent_id`` is the one existing resource. Trac's stub describes its
    resources as `None`; this one leaves it to the default, which is
    ``parent_realm:parent_id``."""

    class ResourceManagerStub(Component, IResourceManager):
        """Fake implementation of IResourceManager."""

        def get_resource_realms(self):
            yield "parent_realm"

        def get_resource_url(self, resource, href, **kwargs):
            return href(resource.realm, resource.id, version=resource.version)

        def resource_exists(self, resource):
            return resource.id == "parent_id"

    registry.enable_component(ResourceManagerStub)
    return ResourceManagerStub


@pytest.fixture
def ticket_realm():
    """A stand-in for the ticket system, which Trac's tests use as a
    second kind of parent: the tickets whose numbers are in the set that
    the fixture returns exist (42 and 43 to begin with)."""
    tickets = {42, 43}

    class TicketRealmStub(Component, IResourceManager):
        def get_resource_realms(self):
            yield "ticket"

        def get_resource_description(
            self, resource, format="default", context=None, **kwargs
        ):
            if format == "compact":
                return f"#{resource.id}"
            return f"Ticket #{resource.id}"

        def resource_exists(self, resource):
            try:
                return int(resource.id) in tickets
            except TypeError, ValueError:
                return False

    _take_over("ticket", TicketRealmStub)
    return tickets
