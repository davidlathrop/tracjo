"""Plugin loading (``trac/tests/loader.py``) and the information about
the plugins.

Not ported: ``test_entry_point_with_extras``, which builds an egg whose
entry points need extras that are not installed. Tracjo does not load eggs
(setuptools' ``pkg_resources``): it imports the ``tracjo.plugins`` entry
points of the installed distributions with `importlib.metadata`, which
leaves the extras of entry points to the installer.
"""

import os
import re
import sys
from pathlib import Path

import pytest

import tracjo
from tracjo.core.components import registry
from tracjo.core.loader import get_plugin_info, load_components, load_py_files

pytestmark = pytest.mark.django_db

PLUGIN = """
from tracjo.core.components import Component

class {name}(Component):
    pass
"""


@pytest.fixture
def plugin_modules():
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        del sys.modules[name]


def find(name):
    return next((c for c in registry.components if c.__name__ == name), None)


def test_single_file_plugins_are_loaded_and_enabled(tmp_path, plugin_modules):
    (tmp_path / "tracjo_test_plugin_a.py").write_text(PLUGIN.format(name="PluginA"))
    load_py_files(tmp_path, auto_enable=True)
    plugin = find("PluginA")
    assert plugin.__module__ == "tracjo_test_plugin_a"
    assert registry.is_enabled(plugin)


def test_shared_plugins_must_be_enabled_explicitly(tmp_path, plugin_modules):
    (tmp_path / "tracjo_test_plugin_b.py").write_text(PLUGIN.format(name="PluginB"))
    load_py_files(tmp_path)
    plugin = find("PluginB")
    assert not registry.is_enabled(plugin)
    registry.enable_component("tracjo_test_plugin_b.*")
    assert registry.is_enabled(plugin)


def test_broken_plugin_is_skipped(tmp_path, plugin_modules, caplog):
    (tmp_path / "tracjo_test_plugin_c.py").write_text(
        PLUGIN.format(name="PluginC") + "\nraise RuntimeError('broken')\n"
    )
    (tmp_path / "tracjo_test_plugin_d.py").write_text(PLUGIN.format(name="PluginD"))
    load_py_files(tmp_path, auto_enable=True)
    assert find("PluginC") is None
    assert "tracjo_test_plugin_c" not in sys.modules
    assert find("PluginD") is not None
    assert "Failed to load plugin" in caplog.text


def test_load_components_uses_the_configured_directories(
    tmp_path, settings, plugin_modules
):
    env_plugins = tmp_path / "plugins"
    shared = tmp_path / "shared"
    env_plugins.mkdir()
    shared.mkdir()
    (env_plugins / "tracjo_test_plugin_e.py").write_text(PLUGIN.format(name="PluginE"))
    (shared / "tracjo_test_plugin_f.py").write_text(PLUGIN.format(name="PluginF"))
    settings.TRACJO_PLUGINS_DIR = env_plugins
    settings.TRACJO_SHARED_PLUGINS_DIR = shared
    load_components()
    assert registry.is_enabled(find("PluginE"))
    assert not registry.is_enabled(find("PluginF"))


def test_missing_directory_is_ignored(tmp_path):
    load_py_files(tmp_path / "nope")


def test_component_loaded_once(tmp_path, settings, plugin_modules):
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "RegressionTestRev6017.py").write_text(
        "from tracjo.wiki.macros import WikiMacroBase\n"
        "\n"
        "class RegressionTestRev6017Macro(WikiMacroBase):\n"
        "    def expand_macro(self, formatter, name, content, args):\n"
        '        return "Hello World"\n'
    )
    settings.TRACJO_PLUGINS_DIR = plugins_dir

    load_components()
    load_components()

    loaded_components = [
        c for c in registry.components if "RegressionTestRev6017" in c.__name__
    ]
    assert len(loaded_components) == 1, "Plugin loaded more than once."


# -- get_plugin_info

DOCUMENTED_PLUGIN = '''
"""A plugin for the tests.

It does nothing.
"""

from tracjo.core.components import Component

author = "Trac Hacks"
author_email = "trac-hacks@domain.com"
home_page = "https://trac-hacks.org/wiki/SingleFilePlugin"
license = "BSD"
summary = "The single-file plugin"
trac = "https://my.trac.com"
version = "1.2"


class SingleFilePlugin(Component):
    """Does nothing.

    At all.
    """


class Other(Component):
    pass
'''


def plugin_named(plugins, name):
    return next((plugin for plugin in plugins if plugin["name"] == name), None)


def test_get_plugin_info_core():
    plugins = get_plugin_info(include_core=True)
    core = plugins[0]
    assert core["name"] == "Tracjo"
    assert core["version"] == tracjo.__version__
    assert core["path"] == str(Path(tracjo.__file__).parent.parent)
    assert core["plugin_filename"] is None
    assert core["readonly"] is True
    assert core["info"]["summary"].startswith("Trac 1.6 re-implemented on Django")

    module = core["modules"]["tracjo.core.project"]
    assert module["summary"].startswith("Options describing the project")
    assert module["description"] is None
    assert module["components"]["ProjectInfo"] == {
        "full_name": "tracjo.core.project.ProjectInfo",
        "summary": "Gives access to the options describing the project.",
        "description": None,
        "enabled": True,
        "required": True,
    }
    store = core["modules"]["tracjo.perm.api"]["components"]["DefaultPermissionStore"]
    assert store["required"] is False
    assert store["summary"] == (
        "Default implementation of permission storage and group management."
    )
    assert store["description"].strip().startswith("This component uses the")

    assert plugin_named(get_plugin_info(), "Tracjo") is None


def test_get_plugin_info_components_of_tests():
    """Components are listed with their enabled state; abstract ones are
    not components."""
    from tracjo.core.components import Component

    class AbstractComponent(Component):
        abstract = True

    class NotAbstractComponent(Component):
        abstract = False

    class RequiredWhenConfigured(Component):
        @property
        def required(self):
            return self.config.getbool("test", "required")

    def components():
        core = get_plugin_info(include_core=True)[0]
        return core["modules"][__name__]["components"]

    assert "AbstractComponent" not in components()
    assert components()["NotAbstractComponent"]["enabled"] is False
    assert components()["NotAbstractComponent"]["full_name"] == (
        f"{__name__}.NotAbstractComponent"
    )
    registry.enable_component(NotAbstractComponent)
    assert components()["NotAbstractComponent"]["enabled"] is True

    # `required` is asked to the component once it exists
    registry.enable_component(RequiredWhenConfigured)
    RequiredWhenConfigured()
    assert components()["RequiredWhenConfigured"]["required"] is False
    RequiredWhenConfigured().config.set("test", "required", "yes")
    assert components()["RequiredWhenConfigured"]["required"] is True


def test_get_plugin_info_single_file_plugin(tmp_path, settings, plugin_modules):
    env_plugins = tmp_path / "plugins"
    shared = tmp_path / "shared"
    env_plugins.mkdir()
    shared.mkdir()
    plugin_file = env_plugins / "tracjo_test_single_file.py"
    plugin_file.write_text(DOCUMENTED_PLUGIN)
    (shared / "tracjo_test_shared_file.py").write_text(PLUGIN.format(name="Shared"))
    settings.TRACJO_PLUGINS_DIR = env_plugins
    settings.TRACJO_SHARED_PLUGINS_DIR = shared
    load_components()

    plugins = get_plugin_info()
    assert [plugin["name"] for plugin in plugins] == sorted(
        (plugin["name"] for plugin in plugins), key=str.lower
    )
    plugin = plugin_named(plugins, "tracjo-test-single-file")
    assert plugin["version"] == "1.2"
    assert plugin["path"] == str(plugin_file)
    assert plugin["plugin_filename"] == "tracjo_test_single_file.py"
    assert plugin["readonly"] is False
    assert plugin["info"] == {
        "author": "Trac Hacks",
        "author_email": "trac-hacks@domain.com",
        "home_page": "https://trac-hacks.org/wiki/SingleFilePlugin",
        "license": "BSD",
        "summary": "The single-file plugin",
        "trac": "https://my.trac.com",
        "version": "1.2",
    }
    assert list(plugin["modules"]) == ["tracjo_test_single_file"]
    module = plugin["modules"]["tracjo_test_single_file"]
    assert module["summary"] == "A plugin for the tests."
    assert module["description"].strip() == "It does nothing."
    assert set(module["components"]) == {"SingleFilePlugin", "Other"}
    component = module["components"]["SingleFilePlugin"]
    assert component["full_name"] == "tracjo_test_single_file.SingleFilePlugin"
    assert component["summary"] == "Does nothing."
    assert component["description"].strip() == "At all."
    assert component["enabled"] is True
    assert component["required"] is False
    assert module["components"]["Other"]["summary"] is None

    # A file of the shared directory cannot be removed from the admin
    # pages and its components are not enabled by default.
    shared_plugin = plugin_named(plugins, "tracjo-test-shared-file")
    assert shared_plugin["plugin_filename"] is None
    assert shared_plugin["readonly"] is True
    assert shared_plugin["version"] == ""
    components = shared_plugin["modules"]["tracjo_test_shared_file"]["components"]
    assert components["Shared"]["enabled"] is False

    plugin_file.chmod(0o444)
    readonly = plugin_named(get_plugin_info(), "tracjo-test-single-file")["readonly"]
    assert readonly is not os.access(plugin_file, os.W_OK)


def test_get_plugin_info_distribution():
    """The components of an installed distribution form one plugin, named
    and described by the metadata of the distribution."""
    import django

    from tracjo.core.components import Component

    class First(Component):
        __module__ = "django.shortcuts"

    class Second(Component):
        __module__ = "django.utils.text"

    plugins = get_plugin_info(include_core=True)
    assert [plugin["name"] for plugin in plugins[:2]] == ["Tracjo", "Django"]
    plugin = plugins[1]
    assert plugin["version"] == django.get_version()
    assert plugin["path"] == str(Path(django.__file__).parent.parent)
    assert plugin["plugin_filename"] is None
    assert plugin["readonly"] is True
    assert plugin["info"]["name"] == "Django"
    assert plugin["info"]["summary"].startswith("A high-level Python web framework")
    assert set(plugin["modules"]) == {"django.shortcuts", "django.utils.text"}
    component = plugin["modules"]["django.shortcuts"]["components"]["First"]
    assert component["full_name"] == "django.shortcuts.First"
    assert component["enabled"] is False


def test_rst_to_wiki_turns_literals_and_roles_into_wiki_code():
    from tracjo.core.loader import rst_to_wiki

    assert rst_to_wiki("The ``[trac] base_url`` option.") == (
        "The `[trac] base_url` option."
    )
    assert rst_to_wiki("Uses :class:`~tracjo.core.Component`.") == (
        "Uses `tracjo.core.Component`."
    )
    assert rst_to_wiki("A ``code with ` backtick``.") == (
        "A {{{code with ` backtick}}}."
    )
    assert rst_to_wiki("No markup, *emphasis* kept.") == "No markup, *emphasis* kept."
    # over a line break, not over a paragraph
    assert rst_to_wiki("Run ``tracjo-admin add\n[owner]``. The ``x`` y.") == (
        "Run `tracjo-admin add [owner]`. The `x` y."
    )
    assert rst_to_wiki("A `` b\n\nc ``") == "A `` b\n\nc ``"


def test_rst_to_wiki_turns_literal_blocks_into_wiki_blocks():
    from tracjo.core.loader import rst_to_wiki

    text = (
        "Configure it::\n"
        "\n"
        "    [trac]\n"
        "    ``permission_policies`` = AuthzPolicy\n"
        "\n"
        "      indented\n"
        "\n"
        "Then ``restart``."
    )
    assert rst_to_wiki(text) == (
        "Configure it:\n"
        "{{{\n"
        "[trac]\n"
        "``permission_policies`` = AuthzPolicy\n"
        "\n"
        "  indented\n"
        "}}}\n"
        "\n"
        "Then `restart`."
    )
    assert rst_to_wiki("Example ::\n\n    x\n") == "Example\n{{{\nx\n}}}\n"
    assert rst_to_wiki("::\n\n    x") == "{{{\nx\n}}}"
    # "::" with no indented block after it is left alone
    assert rst_to_wiki("Odd::\nnot indented") == "Odd::\nnot indented"


@pytest.mark.django_db
def test_plugin_info_gives_tracjo_docstrings_as_wiki_text():
    """The plugins panel renders docstrings as wiki text: Tracjo's own,
    written in reStructuredText, must not show empty code spans."""
    from tracjo.core.loader import get_plugin_info

    docs = []
    for plugin in get_plugin_info(include_core=True):
        for module_name, module in plugin["modules"].items():
            if not module_name.startswith("tracjo."):
                continue
            docs.append(module["description"] or "")
            docs.extend(c["description"] or "" for c in module["components"].values())
    assert docs
    outside_blocks = [re.sub(r"(?ms)^\s*\{\{\{$.*?^\s*\}\}\}$", "", d) for d in docs]
    assert not [d for d in outside_blocks if "``" in d]
