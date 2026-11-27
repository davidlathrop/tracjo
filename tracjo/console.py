"""The ``tracjo-admin`` command, Tracjo's counterpart of ``trac-admin``.

It is Django's ``manage.py`` with the settings module defaulting to
`tracjo.conf.settings`, with these differences:

- without arguments, it prints a short usage (`USAGE`) instead of the list
  of all commands, which ``tracjo-admin help`` prints;
- ``tracjo-admin version <subcommand>`` is the ``version`` command of the
  ticket system, not Django's version;
- ``tracjo-admin initenv`` creates the environment directory before the
  settings are loaded, since they read the secret key from it;
- the ``[logging]`` options of the project apply to the commands, as they
  apply to the web requests (`tracjo.core.log.setup_log`).
"""

import os
import sys

USAGE = """\
tracjo-admin - The Tracjo Administration Console {version}

Usage: tracjo-admin <command> [subcommand] [option ...]

  tracjo-admin console         start the interactive administration console
  tracjo-admin console help    list the commands of trac-admin
  tracjo-admin help            list all the commands, Django's included
  tracjo-admin help <command>  show the help of a command

The environment is in {env_dir}
(TRACJO_ENV_DIR; create it with "tracjo-admin initenv").
"""


def usage():
    """Return the text that ``tracjo-admin`` prints without arguments."""
    import tracjo
    from tracjo.conf.env import get_env_dir

    return USAGE.format(version=tracjo.__version__, env_dir=get_env_dir())


def _management_utility(argv):
    from django.apps import apps
    from django.core.management import ManagementUtility

    class Utility(ManagementUtility):
        def fetch_command(self, subcommand):
            command = super().fetch_command(subcommand)
            if apps.ready:
                # Once Django is set up, before the command runs.
                from tracjo.core.log import setup_log

                setup_log()
            return command

    return Utility(argv)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tracjo.conf.settings")

    if len(argv) < 2:
        sys.stdout.write(usage())
        return

    if argv[1] == "initenv":
        # The environment directory holds the secret key, which the
        # settings need: create it before Django loads the settings.
        from tracjo.conf.env import create_env_dir, get_env_dir

        create_env_dir(get_env_dir())

    utility = _management_utility(argv)
    if len(argv) > 2 and argv[1] == "version":
        # Django answers ``version`` with its own version number, whatever
        # follows; ``tracjo-admin version list`` is the command managing
        # the versions of the ticket system (``--version`` stays Django's).
        import django

        django.setup()
        utility.fetch_command("version").run_from_argv(argv)
        return

    utility.execute()


if __name__ == "__main__":
    main()
