"""The interactive console of ``tracjo-admin`` (``TracadminTestCase`` and
``TracAdminNoEnvTestCase`` of ``trac/admin/tests/console.py``), the
``tracjo-admin`` entry point and the ``[[TracAdminHelp]]`` macro
(``TracAdminHelpMacroTestCase``; the macro's own tests are in
``tracjo/admin/tests/test_console.py``).

`execute` runs a line the way Trac's tests run ``trac-admin``: through
``onecmd``, the standard output and error going to the same buffer.

Not ported: ``TracAdminNoEnvTestCase.test_help``, which checks that
``trac-admin`` without an environment offers only ``help`` and
``initenv``. There is no such mode: ``tracjo-admin console`` always works
on the environment of the settings (``TRACJO_ENV_DIR``), one per
deployment, and lists all its commands.
"""

import io
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

import tracjo
from tracjo.admin.console import TracAdminHelpMacro
from tracjo.core.management import console as console_module
from tracjo.core.management.base import AdminCommand, TracAdminCommand
from tracjo.core.management.console import TracjoAdmin, get_console_commands
from tracjo.tickets import models as ticket_models
from tracjo.wiki.formatter import MacroError

pytestmark = pytest.mark.django_db

HERE = Path(__file__).resolve().parent
STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)

HELP_OK = """\
tracjo-admin - The Tracjo Administration Console %(version)s

Usage: tracjo-admin console [command [subcommand] [option ...]]

Invoking tracjo-admin console without command starts interactive mode.

help                   Show documentation
initenv                Create and initialize a new environment
attachment add         Attach a file to a resource
attachment export      Export an attachment from a resource to file or stdout
attachment list        List attachments of a resource
attachment move        Rename or move an attachment to another resource
attachment remove      Remove an attachment from a resource
changeset added        Notify trac about changesets added to a repository
changeset modified     Notify trac about changesets modified in a repository
component add          Add component
component chown        Change component owner
component list         Show components
component remove       Remove component
component rename       Rename component
config get             Get the value of the given option
config remove          Remove the specified option or section
config set             Set the value for the given option
convert_db             Convert database
deploy                 Extract static resources from Tracjo and all plugins
hotcopy                Make a hot backup copy of an environment
mcp add_token          Create a personal token for a user, and print it
mcp list               List the tokens and the applications that have access
mcp revoke             Revoke the access with the given ids (see 'list')
mcp serve              Serve one user over the standard streams
milestone add          Add milestone
milestone completed    Set milestone complete date
milestone due          Set milestone due date
milestone list         Show milestones
milestone remove       Remove milestone
milestone rename       Rename milestone
permission add         Add a new permission rule
permission export      Export permission rules to a file or stdout as CSV
permission import      Import permission rules from a file or stdin as CSV
permission list        List permission rules
permission remove      Remove a permission rule
priority add           Add a priority value option
priority change        Change a priority value
priority list          Show possible ticket priorities
priority order         Move a priority value up or down in the list
priority remove        Remove a priority value
repository add         Add a source repository
repository alias       Create an alias for a repository
repository list        List source repositories
repository remove      Remove a source repository
repository resync      Re-synchronize trac with repositories
repository set         Set an attribute of a repository
repository sync        Resume synchronization of repositories
resolution add         Add a resolution value option
resolution change      Change a resolution value
resolution list        Show possible ticket resolutions
resolution order       Move a resolution value up or down in the list
resolution remove      Remove a resolution value
session add            Create a session for the given sid
session delete         Delete the session of the specified sid
session list           List the name and email for the given sids
session purge          Purge anonymous sessions older than given age or date
session set            Set the name or email attribute of the given sid
severity add           Add a severity value option
severity change        Change a severity value
severity list          Show possible ticket severities
severity order         Move a severity value up or down in the list
severity remove        Remove a severity value
ticket remove          Remove ticket
ticket remove_comment  Remove ticket comment
ticket_type add        Add a ticket type
ticket_type change     Change a ticket type
ticket_type list       Show possible ticket types
ticket_type order      Move a ticket type up or down in the list
ticket_type remove     Remove a ticket type
upgrade                Upgrade database to current version
version add            Add version
version list           Show versions
version remove         Remove version
version rename         Rename version
version time           Set version date
wiki dump              Export wiki pages to files named by title
wiki export            Export wiki page to file or stdout
wiki import            Import wiki page from file or stdin
wiki list              List wiki pages
wiki load              Import wiki pages from files
wiki remove            Remove wiki page
wiki rename            Rename wiki page
wiki replace           Replace content of wiki pages from files (DANGEROUS!)
wiki upgrade           Upgrade default wiki pages to current version
"""


@pytest.fixture
def admin():
    buffer = io.StringIO()
    return TracjoAdmin(stdout=buffer, stderr=buffer)


def execute(admin, line):
    """Run `line` in the console: return the exit status and the output,
    without trailing spaces."""
    buffer = admin.stdout
    buffer.seek(0)
    buffer.truncate()
    rv = admin.onecmd(line)
    return rv, STRIP_TRAILING_SPACE.sub("", buffer.getvalue())


def add_components(*names):
    for name in names:
        component = ticket_models.Component()
        component.name = name
        component.owner = "somebody"
        component.insert()


# -- help (Trac's test_help_ok and TracAdminNoEnvTestCase)


def test_help_ok(admin):
    rv, output = execute(admin, "help")
    assert rv == 0, output
    assert output == HELP_OK % {"version": tracjo.__version__}
    assert all(len(line) < 80 for line in output.split("\n")), (
        "Lines should be less than 80 characters in length."
    )


def test_help_interactive_has_no_usage(admin):
    admin.interactive = True
    admin.onecmd("help")
    output = admin.stdout.getvalue()
    assert "Usage:" not in output
    assert output.splitlines()[1:3] == [
        "help                   Show documentation",
        "initenv                Create and initialize a new environment",
    ]


def test_help_question_mark(admin):
    assert execute(admin, "?") == execute(admin, "help")


def test_help_with_nocmd(admin):
    _rv, output = execute(admin, "help nocmd")
    assert output.splitlines() == [
        "No documentation found for 'nocmd'. Use 'help' to see the list of commands."
    ]


def test_help_suggests_similar_commands(admin):
    _rv, output = execute(admin, "help compnent")
    assert output.splitlines()[:4] == [
        "No documentation found for 'compnent'. Use 'help' to see the list of "
        "commands.",
        "",
        "Did you mean one of these?",
        "    component",
    ]
    _rv, output = execute(admin, "help wikki")
    assert output.splitlines()[2:] == ["Did you mean this?", "    wiki"]


def test_help_command_group(admin):
    rv, output = execute(admin, "help component")
    assert rv == 0
    assert output == (
        "component add <name> [owner]\n\n    Add component\n\n"
        "component chown <name> <owner>\n\n    Change component owner\n\n"
        "component list \n\n    Show components\n\n".replace(" \n", "\n")
        + "component remove <name>\n\n    Remove component\n\n"
        "component rename <name> <newname>\n\n    Rename component\n\n"
    )


def test_help_subcommand_has_all_paragraphs(admin):
    _rv, output = execute(admin, "help wiki dump")
    assert output == (
        "wiki dump <directory> [page] [...]\n\n"
        "    Export wiki pages to files named by title\n\n"
        "    Individual wiki page names can be specified after the directory. "
        "A name\n"
        "    ending with a * means that all wiki pages starting with that prefix "
        "should\n"
        "    be dumped. If no name is specified, all wiki pages are dumped.\n\n"
    )


def test_help_argparse_command_syntax(admin):
    _rv, output = execute(admin, "help permission add")
    assert output == (
        "permission add <user> <action> [action] [...]\n\n"
        "    Add a new permission rule\n\n"
    )
    _rv, output = execute(admin, "help session add")
    assert output.splitlines()[0] == "session add <sid[:0|1]> [name] [email]"
    _rv, output = execute(admin, "help changeset modified")
    assert output.splitlines()[0] == "changeset modified <repos> <rev> [rev] [...]"


def test_help_environment_commands(admin):
    _rv, output = execute(admin, "help hotcopy")
    assert output == (
        "hotcopy <backupdir> [--no-database]\n\n"
        "    Make a hot backup copy of an environment\n\n"
        "    The database is backed up to the 'db' directory of the destination, "
        "unless\n"
        "    the --no-database option is specified.\n\n"
    )
    for name, syntax in (
        ("deploy", "deploy <directory>"),
        ("upgrade", "upgrade [--no-backup]"),
        ("convert_db", "convert_db <dburi>"),
        ("initenv", "initenv [projectname] [--no-default-data]"),
        ("quit", "quit"),
    ):
        _rv, output = execute(admin, f"help {name}")
        assert output.splitlines()[0].rstrip() == syntax


def test_help_option_of_a_command(admin):
    assert execute(admin, "component add --help") == execute(
        admin, "help component add"
    )


# -- running commands


def test_command_output(admin):
    add_components("component1", "component2")
    rv, output = execute(admin, "component list")
    assert rv == 0
    assert output == (
        "\nName        Owner\n"
        "--------------------\n"
        "component1  somebody\n"
        "component2  somebody\n\n"
    )


def test_command_changes_and_quoting(admin):
    rv, output = execute(admin, 'component add "new component" joe')
    assert (rv, output) == (0, "")
    assert ticket_models.Component.fetch("new component").owner == "joe"
    rv, output = execute(admin, "config set project name 'A project'")
    rv, output = execute(admin, "config get project name")
    assert (rv, output) == (0, "A project\n")


def test_version_command(admin):
    rv, output = execute(admin, "version add 9.9")
    assert rv == 0, output
    assert ticket_models.Version.fetch("9.9").name == "9.9"


def test_backslashes_are_kept_in_interactive_mode(admin):
    admin.interactive = True
    admin.onecmd(r"component add C:\path\name")
    assert ticket_models.Component.fetch(r"C:\path\name").name == r"C:\path\name"


# -- errors (printed without leaving the console)


def test_trac_error_printed_with_its_class(admin):
    rv, output = execute(admin, "component remove nope")
    assert (rv, output) == (2, "ResourceNotFound: Component nope does not exist.\n")


def test_admin_command_error(admin):
    rv, output = execute(admin, "ticket remove x")
    assert (rv, output) == (2, "Error: <ticket#> must be a number\n")


def test_invalid_arguments_print_the_usage(admin):
    rv, output = execute(admin, "component add")
    assert rv == 2
    assert output == (
        "Error: the following arguments are required: <name>\n\n"
        "component add <name> [owner]\n\n"
        "    Add component\n\n"
    )
    rv, output = execute(admin, "component")
    assert rv == 2
    assert output.startswith(
        "Error: the following arguments are required: <subcommand>\n\n"
        "component add <name> [owner]\n\n"
    )


def test_errors_reported_by_the_command_are_not_repeated(admin):
    rv, output = execute(admin, "changeset added")
    assert rv == 2
    assert output.startswith(
        "Error: Invalid arguments\n\nchangeset added <repos> <rev> [rev] [...]\n"
    )
    assert output.count("Invalid arguments") == 1


def test_command_not_found(admin):
    rv, output = execute(admin, "nosuch arg")
    assert rv == 2
    assert output == (
        "Error: Command not found\n\n"
        "No documentation found for 'nosuch'. Use 'help' to see the list of "
        "commands.\n"
    )


def test_django_commands_are_not_offered(admin):
    rv, output = execute(admin, "migrate")
    assert rv == 2
    assert output.startswith("Error: Command not found\n")
    assert "migrate" not in get_console_commands()
    assert "console" not in get_console_commands()


def test_no_closing_quotation(admin):
    rv, output = execute(admin, "wiki export 'WikiStart")
    assert (rv, output) == (2, "Error: No closing quotation\n")


def test_unexpected_error_is_printed_and_logged(admin, monkeypatch, caplog):
    def fail(self, console):
        raise ValueError("boom")

    monkeypatch.setattr(
        "tracjo.tickets.admin.ComponentAdminPanel._do_list", fail, raising=True
    )
    with caplog.at_level(logging.ERROR, logger="tracjo"):
        rv, output = execute(admin, "component list")
    assert (rv, output) == (2, "ValueError: boom\n")
    assert "Exception in tracjo-admin command: 'component list'" in caplog.text


def test_errors_do_not_leave_the_interactive_console(admin):
    admin.stdin = io.StringIO("component remove nope\ncomponent add c9\nquit\n")
    admin.use_rawinput = False
    assert admin.run() == 0
    output = admin.stdout.getvalue()
    assert "ResourceNotFound: Component nope does not exist." in output
    assert ticket_models.Component.fetch("c9").name == "c9"


def test_environment_needing_an_upgrade(admin, monkeypatch):
    monkeypatch.setattr("tracjo.core.env.needs_upgrade", lambda: True)
    rv, output = execute(admin, "component list")
    assert (rv, output) == (
        2,
        "TracError: The Tracjo environment needs to be upgraded. Run:\n\n"
        "  tracjo-admin upgrade\n",
    )


def test_environment_not_initialized(admin, monkeypatch):
    monkeypatch.setattr("tracjo.core.env.needs_upgrade", lambda: True)
    monkeypatch.setattr("tracjo.core.env.is_initialized", lambda: False)
    rv, output = execute(admin, "wiki list")
    assert rv == 2
    assert output.startswith("TracError: The Tracjo environment in ")
    assert output.endswith("is not initialized. Run:\n\n  tracjo-admin initenv\n")


# -- quit, exit, EOF


@pytest.mark.parametrize("line", ["quit", "exit", "EOF"])
def test_quit(admin, line):
    with pytest.raises(SystemExit) as excinfo:
        admin.onecmd(line)
    assert not excinfo.value.code
    assert admin.stdout.getvalue() == "\n"


def test_interactive_loop(admin):
    add_components("component1")
    admin.stdin = io.StringIO("component list\n\nhelp ticket\n")  # then EOF
    admin.use_rawinput = False
    assert admin.run() == 0
    output = admin.stdout.getvalue()
    prompt = f"Tracjo [{admin.env_dir}]> "
    assert output.startswith(
        f"Welcome to tracjo-admin {tracjo.__version__}\n"
        "Interactive Tracjo administration console.\n\n"
        "Type:  '?' or 'help' for help on commands.\n\n" + prompt
    )
    assert "component1  somebody" in output
    assert "ticket remove <ticket#>" in output
    assert output.endswith(prompt + "\n")
    assert output.count(prompt) == 4


def test_keyboard_interrupt_quits(admin, monkeypatch):
    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(admin, "cmdloop", interrupt)
    assert admin.run() == 0


def test_history_file(admin, tmp_path):
    if console_module.readline is None:
        pytest.skip("no readline")
    history = tmp_path / "history"
    admin.history_file = str(history)
    admin.stdin = io.StringIO("quit\n")
    admin.use_rawinput = False
    admin.run()
    assert history.exists()


# -- completion


def complete(admin, line, monkeypatch):
    """Return the completions that readline would offer for `line`, the
    cursor being at its end, through `cmd.Cmd.complete`."""
    readline = pytest.importorskip("readline")
    begidx = len(line) - len(re.split(r"[ \t]", line)[-1])
    monkeypatch.setattr(readline, "get_line_buffer", lambda: line)
    monkeypatch.setattr(readline, "get_begidx", lambda: begidx)
    monkeypatch.setattr(readline, "get_endidx", lambda: len(line))
    text = line[begidx:]
    results = []
    state = 0
    while (result := admin.complete(text, state)) is not None:
        results.append(result)
        state += 1
    return sorted(results)


def test_complete_command_names(admin, monkeypatch):
    assert complete(admin, "comp", monkeypatch) == ["component "]
    assert complete(admin, "ticket", monkeypatch) == ["ticket", "ticket_type"]
    names = complete(admin, "", monkeypatch)
    for name in ("help", "quit", "exit", "initenv", "deploy", "hotcopy", "wiki"):
        assert name in names
    assert complete(admin, "hot", monkeypatch) == ["hotcopy "]


def test_complete_subcommands(admin, monkeypatch):
    assert complete(admin, "component ", monkeypatch) == [
        "add",
        "chown",
        "list",
        "remove",
        "rename",
    ]
    assert complete(admin, "component ch", monkeypatch) == ["chown "]
    assert complete(admin, "wiki im", monkeypatch) == ["import "]


def test_complete_arguments(admin, monkeypatch):
    add_components("component1", "component2", "other")
    assert complete(admin, "component chown comp", monkeypatch) == [
        "component1",
        "component2",
    ]
    assert complete(admin, "component remove o", monkeypatch) == ["other "]
    assert complete(admin, "priority order major ", monkeypatch) == ["down", "up"]
    # A command without completion of its arguments.
    assert complete(admin, "component list ", monkeypatch) == []
    assert complete(admin, "deploy ", monkeypatch) == []


def test_complete_arguments_of_argparse_commands(admin, monkeypatch):
    call_command("permission", "add", "joe", "WIKI_VIEW")
    assert complete(admin, "permission add j", monkeypatch) == ["joe "]
    actions = complete(admin, "permission add joe WIKI_", monkeypatch)
    assert "WIKI_ADMIN" in actions
    assert "WIKI_VIEW" not in actions  # already granted
    assert complete(admin, "permission remove joe ", monkeypatch) == ["WIKI_VIEW "]
    assert complete(admin, "config get proj", monkeypatch) == ["project "]
    assert "name" in complete(admin, "config set project ", monkeypatch)
    assert complete(admin, "session set ", monkeypatch) == [
        "default_handler",
        "email",
        "name",
    ]
    assert complete(admin, "attachment list wi", monkeypatch) == ["wiki:"]


def test_complete_paths(admin, monkeypatch, tmp_path):
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "Page1").write_text("x")
    monkeypatch.chdir(tmp_path)
    assert complete(admin, "wiki load pa", monkeypatch) == ["pages/"]
    assert complete(admin, "wiki load pages/P", monkeypatch) == ["pages/Page1 "]


def test_complete_help(admin, monkeypatch):
    assert complete(admin, "help comp", monkeypatch) == ["component "]
    assert complete(admin, "help component ", monkeypatch) == [
        "add",
        "chown",
        "list",
        "remove",
        "rename",
    ]


def test_completion_error_is_printed(admin, monkeypatch):
    def fail(self, args):
        raise RuntimeError("oops")

    monkeypatch.setattr("tracjo.tickets.admin.ComponentAdminPanel._complete_name", fail)
    assert admin.completedefault("", "component remove ", 17, 17) == []
    assert "Completion error: RuntimeError: oops" in admin.stdout.getvalue()


# -- the commands share TracAdminCommand


def test_ticket_commands_use_the_shared_base():
    from django.core.management import load_command_class

    for name in (
        "component",
        "milestone",
        "version",
        "priority",
        "resolution",
        "severity",
        "ticket_type",
        "ticket",
    ):
        assert isinstance(load_command_class("tracjo.tickets", name), TracAdminCommand)


def test_trac_admin_command_declared_by_the_command(capsys):
    class Command(TracAdminCommand):
        provider = None

        def get_admin_commands(self):
            yield (
                "demo echo",
                "<word> [more] [...]",
                "Echo words\n\n            Prints the words.",
                None,
                self._do_echo,
            )

        def _do_echo(self, console, word, *more):
            console.printout(" ".join([word, *more]))

    Command.__module__ = "tests.demo"
    out = io.StringIO()
    call_command(Command(), "echo", "a", "b", "c", stdout=out)
    assert out.getvalue() == "a b c\n"
    out = io.StringIO()
    call_command(Command(), "echo", "a", stdout=out)
    assert out.getvalue() == "a\n"
    assert Command().get_command_help() == [
        (
            "demo echo",
            "<word> [more] [...]",
            "Echo words\n\n            Prints the words.",
        )
    ]
    with pytest.raises(CommandError):
        call_command(Command(), "echo")


# -- the console command and the entry point


def test_console_command_runs_one_line():
    out = io.StringIO()
    call_command("console", "config", "get", "project", "name", stdout=out)
    assert out.getvalue() == "My Project\n"


def test_console_command_failure():
    out = io.StringIO()
    with pytest.raises(CommandError) as excinfo:
        call_command("console", "ticket", "remove", "x", stdout=out, stderr=out)
    assert excinfo.value.returncode == 2
    assert out.getvalue() == "Error: <ticket#> must be a number\n"


def _run_entry_point(args, env_dir, **env):
    """Run ``tracjo-admin`` in a child process with the test settings."""
    script = (
        "import sys\n"
        "from tracjo.console import main\n"
        f"main(['tracjo-admin', *{list(args)!r}])\n"
    )
    environ = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    environ.update(
        DJANGO_SETTINGS_MODULE="tracjo.conf.test_settings",
        TRACJO_ENV_DIR=str(env_dir),
        **env,
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=environ,
        cwd=str(HERE.parents[2]),
        check=False,
    )


def test_entry_point_usage(tmp_path):
    proc = _run_entry_point([], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith(
        f"tracjo-admin - The Tracjo Administration Console {tracjo.__version__}\n"
    )
    assert "tracjo-admin console " in proc.stdout
    assert "tracjo-admin help " in proc.stdout
    assert str(tmp_path) in proc.stdout


def test_entry_point_keeps_django_help(tmp_path):
    proc = _run_entry_point(["help"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "Type 'tracjo-admin help <subcommand>'" in proc.stdout
    assert "    console\n" in proc.stdout
    assert "    shell\n" in proc.stdout


def test_entry_point_console_help(tmp_path):
    proc = _run_entry_point(["console", "help"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "wiki upgrade           Upgrade default wiki pages" in proc.stdout


def test_run_help_with_arguments():
    """``tracjo-admin console help`` (Trac's ``trac-admin help``), and with
    an argument holding a quote."""
    out = io.StringIO()
    call_command("console", "help", stdout=out, stderr=out)
    assert "Usage: tracjo-admin console" in out.getvalue()
    out = io.StringIO()
    call_command("console", "help", "foo'bar", stdout=out, stderr=out)
    assert "No closing quotation" not in out.getvalue()
    assert "No documentation found for 'foo'bar'" in out.getvalue()


def test_run_cmd_with_env_path(tmp_path):
    """The same through the entry point, the environment path
    (``TRACJO_ENV_DIR``) naming no environment (Trac's ``trac-admin
    notfound-tracenv help``)."""
    env_dir = tmp_path / "notfound-tracenv"
    proc = _run_entry_point(["console", "help"], env_dir)
    assert "Usage: tracjo-admin console" in proc.stdout
    proc = _run_entry_point(["console", "help", "foo'bar"], env_dir)
    output = proc.stdout + proc.stderr
    assert "No closing quotation" not in output
    assert "No documentation found for 'foo'bar'" in output


def test_entry_point_console_exit_status(tmp_path):
    proc = _run_entry_point(["console", "nosuch"], tmp_path)
    assert proc.returncode == 2
    assert proc.stderr.startswith("Error: Command not found\nNo documentation")
    assert "CommandFailed" not in proc.stderr


def test_entry_point_applies_logging_options(tmp_path):
    """The [logging] options apply to the commands (`setup_log`): here,
    the log file receives the startup message."""
    log_file = tmp_path / "admin.log"
    script = (
        "import django\n"
        "django.setup()\n"
        "from django.core.management import call_command\n"
        "call_command('migrate', verbosity=0)\n"
        "from tracjo.core.config import config\n"
        "config.set('logging', 'log_type', 'file')\n"
        f"config.set('logging', 'log_file', {str(log_file)!r})\n"
        "config.save()\n"
        "from tracjo.console import main\n"
        "main(['tracjo-admin', 'config', 'get', 'logging', 'log_type'])\n"
    )
    environ = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    environ.update(
        DJANGO_SETTINGS_MODULE="tracjo.conf.test_settings",
        TRACJO_ENV_DIR=str(tmp_path),
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=environ,
        cwd=str(HERE.parents[2]),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "file\n"
    assert "environment startup" in log_file.read_text()


# -- the [[TracAdminHelp]] macro (Trac's TracAdminHelpMacroTestCase)


@pytest.fixture
def unicode_help_command(monkeypatch):
    """A command whose help has non-ASCII characters, offered by the
    console."""

    class Command(AdminCommand):
        command_name = "unicode-help"
        doc = "Hélp text with unicöde charàcters"

    load_command = TracjoAdmin.load_command

    def load(self, name):
        return Command() if name == "unicode-help" else load_command(self, name)

    monkeypatch.setattr(TracjoAdmin, "load_command", load)
    return Command


def test_unicode_help(unicode_help_command):
    macro = TracAdminHelpMacro()
    text = str(macro.expand_macro(None, None, "unicode-help"))
    assert unicode_help_command.doc in text


def test_invalid_command():
    macro = TracAdminHelpMacro()
    with pytest.raises(MacroError) as excinfo:
        macro.expand_macro(None, None, "copystatic")
    assert str(excinfo.value) == 'Unknown trac-admin command "copystatic"'
