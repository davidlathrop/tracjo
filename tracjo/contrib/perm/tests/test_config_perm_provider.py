"""Tests of `ExtraPermissionsProvider`. Trac has no tests of its own for
the component, which its ticket tests use (``TICKET_CHG_MILESTONE`` in
``trac/ticket/tests/web_ui.py``); these check the behaviour its
documentation describes."""

import pytest

from tracjo.contrib.perm.config_perm_provider import ExtraPermissionsProvider
from tracjo.core.components import registry
from tracjo.core.config import config
from tracjo.perm.api import PermissionCache, PermissionSystem

pytestmark = pytest.mark.django_db


@pytest.fixture
def provider():
    registry.enable_component(ExtraPermissionsProvider)
    return ExtraPermissionsProvider()


def test_disabled_by_default():
    config.set("extra-permissions", "extra_admin", "EXTRA_VIEW")
    assert not registry.is_enabled(ExtraPermissionsProvider)
    assert "EXTRA_VIEW" not in PermissionSystem().get_actions()


def test_no_permissions(provider):
    assert provider.get_permission_actions() == []


def test_meta_permission(provider):
    config.set(
        "extra-permissions", "EXTRA_ADMIN", "EXTRA_VIEW, EXTRA_MODIFY, EXTRA_DELETE"
    )
    assert provider.get_permission_actions() == [
        "EXTRA_VIEW",
        "EXTRA_MODIFY",
        "EXTRA_DELETE",
        ("EXTRA_ADMIN", ["EXTRA_VIEW", "EXTRA_MODIFY", "EXTRA_DELETE"]),
    ]
    actions = PermissionSystem().get_actions_dict()
    assert actions["EXTRA_ADMIN"] == ["EXTRA_VIEW", "EXTRA_MODIFY", "EXTRA_DELETE"]
    assert actions["EXTRA_VIEW"] == []


def test_upper_case(provider):
    """The permissions are created in upper-case characters regardless of
    the casing of the definitions."""
    config.set("extra-permissions", "extra_admin", "extra_view")
    assert provider.get_permission_actions() == [
        "EXTRA_VIEW",
        ("EXTRA_ADMIN", ["EXTRA_VIEW"]),
    ]


def test_no_meta_permission(provider):
    """A meta-name starting with an underscore defines no meta-permission."""
    config.set("extra-permissions", "_perms", "EXTRA_VIEW, EXTRA_MODIFY")
    assert provider.get_permission_actions() == ["EXTRA_VIEW", "EXTRA_MODIFY"]


def test_several_entries(provider):
    """A permission named by several entries is defined once; meta
    permissions defined twice add up."""
    config.set("extra-permissions", "_perms", "EXTRA_VIEW")
    config.set("extra-permissions", "extra_admin", "EXTRA_VIEW, EXTRA_MODIFY")
    config.set("extra-permissions", "extra_super", "EXTRA_ADMIN, EXTRA_DELETE")
    actions = dict(
        a if isinstance(a, tuple) else (a, [])
        for a in provider.get_permission_actions()
    )
    assert actions == {
        "EXTRA_VIEW": [],
        "EXTRA_MODIFY": [],
        "EXTRA_ADMIN": ["EXTRA_VIEW", "EXTRA_MODIFY"],
        "EXTRA_DELETE": [],
        "EXTRA_SUPER": ["EXTRA_ADMIN", "EXTRA_DELETE"],
    }


def test_grant_extra_permission(provider):
    """The permissions can be granted, and the meta permission grants the
    permissions it stands for (Trac's
    ``test_user_with_ticket_chg_milestone_can_change_milestone`` relies on
    it)."""
    config.set("extra-permissions", "_perms", "TICKET_CHG_MILESTONE")
    config.set("extra-permissions", "extra_admin", "EXTRA_VIEW, EXTRA_MODIFY")
    perm_sys = PermissionSystem()
    perm_sys.grant_permission("user1", "TICKET_CHG_MILESTONE")
    perm_sys.grant_permission("user2", "EXTRA_ADMIN")
    assert "TICKET_CHG_MILESTONE" in PermissionCache("user1")
    perm = PermissionCache("user2")
    assert "EXTRA_VIEW" in perm
    assert "EXTRA_MODIFY" in perm
    assert "TICKET_CHG_MILESTONE" not in perm
    # TRAC_ADMIN covers them too.
    assert "EXTRA_ADMIN" in perm_sys.get_actions_dict()["TRAC_ADMIN"]


def test_section_documented():
    """The section is documented for the TracIni page."""
    section = ExtraPermissionsProvider.extra_permissions_section
    assert section.name == "extra-permissions"
    assert section.doc.startswith(
        "This section provides a way to add arbitrary permissions"
    )
