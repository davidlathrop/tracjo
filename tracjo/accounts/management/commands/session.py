import re
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.utils import timezone
from django.utils.translation import gettext as _

from tracjo.accounts.prefs import LAST_VISIT_KEY, SESSION_KEY, UserPreferences
from tracjo.core.exceptions import TracError
from tracjo.core.management.base import AdminCommandError, SubcommandCommand
from tracjo.utils.datefmt import parse_date
from tracjo.web.api import is_valid_default_handler
from tracjo.web.main import RequestDispatcher

CONSOLE_DATE_FORMAT = "%Y-%m-%d"


def parse_age(text):
    """Parse a relative time like "90 days ago" or a date."""
    try:
        return parse_date(text, hint="datetime")
    except TracError as e:
        raise AdminCommandError(str(e)) from e


def valid_default_handlers():
    """Return the names of the components that can serve the start page."""
    handlers = RequestDispatcher().request_handlers
    return sorted(
        name for name, handler in handlers.items() if is_valid_default_handler(handler)
    )


def split_sid(sid):
    """Split ``sid[:0|1]`` into the sid and its authenticated flag, which
    defaults to 1."""
    if sid.endswith(":0"):
        return sid[:-2], 0
    if sid.endswith(":1"):
        return sid[:-2], 1
    return sid, 1


def session_lifetime():
    """Return how long a session created now is kept."""
    return timedelta(seconds=settings.SESSION_COOKIE_AGE)


def valid_session_key(key):
    """Return whether Django accepts `key` as a session key."""
    return bool(re.fullmatch(r"[A-Za-z0-9]{8,}", key))


def anonymous_sessions():
    """Yield `(session_key, data)` for the anonymous sessions holding
    visitor attributes."""
    sessions = Session.objects.filter(expire_date__gt=timezone.now())
    for session in sessions.order_by("session_key").iterator():
        data = session.get_decoded()
        if "_auth_user_id" not in data and SESSION_KEY in data:
            yield session.session_key, data


class Command(SubcommandCommand):
    help = (
        "Manage users and anonymous sessions. An sid is a user name or, "
        "with the suffix ':0', the key of an anonymous session. Anonymous "
        "sessions can only be managed with the database session engine."
    )

    def add_subcommands(self, subparsers):
        list_ = subparsers.add_parser(
            "list",
            help="List the name and email for the given sids",
            description=(
                "Specifying the sid 'anonymous' lists all unauthenticated "
                "sessions, and 'authenticated' all user accounts. '*' lists "
                "both, and is the default if no sids are given."
            ),
        )
        list_.add_argument("sids", nargs="*", metavar="sid[:0|1]")

        add = subparsers.add_parser(
            "add",
            help="Create a session for the given sid",
            description=(
                "Creates a user account without a usable password, or an "
                "anonymous session if the sid has the suffix ':0', and "
                "populates its name and email attributes."
            ),
        )
        add.add_argument("sid", metavar="sid[:0|1]")
        add.add_argument("name", nargs="?")
        add.add_argument("email", nargs="?")

        set_ = subparsers.add_parser(
            "set", help="Set the name or email attribute of the given sid"
        )
        set_.add_argument("attr", metavar="name|email|default_handler")
        set_.add_argument("sid", metavar="sid[:0|1]")
        set_.add_argument("value")

        delete = subparsers.add_parser(
            "delete",
            help="Delete the session of the specified sid",
            description=(
                "Deletes the user account, or the anonymous session if the "
                "sid has the suffix ':0'. Specifying the sid 'anonymous' "
                "deletes all anonymous sessions."
            ),
        )
        delete.add_argument("sids", nargs="+", metavar="sid[:0|1]")

        purge = subparsers.add_parser(
            "purge",
            help="Purge anonymous sessions older than given age or date",
            description=(
                'Age may be specified as a relative time like "90 days ago", '
                "or as a date in the format of the current language or in "
                "ISO 8601 format."
            ),
        )
        purge.add_argument("age")

    # -- completion (Trac's SessionAdmin)

    @staticmethod
    def get_sids():
        """The sids of the users and of the anonymous sessions (with the
        suffix ``:0``)."""
        users = get_user_model().objects.values_list("username", flat=True)
        return [*users, *(f"{key}:0" for key, data in anonymous_sessions())]

    def complete_list(self, args):
        return {*self.get_sids(), "*", "anonymous", "authenticated"} - set(args)

    def complete_set(self, args):
        if len(args) == 1:
            return ["name", "email", "default_handler"]
        elif len(args) == 2:
            return self.get_sids()

    def complete_delete(self, args):
        return {*self.get_sids(), "anonymous"} - set(args)

    # -- subcommands

    def do_list(self, sids, **options):
        sids = sids or ["*"]
        all_anon = "anonymous" in sids or "*" in sids
        all_auth = "authenticated" in sids or "*" in sids
        wanted = {
            split_sid(sid)
            for sid in sids
            if sid not in ("anonymous", "authenticated", "*")
        }

        def format_visit(when):
            return when.strftime(CONSOLE_DATE_FORMAT) if when else ""

        rows = []
        users = get_user_model().objects.order_by("username")
        for user in users.prefetch_related("preferences"):
            if all_auth or (user.username, 1) in wanted:
                prefs = {pref.name: pref.value for pref in user.preferences.all()}
                rows.append(
                    (
                        user.username,
                        1,
                        format_visit(user.last_login),
                        user.name or None,
                        user.email or None,
                        prefs.get("default_handler"),
                    )
                )
        for key, data in anonymous_sessions():
            if all_anon or (key, 0) in wanted:
                attrs = data[SESSION_KEY]
                last_visit = data.get(LAST_VISIT_KEY)
                rows.append(
                    (
                        key,
                        0,
                        format_visit(
                            datetime.fromtimestamp(last_visit, UTC)
                            if last_visit
                            else None
                        ),
                        attrs.get("name"),
                        attrs.get("email"),
                        attrs.get("default_handler"),
                    )
                )
        rows.sort(key=lambda row: (row[0], row[1]))
        headers = (
            _("SID"),
            _("Auth"),
            _("Last Visit"),
            _("Name"),
            _("Email"),
            _("Default Handler"),
        )
        self.print_table(rows, headers)

    def do_add(self, sid, name=None, email=None, **options):
        sid, authenticated = split_sid(sid)
        exists_error = AdminCommandError(
            _("Session '%(sid)s' already exists") % {"sid": sid}
        )
        if authenticated:
            user_model = get_user_model()
            if user_model.objects.filter(username=sid).exists():
                raise exists_error
            user = user_model(username=sid, name=name or "", email=email or "")
            user.set_unusable_password()
            user.save()
        else:
            if not valid_session_key(sid):
                raise AdminCommandError(
                    _("'%(sid)s' is not a valid session key") % {"sid": sid}
                )
            if Session.objects.filter(session_key=sid).exists():
                raise exists_error
            attrs = {}
            if name:
                attrs["name"] = name
            if email:
                attrs["email"] = email
            now = timezone.now()
            data = {SESSION_KEY: attrs, LAST_VISIT_KEY: int(now.timestamp())}
            Session.objects.save(sid, data, now + session_lifetime())

    def do_set(self, attr, sid, value, **options):
        if attr not in ("name", "email", "default_handler"):
            raise AdminCommandError(_("Invalid attribute '%(attr)s'") % {"attr": attr})
        if (
            attr == "default_handler"
            and value
            and value not in valid_default_handlers()
        ):
            raise AdminCommandError(
                _("Invalid default_handler '%(val)s'") % {"val": value}
            )
        sid, authenticated = split_sid(sid)
        not_found = AdminCommandError(_("Session '%(sid)s' not found") % {"sid": sid})
        if authenticated:
            if not get_user_model().objects.filter(username=sid).exists():
                raise not_found
            prefs = UserPreferences(sid)
            if value:
                prefs[attr] = value
            else:
                prefs.pop(attr, None)
            prefs.save()
        else:
            session = Session.objects.filter(session_key=sid).first()
            if session is None:
                raise not_found
            data = session.get_decoded()
            attrs = dict(data.get(SESSION_KEY) or {})
            if value:
                attrs[attr] = value
            else:
                attrs.pop(attr, None)
            data[SESSION_KEY] = attrs
            Session.objects.save(sid, data, session.expire_date)

    def do_delete(self, sids, **options):
        for sid in sids:
            sid, authenticated = split_sid(sid)
            if sid == "anonymous":
                keys = [key for key, data in anonymous_sessions()]
                Session.objects.filter(session_key__in=keys).delete()
            elif authenticated:
                get_user_model().objects.filter(username=sid).delete()
            else:
                Session.objects.filter(session_key=sid).delete()

    def do_purge(self, age, **options):
        limit = parse_age(age).timestamp()
        keys = [
            key
            for key, data in anonymous_sessions()
            if data.get(LAST_VISIT_KEY, 0) < limit
        ]
        Session.objects.filter(session_key__in=keys).delete()
