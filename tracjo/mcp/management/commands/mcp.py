import sys
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from tracjo.core.components import registry
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.mcp.api import SCOPES, Principal
from tracjo.mcp.models import Grant
from tracjo.mcp.server import McpModule
from tracjo.mcp.stdio import StdioServer
from tracjo.mcp.tokens import create_personal_token
from tracjo.utils.datefmt import format_datetime


def get_user(username):
    user = get_user_model().objects.filter(username=username).first()
    if user is None or not user.is_active:
        raise AdminCommandError(f"There is no active user '{username}'.")
    return user


class Command(SubcommandCommand):
    help = (
        "Give AI applications access to the site through the Model Context "
        "Protocol (MCP)."
    )

    def add_subcommands(self, subparsers):
        serve = subparsers.add_parser(
            "serve",
            help="Serve one user over the standard streams",
            description=(
                "For applications running on this machine, which start this "
                "command themselves. The applications running elsewhere "
                "connect to the /mcp URL of the site."
            ),
        )
        serve.add_argument(
            "--user", help="Act as this user. By default, as an anonymous visitor."
        )
        serve.add_argument(
            "--scope",
            choices=SCOPES,
            default="write",
            help=(
                "'read' to change nothing, 'admin' to also allow permanent "
                "deletions. The default is 'write'."
            ),
        )

        list_ = subparsers.add_parser(
            "list",
            help="List the tokens and the applications that have access",
        )
        list_.add_argument("user", nargs="?")

        add = subparsers.add_parser(
            "add_token",
            help="Create a personal token for a user, and print it",
            description=(
                "The user needs the MCP_ACCESS permission. The token cannot be "
                "printed again."
            ),
        )
        add.add_argument("user")
        add.add_argument("name", help="What the token is for")
        add.add_argument("--scope", choices=SCOPES, default="read")
        add.add_argument(
            "--days", type=int, default=90, help="Days it is valid, 0 for no limit"
        )

        revoke = subparsers.add_parser(
            "revoke", help="Revoke the access with the given ids (see 'list')"
        )
        revoke.add_argument("ids", nargs="+", type=int, metavar="id")

    def do_serve(self, user=None, scope="write", **options):
        if not registry.is_enabled(McpModule):
            raise AdminCommandError("The component McpModule is disabled.")
        principal = Principal(get_user(user) if user else AnonymousUser(), scope)
        stdout = sys.stdout
        stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        # Only messages may go to the standard output.
        sys.stdout = sys.stderr
        try:
            StdioServer(principal, sys.stdin, stdout).run()
        except KeyboardInterrupt, BrokenPipeError:
            pass
        finally:
            sys.stdout = stdout

    def do_list(self, user=None, **options):
        grants = Grant.objects.select_related("user", "client")
        if user:
            grants = grants.filter(user=get_user(user))

        def date(value):
            return format_datetime(value, "iso8601") if value else ""

        self.print_table(
            [
                (
                    grant.pk,
                    grant.user.username,
                    "application" if grant.client else "token",
                    grant.name,
                    grant.scope,
                    date(grant.created),
                    date(grant.last_used),
                )
                for grant in grants
            ],
            ["Id", "User", "Kind", "Name", "Scope", "Created", "Last used"],
        )

    def do_add_token(self, user, name, scope="read", days=90, **options):
        if days < 0:
            raise AdminCommandError("The number of days cannot be negative.")
        lifetime = timedelta(days=days) if days else None
        _grant, secret = create_personal_token(get_user(user), name, scope, lifetime)
        self.printout(secret)

    def do_revoke(self, ids, **options):
        known = set(Grant.objects.filter(pk__in=ids).values_list("pk", flat=True))
        unknown = [str(pk) for pk in ids if pk not in known]
        if unknown:
            raise AdminCommandError(f"Unknown ids: {', '.join(unknown)}")
        Grant.objects.filter(pk__in=ids).delete()
