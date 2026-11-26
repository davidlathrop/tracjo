from django.db import models


class PermissionRule(models.Model):
    """One row of Trac's ``permission`` table.

    A rule grants `action` to the subject `username`. An upper-case
    action is a permission (``WIKI_VIEW``); any other value is the name
    of a group the subject belongs to. Subjects are user names or group
    names, including the built-in groups ``anonymous`` and
    ``authenticated``, and need not correspond to an existing account.
    """

    username = models.CharField(max_length=255)
    action = models.CharField(max_length=255)

    class Meta:
        db_table = "permission"
        constraints = [
            models.UniqueConstraint(
                fields=["username", "action"], name="permission_unique"
            )
        ]
        ordering = ["username", "action"]
        verbose_name = "permission rule"

    def __str__(self):
        return f"{self.username}: {self.action}"
