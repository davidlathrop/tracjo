import io
import time
from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from tracjo.accounts.api import get_known_users
from tracjo.accounts.management.commands.session import parse_age, split_sid
from tracjo.accounts.models import User
from tracjo.accounts.prefs import LAST_VISIT_KEY, SESSION_KEY

pytestmark = pytest.mark.django_db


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
