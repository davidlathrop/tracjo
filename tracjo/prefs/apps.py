from django.apps import AppConfig


class PrefsConfig(AppConfig):
    name = "tracjo.prefs"
    label = "prefs"
    verbose_name = "Preferences"

    def ready(self):
        # Importing the module registers its components.
        from . import web_ui  # noqa: F401
