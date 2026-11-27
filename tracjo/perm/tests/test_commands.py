import io
import re

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.perm.api import PermissionSystem
from tracjo.perm.models import PermissionRule

pytestmark = pytest.mark.django_db

AVAILABLE = """
Available actions:
 TEST_ADMIN, TEST_CREATE, TEST_DELETE, TEST_MODIFY, TRAC_ADMIN

"""


def run(*args):
    out = io.StringIO()
    call_command("permission", *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def system(requestor):
    system = PermissionSystem()
    system.grant_permission("anonymous", "TEST_CREATE")
    system.grant_permission("authenticated", "TEST_MODIFY")
    return system


def rules():
    return PermissionSystem().get_all_permissions()


def test_permission_list_ok(system):
    assert run("list") == (
        "\n"
        "User           Action\n"
        "--------------------------\n"
        "anonymous      TEST_CREATE\n"
        "authenticated  TEST_MODIFY\n"
        "\n" + AVAILABLE
    )


def test_permission_list_includes_undefined_actions(system):
    """Undefined actions are included in the User Action table,
    but not in the Available Actions list.
    """
    from tracjo.core.components import Component, registry
    from tracjo.perm.api import IPermissionRequestor

    class SearchModule(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return ["SEARCH_VIEW"]

    registry.enable_component(SearchModule)
    system.grant_permission("anonymous", "SEARCH_VIEW")
    registry.disable_component(SearchModule)
    assert run("list") == (
        "\n"
        "User           Action\n"
        "--------------------------\n"
        "anonymous      SEARCH_VIEW\n"
        "anonymous      TEST_CREATE\n"
        "authenticated  TEST_MODIFY\n"
        "\n" + AVAILABLE
    )


def test_permission_list_for_user_expands_groups_and_meta_permissions(system):
    system.grant_permission("joe", "TEST_ADMIN")
    system.grant_permission("joe", "developers")
    assert run("list", "joe") == (
        "\n"
        "User  Action\n"
        "-----------------\n"
        "joe   TEST_ADMIN\n"
        "joe   TEST_CREATE\n"
        "joe   TEST_DELETE\n"
        "joe   TEST_MODIFY\n"
        "\n" + AVAILABLE
    )


def test_permission_list_wraps_the_available_actions(system):
    # 75 columns at most, with a one-space indent, as trac-admin prints it
    from tracjo.core.components import Component, registry
    from tracjo.perm.api import IPermissionRequestor

    class ManyActions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return [f"SOME_RATHER_LONG_ACTION_NAME_{i}" for i in range(4)]

    registry.enable_component(ManyActions)
    lines = run("list").split("Available actions:\n")[1].splitlines()
    assert lines[0] == (
        " SOME_RATHER_LONG_ACTION_NAME_0, SOME_RATHER_LONG_ACTION_NAME_1,"
    )
    assert all(line.startswith(" ") and len(line) <= 75 for line in lines if line)


def test_permission_add_one_action_ok(system):
    assert run("add", "test_user", "TEST_CREATE") == ""
    assert ("test_user", "TEST_CREATE") in rules()


def test_permission_add_multiple_actions_ok(system):
    run("add", "test_user", "TEST_CREATE", "TEST_MODIFY")
    assert ("test_user", "TEST_CREATE") in rules()
    assert ("test_user", "TEST_MODIFY") in rules()


def test_permission_add_already_exists(system):
    output = run("add", "anonymous", "TEST_DELETE", "TEST_CREATE", "TEST_ADMIN")
    assert output == "The user anonymous already has permission TEST_CREATE.\n"
    # the other actions are granted nevertheless
    assert ("anonymous", "TEST_DELETE") in rules()
    assert ("anonymous", "TEST_ADMIN") in rules()


def test_permission_add_subject_already_in_group(system):
    run("add", "user1", "group2")
    output = run("add", "user1", "group1", "group2", "group3")
    assert output == "The user user1 is already in the group group2.\n"
    assert {a for u, a in rules() if u == "user1"} == {"group1", "group2", "group3"}


def test_permission_add_differs_from_action_by_casing(system):
    with pytest.raises(CommandError, match="differs from a defined action by casing"):
        run("add", "joe", "Test_Create")
    assert all(user != "joe" for user, action in rules())


def test_permission_add_unknown_action(system):
    with pytest.raises(CommandError, match="TEST_UNKNOWN is not a valid action"):
        run("add", "joe", "TEST_CREATE", "TEST_UNKNOWN")
    # nothing is granted when the transaction fails
    assert all(user != "joe" for user, action in rules())


def test_permission_add_to_upper_case_subject(system):
    with pytest.raises(CommandError, match="reserved for permission names"):
        run("add", "JOE", "TEST_CREATE")


def test_permission_remove_one_action_ok(system):
    assert run("remove", "anonymous", "TEST_CREATE") == ""
    assert rules() == [("authenticated", "TEST_MODIFY")]


def test_permission_remove_multiple_actions_ok(system):
    system.grant_permission("anonymous", "TEST_DELETE")
    run("remove", "anonymous", "TEST_CREATE", "TEST_DELETE")
    assert rules() == [("authenticated", "TEST_MODIFY")]


def test_permission_remove_all_actions_for_user(system):
    system.grant_permission("anonymous", "TEST_DELETE")
    run("remove", "anonymous", "*")
    assert rules() == [("authenticated", "TEST_MODIFY")]


def test_permission_remove_action_for_all_users(system):
    system.grant_permission("authenticated", "TEST_CREATE")
    run("remove", "*", "TEST_CREATE")
    assert rules() == [("authenticated", "TEST_MODIFY")]


def test_permission_remove_unknown_user(system):
    message = (
        "Cannot remove permission TEST_CREATE for user joe. "
        "The user has not been granted the permission."
    )
    with pytest.raises(CommandError, match=re.escape(message)):
        run("remove", "joe", "TEST_CREATE")


def test_permission_remove_action_not_granted(system):
    with pytest.raises(CommandError, match="has not been granted the permission"):
        run("remove", "anonymous", "TEST_DELETE")


def test_permission_remove_action_granted_through_meta_permission(system):
    system.grant_permission("joe", "TEST_ADMIN")
    with pytest.raises(
        CommandError, match="granted through a meta-permission or group"
    ):
        run("remove", "joe", "TEST_DELETE")


def test_permission_remove_unknown_action(system):
    with pytest.raises(CommandError, match="TEST_UNKNOWN is not a valid action"):
        run("remove", "anonymous", "TEST_UNKNOWN")


def test_permission_remove_unknown_action_granted(system):
    """NOT_A_PERM does not exist in the system, but the user possesses the
    permission: it can be removed."""
    PermissionRule.objects.create(username="joe", action="NOT_A_PERM")
    assert run("remove", "joe", "NOT_A_PERM") == ""
    assert run("list") == (
        "\n"
        "User           Action\n"
        "--------------------------\n"
        "anonymous      TEST_CREATE\n"
        "authenticated  TEST_MODIFY\n"
        "\n" + AVAILABLE
    )


def test_permission_export_ok(system):
    system.grant_permission("anonymous", "TEST_DELETE")
    assert run("export") == (
        "anonymous,TEST_CREATE,TEST_DELETE\nauthenticated,TEST_MODIFY\n"
    )


def test_permission_export_to_file(system, tmp_path):
    target = tmp_path / "permissions.csv"
    assert run("export", str(target)) == ""
    assert target.read_text().splitlines() == [
        "anonymous,TEST_CREATE",
        "authenticated,TEST_MODIFY",
    ]


def test_permission_export_to_unwritable_file(system, tmp_path):
    with pytest.raises(CommandError, match="Cannot export to"):
        run("export", str(tmp_path / "missing" / "permissions.csv"))


def test_permission_import_ok(system, tmp_path):
    source = tmp_path / "permissions.csv"
    source.write_text("anonymous,TEST_CREATE,TEST_DELETE\njoe,TEST_ADMIN,developers\n")
    assert run("import", str(source)) == ""
    assert rules() == [
        ("anonymous", "TEST_CREATE"),
        ("anonymous", "TEST_DELETE"),
        ("authenticated", "TEST_MODIFY"),
        ("joe", "TEST_ADMIN"),
        ("joe", "developers"),
    ]


def test_permission_import_from_stdin(system, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("joe,TEST_ADMIN\n"))
    run("import")
    assert ("joe", "TEST_ADMIN") in rules()


def test_permission_import_invalid_rows(system, tmp_path):
    source = tmp_path / "permissions.csv"
    source.write_text("joe\n")
    with pytest.raises(CommandError, match="Invalid row 1"):
        run("import", str(source))
    source.write_text("joe,TEST_ADMIN\nJOE,TEST_ADMIN\n")
    with pytest.raises(CommandError, match="Invalid user JOE on line 2"):
        run("import", str(source))
    with pytest.raises(CommandError, match="Cannot import from"):
        run("import", str(tmp_path / "missing.csv"))


def test_export_then_import_round_trips(system, tmp_path):
    target = tmp_path / "permissions.csv"
    system.grant_permission("joe", "developers")
    before = rules()
    run("export", str(target))
    for user, action in before:
        system.revoke_permission(user, action)
    assert rules() == []
    run("import", str(target))
    assert rules() == before
