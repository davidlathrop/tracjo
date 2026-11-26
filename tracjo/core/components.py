"""Component architecture (ported from ``trac.core``).

Trac is assembled from *components* that plug into *extension points*.
Tracjo keeps that model, expressed with ordinary Python inheritance:

* An **interface** is an abstract base class deriving from `Interface`.
  Required methods are marked ``@abstractmethod``; optional methods have a
  default implementation.
* A **component** is a singleton deriving from `Component` and from every
  interface it implements.
* An **extension point**, ``ExtensionPoint(IFoo)``, yields the enabled
  components that implement ``IFoo``.

::

    class ITodoProvider(Interface):
        @abstractmethod
        def get_todos(self): ...

    class TicketTodos(Component, ITodoProvider):
        def get_todos(self):
            return [...]

    class TodoList(Component):
        providers = ExtensionPoint(ITodoProvider)

        def all(self):
            return [todo for p in self.providers for todo in p.get_todos()]

    TodoList().all()        # calling a component class returns its singleton

Components are switched on and off through the ``[components]``
configuration section, exactly as in Trac. Components shipped in
``tracjo.*`` are enabled by default; those in ``tracjo.contrib.*`` (the
equivalent of ``tracopt``) and third-party ones must be enabled explicitly.

Where Django already has a mechanism, Tracjo uses it rather than an
extension point: change listeners are signals, request filters are
middleware, template and static file providers are app directories and
request handlers are URL patterns.
"""

import logging
from abc import ABC, ABCMeta
from functools import cached_property

from tracjo.utils import as_bool

from .exceptions import TracError

__all__ = [
    "Component",
    "ComponentRegistry",
    "ExtensionPoint",
    "Interface",
    "component_name",
    "registry",
]


def component_name(cls_or_name):
    """Return the dotted name identifying a component class."""
    if isinstance(cls_or_name, str):
        return cls_or_name
    return f"{cls_or_name.__module__}.{cls_or_name.__name__}"


class Interface(ABC):  # noqa: B024 - a marker base class without methods
    """Marker base class for extension point interfaces."""


class ComponentRegistry:
    """Keeps track of component classes, their singleton instances and
    whether they are enabled (Trac's ``ComponentManager``)."""

    def __init__(self):
        self._components = []
        self._by_interface = {}
        self._instances = {}
        self._enabled = {}
        self._forced_rules = {}
        self._auto_enabled_modules = set()
        self._rules = None
        self._config_token = None

    # -- registration

    def register(self, cls):
        """Add a component class. Called by the `Component` metaclass."""
        if cls in self._components:
            return
        self._components.append(cls)
        for interface in self.interfaces_of(cls):
            classes = self._by_interface.setdefault(interface, [])
            if cls not in classes:
                classes.append(cls)

    def deregister(self, cls):
        """Remove a component class from the registry."""
        if cls in self._components:
            self._components.remove(cls)
        for classes in self._by_interface.values():
            if cls in classes:
                classes.remove(cls)
        self._instances.pop(cls, None)
        self._enabled.pop(cls, None)

    @staticmethod
    def interfaces_of(cls):
        """Return the interfaces implemented by a component class."""
        return [
            base
            for base in cls.__mro__
            if issubclass(base, Interface)
            and base is not Interface
            and not isinstance(base, ComponentMeta)
        ]

    @property
    def components(self):
        """All registered component classes, in registration order."""
        return tuple(self._components)

    def implementations(self, interface):
        """Return the registered classes implementing `interface`."""
        return tuple(self._by_interface.get(interface, ()))

    def auto_enable_module(self, module_name):
        """Enable the components of `module_name` by default. Used for
        single-file plugins dropped in the plugins directory."""
        self._auto_enabled_modules.add(module_name)
        self._enabled.clear()

    # -- activation

    def activate(self, cls):
        """Return the singleton instance of `cls`, creating it if needed."""
        self._sync()
        instance = self._instances.get(cls)
        if instance is None:
            # Not locked on purpose: briefly having two instances of a
            # component is harmless, a deadlock would not be.
            instance = cls.__new__(cls)
            instance.__init__()
            self._instances[cls] = instance
        return instance

    def __getitem__(self, cls):
        """Return the instance of `cls`, or `None` if it is disabled."""
        if not self.is_enabled(cls):
            return None
        if cls not in self._components:
            raise TracError(f'Component "{cls.__name__}" not registered')
        return self.activate(cls)

    def __contains__(self, cls):
        """Return whether `cls` has been instantiated."""
        return cls in self._instances

    # -- enabling and disabling

    def is_enabled(self, cls):
        """Return whether the given component class is enabled."""
        self._sync()
        try:
            return self._enabled[cls]
        except KeyError:
            enabled = self._enabled[cls] = bool(self.is_component_enabled(cls))
            return enabled

    def is_component_enabled(self, cls):
        """Evaluate the ``[components]`` rules for `cls`.

        The most specific rule wins: a rule for the component itself, then
        for its module, then for each enclosing package. Returns `True`,
        `False`, or `None` when the component is neither enabled nor
        disabled explicitly and is not enabled by default.
        """
        name = component_name(cls).lower()
        rules = self._component_rules()
        cname = name
        while cname:
            enabled = rules.get(cname)
            if enabled is not None:
                return enabled
            idx = cname.rfind(".")
            if idx < 0:
                break
            cname = cname[:idx]
        if cls.__module__ in self._auto_enabled_modules:
            return True
        return self.is_enabled_by_default(name)

    @staticmethod
    def is_enabled_by_default(name):
        """Components of the ``tracjo`` package are enabled by default,
        except the optional ones in ``tracjo.contrib`` and anything
        defined in a test module."""
        name = name.lower()
        if not name.startswith("tracjo."):
            return None
        if name.startswith("tracjo.contrib.") or ".tests." in name:
            return None
        return True

    def enable_component(self, cls_or_name):
        """Force a component, module or package to be enabled, overriding
        the configuration."""
        self._force(cls_or_name, True)

    def disable_component(self, cls_or_name):
        """Force a component, module or package to be disabled, overriding
        the configuration."""
        self._force(cls_or_name, False)

    def _force(self, cls_or_name, enabled):
        name = component_name(cls_or_name).lower().rstrip(".*")
        self._forced_rules[name] = enabled
        self._rules = None
        self._enabled.clear()
        if not enabled and not isinstance(cls_or_name, str):
            self._instances.pop(cls_or_name, None)

    def reset(self):
        """Forget instances and cached decisions.

        Runs whenever the configuration changes, so that components are
        re-created and pick up the new settings, as happens in Trac when
        the environment is reloaded after an edit of ``trac.ini``.
        """
        self._instances.clear()
        self._enabled.clear()
        self._rules = None

    # -- test support

    def snapshot(self):
        """Return an opaque copy of the registry state."""
        return (
            list(self._components),
            {k: list(v) for k, v in self._by_interface.items()},
            dict(self._forced_rules),
            set(self._auto_enabled_modules),
        )

    def restore(self, snapshot):
        """Restore a state returned by `snapshot` and drop all instances."""
        components, by_interface, forced, auto = snapshot
        self._components = list(components)
        self._by_interface = {k: list(v) for k, v in by_interface.items()}
        self._forced_rules = dict(forced)
        self._auto_enabled_modules = set(auto)
        self._config_token = None
        self.reset()

    # -- internals

    def _component_rules(self):
        if self._rules is None:
            from .config import config

            rules = {}
            for name, value in config["components"].options(defaults=False):
                rules[name.rstrip(".*").lower()] = as_bool(value)
            rules.update(self._forced_rules)
            self._rules = rules
        return self._rules

    def _sync(self):
        """Reset the registry if the configuration changed."""
        from .config import config

        token = config.token()
        previous = self._config_token
        if previous is None:
            self._config_token = token
        elif token[0] is not previous[0] or token[1] != previous[1]:
            self._config_token = token
            self.reset()


#: The process-wide component registry.
registry = ComponentRegistry()


class ComponentMeta(ABCMeta):
    """Metaclass registering component classes and making them
    singletons."""

    def __new__(mcs, name, bases, namespace, **kwargs):
        cls = super().__new__(mcs, name, bases, namespace, **kwargs)
        if not any(isinstance(base, ComponentMeta) for base in bases):
            return cls  # the `Component` base class itself
        if namespace.get("abstract"):
            return cls  # abstract component classes aren't registered
        registry.register(cls)
        return cls

    def __call__(cls):
        """Return the singleton instance of the component."""
        return registry.activate(cls)


class Component(metaclass=ComponentMeta):
    """Base class for components.

    A component is instantiated at most once: calling the class returns
    the existing instance. `__init__`, if defined, takes no arguments.

    Set ``abstract = True`` in the body of a base class that should not
    be registered itself. Set ``required = True`` on components that the
    plugin administration page must not allow to be disabled.
    """

    required = False

    @property
    def config(self):
        """The site configuration."""
        from .config import config

        return config

    @cached_property
    def log(self):
        """A logger named after the module defining the component."""
        return logging.getLogger(type(self).__module__)

    def __repr__(self):
        return f"<Component {component_name(type(self))}>"


class ExtensionPoint:
    """The enabled components implementing an interface.

    Used as a class attribute, it evaluates to the list of components on
    instances. It can also be used on its own::

        for provider in ExtensionPoint(ITodoProvider):
            ...
    """

    def __init__(self, interface):
        self.interface = interface
        self.__doc__ = (
            "List of components that implement "
            f"`~{interface.__module__}.{interface.__name__}`"
        )

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return self.extensions()

    def extensions(self):
        """Return the enabled components implementing the interface."""
        components = (registry[cls] for cls in registry.implementations(self.interface))
        return [component for component in components if component is not None]

    def __iter__(self):
        return iter(self.extensions())

    def __repr__(self):
        return f"<ExtensionPoint {self.interface.__name__}>"
