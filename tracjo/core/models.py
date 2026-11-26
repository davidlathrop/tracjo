from django.db import models


class CacheGeneration(models.Model):
    """Generation counter of one cached value (see `tracjo.core.cache`)."""

    id = models.BigIntegerField(primary_key=True)
    generation = models.IntegerField(default=0)
    key = models.CharField(max_length=255)

    class Meta:
        verbose_name = "cache generation"

    def __str__(self):
        return f"{self.key} (generation {self.generation})"


class ConfigOption(models.Model):
    """One stored configuration value (see `tracjo.core.config`).

    This table takes the place of the ``trac.ini`` file of a Trac
    environment. Values are stored as strings, exactly as they would be
    written in the ini file.
    """

    section = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    value = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["section", "name"], name="core_configoption_unique"
            )
        ]
        ordering = ["section", "name"]
        verbose_name = "configuration option"

    def __str__(self):
        return f"[{self.section}] {self.name} = {self.value}"


class System(models.Model):
    """Site-wide key/value bookkeeping (Trac's ``system`` table)."""

    name = models.CharField(primary_key=True, max_length=255)
    value = models.TextField(blank=True, default="")

    class Meta:
        db_table = "system"
        verbose_name = "system value"

    def __str__(self):
        return f"{self.name} = {self.value}"
