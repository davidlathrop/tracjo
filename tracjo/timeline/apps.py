from django.apps import AppConfig


class TimelineConfig(AppConfig):
    name = "tracjo.timeline"
    label = "timeline"
    verbose_name = "Timeline"

    def ready(self):
        # Importing the module registers its components.
        from . import web_ui  # noqa: F401
