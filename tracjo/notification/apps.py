from django.apps import AppConfig


class NotificationConfig(AppConfig):
    name = "tracjo.notification"
    label = "notification"
    verbose_name = "Notifications"

    def ready(self):
        # Import the modules defining components here, so that they are
        # registered when Django starts.
        pass
