import csv
import os
import sys
from contextlib import contextmanager

from django.db import transaction
from django.utils.translation import gettext as _

from tracjo.admin.api import get_dir_list
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.perm.api import PermissionExistsError, PermissionSystem
from tracjo.utils.text import wrap


class Command(SubcommandCommand):
    help = "Manage permission rules."

    def add_subcommands(self, subparsers):
        list_ = subparsers.add_parser("list", help="List permission rules")
        list_.add_argument("user", nargs="?")

        add = subparsers.add_parser("add", help="Add a new permission rule")
        add.add_argument("user")
        add.add_argument("actions", nargs="+", metavar="action")

        remove = subparsers.add_parser("remove", help="Remove a permission rule")
        remove.add_argument("user")
        remove.add_argument("actions", nargs="+", metavar="action")

        export = subparsers.add_parser(
            "export", help="Export permission rules to a file or stdout as CSV"
        )
        export.add_argument("file", nargs="?")

        import_ = subparsers.add_parser(
            "import", help="Import permission rules from a file or stdin as CSV"
        )
        import_.add_argument("file", nargs="?")

    # -- helpers

    @staticmethod
    def get_user_list():
        return {user for user, action in PermissionSystem().get_all_permissions()}

    @staticmethod
    def get_user_perms(user):
        return [
            action
            for subject, action in PermissionSystem().get_all_permissions()
            if subject == user
        ]

    @contextmanager
    def _open(self, filename, mode):
        if filename:
            with open(filename, mode, encoding="utf-8", newline="") as fileobj:
                yield fileobj
        elif "r" in mode:
            yield sys.stdin
        else:
            yield self.stdout

    # -- completion (Trac's PermissionAdmin)

    def complete_list(self, args):
        if len(args) == 1:
            return self.get_user_list()

    def complete_add(self, args):
        if len(args) == 1:
            return self.get_user_list()
        elif len(args) >= 2:
            return (
                set(PermissionSystem().get_actions())
                - set(self.get_user_perms(args[0]))
                - set(args[1:-1])
            )

    def complete_remove(self, args):
        if len(args) == 1:
            return self.get_user_list()
        elif len(args) >= 2:
            return set(self.get_user_perms(args[0])) - set(args[1:-1])

    def complete_import(self, args):
        if len(args) == 1:
            return get_dir_list(args[-1])

    complete_export = complete_import

    # -- subcommands

    def do_list(self, user=None, **options):
        permsys = PermissionSystem()
        if user:
            perms = permsys.get_user_permissions(user, undefined=True)
            rows = [(user, action) for action in perms if perms[action]]
        else:
            rows = list(permsys.get_all_permissions())
        rows.sort()
        self.print_table(rows, [_("User"), _("Action")])
        self.printout()
        self.printout(_("Available actions:"))
        text = ", ".join(sorted(permsys.get_actions()))
        self.printout(
            wrap(text, initial_indent=" ", subsequent_indent=" ", linesep="\n")
        )
        self.printout()

    def do_add(self, user, actions, **options):
        permsys = PermissionSystem()
        if user.isupper():
            raise AdminCommandError(
                _("All upper-cased tokens are reserved for permission names")
            )

        def grant_actions_atomically(actions):
            action = None
            try:
                with transaction.atomic():
                    for action in actions:
                        permsys.grant_permission(user, action)
            except PermissionExistsError as e:
                self.printout(e)
                return action
            except TracError as e:
                raise AdminCommandError(str(e)) from e
            return None

        # An exception rolls back the atomic transaction, so retry it
        # after removing the action that failed from the list.
        actions_to_grant = list(actions)
        while actions_to_grant:
            action_that_failed = grant_actions_atomically(actions_to_grant)
            if action_that_failed is None:
                break
            actions_to_grant.remove(action_that_failed)

    def do_remove(self, user, actions, **options):
        permsys = PermissionSystem()
        rows = list(permsys.get_all_permissions())
        for action in actions:
            found = False
            for u, a in rows:
                if user in (u, "*") and action in (a, "*"):
                    permsys.revoke_permission(u, a)
                    found = True
            if not found:
                params = {"action": action, "user": user}
                if user in self.get_user_list() and action in (
                    permsys.get_user_permissions(user)
                ):
                    msg = _(
                        "Cannot remove permission %(action)s for user "
                        "%(user)s. The permission is granted through "
                        "a meta-permission or group."
                    )
                elif action in permsys.get_actions():
                    msg = _(
                        "Cannot remove permission %(action)s for user "
                        "%(user)s. The user has not been granted the "
                        "permission."
                    )
                else:
                    msg = _("%(name)s is not a valid action.")
                    params = {"name": action}
                raise AdminCommandError(msg % params)

    def do_export(self, file=None, **options):
        try:
            with self._open(file, "w") as f:
                writer = csv.writer(f, lineterminator=os.linesep if file else "\n")
                for user in sorted(self.get_user_list()):
                    writer.writerow([user, *sorted(self.get_user_perms(user))])
        except OSError as e:
            raise AdminCommandError(
                _("Cannot export to %(filename)s: %(error)s")
                % {"filename": file or "stdout", "error": e.strerror}
            ) from e

    def do_import(self, file=None, **options):
        permsys = PermissionSystem()
        reader = None
        try:
            with self._open(file, "r") as f:
                reader = csv.reader(f)
                for row in reader:
                    if len(row) < 2:
                        raise AdminCommandError(
                            _(
                                "Invalid row %(line)d. Expected <user>, "
                                "<action>, [action], [...]"
                            )
                            % {"line": reader.line_num}
                        )
                    user = row[0]
                    actions = row[1:]
                    if user.isupper():
                        raise AdminCommandError(
                            _(
                                "Invalid user %(user)s on line %(line)d: All "
                                "upper-cased tokens are reserved for "
                                "permission names."
                            )
                            % {"user": user, "line": reader.line_num}
                        )
                    old_actions = self.get_user_perms(user)
                    for action in sorted(set(actions) - set(old_actions)):
                        permsys.grant_permission(user, action)
        except csv.Error as e:
            raise AdminCommandError(
                _("Cannot import from %(filename)s line %(line)d: %(error)s ")
                % {
                    "filename": file or "stdin",
                    "line": reader.line_num if reader else 0,
                    "error": e,
                }
            ) from e
        except OSError as e:
            raise AdminCommandError(
                _("Cannot import from %(filename)s: %(error)s")
                % {"filename": file or "stdin", "error": e.strerror}
            ) from e
