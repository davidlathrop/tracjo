from django.apps import AppConfig

#: The permissions of a new environment (Trac's ``db_default.get_data``).
DEFAULT_PERMISSIONS = (
    ("anonymous", "LOG_VIEW"),
    ("anonymous", "FILE_VIEW"),
    ("anonymous", "WIKI_VIEW"),
    ("authenticated", "WIKI_CREATE"),
    ("authenticated", "WIKI_MODIFY"),
    ("anonymous", "SEARCH_VIEW"),
    ("anonymous", "REPORT_VIEW"),
    ("anonymous", "REPORT_SQL_VIEW"),
    ("anonymous", "TICKET_VIEW"),
    ("authenticated", "TICKET_CREATE"),
    ("authenticated", "TICKET_MODIFY"),
    ("anonymous", "BROWSER_VIEW"),
    ("anonymous", "TIMELINE_VIEW"),
    ("anonymous", "CHANGESET_VIEW"),
    ("anonymous", "ROADMAP_VIEW"),
    ("anonymous", "MILESTONE_VIEW"),
)


def insert_default_permissions(default_data=True, **kwargs):
    """Grant the default permissions of a new environment."""
    from .models import PermissionRule

    if not default_data or PermissionRule.objects.exists():
        return
    PermissionRule.objects.bulk_create(
        PermissionRule(username=username, action=action)
        for username, action in DEFAULT_PERMISSIONS
    )
    _rule_changed()


def _rule_changed(**kwargs):
    """Make a change of the permission rules visible, however it was made
    (permission system, Django admin, shell)."""
    from .api import DefaultPermissionStore, PermissionSystem

    DefaultPermissionStore().invalidate()
    PermissionSystem()._clear_caches()


def _user_changed(sender, update_fields=None, **kwargs):
    """Keep the cached set of superusers current."""
    from .api import PermissionSystem

    relevant = {"username", "is_superuser", "is_active"}
    if update_fields is None or relevant & set(update_fields):
        PermissionSystem().invalidate_superusers()


class PermConfig(AppConfig):
    name = "tracjo.perm"
    label = "perm"
    verbose_name = "Permissions"

    def ready(self):
        from django.contrib.auth import get_user_model
        from django.db.models.signals import post_delete, post_save

        from tracjo.core.signals import environment_created

        from . import api  # noqa: F401 - registers the components
        from .models import PermissionRule

        for signal in (post_save, post_delete):
            signal.connect(
                _rule_changed,
                sender=PermissionRule,
                dispatch_uid=f"tracjo.perm.rule_changed.{id(signal)}",
            )
        environment_created.connect(
            insert_default_permissions, dispatch_uid="tracjo.perm.default_data"
        )
        user_model = get_user_model()
        post_save.connect(
            _user_changed, sender=user_model, dispatch_uid="tracjo.perm.user_saved"
        )
        post_delete.connect(
            _user_changed, sender=user_model, dispatch_uid="tracjo.perm.user_deleted"
        )
