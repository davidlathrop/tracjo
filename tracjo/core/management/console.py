"""The interactive administration console, ``tracjo-admin console``
(ported from ``trac.admin.console``).

``trac-admin <env>`` without a command opens an interactive shell in which
the commands of ``trac-admin`` are typed without the environment:
``permission list``, ``help wiki``, with completion of the commands and of
their arguments. `TracjoAdmin` is that shell, for the environment of the
settings (``TRACJO_ENV_DIR``). The commands it runs are the management
commands of the Tracjo apps that implement the console protocol of
`tracjo.core.management.base` (`AdminCommandMixin`), run in the same
process, and ``initenv``.
"""

import cmd
import contextlib
import logging
import os
import shlex
import sys

from django.conf import settings
from django.core.management import call_command, get_commands, load_command_class
from django.core.management.base import CommandError
from django.db import close_old_connections

import tracjo
from tracjo.core.exceptions import TracError
from tracjo.utils.text import console_print, exception_to_unicode, levenshtein_distance
from tracjo.utils.translation import _, ngettext

from .base import AdminCommandError, AdminCommandMixin, print_doc

try:
    import readline
except ImportError:  # pragma: no cover
    readline = None

__all__ = ["TracjoAdmin", "get_console_commands"]

log = logging.getLogger(__name__)

#: The file keeping the history of the interactive console.
HISTORY_FILE = os.path.join("~", ".tracjo_admin_history")
HISTORY_LENGTH = 1000


def get_console_commands():
    """Return the commands that the console offers, as ``{name:
    app_name}``: the management commands of the Tracjo apps that implement
    the console protocol (`AdminCommandMixin`)."""
    commands = {}
    for name, app_name in sorted(get_commands().items()):
        if not app_name.startswith("tracjo"):
            continue
        try:
            command = load_command_class(app_name, name)
        except Exception as e:
            log.warning(
                "Command %s of %s cannot be loaded: %s",
                name,
                app_name,
                exception_to_unicode(e),
            )
            continue
        if isinstance(command, AdminCommandMixin):
            commands[name] = app_name
    return commands


class TracjoAdmin(cmd.Cmd):
    """The interactive console of ``tracjo-admin`` (Trac's ``TracAdmin``).

    `onecmd` runs one line and returns, when not `interactive`, its exit
    status: 0, or 2 after an error, as ``trac-admin <env> <command>``
    does. `run` starts the interactive loop.
    """

    intro = ""
    doc_header = f"Tracjo Admin Console {tracjo.__version__}\nAvailable Commands:\n"
    ruler = ""
    prompt = "Tracjo> "

    def __init__(self, env_dir=None, stdin=None, stdout=None, stderr=None):
        super().__init__(stdin=stdin, stdout=stdout)
        if stdin is not None:
            self.use_rawinput = False
        self.stderr = stderr if stderr is not None else sys.stderr
        self.interactive = False
        self.env_dir = os.fspath(env_dir or settings.TRACJO_ENV_DIR)
        self.prompt = f"Tracjo [{self.env_dir}]> "
        #: the file keeping the history of the commands, if any
        self.history_file = None
        self._commands = None
        self._needs_upgrade = None
        self._saved_delims = None

    # -- output

    def printout(self, *args, **kwargs):
        console_print(self.stdout, *args, **kwargs)

    def printerr(self, *args, **kwargs):
        console_print(self.stderr, *args, **kwargs)

    # -- the loop

    def emptyline(self):
        pass

    def onecmd(self, line):
        if self.interactive:
            line = line.replace("\\", "\\\\")
        try:
            rv = super().onecmd(line) or 0
        except SystemExit:
            raise
        except AdminCommandError as e:
            rv = 2
            if e.reported:
                rv = e.returncode or 2
            elif e.trac_error is not None:
                self.printerr(exception_to_unicode(e.trac_error))
            else:
                self.printerr(_("Error: %(msg)s", msg=str(e)))
                if e.show_usage:
                    self.printout()
                    self.do_help(e.cmd or shlex.split(line)[0])
        except CommandError as e:
            message = str(e)
            if not message.startswith("Error: "):
                message = _("Error: %(msg)s", msg=message)
            self.printerr(message)
            rv = 2
        except TracError as e:
            self.printerr(exception_to_unicode(e))
            rv = 2
        except Exception as e:
            self.printerr(exception_to_unicode(e))
            rv = 2
            log.error(
                "Exception in tracjo-admin command: %r%s",
                line,
                exception_to_unicode(e, traceback=True),
            )
        if not self.interactive:
            return rv
        return None

    def run(self):
        """Run the interactive loop until ``quit``, end of input or
        interruption; return the exit status."""
        self.interactive = True
        self.printout(
            _(
                "Welcome to tracjo-admin %(version)s\n"
                "Interactive Tracjo administration console.\n\n"
                "Type:  '?' or 'help' for help on commands.\n",
                version=tracjo.__version__,
            )
        )
        self._load_history()
        try:
            try:
                self.cmdloop()
            except KeyboardInterrupt:
                self.do_quit("")
        except SystemExit as e:
            return e.code or 0
        finally:
            self._save_history()
        return 0

    def preloop(self):
        if readline is not None and self.use_rawinput:
            # Complete paths, realm:id and option names as one word.
            self._saved_delims = delims = readline.get_completer_delims()
            for c in "-/:()\\":
                delims = delims.replace(c, "")
            readline.set_completer_delims(delims)

    def postloop(self):
        if self._saved_delims is not None:
            readline.set_completer_delims(self._saved_delims)
            self._saved_delims = None

    def _load_history(self):
        if readline is None or not self.history_file:
            return
        with contextlib.suppress(OSError):  # no history yet
            readline.read_history_file(self.history_file)
        readline.set_history_length(HISTORY_LENGTH)

    def _save_history(self):
        if readline is None or not self.history_file:
            return
        try:
            readline.write_history_file(self.history_file)
        except OSError as e:
            log.warning(
                "Cannot write the history file %s: %s",
                self.history_file,
                exception_to_unicode(e),
            )

    # -- the commands

    @property
    def commands(self):
        """The commands offered, ``{name: app_name}``."""
        if self._commands is None:
            self._commands = get_console_commands()
        return self._commands

    def load_command(self, name):
        """Return a new instance of the command `name`, or `None` if the
        console does not offer it."""
        app_name = self.commands.get(name)
        if app_name is None:
            return None
        return load_command_class(app_name, name)

    def needs_upgrade(self):
        from tracjo.core.env import needs_upgrade

        if self._needs_upgrade is None:
            self._needs_upgrade = needs_upgrade()
        return self._needs_upgrade

    def arg_tokenize(self, argstr):
        lex = shlex.shlex(argstr or "", posix=True)
        lex.whitespace_split = True
        lex.commenters = ""
        if os.name == "nt":
            lex.escape = ""
        try:
            return list(lex) or [""]
        except ValueError as e:  # No closing quotation
            raise AdminCommandError(str(e)) from e

    def word_complete(self, text, words):
        words = list({a for a in words if a.startswith(text)})
        if len(words) == 1:
            words[0] += " "  # Only one choice, skip to next arg
        return words

    # -- command dispatcher

    def get_command_help(self, args=()):
        """Return the ``(command, args, doc)`` tuples of the commands
        whose name starts with `args`, sorted: all of them without
        `args` (Trac's ``AdminCommandManager.get_command_help``)."""
        args = [arg for arg in args if arg]
        docs = []
        names = args[:1] or list(self.commands)
        for name in names:
            command = self.load_command(name)
            if command is not None:
                docs.extend(command.get_command_help(*args[1:]))
        docs.sort()
        return docs

    def complete_command(self, args, cmd_only=False):
        """Return the completions of the last of `args`, the words typed,
        the name of the command first."""
        if len(args) == 1:
            return list(self.commands)
        command = self.load_command(args[0])
        if command is None:
            return []
        return command.complete_command(args, cmd_only)

    def get_similar_commands(self, arg, n=5):
        if not arg:
            return []

        def score(cmd, arg):
            if cmd.startswith(arg):
                return 0
            return levenshtein_distance(cmd, arg) / float(len(cmd) + len(arg))

        similars = sorted((score(cmd, arg), cmd) for cmd in self.commands)
        similars = [cmd for val, cmd in similars if val <= 0.5]
        return similars[:n]

    def complete_line(self, text, line, cmd_only=False):
        try:
            args = self.arg_tokenize(line)
        except AdminCommandError:  # No closing quotation
            return []
        if line and line[-1] == " ":  # Space starts new argument
            args.append("")
        comp = []
        try:
            comp = self.complete_command(args, cmd_only)
        except Exception as e:
            self.printerr()
            self.printerr(_("Completion error: %(err)s", err=exception_to_unicode(e)))
            log.error(
                "tracjo-admin completion error: %s",
                exception_to_unicode(e, traceback=True),
            )
        if len(args) == 1:
            comp = list(comp)
            comp.extend(name[3:] for name in self.get_names() if name.startswith("do_"))
        try:
            return comp.complete(text)
        except AttributeError:
            return self.word_complete(text, comp)

    def completenames(self, text, line, begidx, endidx):
        return self.complete_line(text, line, True)

    def completedefault(self, text, line, begidx, endidx):
        return self.complete_line(text, line)

    def default(self, line):
        args = self.arg_tokenize(line)
        name = args[0]
        command = self.load_command(name)
        if command is None:
            raise AdminCommandError(_("Command not found"), show_usage=True)
        if name == "upgrade":
            self._needs_upgrade = None
        else:
            self._check_environment()
        try:
            return self.run_command(name, command, args[1:])
        finally:
            if name == "upgrade":
                self._needs_upgrade = None

    def _check_environment(self):
        from tracjo.core.env import is_initialized

        if self.needs_upgrade():
            self._needs_upgrade = None
            if not is_initialized():
                raise TracError(
                    _(
                        "The Tracjo environment in %(path)s is not "
                        "initialized. Run:\n\n  tracjo-admin initenv",
                        path=self.env_dir,
                    )
                )
            raise TracError(
                _(
                    "The Tracjo environment needs to be upgraded. Run:\n\n"
                    "  tracjo-admin upgrade"
                )
            )

    def run_command(self, name, command, args):
        """Run the management command `command`, named `name`, with the
        arguments `args`, in this process, as a request would: with fresh
        cached values and database connections."""
        from tracjo.core.cache import cache_manager
        from tracjo.core.config import config
        from tracjo.core.log import setup_log

        if "-h" in args or "--help" in args:
            words = [name, *[arg for arg in args if not arg.startswith("-")][:1]]
            return self.do_help(shlex.join(words))
        subcommand = self._subcommand(command, args)
        parser = command.create_parser("tracjo-admin", name)
        try:
            parser.parse_args(args)
        except CommandError as e:
            raise AdminCommandError(
                str(e).removeprefix("Error: "),
                show_usage=True,
                cmd=f"{name} {subcommand}" if subcommand else name,
            ) from e

        close_old_connections()
        cache_manager.reset_metadata()
        config.discard()
        setup_log()
        try:
            call_command(command, *args, stdout=self.stdout, stderr=self.stderr)
        finally:
            cache_manager.reset_metadata()
            config.discard()
            close_old_connections()
        return 0

    @staticmethod
    def _subcommand(command, args):
        """Return the subcommand that `args` start with, if any."""
        if not args or not isinstance(command, AdminCommandMixin):
            return None
        names = {
            parts[1]
            for parts in (cmd[0].split() for cmd in command.get_admin_commands())
            if len(parts) > 1
        }
        return args[0] if args[0] in names else None

    # -- Help

    _help_help = [("help", "", "Show documentation")]

    def all_docs(self):
        return self._help_help + self._help_initenv + self.get_command_help()

    def complete_help(self, text, line, begidx, endidx):
        return self.complete_line(text, line[5:], True)

    def do_help(self, line=None):
        arg = self.arg_tokenize(line)
        if arg[0]:
            doc = getattr(self, "_help_" + arg[0], None)
            if doc is None:
                doc = self.get_command_help(arg)
            if doc:
                print_doc(doc, self.stdout)
            else:
                self.printerr(
                    _(
                        "No documentation found for '%(cmd)s'. Use 'help' to "
                        "see the list of commands.",
                        cmd=" ".join(arg),
                    )
                )
                cmds = self.get_similar_commands(arg[0])
                if cmds:
                    self.printout("")
                    self.printout(
                        ngettext(
                            "Did you mean this?",
                            "Did you mean one of these?",
                            len(cmds),
                        )
                    )
                    for cmd_ in cmds:
                        self.printout("    " + cmd_)
        else:
            self.printout(
                _(
                    "tracjo-admin - The Tracjo Administration Console %(version)s",
                    version=tracjo.__version__,
                )
            )
            if not self.interactive:
                self.printout()
                self.printout(
                    _(
                        "Usage: tracjo-admin console [command [subcommand] "
                        "[option ...]]\n"
                    )
                )
                self.printout(
                    _(
                        "Invoking tracjo-admin console without command starts "
                        "interactive mode.\n"
                    )
                )
            print_doc(self.all_docs(), self.stdout, short=True)

    # -- Quit / EOF

    _help_quit = [("quit", "", "Exit the program")]
    _help_exit = _help_quit
    _help_EOF = _help_quit

    def do_quit(self, line):
        self.printout()
        sys.exit()

    do_exit = do_quit  # Alias
    do_EOF = do_quit  # Alias

    # -- Initenv

    _help_initenv = [
        (
            "initenv",
            "[projectname] [--no-default-data]",
            """Create and initialize a new environment

            Creates the environment directory (TRACJO_ENV_DIR), the
            database schema and the default data, and sets the project
            name if given. Run on an environment that exists, it applies
            the migrations that have not been applied and leaves the data
            alone.

            The optional argument --no-default-data leaves out the sample
            components, milestones, versions and reports; the default wiki
            pages are installed all the same, as in Trac.
            """,
        )
    ]

    def do_initenv(self, line):
        args = [arg for arg in self.arg_tokenize(line) if arg]
        command = load_command_class("tracjo.core", "initenv")
        try:
            return self.run_command("initenv", command, args)
        finally:
            self._needs_upgrade = None
