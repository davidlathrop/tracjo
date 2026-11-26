from django.apps import AppConfig


def _environment_created(**kwargs):
    from .chrome import Chrome

    Chrome().environment_created()


class WebConfig(AppConfig):
    name = "tracjo.web"
    label = "web"
    verbose_name = "Web interface"

    def ready(self):
        from tracjo.core.signals import environment_created

        # Importing these modules registers their components.
        from . import about, chrome, main  # noqa: F401

        environment_created.connect(
            _environment_created, dispatch_uid="tracjo.web.environment_created"
        )
