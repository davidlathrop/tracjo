import pytest
from django.core.exceptions import ValidationError

from tracjo.accounts.api import (
    get_known_users,
    get_user_attribute,
    invalidate_known_users_cache,
)
from tracjo.accounts.models import User, UserPreference

pytestmark = pytest.mark.django_db


def test_user_has_a_single_name_field():
    user = User.objects.create_user("joe", "joe@example.org", name=" Joe Bloggs ")
    assert user.get_full_name() == "Joe Bloggs"
    assert user.get_short_name() == "Joe Bloggs"
    assert User(username="jane").get_short_name() == "jane"
    fields = {field.name for field in User._meta.get_fields()}
    assert "name" in fields
    assert not {"first_name", "last_name"} & fields
    assert str(user) == "joe"


@pytest.mark.parametrize("username", ["anonymous", "Authenticated", "ADMIN", "a b"])
def test_reserved_and_invalid_usernames_are_rejected(username):
    with pytest.raises(ValidationError):
        User(username=username, password="x").full_clean()


@pytest.mark.parametrize("username", ["joe", "Joe.Bloggs", "joe@example.org", "j-b_1"])
def test_valid_usernames(username):
    User(username=username, password="x").full_clean()


def test_preferences_are_unique_per_user():
    joe = User.objects.create(username="joe")
    UserPreference.objects.create(user=joe, name="tz", value="UTC")
    assert str(joe.preferences.get()) == "joe: tz = UTC"
    with pytest.raises(Exception, match=r"(?i)unique"):
        UserPreference.objects.create(user=joe, name="tz", value="CET")


def test_get_known_users():
    User.objects.create(username="joe", name="Joe", email="joe@example.org")
    User.objects.create(username="amy")
    User.objects.create(username="gone", is_active=False)
    assert list(get_known_users()) == [
        ("amy", None, None),
        ("joe", "Joe", "joe@example.org"),
    ]
    assert get_known_users(as_dict=True) == {
        "amy": (None, None),
        "joe": ("Joe", "joe@example.org"),
    }


def test_known_users_follow_changes_of_the_accounts():
    assert list(get_known_users()) == []
    joe = User.objects.create(username="joe")
    assert list(get_known_users()) == [("joe", None, None)]
    joe.name = "Joe"
    joe.save()
    assert get_known_users(as_dict=True) == {"joe": ("Joe", None)}
    joe.delete()
    assert get_known_users(as_dict=True) == {}


def test_bulk_changes_need_an_explicit_invalidation():
    User.objects.create(username="joe")
    assert len(list(get_known_users())) == 1
    User.objects.update(name="Changed")
    invalidate_known_users_cache()
    assert list(get_known_users()) == [("joe", "Changed", None)]


def test_get_user_attribute():
    joe = User.objects.create(username="joe", email="joe@example.org")
    joe.preferences.create(name="tz", value="Europe/Paris")
    assert get_user_attribute("joe", "email") == "joe@example.org"
    assert get_user_attribute("joe", "tz") == "Europe/Paris"
    assert get_user_attribute("joe", "language") is None
    assert get_user_attribute("joe", "language", "en") == "en"
    assert get_user_attribute("nobody", "email", "x") == "x"
