from importlib import import_module

from django.apps import AppConfig

#: Modules whose components need an optional library.
OPTIONAL_MODULES = {
    "pygments": "pygments",
    "rst": "docutils",
    "txtl": "textile",
}


def import_optional(name):
    """Import the module `name` of this package if the library it needs
    is installed. Return the module, or `None`."""
    library = OPTIONAL_MODULES[name]
    try:
        return import_module(f"{__package__}.{name}")
    except ImportError as e:
        if (e.name or "").split(".")[0] != library:
            raise  # not the optional library: a real error
        return None


class MimeviewConfig(AppConfig):
    name = "tracjo.mimeview"
    label = "mimeview"
    verbose_name = "File previews"

    def ready(self):
        # Import the modules defining components here, so that they are
        # registered when Django starts.
        from . import api, patch  # noqa: F401

        for name in OPTIONAL_MODULES:
            import_optional(name)
