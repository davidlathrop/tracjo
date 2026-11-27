from django.apps import AppConfig


class VersionControlConfig(AppConfig):
    name = "tracjo.versioncontrol"
    label = "versioncontrol"
    verbose_name = "Version control"

    def ready(self):
        # Import the modules defining components here, so that they are
        # registered when Django starts.
        pass
