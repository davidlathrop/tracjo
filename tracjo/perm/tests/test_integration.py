import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from tracjo.core.resource import Resource
from tracjo.core.signals import environment_created
from tracjo.perm.api import PermissionSystem
from tracjo.perm.apps import DEFAULT_PERMISSIONS
from tracjo.perm.backends import authname_of, resource_of
from tracjo.perm.models import PermissionRule

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.perm.tests.urls")]


@pytest.fixture
def system(requestor):
    system = PermissionSystem()
    system.grant_permission("anonymous", "TEST_CREATE")
    system.grant_permission("authenticated", "TEST_MODIFY")
    system.grant_permission("joe", "TEST_DELETE")
    return system


@pytest.fixture
def joe():
    return get_user_model().objects.create_user("joe", password="secret")


# -- authentication backend


def test_authname_of(joe):
    assert authname_of(joe) == "joe"
    assert authname_of(AnonymousUser()) == "anonymous"
    assert authname_of(None) == "anonymous"
    joe.is_active = False
    assert authname_of(joe) == "anonymous"


def test_resource_of():
    class Page:
        resource = Resource("wiki", "WikiStart")

    assert resource_of(None) is None
    assert resource_of(Resource("wiki")) == Resource("wiki")
    assert resource_of(Page()) == Resource("wiki", "WikiStart")
    assert resource_of(object()) is None


def test_user_has_perm(system, joe):
    assert joe.has_perm("TEST_CREATE")
    assert joe.has_perm("TEST_MODIFY")
    assert joe.has_perm("TEST_DELETE")
    assert not joe.has_perm("TEST_ADMIN")
    assert joe.has_perm("TEST_DELETE", Resource("wiki", "WikiStart"))
    assert joe.has_perms(["TEST_CREATE", "TEST_DELETE"])
    # an object that designates no resource
    assert not joe.has_perm("TEST_DELETE", object())
    # Django's own permissions are not Trac's business
    assert not joe.has_perm("accounts.change_user")


def test_anonymous_user_has_perm(system):
    anonymous = AnonymousUser()
    assert anonymous.has_perm("TEST_CREATE")
    assert not anonymous.has_perm("TEST_MODIFY")


def test_inactive_user_is_anonymous(system, joe):
    joe.is_active = False
    joe.save()
    assert not joe.has_perm("TEST_MODIFY")


def test_superuser_has_every_perm(system):
    root = get_user_model().objects.create_superuser("root", password="secret")
    assert root.has_perm("TRAC_ADMIN")
    assert root.has_perm("TEST_ADMIN", Resource("wiki", "WikiStart"))


def test_get_all_permissions(system, joe):
    assert joe.get_all_permissions() == {"TEST_CREATE", "TEST_MODIFY", "TEST_DELETE"}
    assert joe.get_all_permissions(Resource("wiki", "WikiStart")) == {
        "TEST_CREATE",
        "TEST_MODIFY",
        "TEST_DELETE",
    }
    assert joe.get_all_permissions(object()) == set()


# -- middleware and view helpers


def test_request_has_authname_and_perm(system, joe, client):
    assert client.get("/whoami").content == b"anonymous:True"
    client.force_login(joe)
    assert client.get("/whoami").content == b"joe:True"


def test_permission_required(system, joe, client):
    assert client.get("/protected").status_code == 403
    assert client.get("/protected-realm").status_code == 403
    assert client.get("/protected-view").status_code == 403
    client.force_login(joe)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected-realm").status_code == 200
    assert client.get("/protected-view").status_code == 200


def test_permission_required_mixin_denies(system, client):
    other = get_user_model().objects.create_user("other")
    client.force_login(other)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected-view").status_code == 403


# -- default data


def test_default_permissions_are_inserted_once():
    environment_created.send(sender=None, default_data=True)
    assert PermissionSystem().get_all_permissions() == sorted(DEFAULT_PERMISSIONS)
    PermissionRule.objects.filter(username="anonymous").delete()
    environment_created.send(sender=None, default_data=True)
    assert {user for user, action in PermissionSystem().get_all_permissions()} == {
        "authenticated"
    }


def test_no_default_permissions_without_default_data():
    environment_created.send(sender=None, default_data=False)
    assert PermissionSystem().get_all_permissions() == []
