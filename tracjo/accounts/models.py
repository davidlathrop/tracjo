from django.contrib.auth.models import AbstractUser
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

#: Subjects with a special meaning in the permission system.
RESERVED_USERNAMES = frozenset({"anonymous", "authenticated"})


def validate_username_not_reserved(value):
    if value.lower() in RESERVED_USERNAMES:
        raise ValidationError(
            _("“%(value)s” is a reserved name."),
            code="reserved",
            params={"value": value},
        )
    if value.isupper():
        raise ValidationError(
            _("All upper-cased tokens are reserved for permission names."),
            code="reserved",
        )


class User(AbstractUser):
    """A user account.

    The `username` is the name Trac knows the user by: it is what tickets
    and wiki pages record as author, and what permissions are granted to.
    `name` and `email` are the "full name" and "email address" a Trac user
    sets in the preferences.
    """

    first_name = None
    last_name = None

    username = models.CharField(
        _("username"),
        max_length=255,
        unique=True,
        help_text=_("Required. Letters, digits and @/./+/-/_ only."),
        validators=[UnicodeUsernameValidator(), validate_username_not_reserved],
        error_messages={"unique": _("A user with that username already exists.")},
    )
    name = models.CharField(_("full name"), max_length=255, blank=True)

    class Meta(AbstractUser.Meta):
        ordering = ["username"]

    def get_full_name(self):
        return self.name.strip()

    def get_short_name(self):
        return self.name.strip() or self.username


class UserPreference(models.Model):
    """A preference of a user: what Trac stores as an attribute of an
    authenticated session (time zone, language, default handler...)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="preferences")
    name = models.CharField(max_length=255)
    value = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"], name="accounts_userpreference_unique"
            )
        ]
        ordering = ["user", "name"]

    def __str__(self):
        return f"{self.user}: {self.name} = {self.value}"
