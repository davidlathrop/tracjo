from django.apps import AppConfig


class McpConfig(AppConfig):
    name = "tracjo.mcp"
    label = "mcp"
    verbose_name = "Model Context Protocol"

    def ready(self):
        # Importing these modules registers their components.
        from . import oauth, prefs, prompts, resources, server  # noqa: F401
        from .tools import (  # noqa: F401
            attachments,
            reports,
            roadmap,
            site,
            source,
            tickets,
            wiki,
        )
