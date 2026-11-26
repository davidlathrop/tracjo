"""Base classes for the management commands that make up ``tracjo-admin``."""

import io

from django.core.management.base import BaseCommand, CommandError

from tracjo.core.exceptions import TracError
from tracjo.utils.text import print_table

__all__ = ["AdminCommandError", "SubcommandCommand"]


class AdminCommandError(CommandError):
    """Raised when an admin command cannot be carried out (Trac's
    ``AdminCommandError``)."""


class SubcommandCommand(BaseCommand):
    """A command made of subcommands, as in ``trac-admin``:
    ``tracjo-admin permission add joe WIKI_ADMIN``.

    Subclasses declare the subcommands in `add_subcommands` and implement
    each one as a ``do_<name>`` method receiving the parsed options as
    keyword arguments.
    """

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
            raise AdminCommandError(str(e)) from e

    def print_table(self, data, headers=None, sep="  "):
        """Write `data` to the standard output as a text table."""
        buffer = io.StringIO()
        print_table(data, headers, sep, out=buffer)
        self.stdout.write(buffer.getvalue(), ending="")

    def printout(self, text=""):
        self.stdout.write(str(text))
