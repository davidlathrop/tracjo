"""Plugin loading (ported from ``trac.loader``).

Components come from three places:

* **Django apps** listed in ``INSTALLED_APPS``. An app registers its
  components simply by importing the modules defining them, typically from
  ``AppConfig.ready()``.
* **Installed distributions** advertising modules in the ``tracjo.plugins``
  entry point group. The modules are imported at start-up. Their components
  must be enabled in the ``[components]`` section.
* **Single-file plugins**: every ``*.py`` file in the ``plugins`` directory
  of the environment (``TRACJO_PLUGINS_DIR``) is imported at start-up and
  its components are enabled by default. Files in the optional shared
  directory (``TRACJO_SHARED_PLUGINS_DIR``, Trac's ``[inherit] plugins_dir``)
  are imported too, but their components must be enabled explicitly.
"""

import importlib.util
import logging
import sys
from importlib.metadata import entry_points
from pathlib import Path

from django.conf import settings

from .components import registry

__all__ = ["ENTRY_POINT_GROUP", "load_components"]

ENTRY_POINT_GROUP = "tracjo.plugins"

log = logging.getLogger(__name__)


def _components_of(module_name):
    return [cls for cls in registry.components if cls.__module__ == module_name]


def load_entry_points(group=ENTRY_POINT_GROUP):
    """Import the modules advertised in the given entry point group."""
    for entry in sorted(entry_points(group=group), key=lambda entry: entry.name):
        log.debug('Loading plugin "%s" from "%s"', entry.name, entry.value)
        try:
            entry.load()
        except Exception:
            log.exception('Skipping plugin "%s"', entry.name)
            for cls in _components_of(entry.module):
                registry.deregister(cls)


def load_py_files(directory, auto_enable=False):
    """Import every ``*.py`` file found in `directory`."""
    directory = Path(directory)
    if not directory.is_dir():
        return
    for plugin_file in sorted(directory.glob("*.py")):
        name = plugin_file.stem
        log.debug("Loading file plugin %s from %s", name, plugin_file)
        try:
            if name not in sys.modules:
                spec = importlib.util.spec_from_file_location(name, plugin_file)
                module = importlib.util.module_from_spec(spec)
                sys.modules[name] = module
                try:
                    spec.loader.exec_module(module)
                except BaseException:
                    del sys.modules[name]
                    raise
        except Exception, SystemExit:
            log.exception("Failed to load plugin from %s", plugin_file)
            for cls in _components_of(name):
                registry.deregister(cls)
        else:
            if auto_enable:
                registry.auto_enable_module(name)


def load_components():
    """Load all plugin components. Called once, when Django starts."""
    load_entry_points()
    plugins_dir = getattr(settings, "TRACJO_PLUGINS_DIR", None)
    if plugins_dir:
        load_py_files(plugins_dir, auto_enable=True)
    shared_dir = getattr(settings, "TRACJO_SHARED_PLUGINS_DIR", None)
    if shared_dir:
        load_py_files(shared_dir)
