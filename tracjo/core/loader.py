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
import os
import re
import sys
from importlib.metadata import (
    PackageNotFoundError,
    distribution,
    entry_points,
    packages_distributions,
)
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings

from .components import registry

__all__ = ["ENTRY_POINT_GROUP", "get_plugin_info", "load_components"]

ENTRY_POINT_GROUP = "tracjo.plugins"

#: The name under which `get_plugin_info` lists Tracjo's own components.
CORE_PLUGIN_NAME = "Tracjo"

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


def _safe_name(name):
    """Return `name` written as a distribution name: every run of other
    characters than letters, digits and dots becomes a dash."""
    return re.sub(r"[^A-Za-z0-9.]+", "-", name)


def _normalized_dir(path):
    return os.path.normcase(os.path.realpath(path)) if path else None


# Inline markup may run over a line break, not over a blank line.
_RST_ROLE_RE = re.compile(r":[\w.+-]+(?::[\w.+-]+)?:`~?((?:[^`\n]|\n(?!\s*\n))+)`")
_RST_LITERAL_RE = re.compile(r"``((?:[^\n]|\n(?!\s*\n))+?)``")


def _rst_inline_to_wiki(text):
    def code(match):
        # Wiki code does not run over lines: join them.
        code = re.sub(r"\s*\n\s*", " ", match.group(1))
        return f"{{{{{{{code}}}}}}}" if "`" in code else f"`{code}`"

    return _RST_LITERAL_RE.sub(code, _RST_ROLE_RE.sub(code, text))


def _indentation(line):
    return len(line) - len(line.lstrip())


def rst_to_wiki(text):
    """Turn the reStructuredText of a docstring into Trac's wiki syntax,
    which the plugins panel renders it with: ````literal```` and
    ``:role:`target``` become ```literal```, and a literal block (the
    indented lines after a paragraph ending with ``::``) becomes a
    ``{{{ }}}`` block. Other text is left as it is.
    """
    lines = text.split("\n")
    out = []  # the converted lines
    prose = []  # the lines of text not converted yet

    def flush():
        if prose:
            out.extend(_rst_inline_to_wiki("\n".join(prose)).split("\n"))
            prose.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip()
        i += 1
        if not stripped.endswith("::"):
            prose.append(line)
            continue
        start = i
        while start < len(lines) and not lines[start].strip():
            start += 1
        indent = _indentation(line)
        if start == len(lines) or _indentation(lines[start]) <= indent:
            prose.append(line)
            continue
        end = start
        while end < len(lines) and (
            not lines[end].strip() or _indentation(lines[end]) > indent
        ):
            end += 1
        while not lines[end - 1].strip():
            end -= 1
        block = lines[start:end]
        dedent = min(_indentation(b) for b in block if b.strip())
        # "Text::" reads "Text:", "Text ::" reads "Text", "::" disappears.
        head = stripped[:-2]
        head = head.rstrip() if head.endswith(" ") or not head.strip() else head + ":"
        if head.strip():
            prose.append(head)
        flush()
        out.append(" " * indent + "{{{")
        out.extend(b[dedent:] if b.strip() else "" for b in block)
        out.append(" " * indent + "}}}")
        i = end
    flush()
    return "\n".join(out)


def _get_doc(obj, module_name):
    """`get_doc`, with Tracjo's own docstrings, written in reStructuredText,
    turned into wiki text (`rst_to_wiki`). The docstrings of plugins are
    taken as they are, as Trac does."""
    from tracjo.utils import get_doc  # tracjo.utils imports this module

    doc = obj.__doc__
    if doc and (module_name == "tracjo" or module_name.startswith("tracjo.")):
        return get_doc(SimpleNamespace(__doc__=rst_to_wiki(doc)))
    return get_doc(obj)


def get_plugin_info(include_core=False):
    """Return package information about Tracjo itself and the installed
    plugins.

    The result is a list of dicts, one per plugin, with Tracjo first (if
    `include_core` is true) and the plugins in alphabetical order:

    ``name``, ``version``
        of the distribution; a single-file plugin is named after its
        module and takes its version from the ``version`` or ``revision``
        variable of the module
    ``path``
        where the plugin is imported from
    ``plugin_filename``
        the name of the file, for a single-file plugin located in the
        plugins directory of the environment (``TRACJO_PLUGINS_DIR``);
        `None` otherwise
    ``readonly``
        false if the plugin is such a file and can be removed
    ``info``
        the metadata of the distribution (see `tracjo.utils.get_pkginfo`)
        or of the module (see `tracjo.utils.get_module_metadata`)
    ``modules``
        a dict mapping the name of each module defining components to a
        dict with its ``summary`` and ``description`` (the first paragraph
        and the rest of its docstring) and its ``components``: a dict
        mapping the name of each component class to its ``full_name``,
        ``summary``, ``description`` and whether it is ``enabled`` and
        ``required``.

    A plugin is an installed distribution, whatever the number of modules
    it contributes. Modules that belong to no distribution, such as the
    single-file plugins, form one plugin each.
    """
    import tracjo
    from tracjo.utils import (
        get_module_metadata,
        get_module_path,
        get_pkginfo,
    )

    plugins_dir = _normalized_dir(getattr(settings, "TRACJO_PLUGINS_DIR", None))
    file_plugin_dirs = {
        plugins_dir,
        _normalized_dir(getattr(settings, "TRACJO_SHARED_PLUGINS_DIR", None)),
    } - {None}
    core_package = tracjo.__name__

    packages = None  # filled on demand: listing the distributions is slow
    candidates = {}

    def is_file_plugin(module, path):
        return (
            "." not in module.__name__
            and not hasattr(module, "__path__")
            and _normalized_dir(os.path.dirname(path)) in file_plugin_dirs
        )

    def find_distribution(module):
        nonlocal packages
        toplevel = module.__name__.partition(".")[0]
        dists = candidates.get(toplevel)
        if dists is None:
            if packages is None:
                packages = packages_distributions()
            dists = candidates[toplevel] = []
            # The name of the package is tried as well, as nothing tells
            # which packages a distribution installed in development mode
            # provides.
            for name in packages.get(toplevel) or [toplevel]:
                try:
                    dists.append(distribution(name))
                except PackageNotFoundError:
                    continue
        if len(dists) > 1:
            # A namespace package shared by distributions: look for the file.
            resource = module.__name__.replace(".", "/")
            resource += "/__init__.py" if hasattr(module, "__path__") else ".py"
            for dist in dists:
                if any(path.as_posix() == resource for path in dist.files or ()):
                    return dist
        return dists[0] if dists else None

    def describe(module):
        """Return the name of the plugin providing `module` and a
        function creating its entry."""
        path = getattr(module, "__file__", None) or ""
        is_core = module.__name__.partition(".")[0] == core_package
        dist = None
        if is_core or not is_file_plugin(module, path):
            dist = find_distribution(module)

        if is_core:
            name = CORE_PLUGIN_NAME
        elif dist is not None:
            name = dist.metadata["Name"]
        else:
            # This is a plain Python source file, not a distribution
            name = _safe_name(module.__name__)

        def create():
            plugin_filename = None
            if dist is not None or is_core:
                location = get_module_path(module) if path else ""
                info = get_pkginfo(dist) if dist is not None else {}
                # Fields that aren't specified used to be written as
                # "UNKNOWN" in the metadata.
                info = {k: "" if v == "UNKNOWN" else str(v) for k, v in info.items()}
                version = tracjo.__version__ if is_core else dist.version
            else:
                location = path
                info = get_module_metadata(module)
                version = info["version"]
                if path and _normalized_dir(os.path.dirname(path)) == plugins_dir:
                    plugin_filename = os.path.basename(path)
            readonly = not (plugin_filename and os.access(location, os.F_OK + os.W_OK))
            return {
                "name": name,
                "version": version,
                "path": location,
                "plugin_filename": plugin_filename,
                "readonly": readonly,
                "info": info,
                "modules": {},
            }

        return name, create

    plugins = {}
    components_of = {}  # module name -> the components dict of its entry
    for component in registry.components:
        module = sys.modules.get(component.__module__)
        if module is None:
            continue

        components = components_of.get(module.__name__)
        if components is None:
            name, create = describe(module)
            if name not in plugins:
                plugins[name] = create()
            summary, description = _get_doc(module, module.__name__)
            components = components_of[module.__name__] = {}
            plugins[name]["modules"][module.__name__] = {
                "summary": summary,
                "description": description,
                "components": components,
            }
        summary, description = _get_doc(component, module.__name__)
        # The instance is asked if there is one: `required` may depend on
        # the configuration.
        c = registry.activate(component) if component in registry else component
        components[component.__name__] = {
            "full_name": f"{module.__name__}.{component.__name__}",
            "summary": summary,
            "description": description,
            "enabled": registry.is_enabled(component),
            "required": getattr(c, "required", False),
        }
    if not include_core:
        plugins.pop(CORE_PLUGIN_NAME, None)
    return sorted(
        plugins.values(),
        key=lambda p: (p["name"] != CORE_PLUGIN_NAME, p["name"].lower()),
    )
