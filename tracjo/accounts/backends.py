"""Authentication backends honouring Trac's authentication options."""

from django.contrib.auth import backends

from .api import LoginModule

__all__ = ["ModelBackend", "RemoteUserBackend"]


class ModelBackend(backends.ModelBackend):
    """Password authentication against the user accounts.

    With ``[trac] ignore_auth_case`` enabled, login names are converted
    to lower case.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is not None and LoginModule().ignore_case:
            username = username.lower()
        return super().authenticate(request, username, password, **kwargs)


class RemoteUserBackend(backends.RemoteUserBackend):
    """Trusts the user name established by the web server, creating the
    account on first login, as Trac does.

    Enabled by the ``TRACJO_REMOTE_USER`` environment variable.
    """

    def clean_username(self, username):
        if LoginModule().ignore_case:
            username = username.lower()
        return username

    def configure_user(self, request, user, created=True):
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        return user
