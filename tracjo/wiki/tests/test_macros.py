"""The base class of the wiki macros."""

import pytest

from tracjo.core.components import registry
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest
from tracjo.wiki.api import WikiSystem
from tracjo.wiki.formatter import MacroError, format_to_html
from tracjo.wiki.macros import WikiMacroBase

pytestmark = pytest.mark.django_db


@pytest.fixture
def context():
    return web_context(MockRequest(), "wiki", "WikiStart")


def test_base_class_is_not_a_macro():
    assert WikiMacroBase not in registry.components
    assert "WikiBase" not in [
        name
        for provider in WikiSystem().macro_providers
        for name in provider.get_macros()
    ]


def test_macro_name():
    class GreetingMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            return "Hello"

    class Salutation(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            return "Good day"

    assert list(GreetingMacro().get_macros()) == ["Greeting"]
    assert list(Salutation().get_macros()) == ["Salutation"]


def test_macro_description():
    class DocumentedMacro(WikiMacroBase):
        """Insert something.

        Takes no arguments.
        """

    class UndocumentedMacro(WikiMacroBase):
        pass

    class DescribedMacro(WikiMacroBase):
        """Not the description."""

        _description = "Insert something else."

    class TranslatedMacro(WikiMacroBase):
        _domain = "messages"
        _description = "Insert something."

    class HiddenMacro(WikiMacroBase):
        """Insert something secret."""

        hide_from_macro_index = True

    assert DocumentedMacro().get_macro_description("Documented") == (
        "Insert something.\n\nTakes no arguments."
    )
    assert UndocumentedMacro().get_macro_description("Undocumented") == ""
    assert DescribedMacro().get_macro_description("Described") == (
        "Insert something else."
    )
    assert TranslatedMacro().get_macro_description("Translated") == (
        "messages",
        "Insert something.",
    )
    assert HiddenMacro().get_macro_description("Hidden") is None


def test_macro_is_expanded(context):
    class GreetingMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content):
            if not content:
                raise MacroError("Nobody to greet")
            return f"Hello {content}!"

    registry.enable_component(GreetingMacro)
    assert format_to_html(context, "[[Greeting(World)]]") == (
        "<p>\nHello World!\n</p>\n"
    )
    assert format_to_html(context, "[[Greeting]]") == (
        '<p>\n<div class="system-message"><strong>Macro Greeting(None) failed'
        "</strong><pre>Nobody to greet</pre></div>\n</p>\n"
    )


def test_macro_without_expansion(context):
    class LazyMacro(WikiMacroBase):
        pass

    registry.enable_component(LazyMacro)
    html = format_to_html(context, "[[Lazy(x)]]")
    assert "<strong>Error: Macro Lazy(x) failed</strong>" in html
    assert "pre-0.11 Wiki macro Lazy by provider" in html
    with pytest.raises(NotImplementedError):
        LazyMacro().parse_macro(None, "Lazy", "x")
