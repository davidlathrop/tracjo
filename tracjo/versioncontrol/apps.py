import threading

from django.apps import AppConfig


def _attribute_changed(sender, instance, **kwargs):
    """Keep the caches current when a row of the ``repository`` table is
    saved or deleted one by one, however that is done (Django admin,
    shell). The code of the app changes these rows in bulk and invalidates
    the caches itself, as Trac does."""
    from .api import DbRepositoryProvider, RepositoryManager
    from .cache import CACHE_METADATA_KEYS, invalidate_metadata

    if instance.name in DbRepositoryProvider.repository_attrs:
        del RepositoryManager()._repositories_token
    if instance.name in CACHE_METADATA_KEYS:
        invalidate_metadata(instance.id)


def _close_repositories(**kwargs):
    """Close the repositories opened by the request that ends."""
    from .api import shutdown_repositories

    shutdown_repositories(threading.get_ident())


def _environment_created(**kwargs):
    from tracjo.core.components import registry

    from .admin import VersionControlAdmin

    admin = registry[VersionControlAdmin]
    if admin is not None:
        admin.environment_created()


class VersionControlConfig(AppConfig):
    name = "tracjo.versioncontrol"
    label = "versioncontrol"
    verbose_name = "Version control"

    def ready(self):
        from django.core.signals import request_finished
        from django.db.models.signals import post_delete, post_save

        from tracjo.core.signals import environment_created

        # Importing these modules registers their components.
        from . import admin, api, cache, svn_authz  # noqa: F401
        from .models import RepositoryAttribute
        from .web_ui import browser, changeset, log  # noqa: F401

        for signal in (post_save, post_delete):
            signal.connect(
                _attribute_changed,
                sender=RepositoryAttribute,
                dispatch_uid=f"tracjo.versioncontrol.attribute_changed.{id(signal)}",
            )
        request_finished.connect(
            _close_repositories, dispatch_uid="tracjo.versioncontrol.close"
        )
        environment_created.connect(
            _environment_created,
            dispatch_uid="tracjo.versioncontrol.environment_created",
        )
