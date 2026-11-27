"""The site configuration (``trac/tests/config.py``).

Trac's ``trac.ini`` is split in Tracjo between the database (the
`ConfigOption` rows that `config.set` and `config.save` write) and the
inherited layers: the ``TRACJO_CONFIG`` setting and the ini files of
``TRACJO_CONFIG_FILES`` (Trac's ``[inherit] file``). The ported tests of
Trac's ``IntegrationTestCase`` that read ``trac.ini`` read such an ini file;
those that write it check the rows saved in the database. Trac's
``ConfigurationTestCase`` builds its configuration in memory: here the
configuration is in the database, its parent in ``TRACJO_CONFIG``.

Not ported: ``UnicodeParserTestCase``, the tests of ``UnicodeConfigParser``,
the parser with which Trac reads and writes ``trac.ini``: Tracjo writes no
ini file and reads the inherited ones with the standard `configparser` (the
``*_unicode`` tests check that non-ASCII names are read from them); and
``test_touch_changes_mtime``: ``Configuration.touch`` changes the
modification time of ``trac.ini`` so that the other processes reload the
environment, whereas Tracjo's processes learn of a saved change through
the cache generations of `tracjo.core.cache`.
"""

import configparser
import os
import time

import pytest
from django.test import override_settings

from tracjo.core.components import Component, Interface, registry
from tracjo.core.config import (
    BoolOption,
    ChoiceOption,
    ConfigSection,
    Configuration,
    ConfigurationError,
    ExtensionOption,
    FloatOption,
    IntOption,
    ListOption,
    Option,
    OrderedExtensionsOption,
    PathOption,
    _IniParent,
    config,
    get_configinfo,
)
from tracjo.core.exceptions import TracError
from tracjo.core.models import ConfigOption

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _restore_option_registries():
    options = dict(Option.registry)
    sections = dict(ConfigSection.registry)
    yield
    Option.registry.clear()
    Option.registry.update(options)
    ConfigSection.registry.clear()
    ConfigSection.registry.update(sections)


@pytest.fixture
def empty_registries():
    """Start without any declared option or section, as Trac's tests do
    (the registries are restored after the test)."""
    Option.registry.clear()
    ConfigSection.registry.clear()


def stored():
    return {(o.section, o.name): o.value for o in ConfigOption.objects.all()}


def write_ini(path, lines):
    """Write an ini file, making sure that its modification time changes
    (Trac's ``_write``)."""
    try:
        previous = path.stat().st_mtime
    except OSError:
        previous = None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*lines, ""]), encoding="utf-8")
    if previous is not None:
        mtime = max(time.time(), previous + 1)
        os.utime(path, (mtime, mtime))


@pytest.fixture
def ini(tmp_path, settings, monkeypatch, empty_registries):
    """The ini file that the configuration inherits from, in the place of
    the ``trac.ini`` of Trac's ``IntegrationTestCase``: call it with the
    lines to write. The file is checked for changes at every access."""
    monkeypatch.setattr(_IniParent, "CHECK_INTERVAL", 0)
    path = tmp_path / "trac-test.ini"

    def write(*lines):
        write_ini(path, list(lines))

    write()
    settings.TRACJO_CONFIG_FILES = [path]
    write.path = path
    return write


# -- reading and writing


def test_default_is_empty_string():
    assert config.get("a", "option") == ""
    assert config.get("a", "option", "x") == "x"
    assert config.getbool("a", "option") is False
    assert config.getint("a", "option") == 0
    assert config.getfloat("a", "option") == 0.0
    assert config.getlist("a", "option") == []
    assert config.getpath("a", "option") == ""


def test_set_is_pending_until_saved():
    config.set("a", "option", "x")
    assert config.get("a", "option") == "x"
    assert stored() == {}
    config.save()
    assert stored() == {("a", "option"): "x"}
    assert config.get("a", "option") == "x"


def test_discard_drops_pending_changes():
    config.set("a", "option", "x")
    config.discard()
    assert config.get("a", "option") == ""
    config.save()
    assert stored() == {}


def test_option_names_are_case_insensitive_and_sections_are_not():
    config.set("a", "Option", "x")
    config.save()
    assert stored() == {("a", "option"): "x"}
    assert config.get("a", "OPTION") == "x"
    assert config.get("A", "option") == ""
    assert config.has_option("a", "oPTION")


def test_set_converts_values_to_strings():
    config.set("a", "number", 42)
    config.set("a", "none", None)
    assert config.get("a", "number") == "42"
    assert config.get("a", "none") == ""
    assert config.getint("a", "number") == 42


def test_remove_option_and_section():
    config.set("a", "one", "1")
    config.set("a", "two", "2")
    config.set("b", "three", "3")
    config.save()

    config.remove("a", "one")
    assert not config.has_option("a", "one")
    config.save()
    assert stored() == {("a", "two"): "2", ("b", "three"): "3"}

    del config["a"]
    assert "a" not in config
    config.save()
    assert stored() == {("b", "three"): "3"}


def test_typed_accessors():
    config.set("a", "yes", "yes")
    config.set("a", "on", "on")
    config.set("a", "one", "1")
    config.set("a", "no", "no")
    config.set("a", "float", "1.5")
    config.set("a", "list", "x, y,,z ")
    config.set("a", "piped", "x|y;z")
    assert config.getbool("a", "yes") is True
    assert config.getbool("a", "on") is True
    assert config.getbool("a", "one") is True
    assert config.getbool("a", "no") is False
    assert config.getfloat("a", "float") == 1.5
    assert config.getlist("a", "list") == ["x", "y", "z"]
    assert config.getlist("a", "list", keep_empty=True) == ["x", "y", "", "z"]
    assert config.getlist("a", "piped", sep=("|", ";")) == ["x", "y", "z"]


def test_invalid_numbers_raise_configuration_error():
    config.set("a", "option", "x")
    with pytest.raises(ConfigurationError, match="expected integer, got 'x'"):
        config.getint("a", "option")
    with pytest.raises(ConfigurationError, match="expected float, got 'x'"):
        config.getfloat("a", "option")


def test_getpath_is_relative_to_conf_directory(settings):
    config.set("a", "relative", "plugins")
    config.set("a", "absolute", "/var/trac")
    conf = settings.TRACJO_ENV_DIR / "conf"
    assert config.getpath("a", "relative") == str(conf / "plugins")
    assert config.getpath("a", "absolute").endswith("/var/trac")


def test_sections_and_options():
    Option("registered", "with_default", "x")
    config.set("b", "two", "2")
    config.set("a", "one", "1")
    config.save()
    assert config.sections(defaults=False) == ["a", "b"]
    assert "registered" in config.sections()
    assert list(config.options("a")) == [("one", "1")]
    assert list(config.options("registered")) == [("with_default", "x")]
    assert "a" in config
    assert "nope" not in config


def test_changes_made_through_the_model_are_seen():
    assert config.get("a", "option") == ""
    row = ConfigOption.objects.create(section="a", name="option", value="x")
    assert config.get("a", "option") == "x"
    row.value = "y"
    row.save()
    assert config.get("a", "option") == "y"
    row.delete()
    assert config.get("a", "option") == ""


# -- inheritance


@override_settings(TRACJO_CONFIG={"a": {"Option": "inherited", "flag": True}})
def test_values_are_inherited_from_settings():
    assert config.get("a", "option") == "inherited"
    assert config.getbool("a", "flag") is True
    assert config.has_option("a", "option", defaults=False)
    assert "a" in config.sections(defaults=False)
    assert sorted(config.options("a")) == [("flag", "enabled"), ("option", "inherited")]

    config.set("a", "option", "local")
    config.save()
    assert config.get("a", "option") == "local"

    config.remove("a", "option")
    config.save()
    assert config.get("a", "option") == "inherited"


@override_settings(TRACJO_CONFIG={"a": {"option": "inherited"}})
def test_value_equal_to_the_inherited_one_is_not_stored():
    config.set("a", "option", "local")
    config.save()
    assert stored() == {("a", "option"): "local"}
    config.set("a", "option", "inherited")
    config.save()
    assert stored() == {}
    assert config.get("a", "option") == "inherited"


def test_values_are_inherited_from_ini_files(tmp_path, settings):
    site = tmp_path / "site.ini"
    base = tmp_path / "base.ini"
    base.write_text("[a]\nfrom_base = base\noption = base\n", encoding="utf-8")
    site.write_text(
        "[inherit]\nfile = base.ini\n[a]\noption = site\nUpper = x\n",
        encoding="utf-8",
    )
    settings.TRACJO_CONFIG_FILES = [site]
    assert config.get("a", "option") == "site"
    assert config.get("a", "from_base") == "base"
    assert config.get("a", "upper") == "x"
    assert {"option", "upper", "from_base"} <= set(config["a"])


def test_settings_take_precedence_over_ini_files(tmp_path, settings):
    # (override_settings and the settings fixture must not be mixed: they
    # would not be undone in the reverse order)
    site = tmp_path / "site.ini"
    site.write_text("[a]\noption = from-file\nother = x\n", encoding="utf-8")
    settings.TRACJO_CONFIG = {"a": {"option": "from-settings"}}
    settings.TRACJO_CONFIG_FILES = [str(site)]
    assert config.get("a", "option") == "from-settings"
    assert config.get("a", "other") == "x"


# -- option descriptors


def test_option_descriptors():
    class Foo:
        option = Option("a", "option", "value", doc="The option.")
        flag = BoolOption("a", "flag", "true")
        number = IntOption("a", "number", 3)
        ratio = FloatOption("a", "ratio", 0.5)
        items = ListOption("a", "items", "x, y")
        piped = ListOption("a", "piped", ["x", "y"], sep="|")
        choice = ChoiceOption("a", "choice", ["one", "two"])
        path = PathOption("a", "path", "")
        section = ConfigSection("a", "The section.")

    foo = Foo()
    assert foo.option == "value"
    assert foo.flag is True
    assert foo.number == 3
    assert foo.ratio == 0.5
    assert foo.items == ["x", "y"]
    assert foo.piped == ["x", "y"]
    assert foo.choice == "one"
    assert foo.path == ""
    assert foo.section is config["a"]

    assert Foo.option is Option.registry["a", "option"]
    assert Foo.option.get() == "value"
    assert Foo.option.doc == "The option."
    assert Foo.section.doc == "The section."
    assert Foo.flag.default == "enabled"
    assert Foo.piped.default == "x|y"

    config.set("a", "option", "changed")
    config.set("a", "flag", "off")
    config.set("a", "choice", "two")
    assert foo.option == "changed"
    assert foo.flag is False
    assert foo.choice == "two"

    with pytest.raises(AttributeError):
        foo.option = "x"


def test_registered_default_takes_precedence_over_argument():
    Option("a", "option", "registered")
    assert config.get("a", "option", "argument") == "registered"
    assert config.has_option("a", "option")
    assert not config.has_option("a", "option", defaults=False)


def test_choice_option_rejects_other_values():
    class Foo:
        choice = ChoiceOption("a", "choice", ["one", "two"])
        loose = ChoiceOption("a", "loose", ["One", "Two"], case_sensitive=False)

    foo = Foo()
    config.set("a", "choice", "three")
    with pytest.raises(ConfigurationError, match='expected one of \\("one", "two"\\)'):
        _ = foo.choice
    config.set("a", "loose", "TWO")
    assert foo.loose == "Two"


def test_values_are_normalized_when_saved():
    BoolOption("a", "flag", False)
    IntOption("a", "number", 0)
    ListOption("a", "items", "")
    config.set("a", "flag", "yes")
    config.set("a", "number", "007")
    config.set("a", "items", "x,y ,  z")
    config.set("a", "unregistered", "yes")
    config.save()
    assert stored() == {
        ("a", "flag"): "enabled",
        ("a", "number"): "7",
        ("a", "items"): "x,y,z",
        ("a", "unregistered"): "yes",
    }


def test_set_defaults():
    Option("zz", "one", "1")
    BoolOption("zz", "two", True)
    config.set("zz", "one", "changed")
    config.save()
    config.set_defaults()
    config.save()
    values = stored()
    assert values["zz", "one"] == "changed"
    assert values["zz", "two"] == "enabled"


def test_set_defaults_of_a_component():
    class WithOptions(Component):
        opt = Option("zz", "component_option", "x")

    Option("zz", "other", "y")
    config.set_defaults(component=__name__ + ".*")
    config.save()
    assert stored() == {("zz", "component_option"): "x"}


def test_options_of_disabled_components_are_left_out():
    class Enabled(Component):
        opt = Option("zz", "enabled_option", "x")

    class Disabled(Component):
        opt = Option("zz", "disabled_option", "x")

    registry.enable_component(Enabled)
    registry.disable_component(Disabled)
    Option("zz", "standalone", "x")

    assert {"enabled_option", "disabled_option", "standalone"} == {
        name for section, name in Option.get_registry() if section == "zz"
    }
    assert {"enabled_option", "standalone"} == {
        name for section, name in Option.get_registry(True) if section == "zz"
    }
    assert sorted(config.defaults(enabled_only=True)["zz"]) == [
        "enabled_option",
        "standalone",
    ]


def test_get_configinfo():
    Option("zz", "unchanged", "x")
    Option("zz", "changed", "x")
    config.set("zz", "changed", "y")
    config.set("zz", "extra", "z")
    config.save()
    info = {section["name"]: section["options"] for section in get_configinfo()}
    assert info["zz"] == [
        {"name": "changed", "value": "y", "modified": True},
        {"name": "extra", "value": "z", "modified": True},
        {"name": "unchanged", "value": "x", "modified": False},
    ]


# -- extension options


class IDummy(Interface):
    pass


@pytest.fixture
def dummies():
    def make(name):
        cls = type(name, (Component, IDummy), {"__module__": __name__})
        registry.enable_component(cls)
        return cls

    return make("Impl1"), make("Impl2"), make("Impl3")


def test_extension_option(dummies):
    impl1, impl2, _impl3 = dummies

    class Foo:
        default = ExtensionOption("a", "default", IDummy, "Impl2")
        unset = ExtensionOption("a", "unset", IDummy)

    foo = Foo()
    assert foo.default is impl2()
    config.set("a", "default", "Impl1")
    assert foo.default is impl1()
    with pytest.raises(ConfigurationError, match="IDummy"):
        _ = foo.unset
    registry.disable_component(impl1)
    with pytest.raises(ConfigurationError, match="Impl1"):
        _ = foo.default


def test_ordered_extensions_option(dummies):
    impl1, impl2, impl3 = dummies

    class Foo:
        ordered = OrderedExtensionsOption("a", "ordered", IDummy, "Impl2, Impl3")
        exclusive = OrderedExtensionsOption(
            "a", "exclusive", IDummy, "Impl3,Impl1", include_missing=False
        )
        empty = OrderedExtensionsOption("a", "empty", IDummy, include_missing=False)

    foo = Foo()
    assert foo.ordered == [impl2(), impl3(), impl1()]
    assert foo.exclusive == [impl3(), impl1()]
    assert foo.empty == []

    config.set("a", "ordered", "Impl3, Missing")
    with pytest.raises(ConfigurationError, match="Missing"):
        _ = foo.ordered


# -- Trac's ConfigurationTestCase: the configuration and its parent

DEFAULT = "dēfault-valué"


@pytest.fixture
def configuration(settings, empty_registries):
    """Options saved in the database, a parent configuration
    (``TRACJO_CONFIG``) and options declared with a default."""
    config.set("séction1", "öption1", "cönfig-valué")
    config.set("séction1", "öption4", "cönfig-valué")
    config.set("séction5", "öption2", "cönfig-valué")
    config.set("séction5", "öption3", "cönfig-valué")
    config.save()
    settings.TRACJO_CONFIG = {
        "séction1": {"öption1": "cönfig-valué", "öption2": "înherited-valué"},
        "séction2": {"öption2": "înherited-valué"},
    }

    class OptionClass:
        Option("séction1", "öption1", DEFAULT)
        Option("séction1", "öption2", DEFAULT)
        Option("séction1", "öption3", DEFAULT)
        Option("séction3", "öption1", DEFAULT)
        Option("séction5", "öption1", DEFAULT)
        Option("séction5", "öption2", DEFAULT)
        ConfigSection("séction4", "Séction 4")


def test_get_from_config(configuration):
    """Value is retrieved from the config."""
    assert config.get("séction1", "öption1") == "cönfig-valué"


def test_get_from_inherited(configuration):
    """Value not specified in the config is retrieved from the inherited
    config."""
    assert config.get("séction1", "öption2") == "înherited-valué"


def test_get_from_default(configuration):
    """Value not specified in the config or the inherited config is
    retrieved from the option default."""
    assert config.get("séction1", "öption3") == DEFAULT


def test_get_is_cached(configuration):
    """Value is cached on first retrieval from the database."""
    option1 = config.get("séction1", "öption1")
    # A change that sends no signal, unlike `save`.
    ConfigOption.objects.filter(section="séction1", name="öption1").update(
        value="cönfig-valué2"
    )
    assert config.get("séction1", "öption1") is option1


def test_contains_from_config(configuration):
    """Contains returns `True` for section defined in config."""
    assert "séction1" in config


def test_contains_from_inherited(configuration):
    """Contains returns `True` for section defined in inherited config."""
    assert "séction2" in config


def test_contains_from_default(configuration):
    """Contains returns `True` for section defined in an option."""
    assert "séction3" in config


def test_sections_with_default(configuration):
    """Sections including defaults."""
    sections = config.sections()
    assert "séction1" in sections
    assert "séction2" in sections
    assert "séction3" in sections
    assert "séction4" not in sections


def test_sections_without_default(configuration):
    """Sections without defaults."""
    sections = config.sections(defaults=False)
    assert "séction1" in sections
    assert "séction2" in sections
    assert "séction3" not in sections
    assert "séction4" not in sections


def test_sections_with_empty(configuration):
    """Sections including empty."""
    sections = config.sections(defaults=False, empty=True)
    assert "séction3" not in sections
    assert "séction4" in sections


def test_remove_option_from_config(configuration):
    """Value is removed from configuration."""
    config.remove("séction1", "öption4")
    assert "öption4" not in config["séction1"]
    assert not config.has_option("séction1", "öption4", defaults=False)
    assert config.get("séction1", "öption4") == ""
    config.save()
    assert ("séction1", "öption4") not in stored()


def test_remove_non_existent_option_from_config(configuration):
    """Removing non-existent value from config doesn't raise error."""
    assert not config.has_option("séction1", "öption5", defaults=False)
    config.remove("séction1", "öption5")
    assert not config.has_option("séction1", "öption5", defaults=False)
    assert config.get("séction1", "öption5") == ""


def test_remove_option_from_section(configuration):
    """Value is removed from section."""
    config["séction1"].remove("öption4")
    assert "öption4" not in config["séction1"]
    assert not config.has_option("séction1", "öption4", defaults=False)
    assert config.get("séction1", "öption4") == ""
    assert config["séction1"].get("öption4") == ""


def test_remove_non_existent_option_from_section(configuration):
    """Removing non-existent value from section doesn't raise error."""
    assert not config.has_option("séction1", "öption5", defaults=False)
    config["séction1"].remove("öption5")
    assert not config.has_option("séction1", "öption5", defaults=False)
    assert config.get("séction1", "öption5") == ""


def assert_section_removed():
    for option in ("öption1", "öption2", "öption3"):
        assert not config.has_option("séction5", option, defaults=False)
    assert "séction5" not in config.sections(defaults=False)
    assert "séction5" in config
    assert config.get("séction5", "öption1") == DEFAULT
    assert config.get("séction5", "öption2") == DEFAULT
    assert config.get("séction5", "öption3") == ""
    config.save()
    assert not ConfigOption.objects.filter(section="séction5").exists()


def test_remove_section_from_config(configuration):
    """Section is removed from configuration."""
    config.remove("séction5")
    assert_section_removed()


def test_remove_section_from_config_when_last_option_removed(configuration):
    """Section is removed from configuration when last option is removed
    from the configuration."""
    config.remove("séction5", "öption1")
    config.remove("séction5", "öption2")
    config.remove("séction5", "öption3")
    assert_section_removed()


def test_remove_non_existent_section(configuration):
    """Removing non-existent section doesn't raise error."""
    assert "séction6" not in config
    config.remove("séction6")


def test_remove_leaves_inherited_unchanged(configuration):
    """Value is not removed from inherited configuration."""
    config.remove("séction1", "öption2")
    config.save()
    parent = config.parents[0]
    assert parent.get("séction1", "öption1") == "cönfig-valué"
    assert config.get("séction1", "öption2") == "înherited-valué"


# -- Trac's IntegrationTestCase: reading ini files, saving to the database


def test_duplicate_section(ini):
    ini("[ä]", "öption = ÿ", "[ä]", "optioñ = true")
    with pytest.raises(TracError) as excinfo:
        config.get("ä", "öption")
    assert isinstance(excinfo.value.__cause__, configparser.DuplicateSectionError)
    assert "section 'ä' already exists" in str(excinfo.value)


def test_duplicate_option(ini):
    ini("[ä]", "öption = ÿ\nöption = ÿ")
    with pytest.raises(TracError) as excinfo:
        config.get("ä", "öption")
    assert isinstance(excinfo.value.__cause__, configparser.DuplicateOptionError)
    assert "option 'öption' in section 'ä' already exists" in str(excinfo.value)


def test_repr():
    # Tracjo's configuration is not a file: it has no file name to show.
    assert repr(Configuration()) == "<Configuration>"
    assert repr(config) == "<Configuration>"


def test_default(ini):
    assert config.get("a", "option") == ""
    assert config.get("a", "option", "value") == "value"

    class Foo:
        str_option = Option("a", "option", "value")
        none_option = Option("b", "option", None)
        int_option = IntOption("b", "int_option", 0)
        bool_option = BoolOption("b", "bool_option", False)
        float_option = FloatOption("b", "float_option", 0.0)
        list_option = ListOption("b", "list_option", [])

    assert config.get("a", "option") == "value"
    assert config.get("b", "option") == ""
    assert config.get("b", "int_option") == "0"
    assert config.get("b", "bool_option") == "disabled"
    assert config.get("b", "float_option") == "0.0"
    assert config.get("b", "list_option") == ""


def test_default_bool(ini):
    assert not config.getbool("a", "option")
    assert config.getbool("a", "option", "yes")
    assert config.getbool("a", "option", 1)

    class Foo:
        option_a = Option("a", "option", "true")

    assert config.getbool("a", "option")


def test_default_int(ini):
    with pytest.raises(ConfigurationError):
        config.getint("a", "option", "b")
    assert config.getint("a", "option") == 0
    assert config.getint("a", "option", "1") == 1
    assert config.getint("a", "option", 1) == 1

    class Foo:
        option_a = Option("a", "option", "2")

    assert config.getint("a", "option") == 2


def test_default_float(ini):
    with pytest.raises(ConfigurationError):
        config.getfloat("a", "option", "b")
    assert config.getfloat("a", "option") == 0.0
    assert config.getfloat("a", "option", "1.2") == 1.2
    assert config.getfloat("a", "option", 1.2) == 1.2
    assert config.getfloat("a", "option", 1) == 1.0

    class Foo:
        option_a = Option("a", "option", "2.5")

    assert config.getfloat("a", "option") == 2.5


def test_default_path(ini):
    class Foo:
        option_a = PathOption("a", "opt1", "file.ini")
        option_b = PathOption("a", "opt2", "/somewhere/file.ini")

    assert config.get("a", "opt1") == "file.ini"
    assert config.getpath("a", "opt1") != "file.ini"
    assert os.path.isabs(config.getpath("a", "opt1"))
    path = os.path.splitdrive(config.getpath("a", "opt2"))[1]
    assert path.replace("\\", "/") == "/somewhere/file.ini"
    path = os.path.splitdrive(config.getpath("a", "opt3", "/none.ini"))[1]
    assert path.replace("\\", "/") == "/none.ini"
    assert config.getpath("a", "opt3", "none.ini") != "none.ini"


def test_read_and_get(ini):
    ini("[a]", "option = x")
    assert config.get("a", "option") == "x"
    assert config.get("a", "option", "y") == "x"
    assert config.get("b", "option2", "y") == "y"


def test_read_and_get_unicode(ini):
    ini("[ä]", "öption = x")
    assert config.get("ä", "öption") == "x"
    assert config.get("ä", "öption", "y") == "x"
    assert config.get("b", "öption2", "y") == "y"


def test_read_and_getbool(ini):
    ini(
        "[a]",
        "option = yes",
        "option2 = true",
        "option3 = eNaBlEd",
        "option4 = on",
        "option5 = 1",
        "option6 = 123",
        "option7 = 123.456",
        "option8 = disabled",
        "option9 = 0",
        "option10 = 0.0",
    )
    assert config.getbool("a", "option")
    assert config.getbool("a", "option", False)
    assert config.getbool("a", "option2")
    assert config.getbool("a", "option3")
    assert config.getbool("a", "option4")
    assert config.getbool("a", "option5")
    assert config.getbool("a", "option6")
    assert config.getbool("a", "option7")
    assert not config.getbool("a", "option8")
    assert not config.getbool("a", "option9")
    assert not config.getbool("a", "option10")
    assert not config.getbool("b", "option_b")
    assert not config.getbool("b", "option_b", False)
    assert not config.getbool("b", "option_b", "disabled")


def test_read_and_getint(ini):
    ini("[a]", "option = 42")
    assert config.getint("a", "option") == 42
    assert config.getint("a", "option", 25) == 42
    assert config.getint("b", "option2") == 0
    assert config.getint("b", "option2", 25) == 25
    assert config.getint("b", "option2", "25") == 25


def test_read_and_getfloat(ini):
    ini("[a]", "option = 42.5")
    assert config.getfloat("a", "option") == 42.5
    assert config.getfloat("a", "option", 25.3) == 42.5
    assert config.getfloat("b", "option2") == 0
    assert config.getfloat("b", "option2", 25.3) == 25.3
    assert config.getfloat("b", "option2", 25) == 25.0
    assert config.getfloat("b", "option2", "25.3") == 25.3


def test_read_and_getlist(ini):
    ini("[a]", "option = foo, bar, baz")
    assert config.getlist("a", "option") == ["foo", "bar", "baz"]
    assert config.getlist("b", "option2") == []
    assert config.getlist("b", "option2", ["foo", "bar", "baz"]) == [
        "foo",
        "bar",
        "baz",
    ]
    assert config.getlist("b", "option2", "foo, bar, baz") == ["foo", "bar", "baz"]


def test_read_and_getlist_sep(ini):
    ini("[a]", "option = foo | bar | baz")
    assert config.getlist("a", "option", sep="|") == ["foo", "bar", "baz"]


def test_read_and_getlist_keep_empty(ini):
    ini("[a]", "option = ,bar,baz")
    assert config.getlist("a", "option") == ["bar", "baz"]
    assert config.getlist("a", "option", keep_empty=True) == ["", "bar", "baz"]


def test_read_and_getlist_false_values(ini):
    values = [None, False, "", "foo", "", "bar", 0, 0.0, 0j, 42, 43.0]
    assert config.getlist("a", "false", values) == [
        False,
        "foo",
        "bar",
        0,
        0.0,
        0j,
        42,
        43.0,
    ]
    assert config.getlist("a", "false", values, keep_empty=True) == values


def test_read_and_getlist_multi_seps(ini):
    ini("[a]", "option = 42 foo,bar||baz,||blah")

    expected = ["42", "foo", "bar", "baz", "blah"]
    assert config.getlist("a", "option", "", sep=(" ", ",", "||")) == expected
    assert config.getlist("a", "option", "", sep=[" ", ",", "||"]) == expected

    assert config.getlist("a", "option", "", sep=(" ", ",", "||"), keep_empty=True) == [
        "42",
        "foo",
        "bar",
        "baz",
        "",
        "blah",
    ]

    expected = ["42 foo,bar", "baz,", "blah"]
    assert config.getlist("a", "option", "", sep=["||"]) == expected
    assert config.getlist("a", "option", "", sep="||") == expected


def test_read_and_choice(ini):
    ini(
        "[a]",
        "option = 2",
        "invalid = d",
        "case-insensitive = b",
        "[û]",
        "èncoded = à",
    )

    class Foo:
        option = ChoiceOption("a", "option", ["Item1", 2, "3"])
        other = ChoiceOption("a", "other", [1, 2, 3])
        invalid = ChoiceOption("a", "invalid", ["a", "b", "c"])
        encoded = ChoiceOption("a", "èncoded", ["à", "ć", "ē"])
        case_insensitive = ChoiceOption(
            "a", "case-insensitive", ["A", "B", "C"], case_sensitive=False
        )

    foo = Foo()
    assert foo.option == "2"
    assert foo.other == "1"
    with pytest.raises(ConfigurationError):
        _ = foo.invalid
    assert foo.encoded == "à"
    config.set("a", "èncoded", "ć")
    assert foo.encoded == "ć"
    assert foo.case_insensitive == "B"


def test_read_and_getextensionoption(ini):
    ini("[a]", "option = ImplA", "invalid = ImplB")

    class IDummy(Interface):
        pass

    class ImplA(Component, IDummy):
        pass

    class Foo(Component):
        default1 = ExtensionOption("a", "default1", IDummy)
        default2 = ExtensionOption("a", "default2", IDummy, "ImplA")
        default3 = ExtensionOption("a", "default3", IDummy, "ImplB")
        option = ExtensionOption("a", "option", IDummy)
        option2 = ExtensionOption("a", "option", IDummy, "ImplB")
        invalid = ExtensionOption("a", "invalid", IDummy)

    registry.enable_component(ImplA)
    registry.enable_component(Foo)

    foo = Foo()
    with pytest.raises(ConfigurationError):
        _ = foo.default1
    assert isinstance(foo.default2, ImplA)
    with pytest.raises(ConfigurationError):
        _ = foo.default3
    assert isinstance(foo.option, ImplA)
    assert isinstance(foo.option2, ImplA)
    with pytest.raises(ConfigurationError):
        _ = foo.invalid


def test_read_and_getorderedextensionsoption(ini):
    ini("[a]", "option = ImplA, ImplB", "invalid = ImplB, ImplD")

    class IDummy(Interface):
        pass

    class ImplA(Component, IDummy):
        pass

    class ImplB(Component, IDummy):
        pass

    class ImplC(Component, IDummy):
        pass

    class Foo(Component):
        default1 = OrderedExtensionsOption(
            "a", "default1", IDummy, include_missing=False
        )
        default2 = OrderedExtensionsOption("a", "default2", IDummy)
        default3 = OrderedExtensionsOption(
            "a", "default3", IDummy, "ImplB, ImplC", include_missing=False
        )
        option = OrderedExtensionsOption("a", "option", IDummy, include_missing=False)
        invalid = OrderedExtensionsOption("a", "invalid", IDummy)

    for cls in (ImplA, ImplB, ImplC, Foo):
        registry.enable_component(cls)

    foo = Foo()
    assert foo.default1 == []
    assert len(foo.default2) == 3
    assert isinstance(foo.default2[0], ImplA)
    assert isinstance(foo.default2[1], ImplB)
    assert isinstance(foo.default2[2], ImplC)
    assert len(foo.default3) == 2
    assert isinstance(foo.default3[0], ImplB)
    assert isinstance(foo.default3[1], ImplC)
    assert len(foo.option) == 2
    assert isinstance(foo.option[0], ImplA)
    assert isinstance(foo.option[1], ImplB)
    with pytest.raises(ConfigurationError):
        _ = foo.invalid


def test_getpath(ini, settings):
    # Relative paths are relative to the conf directory of the environment,
    # where Trac's trac.ini is.
    base = os.path.realpath(settings.TRACJO_ENV_DIR / "conf")
    config.set("a", "path_a", os.path.join(base, "here", "absolute.txt"))
    config.set("a", "path_b", "thisdir.txt")
    config.set("a", "path_c", os.path.join(os.pardir, "parentdir.txt"))
    assert config.getpath("a", "path_a") == os.path.join(base, "here", "absolute.txt")
    assert config.getpath("a", "path_b") == os.path.join(base, "thisdir.txt")
    assert config.getpath("a", "path_c") == os.path.join(
        os.path.dirname(base), "parentdir.txt"
    )


def test_set_and_save(ini):
    config.set("b", "öption0", "y")
    config.set("aä", "öption0", "x")
    config.set("aä", "option2", "Voilà l'été")
    config.set("aä", "option1", "Voilà l'été")
    section = config["b"]
    section.set("option1", None)
    section = config["aä"]
    section.set("öption1", "z")
    section.set("öption2", None)
    assert config.get("aä", "öption0") == "x"
    assert config.get("aä", "option1") == "Voilà l'été"
    assert config.get("aä", "option2") == "Voilà l'été"
    assert config.get("b", "option1") == ""
    assert config.get("aä", "öption1") == "z"
    assert config.get("aä", "öption2") == ""
    config.save()

    assert stored() == {
        ("aä", "option1"): "Voilà l'été",
        ("aä", "option2"): "Voilà l'été",
        ("aä", "öption0"): "x",
        ("aä", "öption1"): "z",
        ("aä", "öption2"): "",
        ("b", "option1"): "",
        ("b", "öption0"): "y",
    }
    config2 = Configuration()
    assert config2.get("aä", "öption0") == "x"
    assert config2.get("aä", "option1") == "Voilà l'été"
    assert config2.get("aä", "option2") == "Voilà l'été"


def test_set_and_save_inherit(ini):
    ini("[a]", "option = x")  # the inherited file
    config.set("a", "option2", "Voilà l'été")
    config.set("a", "option1", "Voilà l'été")
    assert config.get("a", "option") == "x"
    assert config.get("a", "option1") == "Voilà l'été"
    assert config.get("a", "option2") == "Voilà l'été"
    config.save()

    # The inherited option is not copied.
    assert stored() == {
        ("a", "option1"): "Voilà l'été",
        ("a", "option2"): "Voilà l'été",
    }
    config2 = Configuration()
    assert config2.get("a", "option") == "x"
    assert config2.get("a", "option1") == "Voilà l'été"
    assert config2.get("a", "option2") == "Voilà l'été"


def test_simple_remove(ini):
    config.set("a", "option", "x")
    config.save()
    config.get("a", "option")  # populates the cache
    config.set("aä", "öption", "öne")
    config.remove("a", "option")
    assert config.get("a", "option") == ""
    config.remove("aä", "öption")
    assert config.get("aä", "öption") == ""
    config.remove("a", "option2")  # shouldn't fail
    config.remove("b", "option2")  # shouldn't fail
    config.save()
    assert stored() == {}


def test_sections(ini):
    ini("[a]", "option = x", "[b]", "option = y")
    assert config.sections() == ["a", "b"]

    class Foo:
        section_c = ConfigSection("c", "Doc for c")
        option_c = Option("c", "option", "value")

    assert config.sections() == ["a", "b", "c"]
    foo = Foo()
    assert foo.section_c is config["c"]
    assert foo.section_c.get("option") == "value"


def test_sections_unicode(ini):
    ini("[aä]", "öption = x", "[b]", "option = y")
    assert config.sections() == ["aä", "b"]

    class Foo:
        option_c = Option("cä", "option", "value")

    assert config.sections() == ["aä", "b", "cä"]


def test_options(ini):
    ini("[a]", "option = x", "[b]", "option = y")
    assert next(iter(config.options("a"))) == ("option", "x")
    assert next(iter(config.options("b"))) == ("option", "y")
    with pytest.raises(StopIteration):
        next(iter(config.options("c")))
    assert next(iter(config["a"])) == "option"
    assert next(iter(config["b"])) == "option"
    with pytest.raises(StopIteration):
        next(iter(config["c"]))

    class Foo:
        option_a = Option("a", "b", "c")

    assert list(config.options("a")) == [("option", "x"), ("b", "c")]


def test_options_unicode(ini):
    ini("[ä]", "öption = x", "[b]", "option = y")
    assert next(iter(config.options("ä"))) == ("öption", "x")
    assert next(iter(config.options("b"))) == ("option", "y")
    with pytest.raises(StopIteration):
        next(iter(config.options("c")))
    assert next(iter(config["ä"])) == "öption"

    class Foo:
        option_a = Option("ä", "öption2", "c")

    assert list(config.options("ä")) == [("öption", "x"), ("öption2", "c")]


def test_has_option(ini):
    assert not config.has_option("a", "option")
    assert "option" not in config["a"]
    ini("[a]", "option = x")
    assert config.has_option("a", "option")
    assert "option" in config["a"]

    class Foo:
        option_a = Option("a", "option2", "x2")

    assert config.has_option("a", "option2")


def test_has_option_unicode(ini):
    assert not config.has_option("ä", "öption")
    assert "öption" not in config["ä"]
    ini("[ä]", "öption = x")
    assert config.has_option("ä", "öption")
    assert "öption" in config["ä"]

    class Foo:
        option_a = Option("ä", "öption2", "x2")

    assert config.has_option("ä", "öption2")


def test_reparse(ini):
    """An ini file is read again when it changes."""
    ini("[a]", "option = x")
    assert config.get("a", "option") == "x"

    ini("[a]", "option = y")
    assert config.get("a", "option") == "y"


def test_inherit_reparse(ini):
    """So is the file that an ini file inherits from."""
    site = ini.path.parent / "trac-site.ini"
    ini("[inherit]", "file = trac-site.ini")
    write_ini(site, ["[a]", "option = x"])
    assert config.get("a", "option") == "x"

    write_ini(site, ["[a]", "option = y"])
    assert config.get("a", "option") == "y"


def test_inherit_one_level(ini):
    ini("[a]", "option = x")  # the inherited file
    assert config.get("a", "option") == "x"
    # Trac also lists the [inherit] section of trac.ini, which is the
    # TRACJO_CONFIG_FILES setting in Tracjo.
    assert config.sections() == ["a"]
    config.remove("a", "option")  # Should *not* remove option in parent
    assert config.get("a", "option") == "x"
    assert list(config.options("a")) == [("option", "x")]
    assert "a" in config


def test_inherit_multiple(ini, settings):
    class Foo:
        option_b = Option("b", "option2", "default")

    # Relative paths are relative to the conf directory of the environment.
    base = os.path.realpath(settings.TRACJO_ENV_DIR / "conf")
    relsite1 = os.path.join("sub1", "trac-site1.ini")
    relsite2 = os.path.join("sub2", "trac-site2.ini")
    write_ini(
        ini.path.parent / relsite1,
        ["[a]", "option1 = x", "[c]", "option = 1", "path1 = site1"],
    )
    write_ini(
        ini.path.parent / relsite2,
        ["[b]", "option2 = y", "[c]", "option = 2", "path2 = site2"],
    )
    ini("[inherit]", f"file = {relsite1}, {relsite2}")
    assert config.get("a", "option1") == "x"
    assert config.get("b", "option2") == "y"
    assert config.get("c", "option") == "1"
    assert config.getpath("c", "path1") == os.path.join(base, "site1")
    assert config.getpath("c", "path2") == os.path.join(base, "site2")
    assert config.getpath("c", "path3") == ""
    assert config.getpath("c", "path4", "site4") == os.path.join(base, "site4")


def test_option_with_raw_default(ini):
    class Foo:
        option_none = Option("a", "none", None)
        option_blah = Option("a", "blah", "Blàh!")
        option_true = BoolOption("a", "true", True)
        option_false = BoolOption("a", "false", False)
        option_list1 = ListOption(
            "a",
            "list",
            ["#cc0", 4.2, 42, 0, None, True, False, None],
            sep="|",
            keep_empty=True,
        )
        option_list2 = ListOption(
            "a",
            "list-seps",
            ["#cc0", 4.2, 42, 0, None, True, False, None],
            sep=(",", "|"),
            keep_empty=True,
        )
        option_choice = ChoiceOption("a", "choice", [-42, 42])

    config.set_defaults()
    config.save()
    assert stored() == {
        ("a", "blah"): "Blàh!",
        ("a", "choice"): "-42",
        ("a", "false"): "disabled",
        ("a", "list"): "#cc0|4.2|42|0||enabled|disabled|",
        ("a", "list-seps"): "#cc0,4.2,42,0,,enabled,disabled,",
        ("a", "none"): "",
        ("a", "true"): "enabled",
    }


def test_unicode_option_with_raw_default(ini):
    class Foo:
        option_none = Option("résumé", "nöné", None)
        option_blah = Option("résumé", "bláh", "Blàh!")
        option_true = BoolOption("résumé", "trüé", True)
        option_false = BoolOption("résumé", "fálsé", False)
        option_list = ListOption(
            "résumé",
            "liśt",
            ["#ccö", 4.2, 42, 0, None, True, False, None],
            sep="|",
            keep_empty=True,
        )
        option_choice = ChoiceOption("résumé", "chöicé", [-42, 42])

    config.set_defaults()
    config.save()
    assert stored() == {
        ("résumé", "bláh"): "Blàh!",
        ("résumé", "chöicé"): "-42",
        ("résumé", "fálsé"): "disabled",
        ("résumé", "liśt"): "#ccö|4.2|42|0||enabled|disabled|",
        ("résumé", "nöné"): "",
        ("résumé", "trüé"): "enabled",
    }


def test_option_with_non_normal_default(ini):
    class Foo:
        option_int_0 = IntOption("a", "int-0", 0)
        option_float_0 = FloatOption("a", "float-0", 0)
        option_bool_1 = BoolOption("a", "bool-1", "1")
        option_bool_0 = BoolOption("a", "bool-0", "0")
        option_bool_yes = BoolOption("a", "bool-yes", "yes")
        option_bool_no = BoolOption("a", "bool-no", "no")

    expected = {
        ("a", "bool-0"): "disabled",
        ("a", "bool-1"): "enabled",
        ("a", "bool-no"): "disabled",
        ("a", "bool-yes"): "enabled",
        ("a", "float-0"): "0.0",
        ("a", "int-0"): "0",
    }

    config.set_defaults()
    config.save()
    assert stored() == expected

    config.set("a", "bool-1", "True")
    config.save()
    assert stored() == expected


def test_save_changes_mtime(ini):
    """Each save is seen by the other readers of the configuration (in
    Trac, each save changes the modification time of the file)."""

    class Foo:
        IntOption("section", "option", 1)

    sconfig = config
    sconfig.set_defaults()
    sconfig.save()
    rconfig = Configuration()
    assert rconfig.getint("section", "option") == 1
    sconfig.set("section", "option", 2)
    sconfig.save()
    assert rconfig.getint("section", "option") == 2


# -- Trac's ConfigurationSetDefaultsTestCase


@pytest.fixture
def set_defaults_components():
    class CompA(Component):
        opt1 = Option("compa", "opt1", 1)
        opt2 = Option("compa", "opt2", "a")

    class CompB(Component):
        opt3 = Option("compb", "opt3", 2)
        opt4 = Option("compb", "opt4", "b")

    return CompA, CompB


def test_component_module_no_match(set_defaults_components):
    """No defaults written if component doesn't match."""
    config.set_defaults(component="tracjo.core.tests.conf")
    config.save()
    assert stored() == {}


def test_component_class_no_match(set_defaults_components):
    """No defaults written if module doesn't match."""
    config.set_defaults(component="tracjo.core.tests.conf.CompC")
    config.save()
    assert stored() == {}


def test_component_module_match(set_defaults_components):
    """Defaults of components in matching module are written."""
    config.set_defaults(component=__name__)
    config.save()
    assert stored() == {
        ("compa", "opt1"): "1",
        ("compa", "opt2"): "a",
        ("compb", "opt3"): "2",
        ("compb", "opt4"): "b",
    }


def test_component_module_wildcard_match(set_defaults_components):
    """Defaults of components in matching module are written. Trailing
    dot-star are stripped in performing match."""
    config.set_defaults(component=__name__ + ".*")
    config.save()
    assert stored() == {
        ("compa", "opt1"): "1",
        ("compa", "opt2"): "a",
        ("compb", "opt3"): "2",
        ("compb", "opt4"): "b",
    }


def test_component_class_match(set_defaults_components):
    """Defaults of matching component are written."""
    config.set_defaults(component=__name__ + ".CompA")
    config.save()
    assert stored() == {("compa", "opt1"): "1", ("compa", "opt2"): "a"}


def test_component_no_overwrite(set_defaults_components):
    """Values in configuration are not overwritten."""
    config.set("compa", "opt1", 3)
    config.save()
    config.set_defaults(component=__name__ + ".CompA")
    config.save()
    assert stored() == {("compa", "opt1"): "3", ("compa", "opt2"): "a"}


def test_component_no_overwrite_parent(set_defaults_components, tmp_path, settings):
    """Values in parent configuration are not overwritten."""
    site = tmp_path / "trac-site.ini"
    write_ini(site, ["[compa]", "opt1 = 3"])
    settings.TRACJO_CONFIG_FILES = [site]
    config.set_defaults(component=__name__ + ".CompA")
    config.save()

    assert site.read_text(encoding="utf-8") == "[compa]\nopt1 = 3\n"
    assert stored() == {("compa", "opt2"): "a"}


# -- Trac's OptionDocTestCase


def test_config_section():
    class Dummy:
        section_a = ConfigSection("a", "Doc for a")
        section_b = ConfigSection(
            "b",
            "Doc for [%(page)s@%(version)d b]",
            doc_args={"page": "WikiStart", "version": 42},
        )
        section_c = ConfigSection("c", "")

    assert Dummy.section_a.__doc__ == "Doc for a"
    assert Dummy.section_a.doc_args is None
    assert Dummy.section_a.doc == "Doc for a"
    assert Dummy.section_b.__doc__ == "Doc for [%(page)s@%(version)d b]"
    assert Dummy.section_b.doc_args == {"page": "WikiStart", "version": 42}
    assert Dummy.section_b.doc == "Doc for [WikiStart@42 b]"
    assert Dummy.section_c.__doc__ == ""
    assert Dummy.section_c.doc_args is None
    assert Dummy.section_c.doc == ""


def test_option_doc_options():
    class IDummy(Interface):
        pass

    class Dummy(Component, IDummy):
        opt_nodoc = Option("a", "option_nodoc", "default")
        opt = Option(
            "a", "option", "default", doc="Doc for %(name)s", doc_args={"name": "opt"}
        )
        bool_opt = BoolOption(
            "a",
            "bool_opt",
            "false",
            doc="Doc for %(name)s",
            doc_args={"name": "bool_opt"},
        )
        int_opt = IntOption(
            "a", "int_opt", "42", doc="Doc for %(name)s", doc_args={"name": "int_opt"}
        )
        float_opt = IntOption(
            "a",
            "float_opt",
            "4.2",
            doc="Doc for %(name)s",
            doc_args={"name": "float_opt"},
        )
        list_opt = ListOption(
            "a",
            "list_opt",
            "foo,bar,baz",
            doc="Doc for %(name)s",
            doc_args={"name": "list_opt"},
        )
        path_opt = PathOption(
            "a",
            "path_opt",
            "trac.ini",
            doc="Doc for %(name)s",
            doc_args={"name": "path_opt"},
        )
        ext_opt = ExtensionOption(
            "a",
            "ext_opt",
            IDummy,
            "Dummy",
            doc="Doc for %(name)s",
            doc_args={"name": "ext_opt"},
        )
        ordered_ext_opt = OrderedExtensionsOption(
            "a",
            "ordered_ext_opt",
            IDummy,
            "Dummy,Dummy",
            doc="Doc for %(name)s",
            doc_args={"name": "ordered_ext_opt"},
        )

    assert Dummy.opt_nodoc.__doc__ == ""
    assert Dummy.opt_nodoc.doc_args is None
    assert Dummy.opt_nodoc.doc == ""
    for name in (
        "opt",
        "bool_opt",
        "int_opt",
        "float_opt",
        "list_opt",
        "path_opt",
        "ext_opt",
        "ordered_ext_opt",
    ):
        option = getattr(Dummy, name)
        assert option.__doc__ == "Doc for %(name)s"
        assert option.doc_args == {"name": name}
        assert option.doc == f"Doc for {name}"
