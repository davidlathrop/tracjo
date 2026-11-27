"""Site configuration (ported from ``trac.config``).

A Trac environment is configured through ``trac.ini``. Tracjo splits that
file in two:

* **Deployment settings** (database, secret key, e-mail transport, static
  files) are ordinary Django settings.
* **Project options** (project name, ticket workflow, custom fields,
  navigation, wiki and timeline behaviour...) keep Trac's section and
  option names. They are declared in code with the `Option` descriptors
  below and looked up through the `config` object, which reads three
  layers, from most to least specific:

  1. values stored in the database (`ConfigOption`), edited through the
     admin pages or the ``config`` management command;
  2. inherited values: the ``TRACJO_CONFIG`` setting (a dict of dicts) and
     the ini files listed in ``TRACJO_CONFIG_FILES``, which play the role
     of Trac's ``[inherit] file``;
  3. the defaults declared with each `Option`.

Declaring and reading an option::

    class TicketSystem(Component):
        default_priority = Option('ticket', 'default_priority', 'major',
            \"\"\"Default priority for newly created tickets.\"\"\")

    TicketSystem().default_priority          # 'major'
    config.get('ticket', 'default_priority') # 'major'

Changing one::

    config.set('ticket', 'default_priority', 'minor')
    config.save()
"""

import configparser
import os
import re
import time
from contextlib import suppress
from pathlib import Path

from asgiref.local import Local
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from tracjo.utils import as_bool
from tracjo.utils.text import cleandoc, to_unicode

from .cache import cached
from .components import ExtensionPoint, registry
from .exceptions import TracError

__all__ = [
    "BoolOption",
    "ChoiceOption",
    "ConfigSection",
    "Configuration",
    "ConfigurationError",
    "ExtensionOption",
    "FloatOption",
    "IntOption",
    "ListOption",
    "Option",
    "OrderedExtensionsOption",
    "PathOption",
    "Section",
    "config",
    "get_configinfo",
]

_use_default = object()
_MISSING = object()
_REMOVED = object()


def _getint(value):
    return int(value or 0)


def _getfloat(value):
    return float(value or 0.0)


def _getlist(value, sep, keep_empty):
    if not value:
        return []
    if isinstance(value, str):
        if isinstance(sep, (list, tuple)):
            splitted = re.split("|".join(map(re.escape, sep)), value)
        else:
            splitted = value.split(sep)
        items = [item.strip() for item in splitted]
    else:
        items = list(value)
    if not keep_empty:
        items = [item for item in items if item not in (None, "")]
    return items


def _dumps(value):
    """Return `value` the way it would be written in an ini file."""
    if value is None:
        return ""
    if value is True:
        return "enabled"
    if value is False:
        return "disabled"
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(_dumps(v) for v in value)
    return to_unicode(value)


def _getdoc(option_or_section):
    # The message id is the docstring cleaned as Trac's `cleandoc` does
    # (stripped, unlike `inspect.cleandoc`), so that Trac's catalogs apply.
    doc = option_or_section.__doc__
    if doc:
        doc = gettext(doc)
        if option_or_section.doc_args:
            doc %= option_or_section.doc_args
    return doc


class ConfigurationError(TracError):
    """Raised when a value in the configuration is not valid."""

    title = _("Configuration Error")

    def __init__(self, message=None, title=None, show_traceback=False):
        if message is None:
            message = _("Look in the Trac log for more information.")
        super().__init__(message, title, show_traceback)


# -- inherited (read-only) layers


class _DictParent:
    """Inherited values given as the ``TRACJO_CONFIG`` setting."""

    def __init__(self, data):
        self.source = data
        self._data = {
            str(section): {str(k).lower(): _dumps(v) for k, v in options.items()}
            for section, options in data.items()
        }

    version = 0

    def get(self, section, key):
        return self._data.get(section, {}).get(key)

    def options(self, section):
        return list(self._data.get(section, ()))

    def sections(self):
        return set(self._data)


class _IniParent:
    """Inherited values read from an ini file, re-read when it changes.

    The file may itself name parents in ``[inherit] file``.
    """

    CHECK_INTERVAL = 1.0  # seconds between two checks of the file's mtime

    def __init__(self, path):
        self.path = Path(path)
        self._mtime = None
        self._checked = None
        self._data = {}
        self._parents = []

    def _refresh(self):
        now = time.monotonic()
        if self._checked is not None and now - self._checked < self.CHECK_INTERVAL:
            return
        self._checked = now
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime == self._mtime:
            return
        self._mtime = mtime
        self._data = {}
        self._parents = []
        if mtime is None:
            return
        parser = configparser.ConfigParser(interpolation=None)
        try:
            with self.path.open(encoding="utf-8") as fileobj:
                parser.read_file(fileobj)
        except (OSError, configparser.Error) as e:
            raise TracError(
                gettext("Error reading '%(file)s': %(error)s")
                % {"file": self.path, "error": e}
            ) from e
        self._data = {
            section: dict(parser.items(section)) for section in parser.sections()
        }
        for filename in _getlist(self._data.get("inherit", {}).get("file"), ",", False):
            self._parents.append(_IniParent(self.path.parent / filename))

    @property
    def version(self):
        self._refresh()
        return (self._mtime, tuple(parent.version for parent in self._parents))

    def get(self, section, key):
        self._refresh()
        value = self._data.get(section, {}).get(key)
        if value is None:
            for parent in self._parents:
                value = parent.get(section, key)
                if value is not None:
                    break
        return value

    def options(self, section):
        self._refresh()
        options = list(self._data.get(section, ()))
        for parent in self._parents:
            options.extend(o for o in parent.options(section) if o not in options)
        return options

    def sections(self):
        self._refresh()
        sections = set(self._data)
        for parent in self._parents:
            sections |= parent.sections()
        return sections


# -- the configuration object


class Configuration:
    """Access to the site configuration.

    Changes made with `set` and `remove` are private to the current
    request (or thread) until `save` writes them to the database.
    """

    def __init__(self):
        self._local = Local()
        self._sections = {}
        self._dict_parent = None
        self._ini_parents = {}

    def __repr__(self):
        return f"<{type(self).__name__}>"

    def __contains__(self, name):
        """Return whether the configuration has a section of that name."""
        return name in self.sections()

    def __getitem__(self, name):
        """Return the configuration section with the specified name."""
        try:
            return self._sections[name]
        except KeyError:
            section = self._sections[name] = Section(self, name)
            return section

    def __delitem__(self, name):
        self.remove(name)

    # -- reading

    def get(self, section, key, default=""):
        """Return the value of the specified option as a string."""
        return self[section].get(key, default)

    def getbool(self, section, key, default=""):
        """Return the value of the specified option as a boolean.

        "yes", "true", "enabled", "on" and non-zero numbers are true.
        """
        return self[section].getbool(key, default)

    def getint(self, section, key, default=""):
        """Return the value of the specified option as an integer."""
        return self[section].getint(key, default)

    def getfloat(self, section, key, default=""):
        """Return the value of the specified option as a float."""
        return self[section].getfloat(key, default)

    def getlist(self, section, key, default="", sep=",", keep_empty=False):
        """Return a list of values specified as one separated option."""
        return self[section].getlist(key, default, sep, keep_empty)

    def getpath(self, section, key, default=""):
        """Return the value of the specified option as an absolute path.

        Relative paths are resolved against the ``conf`` directory of
        the environment directory.
        """
        return self[section].getpath(key, default)

    def defaults(self, enabled_only=False):
        """Return a dict of the default values, keyed by section.

        If `enabled_only` is true, only options declared by enabled
        components are included.
        """
        defaults = {}
        for (section, key), option in Option.get_registry(enabled_only).items():
            defaults.setdefault(section, {})[key] = option.dumps(option.default)
        return defaults

    def options(self, section, enabled_only=False):
        """Return `(name, value)` tuples for every option in the section,
        including options that only have a default value."""
        return self[section].options(enabled_only)

    def sections(self, enabled_only=False, defaults=True, empty=False):
        """Return a sorted list of section names.

        :param defaults: include sections that only hold default values
        :param empty: include registered sections without any option
        """
        sections = set()
        for section in set(self._stored) | set(self._pending()):
            if self._own_options(section):
                sections.add(section)
        for parent in self.parents:
            sections.update(parent.sections())
        if defaults:
            sections.update(self.defaults(enabled_only))
        if empty:
            sections.update(ConfigSection.get_registry(enabled_only))
        return sorted(sections)

    def has_option(self, section, option, defaults=True):
        """Return whether the option is set in the database or inherited,
        or (if `defaults` is true) declared in the option registry."""
        return self[section].contains(option, defaults)

    # -- writing

    def set(self, section, key, value):
        """Change a configuration value.

        The change is not persistent until `save` is called.
        """
        self[section].set(key, value)

    def remove(self, section, key=None):
        """Remove the specified option, or the whole section."""
        if key:
            self[section].remove(key)
        else:
            self._pending()[section] = dict.fromkeys(
                self._own_options(section), _REMOVED
            )

    def save(self):
        """Write pending changes to the database."""
        pending = self._pending()
        if not any(pending.values()):
            pending.clear()
            return
        self._local.saving = True
        try:
            self._save(pending)
        finally:
            self._local.saving = False
        pending.clear()

    def _save(self, pending):
        from .models import ConfigOption

        with transaction.atomic():
            for section, options in pending.items():
                for key, value in options.items():
                    rows = ConfigOption.objects.filter(section=section, name=key)
                    if value is not _REMOVED:
                        value = self._normalize(section, key, value)
                        inherited = self._parent_value(section, key)
                        if inherited is not None and value == self._normalize(
                            section, key, inherited
                        ):
                            # same as the inherited value: don't shadow it
                            value = _REMOVED
                    if value is _REMOVED:
                        rows.delete()
                    elif not rows.update(value=value):
                        ConfigOption.objects.create(
                            section=section, name=key, value=value
                        )
            del self._stored

    def invalidate(self):
        """Reload the stored values; called when a `ConfigOption` row is
        changed by other means than `save`."""
        if not getattr(self._local, "saving", False):
            del self._stored

    def discard(self):
        """Drop changes that have not been saved."""
        self._pending().clear()

    def set_defaults(self, enabled_only=False, component=None):
        """Store all default values explicitly, so that they are saved.

        Values already set are not overwritten. If `component` is given
        (a component name or a ``package.*`` pattern), only the options
        declared by the matching components are stored.
        """

        def set_option_default(option):
            if not self.has_option(option.section, option.name, defaults=False):
                self.set(option.section, option.name, option.dumps(option.default))

        if component:
            prefix = component.removesuffix(".*").lower().split(".")
            for cls in registry.components:
                clsname = f"{cls.__module__}.{cls.__name__}".lower().split(".")
                if clsname[: len(prefix)] == prefix:
                    for attr in vars(cls).values():
                        if isinstance(attr, Option):
                            set_option_default(attr)
        else:
            for option in Option.get_registry(enabled_only).values():
                set_option_default(option)

    # -- layers

    @cached
    def _stored(self):
        """The values stored in the database, as ``{section: {name: value}}``."""
        from .models import ConfigOption

        data = {}
        try:
            rows = list(ConfigOption.objects.values_list("section", "name", "value"))
        except DatabaseError:
            if connection.in_atomic_block:
                raise
            return data  # the table doesn't exist before the first `migrate`
        for section, name, value in rows:
            data.setdefault(section, {})[name] = value
        return data

    @property
    def parents(self):
        """The inherited layers, most specific first."""
        parents = []
        data = getattr(settings, "TRACJO_CONFIG", None)
        if data:
            if self._dict_parent is None or self._dict_parent.source is not data:
                self._dict_parent = _DictParent(data)
            parents.append(self._dict_parent)
        for path in getattr(settings, "TRACJO_CONFIG_FILES", None) or ():
            path = str(path)
            if path not in self._ini_parents:
                self._ini_parents[path] = _IniParent(path)
            parents.append(self._ini_parents[path])
        return parents

    def token(self):
        """Return a value that changes whenever the saved or inherited
        configuration changes: ``(object, comparable)``, where the first
        item is compared by identity and the second by equality."""
        versions = tuple((id(parent), parent.version) for parent in self.parents)
        return self._stored, versions

    def _pending(self):
        try:
            return self._local.pending
        except AttributeError:
            pending = self._local.pending = {}
            return pending

    def _own_value(self, section, key):
        """Return the pending or stored value of an option, or `_MISSING`."""
        pending = self._pending().get(section)
        if pending is not None and key in pending:
            value = pending[key]
            return _MISSING if value is _REMOVED else value
        return self._stored.get(section, {}).get(key, _MISSING)

    def _own_options(self, section):
        """Return the names of the options set in the database for
        `section`, taking pending changes into account."""
        options = list(self._stored.get(section, ()))
        for key, value in self._pending().get(section, {}).items():
            if value is _REMOVED:
                if key in options:
                    options.remove(key)
            elif key not in options:
                options.append(key)
        return options

    def _parent_value(self, section, key):
        for parent in self.parents:
            value = parent.get(section, key)
            if value is not None:
                return value
        return None

    @staticmethod
    def _normalize(section, key, value):
        option = Option.registry.get((section, key))
        return option.normalize(value) if option else value


class Section:
    """Proxy for one configuration section.

    Obtained with ``config[name]``; not meant to be instantiated directly.
    """

    __slots__ = ("config", "name")

    def __init__(self, config, name):
        self.config = config
        self.name = name

    def __repr__(self):
        return f"<{type(self).__name__} [{self.name}]>"

    def contains(self, key, defaults=True):
        lkey = key.lower()
        if self.config._own_value(self.name, lkey) is not _MISSING:
            return True
        if self.config._parent_value(self.name, lkey) is not None:
            return True
        return defaults and (self.name, key) in Option.registry

    __contains__ = contains

    def iterate(self, enabled_only=False, defaults=True):
        """Iterate over the names of the options in this section."""
        options = set()
        for option in self.config._own_options(self.name):
            options.add(option)
            yield option
        for parent in self.config.parents:
            for option in parent.options(self.name):
                if option not in options:
                    options.add(option)
                    yield option
        if defaults:
            for section, option in Option.get_registry(enabled_only):
                if section == self.name and option.lower() not in options:
                    yield option

    __iter__ = iterate

    def get(self, key, default=""):
        """Return the value of the specified option as a string.

        The default declared for a registered option takes precedence
        over the `default` argument.
        """
        lkey = key.lower()
        value = self.config._own_value(self.name, lkey)
        if value is not _MISSING:
            return value
        value = self.config._parent_value(self.name, lkey)
        if value is not None:
            return value
        if default is not _use_default:
            option = Option.registry.get((self.name, key))
            if option:
                return option.dumps(option.default)
        return default

    def getbool(self, key, default=""):
        """Return the value of the specified option as a boolean."""
        return as_bool(self.get(key, default))

    def getint(self, key, default=""):
        """Return the value of the specified option as an integer.

        :raises ConfigurationError: if the value is not an integer
        """
        value = self.get(key, default)
        try:
            return _getint(value)
        except ValueError:
            raise ConfigurationError(
                gettext("[%(section)s] %(entry)s: expected integer, got %(value)s")
                % {"section": self.name, "entry": key, "value": repr(value)}
            ) from None

    def getfloat(self, key, default=""):
        """Return the value of the specified option as a float.

        :raises ConfigurationError: if the value is not a number
        """
        value = self.get(key, default)
        try:
            return _getfloat(value)
        except ValueError:
            raise ConfigurationError(
                gettext("[%(section)s] %(entry)s: expected float, got %(value)s")
                % {"section": self.name, "entry": key, "value": repr(value)}
            ) from None

    def getlist(self, key, default="", sep=",", keep_empty=True):
        """Return a list of values specified as one separated option.

        `sep` may be a list or tuple of alternative separators.
        """
        return _getlist(self.get(key, default), sep, keep_empty)

    def getpath(self, key, default=""):
        """Return the value of the specified option as an absolute path."""
        path = self.get(key, default)
        if not path:
            return default
        if not os.path.isabs(path):
            path = os.path.join(settings.TRACJO_ENV_DIR, "conf", path)
        return os.path.normcase(os.path.realpath(path))

    def options(self, enabled_only=False, defaults=True):
        """Return `(name, value)` tuples for every option in the section."""
        for key in self.iterate(enabled_only, defaults):
            yield key, self.get(key)

    def set(self, key, value):
        """Change a configuration value; not persistent until
        `Configuration.save` is called."""
        value = to_unicode(value if value is not None else "")
        self.config._pending().setdefault(self.name, {})[key.lower()] = value

    def remove(self, key):
        """Delete an option from this section; not persistent until
        `Configuration.save` is called."""
        self.config._pending().setdefault(self.name, {})[key.lower()] = _REMOVED


#: The site configuration.
config = Configuration()


# -- option descriptors


def _get_registry(cls, enabled_only=False):
    """Return the descriptor registry of `cls`.

    If `enabled_only` is true, descriptors declared on disabled
    components are left out.
    """
    if not enabled_only:
        return cls.registry

    owners = {}
    for component in registry.components:
        for attr in vars(component).values():
            if isinstance(attr, cls):
                owners[attr] = component

    return {
        key: descriptor
        for key, descriptor in cls.registry.items()
        if descriptor not in owners or registry.is_enabled(owners[descriptor])
    }


class ConfigSection:
    """Descriptor documenting a configuration section and giving access
    to it."""

    registry = {}

    @staticmethod
    def get_registry(enabled_only=False):
        """Return the section registry, mapping names to `ConfigSection`."""
        return _get_registry(ConfigSection, enabled_only)

    def __init__(self, name, doc, doc_args=None):
        self.name = name
        self.registry[self.name] = self
        self.__doc__ = cleandoc(doc)
        self.doc_args = doc_args

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return config[self.name]

    def __repr__(self):
        return f"<{type(self).__name__} [{self.name}]>"

    @property
    def doc(self):
        """The localized documentation of the section."""
        return _getdoc(self)


class Option:
    """Descriptor for a configuration option holding a string.

    Read on an instance, it evaluates to the current value. The
    descriptor itself, available on the class, offers `get()` for use
    outside of an instance.
    """

    registry = {}

    def accessor(self, section, name, default):
        return section.get(name, default)

    @staticmethod
    def get_registry(enabled_only=False):
        """Return the option registry, mapping `(section, name)` to
        `Option`."""
        return _get_registry(Option, enabled_only)

    def __init__(self, section, name, default=None, doc="", doc_args=None):
        """Declare the option.

        :param section: the configuration section the option belongs to
        :param name: the name of the option
        :param default: the default value
        :param doc: documentation, in wiki markup
        """
        self.section = section
        self.name = name
        self.default = self.normalize(default)
        self.registry[(self.section, self.name)] = self
        self.__doc__ = cleandoc(doc)
        self.doc_args = doc_args

    def get(self):
        """Return the current value of the option."""
        return self.accessor(config[self.section], self.name, self.default)

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return self.get()

    def __set__(self, instance, value):
        raise AttributeError(gettext("Setting attribute is not allowed."))

    def __repr__(self):
        return f"<{type(self).__name__} [{self.section}] {self.name!r}>"

    @property
    def doc(self):
        """The localized documentation of the option."""
        return _getdoc(self)

    def dumps(self, value):
        """Return the value as the string stored in the configuration."""
        if value is None:
            return ""
        if value is True:
            return "enabled"
        if value is False:
            return "disabled"
        if isinstance(value, str):
            return value
        return to_unicode(value)

    def normalize(self, value):
        """Normalize a value before it is stored."""
        return self.dumps(value)


class BoolOption(Option):
    """Descriptor for boolean configuration options."""

    def accessor(self, section, name, default):
        return section.getbool(name, default)

    def normalize(self, value):
        if value not in (True, False):
            value = as_bool(value)
        return self.dumps(value)


class IntOption(Option):
    """Descriptor for integer configuration options."""

    def accessor(self, section, name, default):
        return section.getint(name, default)

    def normalize(self, value):
        with suppress(ValueError):
            value = _getint(value)
        return self.dumps(value)


class FloatOption(Option):
    """Descriptor for float configuration options."""

    def accessor(self, section, name, default):
        return section.getfloat(name, default)

    def normalize(self, value):
        with suppress(ValueError):
            value = _getfloat(value)
        return self.dumps(value)


class ListOption(Option):
    """Descriptor for configuration options that contain several values
    separated by a specific character."""

    def __init__(
        self,
        section,
        name,
        default=None,
        sep=",",
        keep_empty=False,
        doc="",
        doc_args=None,
    ):
        self.sep = sep
        self.keep_empty = keep_empty
        super().__init__(section, name, default, doc, doc_args)

    def accessor(self, section, name, default):
        return section.getlist(name, default, self.sep, self.keep_empty)

    def dumps(self, value):
        if isinstance(value, (list, tuple)):
            sep = self.sep
            if isinstance(sep, (list, tuple)):
                sep = sep[0]
            return sep.join(Option.dumps(self, v) or "" for v in value)
        return Option.dumps(self, value)

    def normalize(self, value):
        return self.dumps(_getlist(value, self.sep, self.keep_empty))


class ChoiceOption(Option):
    """Descriptor for configuration options providing a choice among a
    list of items. The default value is the first choice."""

    def __init__(
        self, section, name, choices, doc="", doc_args=None, case_sensitive=True
    ):
        super().__init__(section, name, to_unicode(choices[0]), doc, doc_args)
        self.choices = list(dict.fromkeys(to_unicode(c).strip() for c in choices))
        self.case_sensitive = case_sensitive

    def accessor(self, section, name, default):
        value = section.get(name, default)
        choices = self.choices[:]
        if not self.case_sensitive:
            choices = [c.lower() for c in choices]
            value = value.lower()
        try:
            idx = choices.index(value)
        except ValueError:
            raise ConfigurationError(
                gettext(
                    "[%(section)s] %(entry)s: expected one of "
                    "(%(choices)s), got %(value)s"
                )
                % {
                    "section": section.name,
                    "entry": name,
                    "value": repr(value),
                    "choices": ", ".join(f'"{c}"' for c in sorted(self.choices)),
                }
            ) from None
        return self.choices[idx]


class PathOption(Option):
    """Descriptor for file system path configuration options.

    Relative paths are resolved against the ``conf`` directory of the
    environment directory.
    """

    def accessor(self, section, name, default):
        return section.getpath(name, default)


def _missing_extension_error(interface, names, option):
    return ConfigurationError(
        format_html(
            gettext(
                "Cannot find an implementation of the {interface} interface "
                "named {implementation}. Please check that the Component is "
                "enabled or update the option {option}."
            ),
            interface=format_html("<code>{}</code>", interface.__name__),
            implementation=format_html_join(
                ", ", "<code>{}</code>", ((name,) for name in names)
            ),
            option=format_html("<code>[{}] {}</code>", option.section, option.name),
        )
    )


class ExtensionOption(Option):
    """Name of a component implementing `interface`.

    Evaluates to the component instance. Raises a `ConfigurationError` if
    no enabled component implementing the interface has that name.
    """

    def __init__(self, section, name, interface, default=None, doc="", doc_args=None):
        super().__init__(section, name, default, doc, doc_args)
        self.xtnpt = ExtensionPoint(interface)

    def get(self):
        value = super().get()
        for impl in self.xtnpt.extensions():
            if type(impl).__name__ == value:
                return impl
        raise _missing_extension_error(self.xtnpt.interface, [value], self)


class OrderedExtensionsOption(ListOption):
    """A comma separated, ordered list of components implementing
    `interface`. Can be empty.

    Evaluates to the list of component instances. If `include_missing`
    is true (the default), all components implementing the interface are
    returned, those named by the option first.
    """

    def __init__(
        self,
        section,
        name,
        interface,
        default=None,
        include_missing=True,
        doc="",
        doc_args=None,
    ):
        super().__init__(section, name, default, doc=doc, doc_args=doc_args)
        self.xtnpt = ExtensionPoint(interface)
        self.include_missing = include_missing

    def get(self):
        order = super().get()
        components = []
        implementing_classes = []
        for impl in self.xtnpt.extensions():
            name = type(impl).__name__
            implementing_classes.append(name)
            if self.include_missing or name in order:
                components.append(impl)
        not_found = sorted(set(order) - set(implementing_classes))
        if not_found:
            raise _missing_extension_error(self.xtnpt.interface, not_found, self)

        def key(impl):
            name = type(impl).__name__
            if name in order:
                return 0, order.index(name)
            return 1, components.index(impl)

        return sorted(components, key=key)


def get_configinfo():
    """Return a list of dicts with the `name` and `options` of each
    configuration section. `options` is a list of dicts with the `name`,
    `value` and `modified` state of each option, `modified` being true if
    the value differs from its default."""
    all_options = {}
    for (section, name), option in Option.get_registry(enabled_only=True).items():
        all_options.setdefault(section, {})[name] = option
    sections = []
    for section in config.sections(enabled_only=True):
        options = []
        for name, value in config.options(section, enabled_only=True):
            registered = all_options.get(section, {}).get(name)
            if registered:
                default = registered.default
                normalized = registered.normalize(value)
            else:
                default = ""
                normalized = str(value)
            options.append(
                {"name": name, "value": value, "modified": normalized != default}
            )
        options.sort(key=lambda o: o["name"])
        sections.append({"name": section, "options": options})
    sections.sort(key=lambda s: s["name"])
    return sections
