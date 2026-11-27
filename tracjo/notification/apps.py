from django.apps import AppConfig


class NotificationConfig(AppConfig):
    name = "tracjo.notification"
    label = "notification"
    verbose_name = "Notifications"

    def ready(self):
        # Importing these modules registers their components.
        from . import api, mail, prefs  # noqa: F401
