"""The ``component``, ``milestone``, ``version``, ``priority``,
``resolution``, ``severity``, ``ticket_type`` and ``ticket`` commands of
``tracjo-admin`` (``TracAdminTestCase`` of ``trac/ticket/tests/console.py``),
checked against the output that Trac's tests expect from ``trac-admin``:
``console-tests.txt`` is Trac's file, unchanged.

`execute` runs a command line the way Trac's tests run ``trac-admin``: it
returns 0 and the output of the command, or 2 and the output followed by
the error as ``trac-admin`` prints it. The commands raise
`~tracjo.core.management.base.AdminCommandError`, which reaches the user
as Django's ``CommandError: <message>`` with exit status 1: ``trac-admin``
prints ``Error: <message>`` for its own errors and ``<class>: <message>``
for the others (``ResourceNotFound: ...``), which `execute` rebuilds from
the error that caused the command error. ``help <command>`` prints the
documentation of the command, which ``tracjo-admin help <command>`` does.

Deviations, in the tests that call a subcommand with the wrong number of
arguments: ``trac-admin`` answers "Invalid arguments" followed by the
documentation of the subcommand, Django's argument parser names what is
missing or in excess.
"""

import inspect
import io
import re
import shlex
from pathlib import Path

import pytest
from django.core.management import call_command, load_command_class
from django.core.management.base import CommandError, OutputWrapper

from tracjo.admin.api import get_console_locale
from tracjo.core.exceptions import TracError
from tracjo.tickets.testing import insert_ticket
from tracjo.utils.datefmt import get_datetime_format_hint

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("default_data")]

HERE = Path(__file__).resolve().parent

STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)

TEST_DATE = "2004-01-11"  # Set test date to 11th Jan 2004


def load_expected_results(file, pattern):
    """Reads the file, named file, which contains test results separated
    by the regular expression pattern.

    The test results are returned as a dictionary.
    """
    expected = {}
    compiled_pattern = re.compile(pattern)
    with open(file, encoding="utf-8") as f:
        test = None
        for line in f:
            line = line.rstrip()
            match = compiled_pattern.search(line)
            if match:
                test = match.groups()[0]
                expected[test] = ""
            else:
                expected[test] += line + "\n"
    return expected


EXPECTED_RESULTS = load_expected_results(
    HERE / "console-tests.txt", r"===== (test_[^ ]+) ====="
)


def _command(name):
    return load_command_class("tracjo.tickets", name)


def execute(line):
    """Run a command line of ``trac-admin``: ``component add foo bar``,
    or ``help component``."""
    name, *args = shlex.split(line)
    out = io.StringIO()
    if name == "help":
        command = _command(args[0])
        command.stdout = OutputWrapper(out)
        command.print_help("tracjo-admin", *args)
        return 0, STRIP_TRAILING_SPACE.sub("", out.getvalue())
    try:
        call_command(name, *args, stdout=out)
    except CommandError as e:
        cause = e.__cause__
        if isinstance(cause, TracError):
            message = f"{type(cause).__name__}: {cause}"
        else:
            message = f"Error: {e}"
        rv, output = 2, f"{out.getvalue()}{message}\n"
    else:
        rv, output = 0, out.getvalue()
    return rv, STRIP_TRAILING_SPACE.sub("", output)


def assert_expected_result(output, args=None):
    test_name = inspect.stack()[1].function
    expected_result = EXPECTED_RESULTS[test_name]
    if args is not None:
        expected_result %= args
    assert output == expected_result


def get_command_help(*args):
    """Return the documentation of one subcommand: ``get_command_help(
    "version", "time")``."""
    docs = _command(args[0]).get_command_help(*args[1:])
    assert len(docs) == 1
    return docs[0][2]


def complete_command(*args):
    """Return the completions of the last argument, as the interactive
    ``trac-admin`` offers them."""
    return _command(args[0]).complete_command(list(args))


def datetime_format_hint():
    return get_datetime_format_hint(get_console_locale())


def test_component_help():
    rv, output = execute("help component")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_list_ok():
    """
    Tests the 'component list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_add_ok():
    """
    Tests the 'component add' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("component add new_component")
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_add_optional_owner_ok():
    """
    Tests the 'component add' command in trac-admin with the optional
    'owner' argument.  This particular test passes valid arguments and
    checks for success.
    """
    execute("component add new_component new_user")
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_add_complete_optional_owner_restrict_owner_false():
    """Tests completion of the 'component add <component>' command with
    [ticket] restrict_owner = false.
    """
    execute("config set ticket restrict_owner false")
    execute("session add user1")
    execute("session add user3")
    execute("permission add user1 TICKET_MODIFY")
    execute("permission add user2 TICKET_VIEW")
    execute("permission add user3 TICKET_MODIFY")
    output = complete_command("component", "add", "new_component", "")
    assert output == []


def test_component_add_complete_optional_owner_restrict_owner_true():
    """Tests completion of the 'component add <component>' command with
    [ticket] restrict_owner = true.
    """
    execute("config set ticket restrict_owner true")
    execute("session add user1")
    execute("session add user3")
    execute("permission add user1 TICKET_MODIFY")
    execute("permission add user2 TICKET_VIEW")
    execute("permission add user3 TICKET_MODIFY")
    output = complete_command("component", "add", "new_component", "")
    assert output == ["user1", "user3"]


def test_component_add_error_already_exists():
    """
    Tests the 'component add' command in trac-admin.  This particular
    test passes a component name that already exists and checks for an
    error message.
    """
    rv, output = execute("component add component1 new_user")
    assert rv == 2, output
    assert_expected_result(output)


def test_component_rename_ok():
    """
    Tests the 'component rename' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("component rename component1 changed_name")
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_rename_error_bad_component():
    """
    Tests the 'component rename' command in trac-admin.  This particular
    test tries to rename a component that does not exist.
    """
    rv, output = execute("component rename bad_component changed_name")
    assert rv == 2, output
    assert_expected_result(output)


def test_component_rename_error_bad_new_name():
    """
    Tests the 'component rename' command in trac-admin.  This particular
    test tries to rename a component to a name that already exists.
    """
    rv, output = execute("component rename component1 component2")
    assert rv == 2, output
    assert_expected_result(output)


def test_component_chown_ok():
    """
    Tests the 'component chown' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("component chown component2 changed_owner")
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_chown_complete_component():
    """Tests completion of the 'component chown' command."""
    output = complete_command("component", "chown", "")
    assert output == ["component1", "component2"]


def test_component_chown_complete_owner_restrict_owner_false():
    """Tests completion of the 'component chown <component>' command with
    [ticket] restrict_owner = false.
    """
    execute("config set ticket restrict_owner false")
    execute("session add user1")
    execute("session add user3")
    execute("permission add user1 TICKET_MODIFY")
    execute("permission add user2 TICKET_VIEW")
    execute("permission add user3 TICKET_MODIFY")
    output = complete_command("component", "chown", "component1", "")
    assert output == []


def test_component_chown_complete_owner_restrict_owner_true():
    """Tests completion of the 'component chown <component>' command with
    [ticket] restrict_owner = true.
    """
    execute("config set ticket restrict_owner true")
    execute("session add user1")
    execute("session add user3")
    execute("permission add user1 TICKET_MODIFY")
    execute("permission add user2 TICKET_VIEW")
    execute("permission add user3 TICKET_MODIFY")
    output = complete_command("component", "chown", "component1", "")
    assert output == ["user1", "user3"]


def test_component_chown_error_bad_component():
    """
    Tests the 'component chown' command in trac-admin.  This particular
    test tries to change the owner of a component that does not
    exist.
    """
    rv, output = execute("component chown bad_component changed_owner")
    assert rv == 2, output
    assert_expected_result(output)


def test_component_remove_ok():
    """
    Tests the 'component remove' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("component remove component1")
    rv, output = execute("component list")
    assert rv == 0, output
    assert_expected_result(output)


def test_component_remove_error_bad_component():
    """
    Tests the 'component remove' command in trac-admin.  This particular
    test tries to remove a component that does not exist.
    """
    rv, output = execute("component remove bad_component")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_help():
    rv, output = execute("help ticket")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_remove_ok():
    """Ticket is successfully deleted."""
    insert_ticket()
    rv, output = execute("ticket remove 1")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_remove_error_no_ticket_argument():
    """Error reported when ticket# argument is missing."""
    rv, output = execute("ticket remove")
    assert rv == 2, output
    assert EXPECTED_RESULTS["test_ticket_remove_error_no_ticket_argument"].startswith(
        "Error: Invalid arguments\n"
    )
    assert output == "Error: Error: the following arguments are required: <ticket#>\n"


def test_ticket_remove_error_ticket_id_not_an_int():
    """Error reported when ticket id is not an int."""
    insert_ticket()
    rv, output = execute("ticket remove a")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_remove_error_invalid_ticket_id():
    """ResourceNotFound error reported when ticket does not exist."""
    insert_ticket()
    rv, output = execute("ticket remove 2")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_comment_remove_ok():
    """Ticket comment is successfully deleted."""
    ticket = insert_ticket()
    ticket.save_changes("user1", "the comment")
    rv, output = execute("ticket remove_comment 1 1")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_comment_remove_error_no_ticket_argument():
    """Error reported when ticket# argument is missing."""
    rv, output = execute("ticket remove_comment")
    assert rv == 2, output
    assert EXPECTED_RESULTS[
        "test_ticket_comment_remove_error_no_ticket_argument"
    ].startswith("Error: Invalid arguments\n")
    assert output == (
        "Error: Error: the following arguments are required: <ticket#>, <comment#>\n"
    )


def test_ticket_comment_remove_error_no_comment_argument():
    """Error reported when comment# argument is missing."""
    insert_ticket()
    rv, output = execute("ticket remove_comment 1")
    assert rv == 2, output
    assert EXPECTED_RESULTS[
        "test_ticket_comment_remove_error_no_comment_argument"
    ].startswith("Error: Invalid arguments\n")
    assert output == (
        "Error: Error: the following arguments are required: <comment#>\n"
    )


def test_ticket_comment_remove_error_ticket_id_not_an_int():
    """ResourceNotFound error reported when comment does not exist."""
    ticket = insert_ticket()
    ticket.save_changes("user1", "the comment")
    rv, output = execute("ticket remove_comment a 1")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_comment_remove_error_comment_id_not_an_int():
    """ResourceNotFound error reported when comment does not exist."""
    ticket = insert_ticket()
    ticket.save_changes("user1", "the comment")
    rv, output = execute("ticket remove_comment 1 a")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_comment_remove_error_invalid_ticket_id():
    """ResourceNotFound error reported when ticket does not exist."""
    ticket = insert_ticket()
    ticket.save_changes("user1", "the comment")
    rv, output = execute("ticket remove_comment 2 1")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_comment_remove_error_invalid_comment_id():
    """ResourceNotFound error reported when comment does not exist."""
    ticket = insert_ticket()
    ticket.save_changes("user1", "the comment")
    rv, output = execute("ticket remove_comment 1 2")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_type_list_ok():
    """
    Tests the 'ticket_type list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_add_ok():
    """
    Tests the 'ticket_type add' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("ticket_type add new_type")
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_add_error_already_exists():
    """
    Tests the 'ticket_type add' command in trac-admin.  This particular
    test passes a ticket type that already exists and checks for an error
    message.
    """
    rv, output = execute("ticket_type add defect")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_type_change_ok():
    """
    Tests the 'ticket_type change' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("ticket_type change defect bug")
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_change_error_bad_type():
    """
    Tests the 'ticket_type change' command in trac-admin.  This particular
    test tries to change a priority that does not exist.
    """
    rv, output = execute("ticket_type change bad_type changed_type")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_type_change_error_bad_new_name():
    """
    Tests the 'ticket_type change' command in trac-admin.  This particular
    test tries to change a ticket type to another type that already exists.
    """
    rv, output = execute("ticket_type change defect task")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_type_remove_ok():
    """
    Tests the 'ticket_type remove' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("ticket_type remove task")
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_remove_error_bad_type():
    """
    Tests the 'ticket_type remove' command in trac-admin.  This particular
    test tries to remove a ticket type that does not exist.
    """
    rv, output = execute("ticket_type remove bad_type")
    assert rv == 2, output
    assert_expected_result(output)


def test_ticket_type_order_down_ok():
    """
    Tests the 'ticket_type order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("ticket_type order defect down")
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_order_up_ok():
    """
    Tests the 'ticket_type order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("ticket_type order enhancement up")
    rv, output = execute("ticket_type list")
    assert rv == 0, output
    assert_expected_result(output)


def test_ticket_type_order_error_bad_type():
    """
    Tests the 'priority order' command in trac-admin.  This particular
    test tries to reorder a priority that does not exist.
    """
    rv, output = execute("ticket_type order bad_type up")
    assert rv == 2, output
    assert_expected_result(output)


def test_priority_help():
    rv, output = execute("help priority")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_list_ok():
    """
    Tests the 'priority list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_add_ok():
    """
    Tests the 'priority add' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("priority add new_priority")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_add_many_ok():
    """
    Tests adding more than 10 priority values.  This makes sure that
    ordering is preserved when adding more than 10 values.
    """
    for i in range(11):
        execute(f"priority add p{i}")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_add_error_already_exists():
    """
    Tests the 'priority add' command in trac-admin.  This particular
    test passes a priority name that already exists and checks for an
    error message.
    """
    rv, output = execute("priority add blocker")
    assert rv == 2, output
    assert_expected_result(output)


def test_priority_change_ok():
    """
    Tests the 'priority change' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("priority change major normal")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_change_error_bad_priority():
    """
    Tests the 'priority change' command in trac-admin.  This particular
    test tries to change a priority that does not exist.
    """
    rv, output = execute("priority change bad_priority changed_name")
    assert rv == 2, output
    assert_expected_result(output)


def test_priority_change_error_bad_new_name():
    """
    Tests the 'priority change' command in trac-admin.  This particular
    test tries to change a priority to a name that already exists.
    """
    rv, output = execute("priority change major minor")
    assert rv == 2, output
    assert_expected_result(output)


def test_priority_remove_ok():
    """
    Tests the 'priority remove' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("priority remove major")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_remove_error_bad_priority():
    """
    Tests the 'priority remove' command in trac-admin.  This particular
    test tries to remove a priority that does not exist.
    """
    rv, output = execute("priority remove bad_priority")
    assert rv == 2, output
    assert_expected_result(output)


def test_priority_order_down_ok():
    """
    Tests the 'priority order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("priority order blocker down")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_order_up_ok():
    """
    Tests the 'priority order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("priority order critical up")
    rv, output = execute("priority list")
    assert rv == 0, output
    assert_expected_result(output)


def test_priority_order_error_bad_priority():
    """
    Tests the 'priority order' command in trac-admin.  This particular
    test tries to reorder a priority that does not exist.
    """
    rv, output = execute("priority remove bad_priority")
    assert rv == 2, output
    assert_expected_result(output)


def test_severity_help():
    rv, output = execute("help severity")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_list_ok():
    """
    Tests the 'severity list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_add_ok():
    """
    Tests the 'severity add' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("severity add new_severity")
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_add_error_already_exists():
    """
    Tests the 'severity add' command in trac-admin.  This particular
    test passes a severity name that already exists and checks for an
    error message.
    """
    execute("severity add blocker")
    rv, output = execute("severity add blocker")
    assert rv == 2, output
    assert_expected_result(output)


def test_severity_change_ok():
    """
    Tests the 'severity add' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("severity add critical")
    execute('severity change critical "end-of-the-world"')
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_change_error_bad_severity():
    """
    Tests the 'severity change' command in trac-admin.  This particular
    test tries to change a severity that does not exist.
    """
    rv, output = execute("severity change bad_severity changed_name")
    assert rv == 2, output
    assert_expected_result(output)


def test_severity_change_error_bad_new_name():
    """
    Tests the 'severity change' command in trac-admin.  This particular
    test tries to change a severity to a name that already exists.
    """
    execute("severity add major")
    execute("severity add critical")
    rv, output = execute("severity change critical major")
    assert rv == 2, output
    assert_expected_result(output)


def test_severity_remove_ok():
    """
    Tests the 'severity add' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("severity remove trivial")
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_remove_error_bad_severity():
    """
    Tests the 'severity remove' command in trac-admin.  This particular
    test tries to remove a severity that does not exist.
    """
    rv, output = execute("severity remove bad_severity")
    assert rv == 2, output
    assert_expected_result(output)


def test_severity_order_down_ok():
    """
    Tests the 'severity order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("severity add foo")
    execute("severity add bar")
    execute("severity order foo down")
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_order_up_ok():
    """
    Tests the 'severity order' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("severity add foo")
    execute("severity add bar")
    execute("severity order bar up")
    rv, output = execute("severity list")
    assert rv == 0, output
    assert_expected_result(output)


def test_severity_order_error_bad_severity():
    """
    Tests the 'severity order' command in trac-admin.  This particular
    test tries to reorder a priority that does not exist.
    """
    rv, output = execute("severity remove bad_severity")
    assert rv == 2, output
    assert_expected_result(output)


def test_help_version_time():
    doc = get_command_help("version", "time")
    assert datetime_format_hint() in doc
    assert '"YYYY-MM-DDThh:mm:ss±hh:mm"' in doc


def test_version_help():
    rv, output = execute("help version")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_list_ok():
    """
    Tests the 'version list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_add_ok():
    """
    Tests the 'version add' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'version add 9.9 "{TEST_DATE}"')
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_add_too_many_arguments():
    rv, output = execute("version add 7.7 8.8 9.9")
    assert rv == 2, output
    assert EXPECTED_RESULTS["test_version_add_too_many_arguments"].startswith(
        "Error: Invalid arguments\n"
    )
    assert output == "Error: Error: unrecognized arguments: 9.9\n"


def test_version_add_error_already_exists():
    """
    Tests the 'version add' command in trac-admin.  This particular
    test passes a version name that already exists and checks for an
    error message.
    """
    rv, output = execute(f'version add 1.0 "{TEST_DATE}"')
    assert rv == 2, output
    assert_expected_result(output)


def test_version_rename_ok():
    """
    Tests the 'version rename' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("version rename 1.0 9.9")
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_rename_error_bad_version():
    """
    Tests the 'version rename' command in trac-admin.  This particular
    test tries to rename a version that does not exist.
    """
    rv, output = execute("version rename bad_version changed_name")
    assert rv == 2, output
    assert_expected_result(output)


def test_version_rename_error_bad_new_name():
    """
    Tests the 'version rename' command in trac-admin.  This particular
    test tries to rename a version to a name that already exists.
    """
    rv, output = execute("version rename 1.0 2.0")
    assert rv == 2, output
    assert_expected_result(output)


def test_version_time_ok():
    """
    Tests the 'version time' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'version time 2.0 "{TEST_DATE}"')
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_time_unset_ok():
    """
    Tests the 'version time' command in trac-admin.  This particular
    test passes valid arguments for unsetting the date.
    """
    execute(f'version time 2.0 "{TEST_DATE}"')
    execute('version time 2.0 ""')
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_time_error_bad_version():
    """
    Tests the 'version time' command in trac-admin.  This particular
    test tries to change the time on a version that does not exist.
    """
    rv, output = execute(f'version time bad_version "{TEST_DATE}"')
    assert rv == 2, output
    assert_expected_result(output)


def test_version_remove_ok():
    """
    Tests the 'version remove' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("version remove 1.0")
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_version_remove_error_bad_version():
    """
    Tests the 'version remove' command in trac-admin.  This particular
    test tries to remove a version that does not exist.
    """
    rv, output = execute("version remove bad_version")
    assert rv == 2, output
    assert_expected_result(output)


def test_backslash_use_ok():
    execute(r"version add '\'")
    rv, output = execute("version list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_help():
    rv, output = execute("help milestone")
    assert rv == 0, output
    assert_expected_result(output)


def test_help_milestone_due():
    doc = get_command_help("milestone", "due")
    assert datetime_format_hint() in doc
    assert '"YYYY-MM-DDThh:mm:ss±hh:mm"' in doc


def test_help_milestone_completed():
    doc = get_command_help("milestone", "completed")
    assert datetime_format_hint() in doc
    assert '"YYYY-MM-DDThh:mm:ss±hh:mm"' in doc


def test_milestone_list_ok():
    """
    Tests the 'milestone list' command in trac-admin.  Since this command
    has no command arguments, it is hard to call it incorrectly.  As
    a result, there is only this one test.
    """
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_add_ok():
    """
    Tests the 'milestone add' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'milestone add new_milestone "{TEST_DATE}"')
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_add_utf8_ok():
    """
    Tests the 'milestone add' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'milestone add \xa9tat_final "{TEST_DATE}"')  # \xc2\xa9
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_add_error_already_exists():
    """
    Tests the 'milestone add' command in trac-admin.  This particular
    test passes a milestone name that already exists and checks for an
    error message.
    """
    rv, output = execute(f'milestone add milestone1 "{TEST_DATE}"')
    assert rv == 2, output
    assert_expected_result(output)


def test_milestone_add_invalid_date():
    rv, output = execute("milestone add new_milestone <add>")
    assert rv == 2, output
    assert_expected_result(
        output,
        {
            "hint": datetime_format_hint(),
            "isohint": get_datetime_format_hint("iso8601"),
        },
    )


def test_milestone_rename_ok():
    """
    Tests the 'milestone rename' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute("milestone rename milestone1 changed_milestone")
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_rename_error_bad_milestone():
    """
    Tests the 'milestone rename' command in trac-admin.  This particular
    test tries to rename a milestone that does not exist.
    """
    rv, output = execute("milestone rename bad_milestone changed_name")
    assert rv == 2, output
    assert_expected_result(output)


def test_milestone_due_ok():
    """
    Tests the 'milestone due' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'milestone due milestone2 "{TEST_DATE}"')
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_due_unset_ok():
    """
    Tests the 'milestone due' command in trac-admin.  This particular
    test passes valid arguments for unsetting the due date.
    """
    execute(f'milestone due milestone2 "{TEST_DATE}"')
    execute('milestone due milestone2 ""')
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_due_error_bad_milestone():
    """
    Tests the 'milestone due' command in trac-admin.  This particular
    test tries to change the due date on a milestone that does not exist.
    """
    rv, output = execute(f'milestone due bad_milestone "{TEST_DATE}"')
    assert rv == 2, output
    assert_expected_result(output)


def test_milestone_due_invalid_date():
    rv, output = execute("milestone due milestone1 <due>")
    assert rv == 2, output
    assert_expected_result(
        output,
        {
            "hint": datetime_format_hint(),
            "isohint": get_datetime_format_hint("iso8601"),
        },
    )


def test_milestone_completed_ok():
    """
    Tests the 'milestone completed' command in trac-admin.  This particular
    test passes valid arguments and checks for success.
    """
    execute(f'milestone completed milestone2 "{TEST_DATE}"')
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_completed_error_bad_milestone():
    """
    Tests the 'milestone completed' command in trac-admin.  This particular
    test tries to change the completed date on a milestone that does not
    exist.
    """
    rv, output = execute(f'milestone completed bad_milestone "{TEST_DATE}"')
    assert rv == 2, output
    assert_expected_result(output)


def test_milestone_completed_invalid_date():
    rv, output = execute("milestone completed milestone1 <com>")
    assert rv == 2, output
    assert_expected_result(
        output,
        {
            "hint": datetime_format_hint(),
            "isohint": get_datetime_format_hint("iso8601"),
        },
    )


def test_milestone_remove_ok():
    """
    Tests the 'milestone remove' command in trac-admin.  This particular
    test passes a valid argument and checks for success.
    """
    execute("milestone remove milestone3")
    rv, output = execute("milestone list")
    assert rv == 0, output
    assert_expected_result(output)


def test_milestone_remove_error_bad_milestone():
    """
    Tests the 'milestone remove' command in trac-admin.  This particular
    test tries to remove a milestone that does not exist.
    """
    rv, output = execute("milestone remove bad_milestone")
    assert rv == 2, output
    assert_expected_result(output)


# -- beyond Trac's tests


def test_expected_results_are_all_used():
    """Every case of ``console-tests.txt`` is played above."""
    assert len(EXPECTED_RESULTS) == 91
    assert set(EXPECTED_RESULTS) <= set(globals())


def test_resolution_commands():
    rv, output = execute("help resolution")
    assert rv == 0
    assert output.startswith(
        "resolution add <value>\n\n    Add a resolution value option\n"
    )
    assert execute("resolution add later") == (0, "")
    assert execute("resolution list")[1].splitlines()[-2:] == ["later", ""]


def test_ticket_type_help():
    rv, output = execute("help ticket_type")
    assert rv == 0
    assert output == (
        "ticket_type add <value>\n\n    Add a ticket type\n\n"
        "ticket_type change <value> <newvalue>\n\n    Change a ticket type\n\n"
        "ticket_type list\n\n    Show possible ticket types\n\n"
        "ticket_type order <value> up|down\n\n"
        "    Move a ticket type up or down in the list\n\n"
        "ticket_type remove <value>\n\n    Remove a ticket type\n\n"
    )


def test_help_of_one_subcommand_shows_all_paragraphs():
    rv, output = execute("help milestone due")
    assert rv == 0
    assert output.startswith(
        "milestone due <name> <due>\n\n    Set milestone due date\n\n"
        "    The <due> date must be specified in the"
    )


def test_order_invalid_direction():
    rv, output = execute("priority order major sideways")
    assert (rv, output) == (2, "Error: Invalid up/down value: sideways\n")


def test_milestone_rename_moves_tickets():
    ticket = insert_ticket(milestone="milestone1")
    execute("milestone rename milestone1 renamed")
    ticket.refresh_from_db()
    assert ticket["milestone"] == "renamed"


def test_disabled_provider():
    from tracjo.core.components import registry
    from tracjo.tickets.admin import ComponentAdminPanel

    registry.disable_component(ComponentAdminPanel)
    rv, output = execute("component list")
    assert rv == 2
    assert "the component ComponentAdminPanel is disabled" in output
