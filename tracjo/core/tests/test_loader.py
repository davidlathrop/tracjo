import sys

import pytest

from tracjo.core.components import registry
from tracjo.core.loader import load_components, load_py_files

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
