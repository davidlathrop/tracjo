"""Base classes for the management commands that make up ``tracjo-admin``.

Every command group of ``trac-admin`` (``permission``, ``wiki``,
``component``...) is a management command, and so is every command without
subcommands (``deploy``, ``hotcopy``). Besides being run as
``tracjo-admin <command> ...``, they are offered by the interactive console
(``tracjo-admin console``, `tracjo.core.management.console`), which asks
each command for its documentation and for the completions of what is being
typed, as ``trac-admin`` asks its ``IAdminCommandProvider`` components:

- `get_admin_commands` returns the commands in Trac's form, ``(command,
  args, doc, complete, execute)`` tuples: ``("component add", "<name>
  [owner]", "Add component", complete, execute)``;
- `get_command_help` and `complete_command` answer from them, as Trac's
  ``AdminCommandManager`` does.

Three base classes provide this:

`AdminCommand`
    A command without subcommands, whose syntax and documentation are given
    as Trac gives them: ``syntax = "<directory>"``, ``doc = '''Extract
    static resources...'''``; the arguments are parsed by argparse as usual
    (`add_arguments`).
`SubcommandCommand`
    A command whose subcommands are declared with argparse
    (`add_subcommands`) and carried out by ``do_<name>`` methods. The
    console takes their documentation from the parsers, and the completions
    of their arguments from optional ``complete_<name>(args)`` methods.
`TracAdminCommand`
    A command whose subcommands are declared in Trac's form, by the command
    or by a component (`provider`): the parsers, the documentation and the
    completions all come from the declarations.
"""

import argparse
import io
import re
import sys
import textwrap

from django.core.management.base import BaseCommand, CommandError, DjangoHelpFormatter

from tracjo.core.exceptions import TracError
from tracjo.utils.text import console_print, print_table
from tracjo.utils.translation import _

__all__ = [
    "AdminCommand",
    "AdminCommandError",
    "AdminCommandMixin",
    "CommandFailed",
    "SubcommandCommand",
    "TracAdminCommand",
    "admin_command_error",
    "format_arguments",
    "print_doc",
    "split_help_text",
]


class AdminCommandError(CommandError):
    """Raised when an admin command cannot be carried out (Trac's
    ``AdminCommandError``).

    As in Trac, `show_usage` asks the console to print the documentation
    of the command `cmd` (``"component add"``) after the error. When the
    error stands for a `TracError` raised by the code the command called
    (`admin_command_error`), `trac_error` is that error: the console prints
    it as ``trac-admin`` does, with its class (``ResourceNotFound:
    ...``).
    """

    #: Whether the command printed the error itself, as `CommandFailed`.
    reported = False

    def __init__(self, msg, *args, show_usage=False, cmd=None, **kwargs):
        super().__init__(msg, *args, **kwargs)
        self.show_usage = show_usage
        self.cmd = cmd
        self.trac_error = None


class CommandFailed(AdminCommandError):
    """The command failed after printing why, as ``trac-admin`` commands
    do when they return a non-zero status.

    Run from the command line, the command exits with `returncode` without
    printing anything more, and the console prints nothing either; called
    with ``call_command``, it raises this exception.
    """

    reported = True

    def __init__(self, message="", returncode=1):
        super().__init__(message, returncode=returncode)


def admin_command_error(error):
    """Return the `AdminCommandError` reporting a `TracError` that
    reached a command: ``raise admin_command_error(e) from e``."""
    wrapped = AdminCommandError(str(error))
    wrapped.trac_error = error
    return wrapped


# -- documentation, as trac-admin prints it


def split_help_text(text):
    """Split the documentation of a command into paragraphs, with their
    white space normalized (Trac's ``TracAdmin.split_help_text``)."""
    paragraphs = re.split(r"(?m)(?:^[ \t]*\n)+", text)
    return [re.sub(r"(?m)\s+", " ", each.strip()) for each in paragraphs]


def print_doc(docs, stream, short=False, long=False):
    """Print the documentation of commands, ``(command, args, doc)``
    tuples, as ``trac-admin`` prints it (Trac's ``TracAdmin.print_doc``):
    one line per command with `short`, else the synopsis and the first
    paragraph, and all the paragraphs for a single command or with
    `long`."""
    docs = [doc for doc in docs if doc[2]]
    if not docs:
        return
    if short:
        max_len = max(len(doc[0]) for doc in docs)
        for cmd, _args, doc in docs:
            paragraphs = split_help_text(doc)
            console_print(stream, f"{cmd.ljust(max_len)}  {paragraphs[0]}")
    else:
        for cmd, args, doc in docs:
            paragraphs = split_help_text(doc)
            console_print(stream, f"{cmd} {args}\n")
            console_print(stream, f"    {paragraphs[0]}\n")
            if (long or len(docs) == 1) and len(paragraphs) > 1:
                for paragraph in paragraphs[1:]:
                    console_print(
                        stream,
                        textwrap.fill(
                            paragraph,
                            79,
                            initial_indent="    ",
                            subsequent_indent="    ",
                        )
                        + "\n",
                    )


#: The options that `BaseCommand.create_parser` gives every command.
BASE_OPTIONS = frozenset(
    {
        "help",
        "version",
        "verbosity",
        "settings",
        "pythonpath",
        "traceback",
        "no_color",
        "force_color",
        "skip_checks",
    }
)


def format_arguments(parser):
    """Return the arguments that an argparse parser takes in Trac's
    syntax: ``<user> <action> [action] [...]`` for a positional argument
    ``user`` and one or more ``action``. The options a command adds come
    last (``[--no-database]``); the options common to all commands are
    left out."""
    positionals = []
    optionals = []
    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if action.option_strings:
            if action.dest in BASE_OPTIONS or action.help == argparse.SUPPRESS:
                continue
            flag = max(action.option_strings, key=len)
            if action.nargs == 0:
                optionals.append(f"[{flag}]")
            else:
                metavar = action.metavar or action.dest
                optionals.append(f"[{flag} {metavar}]")
            continue
        name = action.metavar or action.dest
        bare = name.removeprefix("<").removesuffix(">")
        if action.nargs is None or action.nargs == 1:
            positionals.append(f"<{bare}>")
        elif action.nargs == "?":
            positionals.append(f"[{bare}]")
        elif action.nargs == "*":
            positionals.extend([f"[{bare}]", "[...]"])
        elif action.nargs == "+":
            positionals.extend([f"<{bare}>", f"[{bare}]", "[...]"])
        elif isinstance(action.nargs, int):
            positionals.extend([f"<{bare}>"] * action.nargs)
        else:  # argparse.REMAINDER and the like
            positionals.append("[...]")
    return " ".join(positionals + optionals)


# -- the console protocol


class AdminCommandMixin:
    """What the commands of ``tracjo-admin`` share: the documentation and
    the completions that the interactive console asks them for, and the
    conversion of the `TracError` reaching them into an
    `AdminCommandError`."""

    @property
    def command_name(self):
        """The name of the command: the name of its module."""
        return type(self).__module__.rpartition(".")[2]

    def get_admin_commands(self):
        """Return the commands, as Trac's ``IAdminCommandProvider``
        declares them: ``(command, args, doc, complete, execute)``
        tuples, `command` starting with the name of this command.
        `complete` is `None` or a function taking the arguments typed so
        far and returning the possible values of the last one."""
        raise NotImplementedError

    def get_command_help(self, *args):
        """Return the ``(command, args, doc)`` tuples of the subcommands
        whose name starts with `args`, sorted (Trac's
        ``AdminCommandManager.get_command_help``): all of them without
        `args`."""
        commands = []
        for cmd in self.get_admin_commands():
            parts = cmd[0].split()
            if parts[1 : len(args) + 1] == list(args):
                commands.append(tuple(cmd[:3]))
        commands.sort()
        return commands

    def complete_command(self, args, cmd_only=False):
        """Return the completions of the last of `args`, the words typed
        so far, the name of the command first (Trac's
        ``AdminCommandManager.complete_command``):
        ``complete_command(["component", "chown", ""])``."""
        comp = []
        for cmd in self.get_admin_commands():
            parts = cmd[0].split()
            plen = min(len(parts), len(args) - 1)
            if args[:plen] != parts[:plen]:  # Prefix doesn't match
                continue
            elif len(args) <= len(parts):  # Command name
                comp.append(parts[len(args) - 1])
            elif not cmd_only:  # Arguments
                if cmd[3] is None:
                    return []
                return cmd[3](args[len(parts) :]) or []
        return comp

    def execute(self, *args, **options):
        try:
            return super().execute(*args, **options)
        except AdminCommandError as e:
            if e.reported and self._called_from_command_line:
                sys.exit(e.returncode)
            raise
        except TracError as e:
            raise admin_command_error(e) from e

    # -- output

    def print_table(self, data, headers=None, sep="  "):
        """Write `data` to the standard output as a text table."""
        buffer = io.StringIO()
        print_table(data, headers, sep, out=buffer)
        self.stdout.write(buffer.getvalue(), ending="")

    def printout(self, text=""):
        self.stdout.write(str(text))

    def printerr(self, text=""):
        self.stderr.write(str(text))


class _RawDescriptionHelpFormatter(
    DjangoHelpFormatter, argparse.RawDescriptionHelpFormatter
):
    """Django's help formatter, printing the description as it is."""


class AdminCommand(AdminCommandMixin, BaseCommand):
    """A command of ``tracjo-admin`` without subcommands, declared as Trac
    declares it::

        class Command(AdminCommand):
            syntax = "<backupdir> [--no-database]"
            doc = '''Make a hot backup copy of an environment

            The database is backed up to...'''

            def add_arguments(self, parser):
                parser.add_argument("backupdir")
                parser.add_argument("--no-database", action="store_true")

    The first paragraph of `doc` is the one-line help listed by the
    console. `complete` returns the completions of the last argument.
    """

    #: The arguments, in Trac's syntax; by default, the parser's.
    syntax = None
    #: The documentation, in Trac's form; its first paragraph is the short
    #: help.
    doc = ""

    @property
    def help(self):
        return "\n\n".join(
            textwrap.fill(paragraph, 79) for paragraph in split_help_text(self.doc)
        )

    def create_parser(self, prog_name, subcommand, **kwargs):
        # Keep the paragraphs of the documentation.
        kwargs.setdefault("formatter_class", _RawDescriptionHelpFormatter)
        return super().create_parser(prog_name, subcommand, **kwargs)

    def complete(self, args):
        """Return the completions of the last of `args`, the arguments
        typed so far."""
        return None

    def get_admin_commands(self):
        syntax = self.syntax
        if syntax is None:
            syntax = format_arguments(self.create_parser("tracjo-admin", ""))
        return [(self.command_name, syntax, self.doc, self.complete, None)]


class SubcommandCommand(AdminCommandMixin, BaseCommand):
    """A command made of subcommands, as in ``trac-admin``:
    ``tracjo-admin permission add joe WIKI_ADMIN``.

    Subclasses declare the subcommands in `add_subcommands` and implement
    each one as a ``do_<name>`` method receiving the parsed options as
    keyword arguments. The console lists each subcommand with the `help`
    of its parser, and documents it with the parser's `description`; an
    optional ``complete_<name>(args)`` method returns the completions of
    the last of `args`, the arguments typed so far. `subcommand_syntax`
    may give the arguments of a subcommand in Trac's syntax, where the
    parser's would differ (``{"added": "<repos> <rev> [rev] [...]"}``).
    """

    subcommand_syntax = {}

    def add_arguments(self, parser):
        subparsers = parser.add_subparsers(
            dest="subcommand", metavar="<subcommand>", required=True
        )
        self.add_subcommands(subparsers)

    def add_subcommands(self, subparsers):
        raise NotImplementedError

    def handle(self, *args, subcommand, **options):
        handler = getattr(self, "do_" + subcommand.replace("-", "_"))
        try:
            return handler(**options)
        except AdminCommandError:
            raise
        except TracError as e:
            raise admin_command_error(e) from e

    def get_admin_commands(self):
        name = self.command_name
        parser = self.create_parser("tracjo-admin", name)
        subparsers = next(
            action
            for action in parser._actions
            if isinstance(action, argparse._SubParsersAction)
        )
        helps = {action.dest: action.help for action in subparsers._choices_actions}
        commands = []
        for subname, subparser in subparsers.choices.items():
            short = helps.get(subname) or ""
            description = subparser.description or ""
            if not description:
                doc = short
            elif not short or description.lstrip().startswith(short):
                doc = description
            else:
                doc = f"{short}\n\n{description}"
            syntax = self.subcommand_syntax.get(subname)
            if syntax is None:
                syntax = format_arguments(subparser)
            complete = getattr(self, "complete_" + subname.replace("-", "_"), None)
            commands.append((f"{name} {subname}", syntax, doc, complete, None))
        return commands


class TracAdminCommand(SubcommandCommand):
    """A ``tracjo-admin`` command made of the subcommands declared in
    Trac's form, by the command (`get_admin_commands`) or by a component
    (`provider`, Trac's ``IAdminCommandProvider``)::

        class Command(TracAdminCommand):
            help = "Manage the components of the ticket system."
            provider = ComponentAdminPanel

    Each argument of a subcommand, ``<name>`` or ``[owner]`` in Trac's
    syntax, is a positional argument of the subcommand, optional if it is
    within brackets; ``[...]`` makes the argument before it take any
    number of values. The function carrying out the subcommand is called
    with the command (where it writes its output) and the arguments given.

    ``tracjo-admin help <command>`` prints the documentation of the
    subcommands as ``trac-admin help <command>`` does.
    """

    #: The component class declaring the subcommands.
    provider = None

    def get_admin_commands(self):
        """The subcommands, as ``(command, args, doc, complete, execute)``
        tuples."""
        return list(self.provider().get_admin_commands())

    def _subcommands(self):
        """The subcommands by name: ``{"add": (...)}``."""
        return {entry[0].split(" ", 1)[1]: entry for entry in self.get_admin_commands()}

    @staticmethod
    def _parse_syntax(args):
        """Return the arguments of a subcommand, ``(metavar, nargs)``
        pairs, from their syntax: ``<name> [owner]``."""
        arguments = []
        for arg in args.split():
            if arg == "[...]" and arguments:
                metavar, nargs = arguments[-1]
                arguments[-1] = (metavar, "*" if nargs == "?" else "+")
            else:
                optional = arg.startswith("[")
                arguments.append((arg.strip("[]"), "?" if optional else None))
        return arguments

    def add_subcommands(self, subparsers):
        for name, (_cmd, args, doc, _complete, _execute) in self._subcommands().items():
            paragraphs = split_help_text(doc)
            parser = subparsers.add_parser(
                name, help=paragraphs[0], description="\n\n".join(paragraphs)
            )
            for index, (metavar, nargs) in enumerate(self._parse_syntax(args)):
                parser.add_argument(f"arg{index}", metavar=metavar, nargs=nargs)

    def handle(self, *args, subcommand, **options):
        if self.provider is not None:
            from tracjo.core.components import registry

            if not registry.is_enabled(self.provider):
                raise AdminCommandError(
                    _(
                        "Command %(command)s is not available: the component "
                        "%(component)s is disabled.",
                        command=subcommand,
                        component=self.provider.__name__,
                    )
                )
        _cmd, cmd_args, _doc, _complete, execute = self._subcommands()[subcommand]
        values = []
        for index, (_metavar, nargs) in enumerate(self._parse_syntax(cmd_args)):
            value = options.get(f"arg{index}")
            if nargs in ("*", "+"):
                values.extend(value or ())
            else:
                values.append(value)
        while values and values[-1] is None:
            values.pop()  # the optional arguments that were not given
        try:
            return execute(self, *values)
        except AdminCommandError:
            raise
        except TracError as e:
            raise admin_command_error(e) from e

    def print_help(self, prog_name, subcommand, *args):
        """Print the documentation of the subcommands, as ``trac-admin help
        <command> [subcommand]`` does: ``tracjo-admin help component``."""
        buffer = io.StringIO()
        print_doc(self.get_command_help(*args), buffer)
        self.stdout.write(buffer.getvalue(), ending="")
