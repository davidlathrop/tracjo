"""The ``[[TracAdminHelp]]`` macro (ported from ``trac.admin.console``):
the help of the commands of the administration console in wiki pages.

The console itself, ``tracjo-admin console``, is
`tracjo.core.management.console`.
"""

import io

from tracjo.utils.html import tag
from tracjo.utils.translation import _, cleandoc_
from tracjo.wiki.formatter import MacroError
from tracjo.wiki.macros import WikiMacroBase

__all__ = ["TracAdminHelpMacro"]


class TracAdminHelpMacro(WikiMacroBase):
    _domain = "messages"
    _description = cleandoc_(
        """
    Display help for trac-admin commands.

    Examples:
    {{{
    [[TracAdminHelp]]               # all commands
    [[TracAdminHelp(wiki)]]         # all wiki commands
    [[TracAdminHelp(wiki export)]]  # the "wiki export" command
    [[TracAdminHelp(upgrade)]]      # the upgrade command
    }}}
    """
    )

    def expand_macro(self, formatter, name, content, args=None):
        from tracjo.core.management.base import print_doc
        from tracjo.core.management.console import TracjoAdmin

        admin = TracjoAdmin()
        if content:
            arg = content.strip().split()
            doc = getattr(TracjoAdmin, "_help_" + arg[0], None)
            if doc is None:
                doc = admin.get_command_help(arg)
            if not doc:
                raise MacroError(
                    _('Unknown trac-admin command "%(command)s"', command=content)
                )
        else:
            doc = admin.all_docs()
        buf = io.StringIO()
        print_doc(doc, buf, long=True)
        return tag.pre(buf.getvalue(), class_="wiki")
