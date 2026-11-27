from django.apps import AppConfig

#: The ticket data of a new environment (Trac's ``db_default.get_data``).
DEFAULT_COMPONENTS = (("component1", "somebody"), ("component2", "somebody"))
DEFAULT_MILESTONES = ("milestone1", "milestone2", "milestone3", "milestone4")
DEFAULT_VERSIONS = ("1.0", "2.0")
DEFAULT_ENUMS = (
    ("resolution", "fixed", "1"),
    ("resolution", "invalid", "2"),
    ("resolution", "wontfix", "3"),
    ("resolution", "duplicate", "4"),
    ("resolution", "worksforme", "5"),
    ("priority", "blocker", "1"),
    ("priority", "critical", "2"),
    ("priority", "major", "3"),
    ("priority", "minor", "4"),
    ("priority", "trivial", "5"),
    ("ticket_type", "defect", "1"),
    ("ticket_type", "enhancement", "2"),
    ("ticket_type", "task", "3"),
)


def insert_default_data(default_data=True, **kwargs):
    """Insert the components, milestones, versions, resolutions, priorities
    and ticket types of a new environment, each in a table that is still
    empty."""
    from .models import Component, Enum, Milestone, Version, invalidate_caches

    if not default_data:
        return
    if not Component.objects.exists():
        Component.objects.bulk_create(
            Component(name=name, owner=owner) for name, owner in DEFAULT_COMPONENTS
        )
    if not Milestone.objects.exists():
        Milestone.objects.bulk_create(
            Milestone(name=name, description=None) for name in DEFAULT_MILESTONES
        )
    if not Version.objects.exists():
        Version.objects.bulk_create(Version(name=name) for name in DEFAULT_VERSIONS)
    if not Enum.objects.exists():
        Enum.objects.bulk_create(
            Enum(type=type, name=name, value=value)
            for type, name, value in DEFAULT_ENUMS
        )
    invalidate_caches()  # `bulk_create` sends no signals


def _environment_created(**kwargs):
    from .default_workflow import ConfigurableTicketWorkflow

    ConfigurableTicketWorkflow().environment_created()


def _row_changed(sender, **kwargs):
    """Keep the caches current when a row that the ticket fields are made
    of is saved or deleted, however that is done (models, Django admin,
    shell)."""
    from .models import Component, Enum, Milestone, Version, invalidate_caches

    # The typed enums are proxy models, each one a sender of its own.
    if issubclass(sender, (Enum, Component, Milestone, Version)):
        invalidate_caches(milestones=issubclass(sender, Milestone))


#: The modules of the ticket subsystem that define components, besides
#: `api`, `default_workflow` and `models`. They are ported one by one; those
#: that do not exist yet are skipped.
OPTIONAL_MODULES = (
    "web_ui",
    "query",
    "report",
    "batch",
    "roadmap",
    "admin",
    "notification",
)


def _import_if_present(module_name):
    """Import a module, unless it does not exist (an error raised while
    importing a module that does exist is not hidden)."""
    import importlib
    import importlib.util

    if importlib.util.find_spec(module_name) is not None:
        importlib.import_module(module_name)


class TicketsConfig(AppConfig):
    name = "tracjo.tickets"
    label = "tickets"
    verbose_name = "Tickets"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from tracjo.core.signals import environment_created

        # Importing these modules registers their components.
        from . import api, default_workflow, models  # noqa: F401

        for module in OPTIONAL_MODULES:
            _import_if_present(f"{self.name}.{module}")

        for signal in (post_save, post_delete):
            signal.connect(
                _row_changed, dispatch_uid=f"tracjo.tickets.row_changed.{id(signal)}"
            )
        environment_created.connect(
            insert_default_data, dispatch_uid="tracjo.tickets.default_data"
        )
        environment_created.connect(
            _environment_created, dispatch_uid="tracjo.tickets.environment_created"
        )
