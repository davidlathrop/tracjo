import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied

from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.exceptions import TracError
from tracjo.core.resource import Resource
from tracjo.perm.api import (
    DefaultPermissionPolicy,
    DefaultPermissionStore,
    IPermissionPolicy,
    PermissionCache,
    PermissionDenied,
    PermissionExistsError,
    PermissionSystem,
)
from tracjo.perm.models import PermissionRule

pytestmark = pytest.mark.django_db


def insert(*rules):
    for username, action in rules:
        PermissionRule.objects.create(username=username, action=action)


# -- DefaultPermissionStore


@pytest.fixture
def store():
    return DefaultPermissionStore()


def test_simple_actions(store):
    insert(("john", "WIKI_MODIFY"), ("john", "REPORT_ADMIN"), ("kate", "TICKET_CREATE"))
    assert store.get_user_permissions("john") == ["REPORT_ADMIN", "WIKI_MODIFY"]
    assert store.get_user_permissions("kate") == ["TICKET_CREATE"]


def test_simple_group(store):
    insert(("dev", "WIKI_MODIFY"), ("dev", "REPORT_ADMIN"), ("john", "dev"))
    assert store.get_user_permissions("john") == ["REPORT_ADMIN", "WIKI_MODIFY"]


def test_nested_groups(store):
    insert(
        ("dev", "WIKI_MODIFY"),
        ("dev", "REPORT_ADMIN"),
        ("admin", "dev"),
        ("john", "admin"),
    )
    assert store.get_user_permissions("john") == ["REPORT_ADMIN", "WIKI_MODIFY"]


def test_mixed_case_group(store):
    insert(
        ("Dev", "WIKI_MODIFY"),
        ("Dev", "REPORT_ADMIN"),
        ("Admin", "Dev"),
        ("john", "Admin"),
    )
    assert store.get_user_permissions("john") == ["REPORT_ADMIN", "WIKI_MODIFY"]


def test_builtin_groups(store):
    insert(
        ("authenticated", "WIKI_MODIFY"),
        ("authenticated", "REPORT_ADMIN"),
        ("anonymous", "TICKET_CREATE"),
    )
    assert store.get_user_permissions("john") == [
        "REPORT_ADMIN",
        "TICKET_CREATE",
        "WIKI_MODIFY",
    ]
    assert store.get_user_permissions("anonymous") == ["TICKET_CREATE"]


def test_store_get_all_permissions(store):
    rules = [("dev", "WIKI_MODIFY"), ("dev", "REPORT_ADMIN"), ("john", "dev")]
    insert(*rules)
    assert sorted(store.get_all_permissions()) == sorted(rules)


def test_store_get_permission_groups(store):
    insert(
        ("user1", "group1"),
        ("group1", "group2"),
        ("group2", "group3"),
        ("user2", "group4"),
        ("user1", "group5"),
        ("group6", "group7"),
        ("user3", "group8"),  # test recursion
        ("group8", "group9"),
        ("group9", "group8"),
    )
    assert store.get_permission_groups("user1") == [
        "group1",
        "group2",
        "group3",
        "group5",
    ]
    assert store.get_permission_groups("user2") == ["group4"]
    assert store.get_permission_groups("user3") == ["group8", "group9"]


def test_store_get_users_with_permissions(store):
    user_model = get_user_model()
    for name in ("john", "kate", "lee"):
        user_model.objects.create(username=name)
    user_model.objects.create(username="gone", is_active=False)
    insert(
        ("dev", "WIKI_MODIFY"),
        ("john", "dev"),
        ("kate", "TICKET_CREATE"),
        ("gone", "WIKI_MODIFY"),
        ("authenticated", "WIKI_VIEW"),
    )
    assert store.get_users_with_permissions(["WIKI_MODIFY"]) == ["john"]
    assert store.get_users_with_permissions(["WIKI_MODIFY", "TICKET_CREATE"]) == [
        "john",
        "kate",
    ]
    assert store.get_users_with_permissions(["WIKI_VIEW"]) == ["john", "kate", "lee"]


def test_rules_changed_through_the_model_are_seen(store):
    rule = PermissionRule.objects.create(username="john", action="WIKI_VIEW")
    assert store.get_user_permissions("john") == ["WIKI_VIEW"]
    rule.action = "WIKI_ADMIN"
    rule.save()
    assert store.get_user_permissions("john") == ["WIKI_ADMIN"]
    PermissionRule.objects.all().delete()
    assert store.get_user_permissions("john") == []


# -- PermissionErrorTestCase (Trac's PermissionError is PermissionDenied;
#    there is no `env` attribute)


def test_default_message():
    permission_error = PermissionDenied()
    assert permission_error.action is None
    assert permission_error.resource is None
    assert str(permission_error) == (
        "Insufficient privileges to perform this operation."
    )
    assert permission_error.title == "Forbidden"
    assert permission_error.message == str(permission_error)


def test_message_specified():
    message = "The message."
    permission_error = PermissionDenied(msg=message)
    assert str(permission_error) == message


def test_message_from_action():
    action = "WIKI_VIEW"
    permission_error = PermissionDenied(action)
    assert permission_error.action == action
    assert permission_error.resource is None
    assert str(permission_error) == (
        "WIKI_VIEW privileges are required to perform this operation. "
        "You don't have the required permissions."
    )


def test_message_from_action_and_resource():
    action = "WIKI_VIEW"
    resource = Resource("wiki", "WikiStart")
    permission_error = PermissionDenied(action, resource)
    assert permission_error.action == action
    assert permission_error.resource == resource
    assert str(permission_error) == (
        "WIKI_VIEW privileges are required to perform this operation on "
        "WikiStart. You don't have the required permissions."
    )


def test_message_from_action_and_resource_without_id():
    action = "TIMELINE_VIEW"
    resource = Resource("timeline")
    permission_error = PermissionDenied(action, resource)
    assert permission_error.action == action
    assert permission_error.resource == resource
    assert str(permission_error) == (
        "TIMELINE_VIEW privileges are required to perform this operation. "
        "You don't have the required permissions."
    )


# -- PermissionSystem


@pytest.fixture
def perm(requestor):
    return PermissionSystem()


def test_get_actions(perm):
    tpr_perms = ["TEST_ADMIN", "TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"]
    assert perm.get_actions() == [*tpr_perms, "TRAC_ADMIN"]
    assert perm.get_actions(skip=perm) == tpr_perms


def test_actions_is_lazy(perm):
    assert perm.actions == perm.get_actions()
    assert perm.actions is perm.actions


def test_get_actions_dict(perm):
    tests = {
        "TEST_ADMIN": ["TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"],
        "TEST_CREATE": [],
        "TEST_DELETE": [],
        "TEST_MODIFY": [],
    }
    assert perm.get_actions_dict() == {
        **tests,
        "TRAC_ADMIN": ["TEST_ADMIN", "TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"],
    }
    assert perm.get_actions_dict(skip=perm) == tests


def test_all_permissions(perm):
    assert perm.get_user_permissions() == {
        "TRAC_ADMIN": True,
        "TEST_CREATE": True,
        "TEST_DELETE": True,
        "TEST_MODIFY": True,
        "TEST_ADMIN": True,
    }


def test_simple_permissions(perm):
    perm.grant_permission("bob", "TEST_CREATE")
    perm.grant_permission("jane", "TEST_DELETE")
    perm.grant_permission("jane", "TEST_MODIFY")
    assert perm.get_user_permissions("bob") == {"TEST_CREATE": True}
    assert perm.get_user_permissions("jane") == {
        "TEST_DELETE": True,
        "TEST_MODIFY": True,
    }


def test_meta_permissions(perm):
    perm.grant_permission("bob", "TEST_CREATE")
    perm.grant_permission("jane", "TEST_ADMIN")
    assert perm.get_user_permissions("bob") == {"TEST_CREATE": True}
    assert perm.get_user_permissions("jane") == {
        "TEST_CREATE": True,
        "TEST_DELETE": True,
        "TEST_MODIFY": True,
        "TEST_ADMIN": True,
    }
    assert perm.get_user_permissions("jane", expand_meta=False) == {"TEST_ADMIN": True}


def test_undefined_permissions(perm, requestor):
    """Only defined actions are returned in the dictionary."""
    perm.grant_permission("bob", "TEST_CREATE")
    perm.grant_permission("jane", "TEST_DELETE")
    perm.grant_permission("jane", "TEST_MODIFY")

    registry.disable_component(requestor)

    perm = PermissionSystem()
    assert perm.get_user_permissions("bob") == {}
    assert perm.get_user_permissions("jane") == {}
    assert perm.get_user_permissions("jane", undefined=True) == {
        "TEST_DELETE": True,
        "TEST_MODIFY": True,
    }


def test_grant_unknown_action(perm):
    with pytest.raises(TracError, match="TEST_UNKNOWN is not a valid action"):
        perm.grant_permission("user1", "TEST_UNKNOWN")


def test_grant_permission_differs_from_action_by_casing(perm):
    with pytest.raises(TracError, match="by casing only"):
        perm.grant_permission("user1", "Test_Create")


def test_grant_permission_already_granted(perm):
    perm.grant_permission("user1", "TEST_CREATE")
    with pytest.raises(PermissionExistsError, match="already has permission"):
        perm.grant_permission("user1", "TEST_CREATE")
    # the failed insert must not have broken the enclosing transaction
    assert perm.get_user_permissions("user1") == {"TEST_CREATE": True}


def test_grant_permission_already_in_group(perm):
    perm.grant_permission("user1", "group1")
    with pytest.raises(PermissionExistsError, match="already in the group group1"):
        perm.grant_permission("user1", "group1")


def test_revoke_permission(perm):
    perm.grant_permission("bob", "TEST_CREATE")
    perm.revoke_permission("bob", "TEST_CREATE")
    assert perm.get_user_permissions("bob") == {}
    assert perm.get_all_permissions() == []


def test_get_all_permissions(perm):
    perm.grant_permission("bob", "TEST_CREATE")
    perm.grant_permission("jane", "TEST_ADMIN")
    assert perm.get_all_permissions() == [
        ("bob", "TEST_CREATE"),
        ("jane", "TEST_ADMIN"),
    ]


def test_get_groups_dict(perm):
    for rule in [
        ("user2", "group1"),
        ("user1", "group1"),
        ("user3", "group1"),
        ("user3", "group2"),
    ]:
        perm.grant_permission(*rule)
    assert perm.get_groups_dict() == {
        "group1": ["user1", "user2", "user3"],
        "group2": ["user3"],
    }


def test_get_users_dict(perm):
    for rule in [
        ("user2", "TEST_CREATE"),
        ("user1", "TEST_DELETE"),
        ("user1", "TEST_ADMIN"),
        ("user1", "TEST_CREATE"),
    ]:
        perm.grant_permission(*rule)
    assert perm.get_users_dict() == {
        "user1": ["TEST_ADMIN", "TEST_CREATE", "TEST_DELETE"],
        "user2": ["TEST_CREATE"],
    }


def test_get_permission_groups(perm):
    for rule in [
        ("user1", "group1"),
        ("group1", "group2"),
        ("group2", "group3"),
        ("user2", "group4"),
        ("user1", "group5"),
        ("group6", "group7"),
        ("user3", "group8"),  # test recursion
        ("group8", "group9"),
        ("group9", "group8"),
        ("user3", "group11"),
        ("group11", "group10"),  # test recursion
        ("group10", "group11"),
        ("group10", "group10"),
    ]:
        perm.grant_permission(*rule)
    builtin = ["anonymous", "authenticated"]
    assert perm.get_permission_groups("user1") == [
        *builtin,
        "group1",
        "group2",
        "group3",
        "group5",
    ]
    assert perm.get_permission_groups("user2") == [*builtin, "group4"]
    assert perm.get_permission_groups("user3") == [
        *builtin,
        "group10",
        "group11",
        "group8",
        "group9",
    ]
    assert perm.get_permission_groups("anonymous") == ["anonymous"]


def test_expand_actions_iter_7467(perm):
    perms = ["TEST_ADMIN", "TEST_CREATE", "TEST_DELETE", "TEST_MODIFY", "TRAC_ADMIN"]
    assert perm.expand_actions(["TRAC_ADMIN"]) == perms
    assert perm.expand_actions(iter(["TRAC_ADMIN"])) == perms


def test_get_users_with_permission(perm):
    user_model = get_user_model()
    for name in ("user1", "user2", "user3", "user4"):
        user_model.objects.create(username=name)
    perm.grant_permission("user1", "TEST_MODIFY")
    perm.grant_permission("user2", "TEST_ADMIN")
    perm.grant_permission("user3", "TRAC_ADMIN")
    assert perm.get_users_with_permission("TEST_MODIFY") == ["user1", "user2", "user3"]
    assert perm.get_users_with_permission("TEST_ADMIN") == ["user2", "user3"]
    # granting a permission is visible at once, despite the short-lived cache
    perm.grant_permission("user4", "TEST_ADMIN")
    assert perm.get_users_with_permission("TEST_ADMIN") == ["user2", "user3", "user4"]


def test_superusers_hold_trac_admin(perm):
    user_model = get_user_model()
    root = user_model.objects.create(username="root", is_superuser=True)
    user_model.objects.create(username="joe")
    assert perm.get_user_permissions("root") == perm.get_user_permissions()
    assert perm.get_user_permissions("joe") == {}
    assert perm.check_permission("TEST_DELETE", "root")
    assert perm.get_users_with_permission("TEST_DELETE") == ["root"]

    root.is_superuser = False
    root.save()
    assert perm.get_user_permissions("root") == {}
    assert not perm.check_permission("TEST_DELETE", "root")

    root.is_superuser = True
    root.is_active = False
    root.save()
    assert perm.get_user_permissions("root") == {}


# -- PermissionCache


@pytest.fixture
def system(requestor):
    system = PermissionSystem()
    system.grant_permission("testuser", "TEST_MODIFY")
    system.grant_permission("testuser", "TEST_ADMIN")
    return system


@pytest.fixture
def cache(system):
    return PermissionCache("testuser")


def test_contains(cache):
    assert "TEST_MODIFY" in cache
    assert "TEST_ADMIN" in cache
    assert "TRAC_ADMIN" not in cache


def test_has_permission(cache):
    assert cache.has_permission("TEST_MODIFY")
    assert cache.has_permission("TEST_ADMIN")
    assert not cache.has_permission("TRAC_ADMIN")


def test_require(cache):
    cache.require("TEST_MODIFY")
    cache.assert_permission("TEST_ADMIN")
    with pytest.raises(PermissionDenied) as excinfo:
        cache.require("TRAC_ADMIN")
    assert excinfo.value.action == "TRAC_ADMIN"
    assert str(excinfo.value) == (
        "TRAC_ADMIN privileges are required to perform this operation. "
        "You don't have the required permissions."
    )
    # Django turns it into a 403 response
    assert isinstance(excinfo.value, DjangoPermissionDenied)


def test_require_on_resource(cache):
    # a realm without resource manager, described as "realm:id"
    with pytest.raises(PermissionDenied) as excinfo:
        cache("generic", "Main").require("TRAC_ADMIN")
    assert excinfo.value.resource == Resource("generic", "Main")
    assert "this operation on generic:Main." in str(excinfo.value)


def test_require_with_message(cache):
    with pytest.raises(PermissionDenied, match=r"^Not for you$"):
        cache.require("TRAC_ADMIN", message="Not for you")
    assert str(PermissionDenied()) == (
        "Insufficient privileges to perform this operation."
    )


def test_assert_permission(cache):
    cache.assert_permission("TEST_MODIFY")
    cache.assert_permission("TEST_ADMIN")
    with pytest.raises(PermissionDenied):
        cache.assert_permission("TRAC_ADMIN")


def test_cache_keeps_decisions_for_the_request(cache, system):
    cache.require("TEST_MODIFY")
    cache.require("TEST_ADMIN")
    system.revoke_permission("testuser", "TEST_ADMIN")
    # Using cached GRANT here
    cache.require("TEST_ADMIN")
    # a new cache (the next request) sees the change
    assert "TEST_ADMIN" not in PermissionCache("testuser")


def test_cache_shared(system):
    perm1 = PermissionCache("testcache")("ticket", 1)
    perm2 = perm1("ticket", 1)  # share internal cache
    system.grant_permission("testcache", "TEST_ADMIN")
    perm1.require("TEST_ADMIN")
    system.revoke_permission("testcache", "TEST_ADMIN")
    # Using cached GRANT here (from shared cache)
    perm2.require("TEST_ADMIN")


def test_has_permission_on_resource_none(cache):
    """'PERM' in perm(None) caches the same value as 'PERM' in perm."""
    assert "TEST_ADMIN" in cache
    assert len(cache._cache) == 1
    assert "TEST_ADMIN" in cache(None)
    assert len(cache._cache) == 1


def test_anonymous_is_the_default_user(system):
    system.grant_permission("anonymous", "TEST_CREATE")
    cache = PermissionCache()
    assert cache.username == "anonymous"
    assert "TEST_CREATE" in cache
    assert "TEST_MODIFY" not in cache
    assert "TEST_CREATE" in PermissionCache("somebody")


# -- policies


@pytest.fixture
def policy(requestor):
    class TestPermissionPolicy(Component, IPermissionPolicy):
        def __init__(self):
            self.allowed = {}
            self.results = {}

        def grant(self, username, permissions):
            self.allowed.setdefault(username, set()).update(permissions)

        def check_permission(self, action, username, resource, perm):
            result = action in self.allowed.get(username, set()) or None
            self.results[(username, action)] = result
            return result

    registry.enable_component(TestPermissionPolicy)
    config.set("trac", "permission_policies", "TestPermissionPolicy")
    return TestPermissionPolicy()


def test_policy_no_permissions(policy):
    perm = PermissionCache("testuser")
    with pytest.raises(PermissionDenied):
        perm.require("TEST_MODIFY")
    with pytest.raises(PermissionDenied):
        perm.require("TEST_ADMIN")
    assert policy.results == {
        ("testuser", "TEST_MODIFY"): None,
        ("testuser", "TEST_ADMIN"): None,
    }


def test_policy_grant(policy):
    perm = PermissionCache("testuser")
    policy.grant("testuser", ["TEST_MODIFY", "TEST_ADMIN"])
    assert "TEST_MODIFY" in perm
    assert "TEST_ADMIN" in perm
    assert policy.results == {
        ("testuser", "TEST_MODIFY"): True,
        ("testuser", "TEST_ADMIN"): True,
    }


def test_policy_chaining(policy):
    config.set(
        "trac", "permission_policies", "TestPermissionPolicy,DefaultPermissionPolicy"
    )
    policy.grant("testuser", ["TEST_MODIFY"])
    system = PermissionSystem()
    system.grant_permission("testuser", "TEST_ADMIN")

    assert system.policies == [policy, DefaultPermissionPolicy()]
    perm = PermissionCache("testuser")
    assert "TEST_MODIFY" in perm
    assert "TEST_ADMIN" in perm
    assert policy.results == {
        ("testuser", "TEST_MODIFY"): True,
        ("testuser", "TEST_ADMIN"): None,
    }


def test_policy_receives_resource_and_perm(requestor):
    seen = []

    class ResourcePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            seen.append((action, username, resource, perm))
            return not (resource and resource.id == "secret")

    registry.enable_component(ResourcePolicy)
    config.set("trac", "permission_policies", "ResourcePolicy")

    perm = PermissionCache("joe")
    assert "TEST_MODIFY" in perm
    assert "TEST_MODIFY" in perm("wiki", "public")
    assert "TEST_MODIFY" not in perm("wiki", "secret")
    assert seen[0][:3] == ("TEST_MODIFY", "joe", None)
    assert seen[1][2] == Resource("wiki", "public")
    assert seen[1][3]._resource == Resource("wiki", "public")
    # a resource without realm is a global check
    assert PermissionSystem().check_permission("TEST_MODIFY", "joe", Resource(None))
    assert seen[-1][2] is None


def test_recursive_policies_do_not_loop(requestor):
    calls = []

    class RecursivePolicy(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            calls.append(action)
            if action == "TEST_MODIFY":
                # depends on the action itself: must not recurse forever
                return "TEST_MODIFY" in perm or "TEST_CREATE" in perm
            return action == "TEST_CREATE"

    registry.enable_component(RecursivePolicy)
    config.set("trac", "permission_policies", "RecursivePolicy")
    assert "TEST_MODIFY" in PermissionCache("joe")
    assert calls == ["TEST_MODIFY", "TEST_CREATE"]


# -- RecursivePolicyTestCase: policies that perform recursive permission
#    checks


@pytest.fixture
def recursive_policies():
    """Two policies, the first of which checks ``ACTION_2`` before deciding
    on any action; return the list of their decisions."""
    decisions = []

    class PermissionPolicy1(Component, IPermissionPolicy):
        def __init__(self):
            self.call_count = 0

        def check_permission(self, action, username, resource, perm):
            self.call_count += 1
            decision = None
            if "ACTION_2" in perm(resource):
                decision = None
            elif action == "ACTION_1":
                decision = username == "user1"
            decisions.append(("policy1", action, decision))
            return decision

    class PermissionPolicy2(Component, IPermissionPolicy):
        def __init__(self):
            self.call_count = 0

        def check_permission(self, action, username, resource, perm):
            self.call_count += 1
            decision = None
            if action == "ACTION_2":
                decision = username == "user2"
            decisions.append(("policy2", action, decision))
            return decision

    registry.enable_component(PermissionPolicy1)
    registry.enable_component(PermissionPolicy2)
    config.set("trac", "permission_policies", "PermissionPolicy1, PermissionPolicy2")
    return decisions


def test_user1_allowed_by_policy1(recursive_policies):
    """policy1 consulted for ACTION_1. policy1 and policy2 consulted
    for ACTION_2.
    """
    ps = PermissionSystem()
    perm_cache = PermissionCache("user1")
    assert "ACTION_1" in perm_cache
    assert ps.policies[0].call_count == 2
    assert ps.policies[1].call_count == 1
    assert recursive_policies == [
        ("policy1", "ACTION_2", None),
        ("policy2", "ACTION_2", False),
        ("policy1", "ACTION_1", True),
    ]


def test_user2_denied_by_no_decision(recursive_policies):
    """policy1 and policy2 consulted for ACTION_1. policy1 and
    policy2 consulted for ACTION_2.
    """
    ps = PermissionSystem()
    perm_cache = PermissionCache("user2")
    assert "ACTION_1" not in perm_cache
    assert ps.policies[0].call_count == 2
    assert ps.policies[1].call_count == 2
    assert recursive_policies == [
        ("policy1", "ACTION_2", None),
        ("policy2", "ACTION_2", True),
        ("policy1", "ACTION_1", None),
        ("policy2", "ACTION_1", None),
    ]


def test_user1_denied_by_policy2(recursive_policies):
    """policy1 consulted for ACTION_2. policy2 consulted for ACTION_2."""
    ps = PermissionSystem()
    perm_cache = PermissionCache("user1")
    assert "ACTION_2" not in perm_cache
    assert ps.policies[0].call_count == 1
    assert ps.policies[1].call_count == 1
    assert recursive_policies == [
        ("policy1", "ACTION_2", None),
        ("policy2", "ACTION_2", False),
    ]


def test_user1_allowed_by_policy2(recursive_policies):
    """policy1 consulted for ACTION_2. policy2 consulted for ACTION_2."""
    ps = PermissionSystem()
    perm_cache = PermissionCache("user2")
    assert "ACTION_2" in perm_cache
    assert ps.policies[0].call_count == 1
    assert ps.policies[1].call_count == 1
    assert recursive_policies == [
        ("policy1", "ACTION_2", None),
        ("policy2", "ACTION_2", True),
    ]


def test_unknown_policy_is_a_configuration_error(requestor):
    config.set("trac", "permission_policies", "NoSuchPolicy")
    with pytest.raises(TracError, match="NoSuchPolicy"):
        PermissionCache("joe").has_permission("TEST_MODIFY")
