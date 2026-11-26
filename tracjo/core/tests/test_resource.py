import doctest

import pytest
from django.http import Http404

from tracjo.core import href, resource
from tracjo.core.components import Component, registry
from tracjo.core.href import Href
from tracjo.core.resource import (
    IResourceManager,
    Resource,
    ResourceNotFound,
    ResourceSystem,
    get_resource_description,
    get_resource_name,
    get_resource_shortname,
    get_resource_summary,
    get_resource_url,
    render_resource_link,
    resource_exists,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("module", [href, resource])
def test_doctests(module):
    failures, tests = doctest.testmod(module)
    assert tests > 0
    assert failures == 0


def test_equals():
    # Plain equalities
    assert Resource() == Resource()
    assert Resource(None) == Resource()
    assert Resource("wiki") == Resource("wiki")
    assert Resource("wiki", "WikiStart") == Resource("wiki", "WikiStart")
    assert Resource("wiki", "WikiStart", 42) == Resource("wiki", "WikiStart", 42)
    # Inequalities
    assert Resource("wiki", "WikiStart", 42) != Resource("wiki", "WikiStart", 43)
    assert Resource("wiki", "WikiStart", 0) != Resource("wiki", "WikiStart", None)
    # Resource hierarchy
    r1 = Resource("attachment", "file.txt")
    r1.parent = Resource("wiki", "WikiStart")
    r2 = Resource("attachment", "file.txt")
    r2.parent = Resource("wiki", "WikiStart")
    assert r1 == r2
    r2.parent = r2.parent(version=42)
    assert r1 != r2
    assert Resource("wiki") != None  # noqa: E711


def test_hash_includes_the_hierarchy():
    parent1 = Resource("wiki", "WikiStart")
    parent2 = Resource("wiki", "SandBox")
    assert hash(parent1.child("attachment", "f")) == hash(
        Resource("wiki", "WikiStart").child("attachment", "f")
    )
    assert hash(parent1.child("attachment", "f")) != hash(
        parent2.child("attachment", "f")
    )


def test_resource_not_found_is_a_404():
    assert issubclass(ResourceNotFound, Http404)
    assert str(ResourceNotFound("No such page")) == "No such page"


@pytest.fixture
def manager():
    class ThingManager(Component, IResourceManager):
        def get_resource_realms(self):
            yield "thing"

        def get_resource_url(self, resource, href, **kwargs):
            return href("things", resource.id, **kwargs)

        def get_resource_description(
            self, resource, format="default", context=None, **kwargs
        ):
            if format == "compact":
                return f"!{resource.id}"
            if format == "summary":
                return f"Thing {resource.id}: a thing"
            return f"Thing {resource.id}"

        def resource_exists(self, resource):
            return resource.id == "known"

    registry.enable_component(ThingManager)
    return ThingManager()


def test_resource_manager(manager):
    system = ResourceSystem()
    assert system.get_resource_manager("thing") is manager
    assert system.get_resource_manager("other") is None
    assert "thing" in system.get_known_realms()

    thing = Resource("thing", "known")
    assert get_resource_url(thing, Href("/base"), q=1) == "/base/things/known?q=1"
    assert get_resource_name(thing) == "Thing known"
    assert get_resource_shortname(thing) == "!known"
    assert get_resource_summary(thing) == "Thing known: a thing"
    assert get_resource_description(thing, "compact") == "!known"
    assert resource_exists(thing) is True
    assert resource_exists(Resource("thing", "unknown")) is False


def test_default_url_is_rooted_at_the_site():
    assert get_resource_url(Resource("generic", "Main")) == "/generic/Main"


def test_render_resource_link(manager):
    class Context:
        href = Href("/base")

    link = render_resource_link(Context, Resource("thing", "known"))
    assert link == '<a class="thing" href="/base/things/known">Thing known</a>'
    link = render_resource_link(Context, Resource("thing", "<gone>"), "compact")
    assert link == (
        '<a class="thing missing" href="/base/things/%3Cgone%3E" '
        'rel="nofollow">!&lt;gone&gt;</a>'
    )
