from django.apps import AppConfig


def _row_saved(sender, instance, created, **kwargs):
    """Keep the caches current when a row of the ``wiki`` table is saved,
    however that is done (wiki pages, Django admin, shell)."""
    from .api import WikiSystem
    from .models import invalidate_caches

    # A new version of a known page doesn't change the set of page names.
    known = created and instance.name in WikiSystem().pages
    invalidate_caches(instance.name, names_changed=not known)


def _row_deleted(sender, instance, **kwargs):
    """Keep the caches current when a row of the ``wiki`` table is
    deleted."""
    from .api import WikiSystem
    from .models import invalidate_caches

    # The page is gone with its last version only.
    gone = (
        instance.name in WikiSystem().pages
        and not sender.objects.filter(name=instance.name).exists()
    )
    invalidate_caches(instance.name, names_changed=gone)


class WikiConfig(AppConfig):
    name = "tracjo.wiki"
    label = "wiki"
    verbose_name = "Wiki"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        # Importing these modules registers their components.
        from . import api, intertrac, interwiki, parser, web_api  # noqa: F401
        from .models import WikiPage

        post_save.connect(
            _row_saved, sender=WikiPage, dispatch_uid="tracjo.wiki.row_saved"
        )
        post_delete.connect(
            _row_deleted, sender=WikiPage, dispatch_uid="tracjo.wiki.row_deleted"
        )
