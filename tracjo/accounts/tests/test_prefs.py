import time

import pytest
from django.contrib.sessions.models import Session
from django.utils import timezone

from tracjo.accounts.models import User
from tracjo.accounts.prefs import (
    LAST_VISIT_KEY,
    SESSION_KEY,
    PreferenceStore,
    UserPreferences,
)
from tracjo.core.config import config

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tracjo.accounts.tests.urls")]


# -- PreferenceStore (Trac's SessionDict tests)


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


# -- RequestPreferences (Trac's Session tests)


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
