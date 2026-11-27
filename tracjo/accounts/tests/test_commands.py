"""The ``session`` command of ``tracjo-admin``.

The end of the module ports the tests of Trac's ``SessionAdmin``
(``SessionTestCase.test_session_admin_*`` and ``TracAdminTestCase`` of
``trac/web/tests/session.py``) on Trac's data: the sessions ``name00`` to
``name09`` are user accounts, ``name10`` to ``name19`` anonymous Django
sessions. The commands run in the console of ``tracjo-admin``, whose output
is compared with what Trac's tests expect from ``trac-admin``
(``console-tests.txt`` is Trac's file, unchanged).

Deviations: where a subcommand is given too few arguments, ``trac-admin``
answers "Invalid arguments", Django's argument parser names what is
missing; and the documentation of ``session add`` says that it creates a
user account.
"""

import inspect
import io
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from tracjo.accounts.api import get_known_users
from tracjo.accounts.management.commands.session import (
    Command,
    parse_age,
    split_sid,
)
from tracjo.accounts.models import User
from tracjo.accounts.prefs import LAST_VISIT_KEY, SESSION_KEY, UserPreferences
from tracjo.admin.api import console_date_format, get_console_locale
from tracjo.core.components import Component, registry
from tracjo.core.management.base import AdminCommandError
from tracjo.core.management.console import TracjoAdmin
from tracjo.utils.datefmt import get_datetime_format_hint
from tracjo.web.api import IRequestHandler

pytestmark = pytest.mark.django_db

HERE = Path(__file__).resolve().parent

STRIP_TRAILING_SPACE = re.compile(r"( +)$", re.MULTILINE)


def run(*args):
    out = io.StringIO()
    call_command("session", *args, stdout=out)
    return out.getvalue()


def create_session(key, **data):
    Session.objects.save(key, data, timezone.now() + timedelta(days=90))


def anonymous_session(key, last_visit=None, **attrs):
    last_visit = int(time.time() if last_visit is None else last_visit)
    create_session(key, **{SESSION_KEY: attrs, LAST_VISIT_KEY: last_visit})


@pytest.fixture
def sessions():
    visit = datetime(2011, 1, 2, tzinfo=UTC)
    joe = User.objects.create(
        username="joe", name="Joe Bloggs", email="joe@example.org", last_login=visit
    )
    joe.preferences.create(name="default_handler", value="TimelineModule")
    User.objects.create(username="amy")
    anonymous_session("anon0001", visit.timestamp(), name="Anon", email="a@example.org")
    anonymous_session("anon0002", visit.timestamp())


def test_split_sid():
    assert split_sid("joe") == ("joe", 1)
    assert split_sid("joe:1") == ("joe", 1)
    assert split_sid("abcdef:0") == ("abcdef", 0)


def test_parse_age():
    now = timezone.now()
    assert abs((now - parse_age("90 days ago")).total_seconds() - 90 * 86400) < 5
    assert abs((now - parse_age("1 hour ago")).total_seconds() - 3600) < 5
    assert parse_age("2011-01-02") == datetime(2011, 1, 2, tzinfo=UTC)
    assert parse_age("2011-01-02T03:04:05+00:00") == datetime(
        2011, 1, 2, 3, 4, 5, tzinfo=UTC
    )
    with pytest.raises(CommandError, match="invalid date"):
        parse_age("whenever")


def test_session_list_all(sessions):
    assert run("list") == (
        "\n"
        "SID       Auth  Last Visit  Name        Email            Default Handler\n"
        "------------------------------------------------------------------------\n"
        "amy       1                                              \n"
        "anon0001  0     2011-01-02  Anon        a@example.org    \n"
        "anon0002  0     2011-01-02                               \n"
        "joe       1     2011-01-02  Joe Bloggs  joe@example.org  TimelineModule\n"
        "\n"
    )
    assert run("list", "*") == run("list")


def test_session_list_authenticated(sessions):
    output = run("list", "authenticated")
    assert "amy" in output
    assert "joe" in output
    assert "anon" not in output


def test_session_list_anonymous(sessions):
    output = run("list", "anonymous")
    assert "anon0001" in output
    assert "anon0002" in output
    assert "joe" not in output


def test_session_list_by_sid(sessions):
    output = run("list", "joe", "anon0001:0")
    lines = [line.split()[0] for line in output.splitlines()[3:] if line]
    assert lines == ["anon0001", "joe"]
    # the authenticated flag defaults to 1
    assert "anon0001" not in run("list", "anon0001")


def test_session_add_authenticated():
    run("add", "john", "John Doe", "john@example.org")
    user = User.objects.get(username="john")
    assert (user.name, user.email) == ("John Doe", "john@example.org")
    assert not user.has_usable_password()
    assert get_known_users(as_dict=True) == {"john": ("John Doe", "john@example.org")}


def test_session_add_without_attributes():
    run("add", "john:1")
    assert get_known_users(as_dict=True) == {"john": (None, None)}


def test_session_add_duplicate(sessions):
    with pytest.raises(CommandError, match="Session 'joe' already exists"):
        run("add", "joe", "Other")
    with pytest.raises(CommandError, match="Session 'anon0001' already exists"):
        run("add", "anon0001:0")


def test_session_add_anonymous():
    run("add", "anon1234:0", "Anon", "anon@example.org")
    data = Session.objects.get(session_key="anon1234").get_decoded()
    assert data[SESSION_KEY] == {"name": "Anon", "email": "anon@example.org"}
    assert not User.objects.exists()
    with pytest.raises(CommandError, match="not a valid session key"):
        run("add", "short:0")


def test_session_set(sessions):
    run("set", "name", "joe", "Joseph")
    run("set", "email", "joe:1", "")
    run("set", "default_handler", "joe", "AboutModule")
    joe = User.objects.get(username="joe")
    assert (joe.name, joe.email) == ("Joseph", "")
    assert joe.preferences.get(name="default_handler").value == "AboutModule"
    run("set", "default_handler", "joe", "")
    assert not joe.preferences.exists()
    assert get_known_users(as_dict=True)["joe"] == ("Joseph", None)


def test_session_set_anonymous(sessions):
    run("set", "name", "anon0001:0", "Changed")
    run("set", "email", "anon0001:0", "")
    data = Session.objects.get(session_key="anon0001").get_decoded()
    assert data[SESSION_KEY] == {"name": "Changed"}


def test_session_set_errors(sessions):
    with pytest.raises(CommandError, match="Invalid attribute 'tz'"):
        run("set", "tz", "joe", "UTC")
    with pytest.raises(CommandError, match="Invalid default_handler 'LoginModule'"):
        run("set", "default_handler", "joe", "LoginModule")
    with pytest.raises(CommandError, match="Invalid default_handler 'NoSuchModule'"):
        run("set", "default_handler", "joe", "NoSuchModule")
    with pytest.raises(CommandError, match="Session 'nobody' not found"):
        run("set", "name", "nobody", "x")
    with pytest.raises(CommandError, match="Session 'nosuchkey' not found"):
        run("set", "name", "nosuchkey:0", "x")
    assert not User.objects.filter(username="nobody").exists()


def test_session_delete(sessions):
    run("delete", "joe", "anon0001:0")
    assert list(User.objects.values_list("username", flat=True)) == ["amy"]
    assert list(Session.objects.values_list("session_key", flat=True)) == ["anon0002"]
    assert "joe" not in get_known_users(as_dict=True)


def test_session_delete_anonymous(sessions):
    # sessions of logged-in users are not anonymous sessions
    create_session("userkey1", _auth_user_id="1")
    run("delete", "anonymous")
    assert list(Session.objects.values_list("session_key", flat=True)) == ["userkey1"]
    assert User.objects.count() == 2


def test_session_purge(sessions):
    anonymous_session("recent01", name="Recent")
    run("purge", "2011-01-01")
    assert Session.objects.count() == 3
    run("purge", "20 days ago")
    assert list(Session.objects.values_list("session_key", flat=True)) == ["recent01"]
    assert User.objects.count() == 2


# -- Trac's tests of SessionAdmin, on Trac's data


def prep_session_table(spread_visits=False):
    """Populate the users and anonymous sessions with known values.

    :return: a tuple of lists `(auth_list, anon_list, all_list)`
    """
    User.objects.all().delete()
    Session.objects.all().delete()
    last_visit_base = datetime(2010, 1, 1, tzinfo=UTC)
    visit_delta = timedelta(days=1 if spread_visits else 0)
    auth_list, anon_list = [], []
    for x in range(20):
        sid = f"name{x:02d}"
        authenticated = int(x < 10)
        last_visit = last_visit_base + visit_delta * x
        val = f"val{x:02d}"
        data = (
            sid,
            authenticated,
            last_visit.strftime(console_date_format),
            val,
            val,
            None,
        )
        if authenticated:
            auth_list.append(data)
            User.objects.create(
                username=sid, name=val, email=val, last_login=last_visit
            )
        else:
            anon_list.append(data)
            anonymous_session(sid, last_visit.timestamp(), name=val, email=val)
    all_list = auth_list + anon_list
    return auth_list, anon_list, all_list


def get_session_attrs(sid):
    """The attributes of the user or anonymous session `sid`, or `None` if
    there is no such session."""
    if User.objects.filter(username=sid).exists():
        return dict(UserPreferences(sid))
    session = Session.objects.filter(session_key=sid).first()
    if session is not None:
        return session.get_decoded()[SESSION_KEY]
    return None


@pytest.fixture
def default_handler_stub():
    class DefaultHandlerStub(Component, IRequestHandler):
        def process_request(self, request):
            pass

    registry.enable_component(DefaultHandlerStub)
    return DefaultHandlerStub


def test_session_admin_list():
    auth_list, anon_list, all_list = prep_session_table()
    sess_admin = Command()

    # Verify the empty case
    assert sess_admin.get_list([]) == []

    assert sess_admin.get_list(["authenticated"]) == auth_list
    assert sess_admin.get_list(["anonymous"]) == anon_list
    assert sess_admin.get_list(["*"]) == all_list
    assert sess_admin.get_list(["name00"])[0] == auth_list[0]
    assert sess_admin.get_list(["name10:0"])[0] == anon_list[0]
    assert sess_admin.get_list(["name00", "name01", "name02"]) == all_list[:3]


def test_session_admin_add():
    prep_session_table()
    sess_admin = Command()

    with pytest.raises(AdminCommandError):
        sess_admin.do_add("name00")

    sess_admin.do_add("john")
    assert get_session_attrs("john") == {}
    assert ("john", None, None) in list(get_known_users())

    sess_admin.do_add("john1", "John1")
    assert get_session_attrs("john1") == {"name": "John1"}
    assert ("john1", "John1", None) in list(get_known_users())

    sess_admin.do_add("john2", "John2", "john2@example.org")
    assert get_session_attrs("john2") == {
        "name": "John2",
        "email": "john2@example.org",
    }
    assert ("john2", "John2", "john2@example.org") in list(get_known_users())

    sess_admin.do_add("alice1", None, "alice1@example.org")
    assert get_session_attrs("alice1") == {"email": "alice1@example.org"}
    sess_admin.do_add("alice2", "", "alice2@example.org")
    assert get_session_attrs("alice2") == {"email": "alice2@example.org"}
    sess_admin.do_add("bob1", "Bob 1", None)
    assert get_session_attrs("bob1") == {"name": "Bob 1"}
    sess_admin.do_add("bob2", "Bob 2", "")
    assert get_session_attrs("bob2") == {"name": "Bob 2"}
    sess_admin.do_add("charlie1", "", "")
    assert get_session_attrs("charlie1") == {}
    sess_admin.do_add("charlie2", None, None)
    assert get_session_attrs("charlie2") == {}


def test_session_admin_set(default_handler_stub):
    prep_session_table()
    sess_admin = Command()

    with pytest.raises(AdminCommandError):
        sess_admin.do_set("name", "nothere", "foo")

    list(get_known_users())  # Prep the cache
    assert ("name00", "val00", "val00") in list(get_known_users())
    sess_admin.do_set("name", "name00", "john")
    assert get_session_attrs("name00") == {"name": "john", "email": "val00"}
    assert ("name00", "john", "val00") in list(get_known_users())

    sess_admin.do_set("email", "name00", "john@example.org")
    assert get_session_attrs("name00") == {
        "name": "john",
        "email": "john@example.org",
    }
    assert ("name00", "john", "john@example.org") in list(get_known_users())
    sess_admin.do_set("default_handler", "name00", "DefaultHandlerStub")
    assert get_session_attrs("name00") == {
        "name": "john",
        "email": "john@example.org",
        "default_handler": "DefaultHandlerStub",
    }

    sess_admin.do_set("name", "name00", "")
    assert get_session_attrs("name00") == {
        "email": "john@example.org",
        "default_handler": "DefaultHandlerStub",
    }
    sess_admin.do_set("email", "name00", "")
    assert get_session_attrs("name00") == {"default_handler": "DefaultHandlerStub"}
    sess_admin.do_set("default_handler", "name00", "")
    assert get_session_attrs("name00") == {}


def test_session_admin_delete():
    prep_session_table()
    sess_admin = Command()

    assert ("name00", "val00", "val00") in list(get_known_users())
    sess_admin.do_delete(["name00"])
    assert get_session_attrs("name00") is None
    assert ("name00", "val00", "val00") not in list(get_known_users())

    sess_admin.do_delete(["nothere"])
    assert get_session_attrs("nothere") is None

    auth_list, _anon_list, _all_list = prep_session_table()
    sess_admin.do_delete(["anonymous"])
    result = sess_admin.get_list(["*"])
    assert result == auth_list


def test_session_admin_purge():
    sess_admin = Command()

    auth_list, anon_list, _all_list = prep_session_table(spread_visits=True)
    sess_admin.do_purge("2010-01-02")
    result = sess_admin.get_list(["*"])
    assert result == auth_list + anon_list
    assert get_session_attrs(anon_list[0][0]) == {"name": "val10", "email": "val10"}
    assert get_session_attrs(anon_list[1][0]) == {"name": "val11", "email": "val11"}

    auth_list, anon_list, _all_list = prep_session_table(spread_visits=True)
    sess_admin.do_purge("2010-01-12")
    result = sess_admin.get_list(["*"])
    assert result == auth_list + anon_list[1:]
    assert not Session.objects.filter(session_key=anon_list[0][0]).exists()
    assert get_session_attrs(anon_list[0][0]) is None
    assert get_session_attrs(anon_list[1][0]) == {"name": "val11", "email": "val11"}


# -- Trac's TracAdminTestCase: the commands in the console


def load_expected_results(file, pattern):
    """Reads the file, named file, which contains test results separated
    by the regular expression pattern.

    The test results are returned as a dictionary.
    """
    expected = {}
    compiled_pattern = re.compile(pattern)
    with open(file, encoding="utf-8") as f:
        test = None
        for line in f:
            line = line.rstrip()
            match = compiled_pattern.search(line)
            if match:
                test = match.groups()[0]
                expected[test] = ""
            else:
                expected[test] += line + "\n"
    return expected


EXPECTED_RESULTS = load_expected_results(
    HERE / "console-tests.txt", r"===== (test_[^ ]+) ====="
)


def assert_expected_result(output, args=None):
    test_name = inspect.stack()[1].function
    expected_result = EXPECTED_RESULTS[test_name]
    if args is not None:
        expected_result %= args
    assert output == expected_result


@pytest.fixture
def execute():
    """Run a line in the console of ``tracjo-admin``: return the exit
    status and the output, without trailing spaces."""
    buffer = io.StringIO()
    admin = TracjoAdmin(stdout=buffer, stderr=buffer)

    def execute(line):
        buffer.seek(0)
        buffer.truncate()
        rv = admin.onecmd(line)
        return rv, STRIP_TRAILING_SPACE.sub("", buffer.getvalue())

    return execute


def today():
    return timezone.now().strftime(console_date_format)


def test_session_list_no_sessions(execute):
    rv, output = execute("session list authenticated")
    assert rv == 0, output
    assert_expected_result(output)


def test_session_list_authenticated_sid(execute):
    prep_session_table()
    rv, output = execute("session list name00")
    assert rv == 0, output
    assert_expected_result(output)


def test_session_list_anonymous_sid(execute):
    prep_session_table()
    rv, output = execute("session list name10:0")
    assert rv == 0, output
    assert_expected_result(output)


def test_session_list_missing_sid(execute):
    prep_session_table()
    rv, output = execute("session list thisdoesntexist")
    assert rv == 0, output
    assert_expected_result(output)


def test_session_add_missing_sid(execute):
    rv, output = execute("session add")
    assert rv == 2, output
    assert EXPECTED_RESULTS["test_session_add_missing_sid"].startswith(
        "Error: Invalid arguments\n\n"
        "session add <sid[:0|1]> [name] [email]\n\n"
        "    Create a session for the given sid\n\n"
    )
    assert output == (
        "Error: the following arguments are required: sid[:0|1]\n\n"
        "session add <sid[:0|1]> [name] [email]\n\n"
        "    Create a session for the given sid\n\n"
        "    Creates a user account without a usable password, or an anonymous "
        "session\n"
        "    if the sid has the suffix ':0', and populates its name and email\n"
        "    attributes.\n\n"
    )


def test_session_add_duplicate_sid(execute):
    prep_session_table()
    rv, output = execute("session add name00")
    assert rv == 2, output
    assert_expected_result(output)


def test_session_add_sid_all(execute):
    rv, output = execute("session add john John john@example.org")
    assert rv == 0, output
    rv, output = execute("session list john")
    assert_expected_result(output, {"today": today()})


def test_session_add_sid(execute):
    rv, output = execute("session add john")
    assert rv == 0, output
    rv, output = execute("session list john")
    assert_expected_result(output, {"today": today()})


def test_session_add_sid_name(execute):
    rv, output = execute("session add john John")
    assert rv == 0, output
    rv, output = execute("session list john")
    assert_expected_result(output, {"today": today()})


def test_session_set_attr_name(execute):
    prep_session_table()
    rv, output = execute("session set name name00 JOHN")
    assert rv == 0, output
    rv, output = execute("session list name00")
    assert_expected_result(output)


def test_session_set_attr_email(execute):
    prep_session_table()
    rv, output = execute("session set email name00 JOHN@EXAMPLE.ORG")
    assert rv == 0, output
    rv, output = execute("session list name00")
    assert_expected_result(output)


def test_session_set_attr_default_handler(execute, default_handler_stub):
    prep_session_table()
    rv, output = execute("session set default_handler name00 DefaultHandlerStub")
    assert rv == 0, output
    rv, output = execute("session list name00")
    assert_expected_result(output)


def test_session_set_attr_default_handler_invalid(execute, default_handler_stub):
    prep_session_table()
    rv, output = execute("session set default_handler name00 InvalidModule")
    assert rv == 2, output
    assert_expected_result(output)


def assert_invalid_arguments(output, missing):
    """`output` is Trac's "Invalid arguments" error, naming what is
    missing."""
    test_name = inspect.stack()[1].function
    expected_result = EXPECTED_RESULTS[test_name]
    assert expected_result.startswith("Error: Invalid arguments\n")
    assert output == expected_result.replace(
        "Invalid arguments", f"the following arguments are required: {missing}", 1
    )


def test_session_set_attr_missing_attr(execute):
    rv, output = execute("session set")
    assert rv == 2, output
    assert_invalid_arguments(output, "name|email|default_handler, sid[:0|1], value")


def test_session_set_attr_missing_value(execute):
    rv, output = execute("session set name john")
    assert rv == 2, output
    assert_invalid_arguments(output, "value")


def test_session_set_attr_missing_sid(execute):
    rv, output = execute("session set name")
    assert rv == 2, output
    assert_invalid_arguments(output, "sid[:0|1], value")


def test_session_set_attr_nonexistent_sid(execute):
    rv, output = execute("session set name john foo")
    assert rv == 2, output
    assert_expected_result(output)


def test_session_delete_sid(execute):
    prep_session_table()
    rv, output = execute("session delete name00")
    assert rv == 0, output
    rv, output = execute("session list nam00")
    assert_expected_result(output)


def test_session_delete_missing_params(execute):
    rv, output = execute("session delete")
    assert rv == 0, output
    assert_expected_result(output)


def test_session_delete_multiple_sids(execute):
    prep_session_table()
    rv, output = execute("session delete name00 name01 name02 name03")
    assert rv == 0, output
    rv, output = execute("session list *")
    assert_expected_result(output)


def test_session_purge_age(execute):
    prep_session_table(spread_visits=True)
    rv, output = execute("session purge 20100112")
    assert rv == 0, output
    rv, output = execute("session list *")
    assert_expected_result(output)


def test_session_purge_invalid_date(execute):
    rv, output = execute("session purge <purge>")
    assert rv == 2, output
    assert_expected_result(
        output,
        {
            "hint": get_datetime_format_hint(get_console_locale()),
            "isohint": get_datetime_format_hint("iso8601"),
        },
    )


def test_help_session_purge():
    docs = Command().get_command_help("purge")
    assert len(docs) == 1
    assert '"YYYY-MM-DDThh:mm:ss±hh:mm"' in docs[0][2]
