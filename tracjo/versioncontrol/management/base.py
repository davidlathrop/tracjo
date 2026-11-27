"""What the ``repository`` and ``changeset`` commands share: failing the
way ``trac-admin`` does, after the errors have been printed."""

import re
import sys
import textwrap

from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.utils.translation import _

__all__ = ["ErrorsReported", "VersionControlCommand", "format_help"]


class ErrorsReported(AdminCommandError):
    """The command failed and printed why, as ``trac-admin`` does.

    Run from the command line, the command exits with status 2 without
    printing anything more; called with ``call_command``, it raises this
    exception, whose message repeats the errors.
    """

    # The interactive console does not print the errors again.
    reported = True

    def __init__(self, message):
        super().__init__(message, returncode=2)


def _split_help_text(text):
    """Split a help text into paragraphs of single-spaced text (Trac's
    ``TracAdmin.split_help_text``)."""
    paragraphs = re.split(r"(?m)(?:^[ \t]*\n)+", text)
    return [re.sub(r"(?m)\s+", " ", each.strip()) for each in paragraphs]


def format_help(cmd, args, doc):
    """Return the help of a command as ``trac-admin help <cmd>`` prints it:
    the synopsis, then each paragraph of the documentation indented and
    wrapped at 79 columns."""
    paragraphs = _split_help_text(doc)
    lines = [f"{cmd} {args}\n", f"    {paragraphs[0]}\n"]
    for paragraph in paragraphs[1:]:
        lines.append(
            textwrap.fill(
                paragraph, 79, initial_indent="    ", subsequent_indent="    "
            )
            + "\n"
        )
    return "".join(line + "\n" for line in lines)


class VersionControlCommand(SubcommandCommand):
    """Base class of the version control commands."""

    def execute(self, *args, **options):
        try:
            return super().execute(*args, **options)
        except ErrorsReported as e:
            if self._called_from_command_line:
                sys.exit(e.returncode)
            raise

    def invalid_arguments(self, cmd, args, doc):
        """Answer as ``trac-admin`` does when a command is given the wrong
        number of arguments: print the error and the help of the command,
        then fail."""
        message = _("Invalid arguments")
        self.stderr.write(_("Error: %(msg)s", msg=message))
        self.stdout.write("")
        self.stdout.write(format_help(cmd, args, doc), ending="")
        raise ErrorsReported(message)

    def report_errors(self, errors):
        """Print `errors` on the standard error and fail, if there are
        any."""
        for error in errors:
            self.stderr.write(error)
        if errors:
            raise ErrorsReported("\n".join(errors))
