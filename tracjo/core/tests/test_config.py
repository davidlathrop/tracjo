import pytest
from django.test import override_settings

from tracjo.core.components import Component, Interface, registry
from tracjo.core.config import (
    BoolOption,
    ChoiceOption,
    ConfigSection,
    ConfigurationError,
    ExtensionOption,
    FloatOption,
    IntOption,
    ListOption,
    Option,
    OrderedExtensionsOption,
    PathOption,
    config,
    get_configinfo,
)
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


def stored():
    return {(o.section, o.name): o.value for o in ConfigOption.objects.all()}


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
