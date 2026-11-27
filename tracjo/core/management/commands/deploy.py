"""The ``deploy`` command (Trac's ``EnvironmentAdmin._do_deploy``).

What a web server needs to serve the site, in a directory:

``htdocs/``
    The static files, collected by Django's ``collectstatic`` with Trac's
    layout (``common/``, ``site/``, one directory per plugin), to be served
    under ``/chrome/``.
``cgi-bin/tracjo_wsgi.py``, ``cgi-bin/tracjo_asgi.py``
    The WSGI and ASGI entry points of the environment: they set
    ``TRACJO_ENV_DIR`` and ``DJANGO_SETTINGS_MODULE`` as they were when
    the command ran.

Trac also writes CGI and FastCGI scripts; Tracjo does not support those
front ends.
"""

import importlib
import os
import sys
import sysconfig
import textwrap
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.management.commands.collectstatic import (
    Command as CollectStaticCommand,
)
from django.core.files.storage import storages
from django.core.management import call_command

from tracjo.core.management.base import AdminCommand, AdminCommandError
from tracjo.utils import is_path_below
from tracjo.utils.text import path_to_unicode
from tracjo.utils.translation import _

SCRIPTS = {
    "tracjo_wsgi.py": (
        "WSGI",
        "django.core.wsgi",
        "get_wsgi_application",
        "gunicorn --pythonpath {script_dir} tracjo_wsgi:application",
    ),
    "tracjo_asgi.py": (
        "ASGI",
        "django.core.asgi",
        "get_asgi_application",
        "uvicorn --app-dir {script_dir} tracjo_asgi:application",
    ),
}

SCRIPT_TEMPLATE = '''\
"""{kind} entry point of the Tracjo environment {env_dir}

Written by "tracjo-admin deploy" with {python}.
Serve it with, for example:

    {example}

See the deployment documentation of Tracjo (docs/DEPLOYMENT.md).
"""

import os
{sys_path}
os.environ["TRACJO_ENV_DIR"] = {env_dir!r}
os.environ["DJANGO_SETTINGS_MODULE"] = {settings_module!r}

from {module} import {function}  # noqa: E402

application = {function}()
'''


def static_sources():
    """Return the directories that the static files are collected from,
    as ``(label, source directory, destination below htdocs)`` tuples."""
    sources = []
    for finder in finders.get_finders():
        if isinstance(finder, finders.AppDirectoriesFinder):
            for app_name in finder.apps:
                location = finder.storages[app_name].location
                sources.append((app_name, location, ""))
        elif isinstance(finder, finders.FileSystemFinder):
            for prefix, root in finder.locations:
                sources.append(("STATICFILES_DIRS", os.fspath(root), prefix))
    return sources


def settings_module_root():
    """Return the directory that must be on the Python path for the
    settings module to be imported, or `None` if it is in the installed
    packages (Tracjo's own settings, for example)."""
    name = settings.SETTINGS_MODULE
    if not name or name.split(".")[0] == "tracjo":
        return None
    module = importlib.import_module(name)
    path = Path(module.__file__).resolve().parent
    if Path(module.__file__).name == "__init__.py":
        path = path.parent
    for _each in range(name.count(".")):
        path = path.parent
    for key in ("purelib", "platlib"):
        installed = sysconfig.get_paths().get(key)
        if installed and is_path_below(path, installed):
            return None
    return path


class Command(AdminCommand):
    syntax = "<directory>"
    doc = """Extract static resources from Tracjo and all plugins

    The static files are collected (as Django's collectstatic does) in the
    htdocs directory of <directory>, to be served by the web server under
    the /chrome/ path of the site, and WSGI and ASGI scripts serving the
    environment are written in its cgi-bin directory.
    """

    def add_arguments(self, parser):
        parser.add_argument("directory", help="Directory to deploy to")

    def handle(self, directory, **options):
        target = Path(os.path.abspath(os.path.normpath(directory)))
        chrome_target = target / "htdocs"
        script_target = target / "cgi-bin"
        sources = static_sources()

        # Check source and destination to avoid recursively copying files
        for _label, root, prefix in sources:
            source = os.path.normpath(root)
            dest = chrome_target / prefix if prefix else chrome_target
            if os.path.exists(source) and is_path_below(dest, source):
                raise AdminCommandError(
                    _(
                        "Resources cannot be deployed to a target "
                        "directory that is equal to or below the source "
                        "directory '%(source)s'.\n\nPlease choose a "
                        "different target directory and try again.",
                        source=source,
                    )
                )

        # Copy static content
        chrome_target.mkdir(parents=True, exist_ok=True)
        self.printout(_("Copying resources from:"))
        label = None
        for each, root, prefix in sources:
            if each != label:
                self.printout(f"  {each}")
                label = each
            self.printout(
                f"    {os.path.normpath(root)}" + (f" ({prefix})" if prefix else "")
            )
        self._collect_static(chrome_target, options["verbosity"])

        # Create scripts
        script_target.mkdir(parents=True, exist_ok=True)
        self.printout(_("Creating scripts."))
        for name in SCRIPTS:
            self._write_script(script_target, name)

        self.printout(self._instructions(target))

    def _collect_static(self, location, verbosity):
        params = settings.STORAGES["staticfiles"]
        storage = storages.create_storage(
            {
                **params,
                "OPTIONS": {**params.get("OPTIONS", {}), "location": str(location)},
            }
        )
        command = CollectStaticCommand()
        command.storage = storage
        call_command(
            command,
            interactive=False,
            verbosity=verbosity,
            stdout=self.stdout._out,
            stderr=self.stderr._out,
        )

    def _write_script(self, script_target, name):
        kind, module, function, example = SCRIPTS[name]
        root = settings_module_root()
        sys_path = ""
        if root is not None:
            sys_path = (
                f"import sys\n\nsys.path.insert(0, {os.fspath(root)!r})  "
                "# where the settings module is\n"
            )
        text = SCRIPT_TEMPLATE.format(
            kind=kind,
            env_dir=os.fspath(settings.TRACJO_ENV_DIR),
            python=sys.executable,
            example=example.format(script_dir=script_target),
            sys_path=sys_path,
            settings_module=settings.SETTINGS_MODULE,
            module=module,
            function=function,
        )
        dest = script_target / name
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)

    def _instructions(self, target):
        script_dir = target / "cgi-bin"
        variables = sorted(
            name
            for name in os.environ
            if name.startswith("TRACJO_")
            and name not in ("TRACJO_ENV_DIR", "TRACJO_SECRET_KEY")
        )
        paragraphs = [
            fill(
                _(
                    "Tracjo does not support CGI and FastCGI: no CGI or "
                    "FastCGI script was written. Serve the site through WSGI "
                    "or ASGI."
                )
            ),
            _("To serve the site:"),
            fill(
                _(
                    "Run %(path)s with a WSGI server, for example:",
                    path=path_to_unicode(script_dir / "tracjo_wsgi.py"),
                ),
                " - ",
            ),
            "     " + SCRIPTS["tracjo_wsgi.py"][3].format(script_dir=script_dir),
            fill(
                _(
                    "or %(path)s with an ASGI server, for example:",
                    path=path_to_unicode(script_dir / "tracjo_asgi.py"),
                ),
                "   ",
            ),
            "     " + SCRIPTS["tracjo_asgi.py"][3].format(script_dir=script_dir),
            fill(
                _(
                    "Have the web server serve %(htdocs)s under the /chrome/ "
                    "path of the site, and set TRACJO_SERVE_STATIC = False in "
                    "the settings.",
                    htdocs=path_to_unicode(target / "htdocs"),
                ),
                " - ",
            ),
        ]
        if variables:
            paragraphs.append(
                fill(
                    _(
                        "The scripts do not set the other variables this "
                        "command ran with: set %(names)s in the environment "
                        "of the server.",
                        names=", ".join(variables),
                    ),
                    " - ",
                )
            )
        paragraphs.append(
            fill(_("See the deployment documentation of Tracjo (docs/DEPLOYMENT.md)."))
        )
        return "\n" + "\n\n".join(paragraphs)


def fill(text, indent=""):
    """Wrap a paragraph at 79 columns, the first line starting with
    `indent` and the others aligned with it."""
    return textwrap.fill(
        text,
        79,
        initial_indent=indent,
        subsequent_indent=" " * len(indent),
        break_on_hyphens=False,
        break_long_words=False,
    )
