"""Base class of the wiki macros (ported from ``trac.wiki.macros``).

The macros Trac ships (``[[TitleIndex]]``, ``[[Image]]``, ``[[MacroList]]``,
...) come with the wiki application proper.
"""

import inspect

from tracjo.core.components import Component

from .api import IWikiMacroProvider
from .formatter import MacroError, ProcessorError  # noqa: F401 - for plugins

__all__ = ["WikiMacroBase"]


class WikiMacroBase(Component, IWikiMacroProvider):
    """Abstract base class for wiki macros and processors.

    On usage error, the `MacroError` or `ProcessorError` exception should be
    raised, to ensure proper display of the error message in the rendered
    wiki content.

    The `_description` attribute contains the macro help.

    Set the `hide_from_macro_index` attribute to `True` to prevent
    displaying help in the macro index (`[[MacroList]]`). If the
    default value of `False` and the `_description` is empty,
    "No documentation found" will be displayed.
    """

    abstract = True

    #: A gettext domain to translate the macro description
    _domain = None

    #: A macro description
    _description = None

    #: Hide from macro index
    hide_from_macro_index = False

    def get_macros(self):
        """Yield the name of the macro based on the class name."""
        name = type(self).__name__
        if name.endswith("Macro"):
            name = name[:-5]
        yield name

    def get_macro_description(self, name):
        """Return the subclass's gettext domain and macro description"""
        if self.hide_from_macro_index:
            return None
        domain, description = self._domain, self._description
        if description:
            return (domain, description) if domain else description
        # For pre-0.12 compatibility
        # don't use inspect.getdoc() to avoid retrieving from the inheritance
        # hierarchy
        return inspect.cleandoc(self.__doc__) if self.__doc__ else ""

    def parse_macro(self, parser, name, content):
        raise NotImplementedError

    def expand_macro(self, formatter, name, content, args=None):
        raise NotImplementedError(
            f"pre-0.11 Wiki macro {name} by provider {type(self)} no longer supported"
        )
