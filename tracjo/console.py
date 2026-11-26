"""The ``tracjo-admin`` command, Tracjo's counterpart of ``trac-admin``.

It is Django's ``manage.py`` with the settings module defaulting to
`tracjo.conf.settings`.
"""

import os
import sys


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tracjo.conf.settings")

    if len(argv) > 1 and argv[1] == "initenv":
        # The environment directory holds the secret key, which the
        # settings need: create it before Django loads the settings.
        from tracjo.conf.env import create_env_dir, get_env_dir

        create_env_dir(get_env_dir())

    from django.core.management import execute_from_command_line

    execute_from_command_line(argv)


if __name__ == "__main__":
    main()
