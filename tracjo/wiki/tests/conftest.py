import pytest

from tracjo.core.components import Component, registry
from tracjo.core.exceptions import TracError
from tracjo.perm.api import IPermissionRequestor, PermissionSystem
from tracjo.utils.html import html
from tracjo.utils.translation import tag_
from tracjo.wiki.api import IWikiMacroProvider, IWikiSyntaxProvider
from tracjo.wiki.formatter import MacroError, ProcessorError
from tracjo.wiki.macros import WikiMacroBase


@pytest.fixture
def wiki_permissions():
    """Define the permissions that the links to wiki pages check, which
    come with the wiki pages themselves (``WikiModule``), and let anonymous
    users view the wiki."""

    class WikiPermissions(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return ["WIKI_CREATE", "WIKI_VIEW"]

    registry.enable_component(WikiPermissions)
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    return PermissionSystem()


@pytest.fixture
def wiki_test_components(monkeypatch):
    """The macros and the link resolver that the wiki syntax tests use
    (the components defined by ``trac/wiki/tests/formatter.py``)."""
    from tracjo.mimeview.api import PlainTextRenderer

    # We need to supply our own macro because the real macros
    # can not be loaded using our 'fake' environment.

    # Make sure that the plain text renderer is the one used for
    # "text/plain", whatever other renderers are there.
    old_ratio = PlainTextRenderer.get_quality_ratio

    def override_pygments(self, mimetype):
        return 10 if mimetype == "text/plain" else old_ratio(self, mimetype)

    monkeypatch.setattr(PlainTextRenderer, "get_quality_ratio", override_pygments)

    class HelloWorldMacro(WikiMacroBase):
        """A dummy macro used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return "Hello World, args = " + content

    class NoDescriptionMacro(WikiMacroBase):
        # Macro with no description string

        def expand_macro(self, formatter, name, content):
            return ""

    class NoDescriptionHiddenMacro(WikiMacroBase):
        # Macro with no description string
        # Hidden from the macro index (MacroList)

        hide_from_macro_index = True

        def expand_macro(self, formatter, name, content):
            return ""

    class IWikiMacroProviderMacros(Component, IWikiMacroProvider):
        # Macro for testing MacroList output

        def get_macros(self):
            yield "ProviderMacro1"
            yield "ProviderMacro2"

        def get_macro_description(self, name):
            if name == "ProviderMacro1":
                return "ProviderMacro1 description"
            if name == "ProviderMacro2":
                return None  # Will be hidden from macro index

        def expand_macro(self, formatter, name, content, args=None):
            return f"The macro is named {name}"

    class DivHelloWorldMacro(WikiMacroBase):
        """A dummy macro returning a div block, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return f"<div>Hello World, args = {content}</div>"

    class TableHelloWorldMacro(WikiMacroBase):
        """A dummy macro returning a table block, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return f"""
        <table><tr><th>Hello World</th><td>{content}</td></tr></table>
        """

    class DivCodeMacro(WikiMacroBase):
        """A dummy macro returning a div block, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return f'<div class="code">Hello World, args = {content}</div>'

    class DivCodeElementMacro(WikiMacroBase):
        """A dummy macro returning an Element, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return html.div("Hello World, args = ", content, class_="code")

    class DivCodeStreamMacro(WikiMacroBase):
        """A dummy macro returning a template, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            from django.template import Context, Template

            template = """
            <div>Hello World, args = {{ args }}</div>
            """
            tmpl = Template(template.strip())
            return tmpl.render(Context({"args": content}))

    class NoneMacro(WikiMacroBase):
        """A dummy macro returning `None`, used by the unit test."""

        def expand_macro(self, formatter, name, content):
            return None

    class WikiProcessorSampleMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content, args):
            if args is None:
                return "Called as a macro: " + content
            else:
                return (
                    "Called as a processor with params: <dl>{}</dl>".format(
                        "".join(f"<dt>{k}</dt><dd>{args[k]}</dd>" for k in sorted(args))
                    )
                    + content
                )

    class ValueErrorWithUtf8Macro(WikiMacroBase):
        def expand_macro(self, formatter, name, content, args):
            raise ValueError(content.encode("utf-8"))

    class TracErrorWithUnicodeMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content, args):
            raise TracError(str(content))

    class MacroErrorWithFragmentMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content, args=None):
            raise MacroError(
                tag_("The content: %(content)s", content=html.code(content))
            )

    class ProcessorErrorWithFragmentMacro(WikiMacroBase):
        def expand_macro(self, formatter, name, content, args=None):
            raise ProcessorError(
                tag_("The content: %(content)s", content=html.code(content))
            )

    class SampleResolver(Component, IWikiSyntaxProvider):
        """A dummy macro returning a div block, used by the unit test."""

        def get_wiki_syntax(self):
            return []

        def get_link_resolvers(self):
            yield ("link", self._format_link)

        def _format_link(self, formatter, ns, target, label):
            kind, module = "text", "stuff"
            try:
                kind = "odd" if int(target) % 2 else "even"
                module = "thing"
            except ValueError:
                pass
            return html.a(
                label, class_=f"{kind} resolver", href=formatter.href(module, target)
            )

    components = [
        HelloWorldMacro,
        NoDescriptionMacro,
        NoDescriptionHiddenMacro,
        IWikiMacroProviderMacros,
        DivHelloWorldMacro,
        TableHelloWorldMacro,
        DivCodeMacro,
        DivCodeElementMacro,
        DivCodeStreamMacro,
        NoneMacro,
        WikiProcessorSampleMacro,
        ValueErrorWithUtf8Macro,
        TracErrorWithUnicodeMacro,
        MacroErrorWithFragmentMacro,
        ProcessorErrorWithFragmentMacro,
        SampleResolver,
    ]
    for component in components:
        registry.enable_component(component)
    return components
