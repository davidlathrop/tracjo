"""Per-user attributes and preferences (ported from ``trac.web.session``).

Trac keeps a "session" for every visitor: a small dictionary of strings
holding the user's full name and e-mail address, preferences such as time
zone and language, and UI state. Tracjo offers the same dictionary as
``request.prefs`` and stores it the Django way:

* for a logged-in user, ``name`` and ``email`` are the fields of the
  `User` and everything else is a `UserPreference` row;
* for an anonymous visitor, the dictionary lives in the Django session.

When a visitor logs in for the first time, what they set anonymously is
carried over to their account (see `promote_anonymous_preferences`).
"""

import time

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from tracjo.utils import as_bool, as_float, as_int

__all__ = [
    "PreferenceStore",
    "RequestPreferences",
    "UserPreferences",
    "promote_anonymous_preferences",
]

#: Keys of the Django session holding an anonymous visitor's data.
SESSION_KEY = "tracjo.prefs"
LAST_VISIT_KEY = "tracjo.last_visit"

#: The last visit time of an anonymous session is refreshed once a day.
UPDATE_INTERVAL = 3600 * 24

#: How long an anonymous session lasts when ``[trac]
#: anonymous_session_lifetime`` is 0, which keeps the sessions forever:
#: a Django session must have an expiry date.
NEVER_PURGED_AGE = 3600 * 24 * 365 * 100

#: Attributes stored as fields of the user rather than as preferences.
USER_FIELDS = ("name", "email")


class PreferenceStore(dict):
    """A dictionary of strings with typed accessors (Trac's
    ``SessionDict``)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.authenticated = False
        self.last_visit = 0
        self.sid = None

    def __setitem__(self, key, value):
        super().__setitem__(key, str(value))

    def as_bool(self, key, default=None):
        """Return the value as a boolean, or `default` if the key is
        missing or the value cannot be converted."""
        if key not in self:
            return default
        return as_bool(self[key], default)

    def as_int(self, key, default=None, min=None, max=None):
        """Return the value as an integer limited to the given bounds,
        or `default` if the key is missing or the value is not a number."""
        if key not in self:
            return default
        return as_int(self[key], default, min, max)

    def as_float(self, key, default=None, min=None, max=None):
        """Return the value as a float limited to the given bounds, or
        `default` if the key is missing or the value is not a number."""
        if key not in self:
            return default
        return as_float(self[key], default, min, max)

    def set(self, key, value, default=None):
        """Set a variable, or remove it if it's equal to the default
        value."""
        value = str(value)
        if default is not None and value == str(default):
            self.pop(key, None)
            return
        super().__setitem__(key, value)


class UserPreferences(PreferenceStore):
    """The attributes of the user called `username`, whether or not a
    request of that user is being handled (Trac's ``DetachedSession``).

    Saving the attributes of an unknown user creates an account without
    a usable password, as Trac creates a session for a user who has not
    logged in yet.
    """

    def __init__(self, username):
        super().__init__()
        self._user = None
        self._old = {}
        if username:
            self.sid = username
            self.authenticated = True
            self._load(get_user_model().objects.filter(username=username).first())

    def _load(self, user):
        self._user = user
        self.clear()
        self.last_visit = 0
        if user is not None:
            for field in USER_FIELDS:
                value = getattr(user, field)
                if value:
                    dict.__setitem__(self, field, value)
            self.update(user.preferences.values_list("name", "value"))
            if user.last_login:
                self.last_visit = int(user.last_login.timestamp())
        self._old = dict(self)

    def save(self):
        if self._user is not None and self == self._old:
            return
        with transaction.atomic():
            user = self._user
            if user is None:
                user = self._user = self._create_user()

            changed_fields = []
            for field in USER_FIELDS:
                value = self.get(field, "")
                if getattr(user, field) != value:
                    setattr(user, field, value)
                    changed_fields.append(field)
            if changed_fields:
                user.save(update_fields=changed_fields)

            old = {k: v for k, v in self._old.items() if k not in USER_FIELDS}
            new = {k: v for k, v in self.items() if k not in USER_FIELDS}
            removed = old.keys() - new.keys()
            if removed:
                user.preferences.filter(name__in=removed).delete()
            for name, value in new.items():
                if old.get(name) != value:
                    user.preferences.update_or_create(
                        name=name, defaults={"value": value}
                    )
        self._old = dict(self)

    def _create_user(self):
        user_model = get_user_model()
        user = user_model(username=self.sid)
        user.set_unusable_password()
        try:
            with transaction.atomic():
                user.save()
        except IntegrityError:  # created by a concurrent request
            user = user_model.objects.get(username=self.sid)
        return user


class RequestPreferences(UserPreferences):
    """The attributes of the visitor making a request (Trac's
    ``Session``), available as ``request.prefs``."""

    def __init__(self, request):
        super().__init__(None)
        self.request = request
        user = request.user
        if user.is_authenticated:
            self.authenticated = True
            self.sid = user.get_username()
            self._load(user)
        else:
            self.sid = request.session.session_key
            self.update(request.session.get(SESSION_KEY) or {})
            self.last_visit = request.session.get(LAST_VISIT_KEY, 0)
            self._old = dict(self)

    def save(self):
        if self.authenticated:
            super().save()
            return

        session = self.request.session
        now = int(time.time())
        if self != self._old:
            if self:
                session[SESSION_KEY] = dict(self)
            else:
                # No need to keep around empty anonymous sessions
                session.pop(SESSION_KEY, None)
                session.pop(LAST_VISIT_KEY, None)
            self._old = dict(self)
        if self and now - self.last_visit > UPDATE_INTERVAL:
            # Touching the session also pushes back its expiry date.
            self.last_visit = session[LAST_VISIT_KEY] = now
            self._set_expiry(session)
        self.sid = session.session_key

    @staticmethod
    def _set_expiry(session):
        from tracjo.core.project import project

        lifetime = project.anonymous_session_lifetime
        # As in Trac, sessions older than the lifetime are purged (Django
        # ignores them once expired, `clearsessions` deletes them), and
        # 0 disables the purge.
        session.set_expiry(lifetime * 86400 if lifetime > 0 else NEVER_PURGED_AGE)


def promote_anonymous_preferences(request, user):
    """Carry what a visitor set anonymously over to the account they just
    logged in to.

    As in Trac, the anonymous data never overrides what the account
    already has: name and e-mail address are only filled in if empty, and
    the preferences only if the account has none at all.
    """
    anonymous = request.session.pop(SESSION_KEY, None)
    request.session.pop(LAST_VISIT_KEY, None)
    if not anonymous:
        return

    changed_fields = []
    for field in USER_FIELDS:
        value = anonymous.pop(field, "")
        if value and not getattr(user, field):
            setattr(user, field, value)
            changed_fields.append(field)
    if changed_fields:
        user.save(update_fields=changed_fields)

    if anonymous and not user.preferences.exists():
        user.preferences.bulk_create(
            [
                user.preferences.model(user=user, name=name, value=value)
                for name, value in anonymous.items()
            ]
        )
