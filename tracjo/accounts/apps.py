from django.apps import AppConfig


def _user_logged_in(sender, request, user, **kwargs):
    from .middleware import AUTH_IP_KEY
    from .prefs import promote_anonymous_preferences

    if request is None:
        return
    promote_anonymous_preferences(request, user)
    request.session[AUTH_IP_KEY] = request.META.get("REMOTE_ADDR")


def _user_changed(sender, update_fields=None, **kwargs):
    """Keep the cached list of known users current."""
    from .api import invalidate_known_users_cache

    relevant = {"username", "name", "email", "is_active"}
    if update_fields is None or relevant & set(update_fields):
        invalidate_known_users_cache()


class AccountsConfig(AppConfig):
    name = "tracjo.accounts"
    label = "accounts"
    verbose_name = "Accounts"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in
        from django.db.models.signals import post_delete, post_save

        from . import api  # noqa: F401 - registers the components
        from .models import User

        user_logged_in.connect(_user_logged_in, dispatch_uid="tracjo.accounts.login")
        post_save.connect(
            _user_changed, sender=User, dispatch_uid="tracjo.accounts.user_saved"
        )
        post_delete.connect(
            _user_changed, sender=User, dispatch_uid="tracjo.accounts.user_deleted"
        )
