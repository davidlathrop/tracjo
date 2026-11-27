"""The ``console`` command: the interactive administration console of
``tracjo-admin`` (``trac-admin <env>`` without a command).

``tracjo-admin console`` starts it; ``tracjo-admin console <command>
[args...]`` runs one of its commands and exits with the status that
``trac-admin`` would: ``tracjo-admin console help`` lists the commands of
``trac-admin``.
"""

import argparse
import os
import shlex
import sys

from django.core.management.base import BaseCommand

from tracjo.core.management.base import CommandFailed
from tracjo.core.management.console import HISTORY_FILE, TracjoAdmin
from tracjo.utils.translation import _


class Command(BaseCommand):
    help = (
        "Start the interactive administration console (trac-admin's "
        "interactive mode), or run one of its commands: 'tracjo-admin "
        "console help' lists them."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "words",
            nargs=argparse.REMAINDER,
            metavar="command",
            help="Command to run instead of starting the interactive console",
        )

    def handle(self, words=(), **options):
        console = TracjoAdmin(
            stdout=getattr(self.stdout, "_out", self.stdout),
            stderr=getattr(self.stderr, "_out", self.stderr),
        )
        if words:
            rv = console.onecmd(shlex.join(words))
        else:
            console.history_file = os.path.expanduser(HISTORY_FILE)
            rv = console.run()
        if rv:
            if self._called_from_command_line:
                sys.exit(rv)
            raise CommandFailed(_("The command failed."), returncode=rv)
