"""The tables of the version control subsystem (Trac's ``repository``,
``revision`` and ``node_change``).

``repository`` holds the attributes of the repositories registered in the
database (``name``, ``dir``, ``type``, ``alias``...) and the metadata of
their cache (``repository_dir``, ``youngest_rev``), one row per attribute;
``revision`` and ``node_change`` are the cache of the changesets of the
repositories that are cached (see `tracjo.versioncontrol.cache`).

The rows are written by `DbRepositoryProvider`, `RepositoryManager` and
`CachedRepository`, which also keep their caches current; rows changed one
by one by other means (the Django admin, the shell) are followed through
model signals (see `tracjo.versioncontrol.apps`).
"""
# ruff: noqa: DJ001 - Trac's text columns are nullable and empty values are
# stored as NULL, which SQL written for Trac relies on.

from django.db import models

from tracjo.core.fields import UTimestampField

__all__ = ["NodeChange", "RepositoryAttribute", "Revision"]


class RepositoryAttribute(models.Model):
    """One attribute of a repository: one row of Trac's ``repository``
    table.

    `id` is the repository's id, which the other tables refer to as
    ``repos``; the repository's name is the `value` of its ``name`` row.
    Trac's key, ``(id, name)``, is the primary key: the column holding the
    repository id is called ``id``, which leaves no room for Django's
    surrogate key.
    """

    pk = models.CompositePrimaryKey("id", "name")
    id = models.IntegerField()
    name = models.CharField(max_length=255)
    value = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "repository"
        verbose_name = "repository attribute"

    def __str__(self):
        return f"{self.id}: {self.name} = {self.value}"


class Revision(models.Model):
    """A cached changeset: one row of Trac's ``revision`` table."""

    repos = models.IntegerField()
    rev = models.CharField(max_length=255)
    time = UTimestampField(null=True)
    author = models.TextField(null=True, blank=True)
    message = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "revision"
        constraints = [
            models.UniqueConstraint(fields=["repos", "rev"], name="revision_unique")
        ]
        indexes = [
            models.Index(fields=["repos", "time"], name="revision_repos_time_idx")
        ]

    def __str__(self):
        return f"[{self.rev}] in repository {self.repos}"


class NodeChange(models.Model):
    """The change of one path in a cached changeset: one row of Trac's
    ``node_change`` table.

    `node_type` is ``D`` (directory) or ``F`` (file), `change_type` one of
    ``A`` (add), ``C`` (copy), ``D`` (delete), ``E`` (edit) and ``M``
    (move); `base_path` and `base_rev` are where the node comes from.
    """

    repos = models.IntegerField()
    rev = models.CharField(max_length=255)
    path = models.CharField(max_length=255)
    node_type = models.CharField(max_length=1, null=True, blank=True)
    change_type = models.CharField(max_length=1, null=True, blank=True)
    base_path = models.TextField(null=True, blank=True)
    base_rev = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "node_change"
        indexes = [
            models.Index(
                fields=["repos", "rev", "path"], name="node_change_repos_rev_idx"
            ),
            models.Index(
                fields=["repos", "path", "rev"], name="node_change_repos_path_idx"
            ),
        ]

    def __str__(self):
        return f"{self.change_type} {self.path} in [{self.rev}]"
