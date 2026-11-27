from django.apps import AppConfig


class SearchConfig(AppConfig):
    name = "tracjo.search"
    label = "search"
    verbose_name = "Search"

    def ready(self):
        # Importing the module registers its components.
        from . import web_ui  # noqa: F401
