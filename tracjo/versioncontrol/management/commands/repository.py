"""The ``repository`` command (the ``repository`` commands of Trac's
``DbRepositoryProvider`` and ``VersionControlAdmin``)."""

import os.path

from tracjo.admin.api import get_dir_list
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommandError
from tracjo.utils.translation import _, ngettext
from tracjo.versioncontrol.api import (
    DbRepositoryProvider,
    RepositoryManager,
    is_default,
)
from tracjo.versioncontrol.management.base import VersionControlCommand

RESYNC_DOC = """Re-synchronize trac with repositories

When [rev] is specified, only that revision is synchronized.
Otherwise, the complete revision history is synchronized. Note
that this operation can take a long time to complete.
If synchronization gets interrupted, it can be resumed later
using the `sync` command.

<repos> must be the repository name, not the repository path.
Use `list` to see a list of repository names and associated
paths. To synchronize all repositories, specify "*" for
<repos>. The default repository can be specified
using "(default)".
"""

SYNC_DOC = """Resume synchronization of repositories

It works like `resync`, except that it doesn't clear the already
synchronized changesets, so it's a better way to resume an
interrupted `resync`.

See `resync` help for detailed usage.
"""


class Command(VersionControlCommand):
    help = "Manage the source repositories."

    def add_subcommands(self, subparsers):
        add = subparsers.add_parser("add", help="Add a source repository")
        add.add_argument("repos")
        add.add_argument("dir")
        add.add_argument("type", nargs="?")

        alias = subparsers.add_parser("alias", help="Create an alias for a repository")
        alias.add_argument("name")
        alias.add_argument("target")

        subparsers.add_parser("list", help="List source repositories")

        remove = subparsers.add_parser("remove", help="Remove a source repository")
        remove.add_argument("repos")

        for name, doc in (("resync", RESYNC_DOC), ("sync", SYNC_DOC)):
            sync = subparsers.add_parser(
                name, help=doc.splitlines()[0], description=doc
            )
            sync.add_argument("repos")
            sync.add_argument("rev", nargs="?")

        attrs = ", ".join(DbRepositoryProvider.repository_attrs)
        set_ = subparsers.add_parser(
            "set",
            help="Set an attribute of a repository",
            description=f"The following keys are supported: {attrs}",
        )
        set_.add_argument("repos")
        set_.add_argument("key")
        set_.add_argument("value")

    # -- completion (Trac's DbRepositoryProvider and VersionControlAdmin)

    @staticmethod
    def get_reponames():
        return DbRepositoryProvider().get_reponames()

    def complete_add(self, args):
        if len(args) == 2:
            return get_dir_list(args[-1], True)
        elif len(args) == 3:
            return RepositoryManager().get_supported_types()

    def complete_alias(self, args):
        if len(args) == 2:
            return self.get_reponames()

    def complete_remove(self, args):
        if len(args) == 1:
            return self.get_reponames()

    complete_resync = complete_sync = complete_remove

    def complete_set(self, args):
        if len(args) == 1:
            return self.get_reponames()
        elif len(args) == 2:
            return DbRepositoryProvider.repository_attrs

    # -- DbRepositoryProvider commands

    def do_add(self, repos, dir, type=None, **options):
        DbRepositoryProvider().add_repository(repos, os.path.abspath(dir), type)

    def do_alias(self, name, target, **options):
        DbRepositoryProvider().add_alias(name, target)

    def do_remove(self, repos, **options):
        DbRepositoryProvider().remove_repository(repos)

    def do_set(self, repos, key, value, **options):
        reponame = repos
        if key not in DbRepositoryProvider.repository_attrs:
            raise AdminCommandError(_('Invalid key "%(key)s"', key=key))
        if key == "dir":
            value = os.path.abspath(value)
        DbRepositoryProvider().modify_repository(reponame, {key: value})
        if not reponame:
            reponame = "(default)"
        if key == "dir":
            self.printout(
                _('You should now run "repository resync %(name)s".', name=reponame)
            )
        elif key == "type":
            self.printout(
                _('You may have to run "repository resync %(name)s".', name=reponame)
            )

    # -- VersionControlAdmin commands

    def do_list(self, **options):
        rm = RepositoryManager()
        values = []
        for reponame, info in sorted(rm.get_all_repositories().items()):
            alias = ""
            if "alias" in info:
                alias = info["alias"] or "(default)"
            values.append(
                (
                    reponame or "(default)",
                    info.get("type", ""),
                    alias,
                    info.get("dir", ""),
                )
            )
        self.print_table(values, [_("Name"), _("Type"), _("Alias"), _("Directory")])

    def do_resync(self, repos, rev=None, **options):
        self._sync(repos, rev, clean=True)

    def do_sync(self, repos, rev=None, **options):
        self._sync(repos, rev, clean=False)

    def _sync(self, reponame, rev, clean):
        from tracjo.versioncontrol.models import Revision

        rm = RepositoryManager()
        if reponame == "*":
            if rev is not None:
                raise TracError(
                    _("Cannot synchronize a single revision on multiple repositories")
                )
            repositories = rm.get_real_repositories()
        else:
            if is_default(reponame):
                reponame = ""
            repos = rm.get_repository(reponame)
            if repos is None:
                raise TracError(
                    _(
                        'Repository "%(repo)s" doesn\'t exist',
                        repo=reponame or "(default)",
                    )
                )
            repositories = [repos]

        for repos in sorted(repositories, key=lambda r: r.reponame):
            pretty_name = repos.reponame or "(default)"
            if rev is not None:
                repos.sync_changeset(rev)
                self.printout(
                    _(
                        "%(rev)s resynced on %(reponame)s.",
                        rev=rev,
                        reponame=pretty_name,
                    )
                )
            else:
                self.printout(
                    _(
                        "Resyncing repository history for %(reponame)s... ",
                        reponame=pretty_name,
                    )
                )
                repos.sync(self._sync_feedback, clean=clean)
                self._sync_feedback(None)
                cnt = Revision.objects.filter(repos=repos.id).count()
                self.printout(
                    ngettext(
                        "%(num)s revision cached.", "%(num)s revisions cached.", cnt
                    )
                )
        self.printout(_("Done."))

    def _sync_feedback(self, rev):
        if rev is not None:
            self.stdout.write(f" [{rev}]\r", ending="")
        else:
            # Erase to end of line.
            self.stdout.write("\033[K", ending="")
        self.stdout.flush()
