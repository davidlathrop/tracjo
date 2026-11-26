from abc import abstractmethod

import pytest

from tracjo.core.components import (
    Component,
    ExtensionPoint,
    Interface,
    component_name,
    registry,
)
from tracjo.core.config import config
from tracjo.core.exceptions import TracError

pytestmark = pytest.mark.django_db


class ITest(Interface):
    @abstractmethod
    def test(self):
        """Return a value."""

    def optional(self):
        return "default"


class IOtherTest(Interface):
    @abstractmethod
    def other_test(self):
        """Return another value."""


def make(name, *bases, enable=True, **namespace):
    """Define a component class; it is deregistered when the test ends."""
    cls = type(name, (Component, *bases), {"__module__": __name__, **namespace})
    if enable:
        registry.enable_component(cls)
    return cls


def test_base_class_is_not_registered():
    assert Component not in registry.components


def test_abstract_component_is_not_registered():
    abstract = make("AbstractComponent", abstract=True)
    concrete = type("Concrete", (abstract,), {"__module__": __name__})
    assert abstract not in registry.components
    assert concrete in registry.components


def test_component_is_a_singleton():
    cls = make("Single")
    assert cls() is cls()
    assert registry[cls] is cls()
    assert cls in registry


def test_init_runs_once_without_arguments():
    calls = []
    cls = make("WithInit", __init__=lambda self: calls.append(self))
    cls()
    cls()
    assert len(calls) == 1


def test_component_has_config_and_log():
    cls = make("WithServices")
    assert cls().config is config
    assert cls().log.name == __name__


def test_unregistered_component_cannot_be_looked_up():
    cls = make("Gone")
    registry.deregister(cls)
    registry.enable_component(cls)
    with pytest.raises(TracError):
        registry[cls]


def test_missing_required_method_is_an_error():
    cls = make("Incomplete", ITest)
    with pytest.raises(TypeError):
        cls()


def test_extension_point_lists_implementations_in_registration_order():
    first = make("First", ITest, test=lambda self: "x")
    second = make("Second", ITest, test=lambda self: "y")
    make("Unrelated", IOtherTest, other_test=lambda self: "z")

    class Consumer(Component):
        tests = ExtensionPoint(ITest)

    assert Consumer().tests == [first(), second()]
    assert [t.test() for t in ExtensionPoint(ITest)] == ["x", "y"]
    assert Consumer.tests.interface is ITest


def test_optional_interface_methods_have_defaults():
    cls = make("Minimal", ITest, test=lambda self: "x")
    assert cls().optional() == "default"


def test_component_implementing_several_interfaces():
    cls = make(
        "Both", ITest, IOtherTest, test=lambda self: "x", other_test=lambda self: "y"
    )
    assert ExtensionPoint(ITest).extensions() == [cls()]
    assert ExtensionPoint(IOtherTest).extensions() == [cls()]


def test_interfaces_are_inherited_by_subclasses():
    base = make("Base", ITest, test=lambda self: "base")
    sub = type("Sub", (base,), {"__module__": __name__, "test": lambda self: "sub"})
    registry.enable_component(sub)
    assert ExtensionPoint(ITest).extensions() == [base(), sub()]


def test_disabled_component_is_left_out():
    cls = make("Disabled", ITest, test=lambda self: "x")
    registry.disable_component(cls)
    assert not registry.is_enabled(cls)
    assert registry[cls] is None
    assert ExtensionPoint(ITest).extensions() == []
    # the class can still be instantiated explicitly, as in Trac
    assert cls().test() == "x"


def test_deregister():
    cls = make("Temporary", ITest, test=lambda self: "x")
    assert ExtensionPoint(ITest).extensions() == [cls()]
    registry.deregister(cls)
    assert cls not in registry.components
    assert ExtensionPoint(ITest).extensions() == []


def test_components_in_test_modules_are_disabled_by_default():
    cls = make("NotEnabled", enable=False)
    assert registry.is_component_enabled(cls) is None
    assert not registry.is_enabled(cls)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("tracjo.wiki.api.WikiSystem", True),
        ("tracjo.contrib.git.GitConnector", None),
        ("tracjo.core.tests.test_components.Foo", None),
        ("acct_mgr.api.AccountManager", None),
    ],
)
def test_default_enabled_state(name, expected):
    assert registry.is_enabled_by_default(name) is expected


def test_components_section_rules():
    cls = make("Ruled", enable=False)
    name = component_name(cls)
    module = cls.__module__
    package = module.rpartition(".")[0]

    config.set("components", package + ".*", "enabled")
    config.save()
    assert registry.is_enabled(cls)

    # the most specific rule wins
    config.set("components", name, "disabled")
    config.save()
    assert not registry.is_enabled(cls)

    config.set("components", name, "enabled")
    config.set("components", module + ".*", "disabled")
    config.save()
    assert registry.is_enabled(cls)

    config.remove("components", name)
    config.save()
    assert not registry.is_enabled(cls)


def test_rule_names_are_case_insensitive():
    cls = make("CaseRuled", enable=False)
    config.set("components", component_name(cls).upper(), "on")
    config.save()
    assert registry.is_enabled(cls)


def test_instances_are_recreated_when_the_configuration_changes():
    cls = make("Reloaded")
    before = cls()
    config.set("project", "name", "Changed")
    config.save()
    assert cls() is not before


def test_auto_enabled_module():
    cls = make("FromPluginsDir", enable=False)
    registry.auto_enable_module(cls.__module__)
    assert registry.is_enabled(cls)
    # an explicit rule still wins
    config.set("components", component_name(cls), "disabled")
    config.save()
    assert not registry.is_enabled(cls)
