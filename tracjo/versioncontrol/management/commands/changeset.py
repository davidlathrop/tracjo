"""The ``changeset`` command: the entry points of the hooks of the version
control systems (Trac's ``changeset added`` and ``changeset modified``).

A Subversion post-commit hook, for example, runs::

    tracjo-admin changeset added "$REPOS" "$REV"
"""

import logging

from tracjo.core.exceptions import TracError
from tracjo.utils.text import exception_to_unicode
from tracjo.versioncontrol.api import (
    DbRepositoryProvider,
    RepositoryManager,
    is_default,
)
from tracjo.versioncontrol.management.base import VersionControlCommand

log = logging.getLogger(__name__)

ADDED_DOC = """Notify trac about changesets added to a repository

This command should be called from a post-commit hook. It will
trigger a cache update and notify components about the addition.
"""

MODIFIED_DOC = """Notify trac about changesets modified in a repository

This command should be called from a post-revprop hook after
revision properties like the commit message, author or date
have been changed. It will trigger a cache update for the given
revisions and notify components about the change.
"""

ARGS = "<repos> <rev> [rev] [...]"


class Command(VersionControlCommand):
    help = "Notify Tracjo about changesets added to or modified in a repository."
    subcommand_syntax = {"added": ARGS, "modified": ARGS}

    def add_subcommands(self, subparsers):
        for name, doc in (("added", ADDED_DOC), ("modified", MODIFIED_DOC)):
            parser = subparsers.add_parser(
                name, help=doc.splitlines()[0], description=doc
            )
            # Optional for the parser: a missing argument is reported as
            # trac-admin reports it (see `VersionControlCommand`).
            parser.add_argument("repos", nargs="?", metavar="<repos>")
            parser.add_argument("revs", nargs="*", metavar="<rev>")

    def complete_added(self, args):
        if len(args) == 1:
            return DbRepositoryProvider().get_reponames()

    complete_modified = complete_added

    def do_added(self, repos=None, revs=(), **options):
        if repos is None or not revs:
            self.invalid_arguments("changeset added", ARGS, ADDED_DOC)
        self._notify("changeset_added", repos, revs)

    def do_modified(self, repos=None, revs=(), **options):
        if repos is None or not revs:
            self.invalid_arguments("changeset modified", ARGS, MODIFIED_DOC)
        self._notify("changeset_modified", repos, revs)

    def _notify(self, event, reponame, revs):
        if is_default(reponame):
            reponame = ""
        try:
            errors = RepositoryManager().notify(event, reponame, revs)
        except Exception as e:
            # What trac-admin does with any error, a failing receiver of
            # the signals included.
            if not isinstance(e, TracError):
                log.error(
                    "Exception in tracjo-admin command: changeset %s%s",
                    event.removeprefix("changeset_"),
                    exception_to_unicode(e, traceback=True),
                )
            errors = [exception_to_unicode(e)]
        self.report_errors(errors)
