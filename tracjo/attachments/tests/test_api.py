"""The permission policy of the attachments (``LegacyAttachmentPolicyTestCase``
of ``trac/tests/attachment.py``)."""

import io

import pytest

from tracjo.attachments.api import (
    ILegacyAttachmentPolicyDelegate,
    LegacyAttachmentPolicy,
)
from tracjo.attachments.models import Attachment
from tracjo.core.components import Component, registry
from tracjo.core.config import config
from tracjo.core.resource import Resource
from tracjo.perm.api import IPermissionPolicy, PermissionCache

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def policy(parent_realm):
    """What ``LegacyAttachmentPolicyTestCase.setUp`` prepares."""
    config.set(
        "trac", "permission_policies", "DefaultPermissionPolicy,LegacyAttachmentPolicy"
    )
    return LegacyAttachmentPolicy()


def _insert_attachment(author):
    parent_resource = Resource("parent_realm", "parent_id")
    att = Attachment.fetch("parent_realm", "parent_id")
    att.author = author
    att.insert("file.txt", io.BytesIO(), 1)
    return Resource("attachment", "file.txt", parent=parent_resource)


def test_authenticated_can_delete_own_attachments(policy):
    """Authenticated user can delete their own attachments."""
    resource = _insert_attachment(author="user1")
    perm_cache = PermissionCache("user1", resource)
    action = "ATTACHMENT_DELETE"

    assert action in perm_cache
    assert policy.check_permission(action, perm_cache.username, resource, perm_cache)


def test_authenticated_cannot_delete_other_attachments(policy):
    """Authenticated user cannot delete other attachments."""
    resource = _insert_attachment(author="user1")
    perm_cache = PermissionCache("user2", resource)
    action = "ATTACHMENT_DELETE"

    assert action not in perm_cache
    assert (
        policy.check_permission(action, perm_cache.username, resource, perm_cache)
        is None
    )


def test_anonymous_cannot_delete_attachments(policy):
    """Anonymous user cannot delete attachments."""
    resource = _insert_attachment(author="anonymous")
    perm_cache = PermissionCache("anonymous", resource)
    action = "ATTACHMENT_DELETE"

    assert action not in perm_cache
    assert (
        policy.check_permission(action, perm_cache.username, resource, perm_cache)
        is None
    )


# -- what Trac's tests leave out


@pytest.fixture
def granted():
    """A policy granting the actions on the parent resources that are in
    the set that the fixture returns, in place of the default one."""
    actions = set()

    class ParentPermissions(Component, IPermissionPolicy):
        def check_permission(self, action, username, resource, perm):
            if resource and resource.realm != "attachment":
                return action in actions
            return None

    registry.enable_component(ParentPermissions)
    config.set(
        "trac", "permission_policies", "LegacyAttachmentPolicy, ParentPermissions"
    )
    return actions


@pytest.mark.parametrize(
    ("realm", "actions"),
    [
        ("ticket", ("TICKET_VIEW", "TICKET_APPEND", "TICKET_ADMIN")),
        ("wiki", ("WIKI_VIEW", "WIKI_MODIFY", "WIKI_DELETE")),
        ("milestone", ("MILESTONE_VIEW", "MILESTONE_MODIFY", "MILESTONE_DELETE")),
    ],
)
def test_actions_on_the_parent(policy, granted, realm, actions):
    """Viewing, creating and deleting the attachments of a ticket, a wiki
    page or a milestone needs an action on the parent."""
    attachment = Resource(realm, "1").child("attachment", "file.txt")
    new_attachment = Resource(realm, "1").child("attachment")
    checks = (
        ("ATTACHMENT_VIEW", attachment),
        ("ATTACHMENT_CREATE", new_attachment),
        # without an author to compare with, as the attachment doesn't exist
        ("ATTACHMENT_DELETE", new_attachment),
    )
    for (action, resource), legacy_action in zip(checks, actions, strict=True):
        perm = PermissionCache("joe")
        assert policy.check_permission(action, "joe", resource, perm) is False
        assert action not in perm(resource)
        granted.add(legacy_action)
        perm = PermissionCache("joe")
        assert policy.check_permission(action, "joe", resource, perm) is True
        assert action in perm(resource)


def test_no_decision(policy):
    perm = PermissionCache("joe")
    attachment = Resource("wiki", "WikiStart").child("attachment", "file.txt")
    # not an attachment action, or not an attachment
    assert policy.check_permission("WIKI_VIEW", "joe", attachment, perm) is None
    resource = Resource("wiki", "WikiStart")
    assert policy.check_permission("ATTACHMENT_VIEW", "joe", resource, perm) is None
    assert policy.check_permission("ATTACHMENT_VIEW", "joe", None, perm) is None
    # an attachment without parent
    resource = Resource("attachment", "file.txt")
    assert policy.check_permission("ATTACHMENT_VIEW", "joe", resource, perm) is None
    # a parent realm the policy doesn't know, and no delegate
    attachment = Resource("parent_realm", "parent_id").child("attachment", "file.txt")
    assert policy.check_permission("ATTACHMENT_VIEW", "joe", attachment, perm) is None


def test_delegates(policy):
    """The attachments of the other realms are left to the delegates."""
    calls = []

    class Undecided(Component, ILegacyAttachmentPolicyDelegate):
        def check_attachment_permission(self, action, username, resource, perm):
            calls.append(("undecided", action, username, resource))
            return None

    class Delegate(Component, ILegacyAttachmentPolicyDelegate):
        def check_attachment_permission(self, action, username, resource, perm):
            calls.append(("delegate", action, username, resource))
            return action == "ATTACHMENT_VIEW"

    registry.enable_component(Undecided)
    registry.enable_component(Delegate)
    attachment = Resource("parent_realm", "parent_id").child("attachment", "file.txt")
    perm = PermissionCache("joe", attachment)

    assert policy.check_permission("ATTACHMENT_VIEW", "joe", attachment, perm) is True
    assert sorted(calls) == [
        ("delegate", "ATTACHMENT_VIEW", "joe", attachment),
        ("undecided", "ATTACHMENT_VIEW", "joe", attachment),
    ]
    assert (
        policy.check_permission("ATTACHMENT_CREATE", "joe", attachment, perm) is False
    )
    assert "ATTACHMENT_VIEW" in perm
    assert "ATTACHMENT_CREATE" not in perm
    # The delegates are not asked about the realms of the policy.
    calls.clear()
    attachment = Resource("wiki", "WikiStart").child("attachment", "file.txt")
    policy.check_permission("ATTACHMENT_VIEW", "joe", attachment, perm)
    assert calls == []
