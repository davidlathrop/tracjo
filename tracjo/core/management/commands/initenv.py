from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from tracjo.conf.env import create_env_dir
from tracjo.core.config import config
from tracjo.core.models import System
from tracjo.core.signals import environment_created

INITIALIZED_KEY = "environment_created"


class Command(BaseCommand):
    help = (
        "Create and initialize the environment: its directory, the database "
        "schema and the default data (Trac's 'initenv')."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "project_name", nargs="?", help="Name of the project ([project] name)"
        )
        parser.add_argument(
            "--no-default-data",
            action="store_true",
            help="Don't insert the sample components, milestones, versions "
            "and reports (the default wiki pages are installed all the same, "
            "as in Trac)",
        )

    def handle(self, project_name=None, no_default_data=False, **options):
        verbosity = options["verbosity"]
        env_dir = settings.TRACJO_ENV_DIR
        create_env_dir(env_dir)

        call_command("migrate", interactive=False, verbosity=min(verbosity, 1))

        if System.objects.filter(name=INITIALIZED_KEY).exists():
            self.stdout.write(
                f"The environment in {env_dir} was already initialized; "
                "the database schema is up to date."
            )
            return

        environment_created.send(sender=None, default_data=not no_default_data)
        if project_name:
            config.set("project", "name", project_name)
            config.save()
        System.objects.create(name=INITIALIZED_KEY, value=timezone.now().isoformat())

        self.stdout.write(
            self.style.SUCCESS(f"Environment created in {env_dir}.")
            + "\n\nCreate an administrator account with:\n\n"
            "    tracjo-admin createsuperuser\n\n"
            "then start the development server with:\n\n"
            "    tracjo-admin runserver\n"
        )
