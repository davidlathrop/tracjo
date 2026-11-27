"""Optional components (Trac's ``tracopt`` package).

Components in ``tracjo.contrib`` are disabled by default; enable them in
the ``[components]`` section, for example::

    [components]
    tracjo.contrib.versioncontrol.git.* = enabled
"""

import importlib
import importlib.util
import logging

from django.apps import AppConfig

log = logging.getLogger(__name__)

#: The modules defining the optional components. Those that do not exist
#: yet are skipped; those whose third-party library is missing are skipped
#: with a log message.
OPTIONAL_MODULES = (
    "versioncontrol.git.git_fs",
    "versioncontrol.svn.svn_fs",
    "versioncontrol.svn.svn_prop",
    "perm.authz_policy",
    "perm.config_perm_provider",
    "ticket.clone",
    "ticket.commit_updater",
    "ticket.deleter",
)


class ContribConfig(AppConfig):
    name = "tracjo.contrib"
    label = "contrib"
    verbose_name = "Optional components"

    def ready(self):
        for module in OPTIONAL_MODULES:
            name = f"{self.name}.{module}"
            try:
                spec = importlib.util.find_spec(name)
            except ModuleNotFoundError:  # a parent package doesn't exist yet
                continue
            if spec is None:
                continue
            try:
                importlib.import_module(name)
            except ImportError as e:
                # A library the module needs is not installed.
                log.info("Optional components of %s unavailable: %s", name, e)
