"""The visitors' attributes and preferences, Trac's sessions
(``SessionDictTestCase`` and ``SessionTestCase`` of
``trac/web/tests/session.py``).

Trac's session is ``request.prefs``, its ``DetachedSession`` is
`UserPreferences`; an anonymous visitor's attributes live in the Django
session, whose cookie Django manages. Hence the differences with Trac's
tests:

- Django creates the session, and sends its cookie, only once there is
  something to keep in it, where Trac sends a cookie to every new visitor
  (``test_new_session`` is not ported; see
  ``test_anonymous_without_preferences_gets_no_session``). For a
  logged-in user, Django keeps using the session cookie, whose key changes
  at login, where Trac expires its session cookie.
- The key of an anonymous session is the one Django generates: it cannot
  be changed, and loading another session copies its attributes rather
  than switching to it (``AdvancedPreferencePanel``), so
  ``test_change_anonymous_session`` and
  ``test_session_change_id_with_invalid_sid`` are not ported.
- Anonymous sessions older than ``[trac] anonymous_session_lifetime``
  expire rather than being deleted when another session is saved:
  Django ignores them, and its ``clearsessions`` command deletes them.
"""

import time
from datetime import UTC, datetime

import pytest
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from tracjo.accounts.api import get_known_users, invalidate_known_users_cache
from tracjo.accounts.models import User
from tracjo.accounts.prefs import (
    LAST_VISIT_KEY,
    SESSION_KEY,
    PreferenceStore,
    RequestPreferences,
    UserPreferences,
)
from tracjo.core.config import config
from tracjo.core.exceptions import TracValueError
from tracjo.web.testing import MockRequest

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.accounts.tests.urls")]

#: The user names of Trac's tests: plain, with a dot, non-ASCII and LDAP.
USERNAMES = ("john", "j.smith", "Jöhn", "john@EXAMPLE.LOCAL")


# -- PreferenceStore (Trac's SessionDict tests)


def test_initializer():
    """`PreferenceStore` initializer accepts same arguments as `dict`."""
    store = PreferenceStore(kwarg1=1, kwarg2="b")
    assert store["kwarg1"] == 1
    assert store["kwarg2"] == "b"

    store = PreferenceStore([("kwarg1", 1), ("kwarg2", "b")])
    assert store["kwarg1"] == 1
    assert store["kwarg2"] == "b"


def test_values_are_strings():
    store = PreferenceStore()
    store["number"] = 42
    store.set("flag", True)
    assert store == {"number": "42", "flag": "True"}


def test_set_removes_values_equal_to_the_default():
    store = PreferenceStore(rows="20")
    store.set("rows", 20, 20)
    assert "rows" not in store
    store.set("rows", 30, 20)
    assert store["rows"] == "30"
    store.set("other", "x", "x")
    assert "other" not in store


def test_typed_accessors():
    store = PreferenceStore(yes="1", no="off", number="42", ratio="0.5", text="x")
    assert store.as_bool("yes") is True
    assert store.as_bool("no") is False
    assert store.as_bool("missing") is None
    assert store.as_bool("missing", True) is True
    assert store.as_bool("text", "default") == "default"
    assert store.as_int("number") == 42
    assert store.as_int("number", max=10) == 10
    assert store.as_int("number", min=50) == 50
    assert store.as_int("text", 7) == 7
    assert store.as_int("missing") is None
    assert store.as_float("ratio") == 0.5
    assert store.as_float("ratio", min=1) == 1.0
    assert store.as_float("text", 2.5) == 2.5


# -- UserPreferences (Trac's DetachedSession tests)


def test_load_user_preferences():
    login = timezone.now()
    joe = User.objects.create(username="joe", name="Joe", last_login=login)
    joe.preferences.create(name="tz", value="UTC")
    prefs = UserPreferences("joe")
    assert prefs == {"name": "Joe", "tz": "UTC"}
    assert prefs.sid == "joe"
    assert prefs.authenticated is True
    assert prefs.last_visit == int(login.timestamp())


def test_save_user_preferences():
    joe = User.objects.create(username="joe", name="Joe", email="old@example.org")
    joe.preferences.create(name="tz", value="UTC")
    joe.preferences.create(name="language", value="fr")

    prefs = UserPreferences("joe")
    prefs["email"] = "joe@example.org"
    del prefs["name"]
    prefs["tz"] = "Europe/Paris"
    del prefs["language"]
    prefs["dateinfo"] = "absolute"
    prefs.save()

    joe.refresh_from_db()
    assert (joe.name, joe.email) == ("", "joe@example.org")
    assert dict(joe.preferences.values_list("name", "value")) == {
        "tz": "Europe/Paris",
        "dateinfo": "absolute",
    }
    assert UserPreferences("joe") == prefs


def test_save_without_changes_does_not_touch_the_database(
    django_assert_num_queries,
):
    User.objects.create(username="joe")
    prefs = UserPreferences("joe")
    with django_assert_num_queries(0):
        prefs.save()


def test_saving_the_preferences_of_an_unknown_user_creates_the_account():
    prefs = UserPreferences("newcomer")
    assert prefs == {}
    assert prefs.last_visit == 0
    prefs["name"] = "New Comer"
    prefs["tz"] = "UTC"
    prefs.save()
    user = User.objects.get(username="newcomer")
    assert user.name == "New Comer"
    assert not user.has_usable_password()
    assert dict(user.preferences.values_list("name", "value")) == {"tz": "UTC"}


def test_create_new_session():
    """Setting attribute on a new session invalidates known_users cache."""
    sid = "user"
    prefs = UserPreferences(sid)
    assert prefs.authenticated

    assert list(get_known_users()) == []
    prefs.save()
    known_users = list(get_known_users())
    assert len(known_users) == 1
    assert known_users[0][0] == sid
    assert known_users[0][1] is None
    assert known_users[0][2] is None


def test_create_new_anonymous_session(client):
    """Setting attribute on a new anonymous session doesn't invalidate
    known_users cache."""
    assert list(get_known_users()) == []
    # insert a user without invalidating cache
    User.objects.bulk_create([User(username="user", name="Name")])
    client.get("/prefs?name=Anonymous")
    assert list(get_known_users()) == []

    invalidate_known_users_cache()
    assert len(list(get_known_users())) == 1


def test_session_set_email():
    """Setting session email invalidates known_users cache."""
    sid = "user"
    email = "user@domain.org"
    prefs = UserPreferences(sid)
    prefs["email"] = email

    assert list(get_known_users()) == []
    prefs.save()
    known_users = list(get_known_users())
    assert len(known_users) == 1
    assert known_users[0][0] == sid
    assert known_users[0][1] is None
    assert known_users[0][2] == email


def test_session_set_name():
    """Setting session name invalidates known_users cache."""
    sid = "user"
    name = "The User"
    prefs = UserPreferences(sid)
    prefs["name"] = name

    assert list(get_known_users()) == []
    prefs.save()
    known_users = list(get_known_users())
    assert len(known_users) == 1
    assert known_users[0][0] == sid
    assert known_users[0][1] == name
    assert known_users[0][2] is None


# -- RequestPreferences (Trac's Session tests)


def preferences_of(username, **preferences):
    """Return ``request.prefs`` for a request of `username`, whose account
    has the given preferences."""
    user = User.objects.create(username=username)
    for name, value in preferences.items():
        user.preferences.create(name=name, value=value)
    return MockRequest(authname=username).prefs


def test_authenticated_session():
    """The preferences of a logged-in user are those of their account,
    whatever the session holds."""
    for username in USERNAMES:
        request = MockRequest(authname=username)
        request.session[SESSION_KEY] = {"foo": "anonymous"}
        prefs = RequestPreferences(request)
        assert prefs.sid == username
        assert prefs.authenticated
        assert "foo" not in prefs
        prefs["foo"] = "bar"
        prefs.save()
        user = User.objects.get(username=username)
        assert user.preferences.get(name="foo").value == "bar"
        assert request.session[SESSION_KEY] == {"foo": "anonymous"}


def test_as_int():
    prefs = preferences_of("123456", foo="bar", baz=3)

    assert prefs.get("foo") == "bar"
    assert prefs.as_int("foo", 2) == 2
    assert prefs.as_int("baz", 1) == 3
    assert prefs.as_int("baz", 1, max=2) == 2
    assert prefs.as_int("baz", 1, min=4) == 4
    assert prefs.as_int("bat") is None


def test_as_float():
    prefs = preferences_of("123456", foo="bar", baz=3.3)

    assert prefs.get("foo") == "bar"
    assert prefs.as_float("foo", 2) == 2
    assert prefs.as_float("baz", 1) == 3.3
    assert prefs.as_float("baz", 1, max=2.2) == 2.2
    assert prefs.as_float("baz", 1, min=4.4) == 4.4
    assert prefs.as_float("bat") is None


def test_as_bool():
    prefs = preferences_of("123456", foo="bar", baz=1)

    assert prefs.get("foo") == "bar"
    assert prefs.as_bool("foo", None) is None
    assert prefs.as_int("baz")
    assert prefs.as_int("baz", False)
    assert prefs.as_bool("baz") is True
    assert prefs.as_bool("bat") is None


def anonymous_session(client, **data):
    """Give `client` an anonymous session holding `data`."""
    session = client.session
    session.update(data)
    session.save()
    return session


def test_modify_anonymous_session_var(client):
    """Modifying an existing variable updates the session accordingly for
    an anonymous visitor."""
    anonymous_session(client, **{SESSION_KEY: {"foo": "bar"}})
    assert client.get("/prefs").json()["prefs"] == {"foo": "bar"}
    client.get("/prefs?foo=baz")
    assert client.session[SESSION_KEY] == {"foo": "baz"}


def test_authenticated_session_independence_var(client):
    """An anonymous session doesn't interfere with the preferences of an
    account (in Trac, an anonymous session with the same sid as a user)."""
    john = User.objects.create(username="john")
    john.preferences.create(name="foo", value="bar")

    assert "foo" not in client.get("/prefs").json()["prefs"]
    client.get("/prefs?foo=baz")

    assert list(john.preferences.values_list("value", flat=True)) == ["bar"]
    assert client.session[SESSION_KEY] == {"foo": "baz"}


def test_update_session(client):
    """Accessing a session after one day updates its last visit time, so
    that the session doesn't get purged."""
    now = time.time()
    anonymous_session(client, **{SESSION_KEY: {"foo": "bar"}, LAST_VISIT_KEY: 1})

    response = client.get("/prefs?modified=True")  # updating does require changes

    assert response.cookies["sessionid"]["max-age"] == 90 * 86400
    assert client.session.get_expiry_age() == 90 * 86400
    assert abs(client.session[LAST_VISIT_KEY] - now) < 60


def _purge_anonymous_session(monkeypatch):
    """Create anonymous sessions last visited at different times, purge
    the expired ones, and return the names of those that remain."""
    now = int(time.time())
    lifetime = 90 * 86400  # default lifetime
    names = {}
    for name, last_visit in (
        ("123456", now),
        ("987654", now - lifetime - 3600),
        ("876543", now - lifetime + 3600),
        ("765432", now - 3600),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(time, "time", lambda last_visit=last_visit: last_visit)
            patch.setattr(
                timezone,
                "now",
                lambda last_visit=last_visit: datetime.fromtimestamp(last_visit, UTC),
            )
            request = MockRequest()
            request.prefs["foo"] = "bar"
            request.prefs.save()
            request.session.save()
        names[request.session.session_key] = name

    call_command("clearsessions")

    return sorted(
        names[key] for key in Session.objects.values_list("session_key", flat=True)
    )


def test_purge_anonymous_session(monkeypatch):
    """Old sessions get purged."""
    sids = _purge_anonymous_session(monkeypatch)
    assert sids == ["123456", "765432", "876543"]


def test_purge_anonymous_session_with_short_lifetime(monkeypatch):
    config.set("trac", "anonymous_session_lifetime", "1")
    config.save()
    sids = _purge_anonymous_session(monkeypatch)
    assert sids == ["123456", "765432"]


def test_purge_anonymous_session_disabled(monkeypatch):
    config.set("trac", "anonymous_session_lifetime", "0")
    config.save()
    sids = _purge_anonymous_session(monkeypatch)
    assert sids == ["123456", "765432", "876543", "987654"]


def test_session_get_session_with_invalid_sid():
    """The key of a session to load must be alphanumeric."""
    from tracjo.prefs.web_ui import PreferencesModule

    def get_session(sid):
        request = MockRequest(
            method="POST",
            path_info="/prefs/advanced",
            args={"loadsid": sid, "restore": True},
        )
        PreferencesModule().process_request(request, "advanced")
        return [str(warning) for warning in request.chrome["warnings"]]

    # valid keys, of no session
    assert get_session("0123456789") == ["Session '0123456789' not found"]
    assert get_session("abcxyz") == ["Session 'abcxyz' not found"]
    assert get_session("abc123xyz") == ["Session 'abc123xyz' not found"]
    for sid in (
        "abc 123 xyz",
        "abc-123-xyz",
        "abc<i>123</i>xyz",
        "abc123xÿz",
        "abc¹₂³xyz",  # Unicode digits
    ):
        with pytest.raises(TracValueError):
            get_session(sid)


def test_anonymous_without_preferences_gets_no_session(client):
    response = client.get("/prefs")
    assert response.json() == {
        "prefs": {},
        "sid": None,
        "authenticated": False,
        "authname": "anonymous",
    }
    assert "sessionid" not in response.cookies
    assert Session.objects.count() == 0


def test_anonymous_request_costs_one_query_once_caches_are_warm(
    client, django_assert_num_queries
):
    client.get("/untouched")
    # the generations of the cached values (configuration, permissions...)
    with django_assert_num_queries(1):
        client.get("/untouched")


def test_anonymous_preferences_live_in_the_session(client):
    client.get("/prefs?name=Anon&tz=UTC")
    assert "sessionid" in client.cookies
    data = client.session
    assert data[SESSION_KEY] == {"name": "Anon", "tz": "UTC"}
    assert time.time() - data[LAST_VISIT_KEY] < 60

    response = client.get("/prefs?tz=")
    assert response.json()["prefs"] == {"name": "Anon"}
    assert response.json()["sid"] == client.session.session_key
    assert client.session[SESSION_KEY] == {"name": "Anon"}


def test_empty_anonymous_preferences_are_dropped(client):
    client.get("/prefs?tz=UTC")
    client.get("/prefs?tz=")
    assert SESSION_KEY not in client.session
    assert LAST_VISIT_KEY not in client.session


def test_anonymous_session_lifetime_option(client):
    config.set("trac", "anonymous_session_lifetime", "10")
    config.save()
    client.get("/prefs?tz=UTC")
    assert client.session.get_expiry_age() == 10 * 86400


def test_preferences_are_not_saved_after_a_server_error(client):
    assert client.get("/failing").status_code == 500
    assert Session.objects.count() == 0


def test_authenticated_preferences_live_in_the_database(client):
    joe = User.objects.create(username="joe")
    client.force_login(joe)
    response = client.get("/prefs?name=Joe&tz=UTC")
    assert response.json() == {
        "prefs": {"name": "Joe", "tz": "UTC"},
        "sid": "joe",
        "authenticated": True,
        "authname": "joe",
    }
    joe.refresh_from_db()
    assert joe.name == "Joe"
    assert joe.preferences.get().value == "UTC"
    assert SESSION_KEY not in client.session


# -- promotion of the anonymous preferences at login


def login(client, username="joe", password="secret"):
    return client.post("/login", {"username": username, "password": password})


def test_anonymous_preferences_are_promoted_at_first_login(client):
    joe = User.objects.create_user("joe", password="secret")
    client.get("/prefs?name=Joe&email=joe@example.org&tz=UTC&language=fr")
    assert login(client).status_code == 302

    joe.refresh_from_db()
    assert (joe.name, joe.email) == ("Joe", "joe@example.org")
    assert dict(joe.preferences.values_list("name", "value")) == {
        "tz": "UTC",
        "language": "fr",
    }
    assert SESSION_KEY not in client.session
    assert client.get("/prefs").json()["prefs"] == {
        "name": "Joe",
        "email": "joe@example.org",
        "tz": "UTC",
        "language": "fr",
    }


def test_existing_account_data_wins_over_anonymous_preferences(client):
    joe = User.objects.create_user("joe", password="secret", name="Joe Bloggs")
    joe.preferences.create(name="tz", value="Europe/Paris")
    client.get("/prefs?name=Anon&email=anon@example.org&tz=UTC&language=fr")
    login(client)

    joe.refresh_from_db()
    assert (joe.name, joe.email) == ("Joe Bloggs", "anon@example.org")
    assert dict(joe.preferences.values_list("name", "value")) == {"tz": "Europe/Paris"}
    assert SESSION_KEY not in client.session


def test_session_promotion():
    """What a visitor set anonymously goes to their account when they log
    in."""
    for username in USERNAMES:
        User.objects.create_user(username, password="secret")
        client = Client()
        client.get("/prefs?foo=bar")
        assert login(client, username).status_code == 302
        assert client.get("/prefs").json() == {
            "prefs": {"foo": "bar"},
            "sid": username,
            "authenticated": True,
            "authname": username,
        }

    users = User.objects.values_list("username", flat=True)
    assert set(users) == set(USERNAMES)


@pytest.fixture
def remote_user(settings):
    """Trust the user name set by the web server (``TRACJO_REMOTE_USER``)."""
    middleware = list(settings.MIDDLEWARE)
    index = middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    middleware.insert(
        index + 1, "django.contrib.auth.middleware.PersistentRemoteUserMiddleware"
    )
    settings.MIDDLEWARE = middleware
    settings.AUTHENTICATION_BACKENDS = [
        "tracjo.accounts.backends.RemoteUserBackend",
        *settings.AUTHENTICATION_BACKENDS,
    ]


def test_new_session_promotion(remote_user):
    """Without a preexisting anonymous session, the account is created
    when the user logs in."""
    for username in USERNAMES:
        response = Client().get("/prefs?foo=bar", REMOTE_USER=username)
        assert response.json() == {
            "prefs": {"foo": "bar"},
            "sid": username,
            "authenticated": True,
            "authname": username,
        }

    users = User.objects.values_list("username", "is_active")
    assert set(users) == {(username, True) for username in USERNAMES}
