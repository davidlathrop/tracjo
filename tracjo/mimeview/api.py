"""
File metadata management (ported from ``trac.mimeview.api``)
------------------------------------------------------------

The `tracjo.mimeview` package centralizes the intelligence related to
file metadata, principally concerning the `type` (MIME type) of the
content and, if relevant, concerning the text encoding (charset) used
by the content.

There are primarily two approaches for getting the MIME type of a
given file, either taking advantage of existing conventions for the
file name, or examining the file content and applying various
heuristics.

The module also knows how to convert the file content from one type to
another type.

In some cases, only the `url` pointing to the file's content is
actually needed, that's why we avoid to read the file's content when
it's not needed.

The actual `content` to be converted might be a `str` object, but
it can also be the raw byte string (`bytes`) object, or simply an object
that can be `read()`.

`Mimeview` is the entry point::

    mimeview = Mimeview()
    mimetype = mimeview.get_mimetype(filename, content)
    markup = mimeview.render(context, mimetype, content, filename, url)

Renderers, annotators and converters plug into it by implementing
`IHTMLPreviewRenderer`, `IHTMLPreviewAnnotator` and `IContentConverter`.
"""

import io
import mimetypes
import re
from abc import abstractmethod
from collections import namedtuple
from contextlib import suppress

from django.http import HttpResponse, StreamingHttpResponse
from django.utils.safestring import SafeData

from tracjo.core.components import Component, ExtensionPoint, Interface
from tracjo.core.config import IntOption, ListOption, Option
from tracjo.core.exceptions import TracError
from tracjo.utils import Ranges, content_disposition
from tracjo.utils.html import Fragment, Markup, escape, tag
from tracjo.utils.text import exception_to_unicode, to_unicode
from tracjo.utils.translation import _, tag_
from tracjo.web.context import RenderingContext

__all__ = [
    "KNOWN_MIME_TYPES",
    "MIME_MAP",
    "Content",
    "IContentConverter",
    "IHTMLPreviewAnnotator",
    "IHTMLPreviewRenderer",
    "ImageRenderer",
    "LineNumberAnnotator",
    "Mimeview",
    "PlainTextRenderer",
    "RenderingContext",
    "WikiTextRenderer",
    "content_to_unicode",
    "ct_mimetype",
    "detect_unicode",
    "get_mimetype",
    "is_binary",
]


# Some common MIME types and their associated keywords and/or file extensions

KNOWN_MIME_TYPES = {
    "application/javascript": "js",
    "application/msword": "doc dot",
    "application/pdf": "pdf",
    "application/postscript": "ps",
    "application/rtf": "rtf",
    "application/x-dos-batch": "bat batch cmd dos",
    "application/x-sh": "sh",
    "application/x-csh": "csh",
    "application/x-genshi": "genshi",
    "application/x-troff": "nroff roff troff",
    "application/x-yaml": "yml yaml",
    "application/rss+xml": "rss",
    "application/xsl+xml": "xsl",
    "application/xslt+xml": "xslt",
    "image/x-icon": "ico",
    "image/svg+xml": "svg",
    "model/vrml": "vrml wrl",
    "text/css": "css",
    "text/html": "html htm",
    "text/html+jinja": "jinja",
    "text/plain": "txt TXT text README INSTALL AUTHORS COPYING ChangeLog RELEASE",
    "text/xml": "xml",
    # see also TEXT_X_TYPES below
    "text/x-apacheconf": "apache",
    "text/x-csrc": "c xs",
    "text/x-chdr": "h",
    "text/x-c++src": "cc CC cpp C c++ C++",
    "text/x-c++hdr": "hh HH hpp H",
    "text/x-csharp": "cs c# C#",
    "text/x-diff": "patch",
    "text/x-eiffel": "e",
    "text/x-elisp": "el",
    "text/x-fortran": "f",
    "text/x-haskell": "hs",
    "text/x-ini": "ini cfg",
    "text/x-nginx-conf": "nginx",
    "text/x-objc": "m mm",
    "text/x-ocaml": "ml mli",
    "text/x-makefile": "make mk Makefile GNUMakefile",
    "text/x-pascal": "pas",
    "text/x-perl": "pl pm PL",
    "text/x-php": "php3 php4",
    "text/x-python": "py",
    "text/x-python-doctest": "pycon",
    "text/x-pyrex": "pyx",
    "text/x-ruby": "rb",
    "text/x-scheme": "scm",
    "text/x-textile": "txtl",
    "text/x-vba": "vb vba bas",
    "text/x-verilog": "v",
    "text/x-vhdl": "vhd",
}
for _mimetype, _keywords in KNOWN_MIME_TYPES.items():
    _keywords = _keywords.split()
    if _mimetype.startswith("text/x-"):
        _keywords.append(_mimetype[len("text/x-") :])
    KNOWN_MIME_TYPES[_mimetype] = _keywords

# extend the above with simple (text/x-<something>: <something>) mappings

TEXT_X_TYPES = """
    ada asm asp awk idl inf java ksh lua m4 mail psp rfc rst sql tcl tex zsh
"""
for _keyword in TEXT_X_TYPES.split():
    KNOWN_MIME_TYPES.setdefault(f"text/x-{_keyword}", []).append(_keyword)


# Default mapping from keywords/extensions to known MIME types:

MIME_MAP = {}
for _mimetype, _keywords in KNOWN_MIME_TYPES.items():
    MIME_MAP[_mimetype] = _mimetype
    MIME_MAP.update((_keyword, _mimetype) for _keyword in _keywords)

# Simple builtin autodetection from the content using a regexp
MODE_RE = re.compile(
    rb"""
      \#!.+?env\s+(\w+)                     # 1. look for shebang with env
    | \#!(?:[/\w.-_]+/)?(\w+)               # 2. look for regular shebang
    | -\*-\s*(?:mode:\s*)?([\w+-]+)\s*-\*-  # 3. look for Emacs' -*- mode -*-
    | vim:.*?(?:syntax|filetype|ft)=(\w+)   # 4. look for VIM's syntax=<n>
    """,
    re.VERBOSE,
)


def get_mimetype(filename, content=None, mime_map=MIME_MAP, mime_map_patterns=None):
    """Guess the most probable MIME type of a file with the given name.

    `filename` is either a filename (the lookup will then use the suffix)
    or some arbitrary keyword.

    `content` is either a `bytes` or a `str` string.

    `mime_map_patterns` maps MIME types to compiled regular expressions
    matching file names.
    """
    # 0) mimetype from filename pattern (most specific)
    for mimetype, regexp in (mime_map_patterns or {}).items():
        if regexp.match(filename):
            return mimetype
    suffix = filename.split(".")[-1]
    if suffix in mime_map:
        # 1) mimetype from the suffix, using the `mime_map`
        return mime_map[suffix]
    else:
        mimetype = None
        with suppress(Exception):
            # 2) mimetype from the suffix, using the `mimetypes` module
            mimetype = mimetypes.guess_type(filename)[0]
        if not mimetype and content:
            chunk = (content[:1000], content[-1000:])
            if isinstance(content, str):
                chunk = (v.encode("utf-8") for v in chunk)
            chunk = b"\n\n".join(chunk)
            match = MODE_RE.search(chunk)
            if match:
                mode = str(
                    match.group(1)
                    or match.group(2)
                    or match.group(4)
                    or match.group(3).lower(),
                    "iso-8859-1",
                )
                if mode in mime_map:
                    # 3) mimetype from the content, using the `MODE_RE`
                    return mime_map[mode]
            else:
                if is_binary(content):
                    # 4) mimetype from the content, using`is_binary`
                    return "application/octet-stream"
        return mimetype


def ct_mimetype(content_type):
    """Return the mimetype part of a content type."""
    return (content_type or "").split(";")[0].strip()


def is_binary(data):
    """Detect binary content by checking the first thousand bytes for zeroes.

    Operate on either `bytes` or `str` strings.
    """
    if isinstance(data, bytes):
        if detect_unicode(data):
            return False
        return data.find(0, 0, 1000) != -1
    if isinstance(data, str):
        return data.find("\0", 0, 1000) != -1
    return False


def detect_unicode(data):
    """Detect different unicode charsets by looking for BOMs (Byte Order Mark).

    Operate obviously only on `bytes` objects.
    """
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le"
    elif data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    elif data.startswith(b"\xef\xbb\xbf"):
        return "utf-8"
    else:
        return None


def content_to_unicode(content, mimetype):
    """Retrieve an `str` object from a `content` to be previewed.

    `content` is a `str`, a `bytes` object decoded according to the
    `mimetype` (see `Mimeview.get_charset`), or an object with a `read`
    method, of which at most ``[mimeviewer] max_preview_size`` bytes are
    read.

    In case the raw content had an unicode BOM, we remove it.
    """
    mimeview = Mimeview()
    if hasattr(content, "read"):
        content = content.read(mimeview.max_preview_size)
    u = mimeview.to_unicode(content, mimetype)
    if u and u[0] == "﻿":
        u = u[1:]
    return u


class IHTMLPreviewRenderer(Interface):
    """Extension point interface for components that add HTML renderers of
    specific content types to the `Mimeview` component.

    .. note::

      This interface will be merged with IContentConverter, as
      conversion to text/html will simply be a particular content
      conversion.

      Note however that the IHTMLPreviewRenderer will still be
      supported for a while through an adapter, whereas the
      IContentConverter interface itself will be changed.

      So if all you want to do is convert to HTML and don't feel like
      following the API changes, you should rather implement this
      interface for the time being.
    """

    #: implementing classes should set this property to True if they
    #: support text content where Trac should expand tabs into spaces
    expand_tabs = False

    #: indicate whether the output of this renderer is source code that can
    #: be decorated with annotations
    returns_source = False

    def get_extra_mimetypes(self):
        """Augment the Mimeview system with new mimetypes associations.

        This is an optional method. Not implementing the method or
        returning nothing is fine, the component will still be asked
        via `get_quality_ratio` if it supports a known mimetype.  But
        implementing it can be useful when the component knows about
        additional mimetypes which may augment the list of already
        mimetype to keywords associations.

        Generate ``(mimetype, keywords)`` pairs for each additional
        mimetype, with ``keywords`` being a list of keywords or
        extensions that can be used as aliases for the mimetype
        (typically file suffixes or Wiki processor keys).
        """
        return ()

    @abstractmethod
    def get_quality_ratio(self, mimetype):
        """Return the level of support this renderer provides for the `content`
        of the specified MIME type. The return value must be a number between
        0 and 9, where 0 means no support and 9 means "perfect" support.
        """

    @abstractmethod
    def render(self, context, mimetype, content, filename=None, url=None):
        """Render an XHTML preview of the raw ``content`` in a
        `RenderingContext`.

        The `content` might be:
         * a `bytes` object
         * an `str` string
         * any object with a `read` method, returning one of the above

        It is assumed that the content will correspond to the given `mimetype`.

        Besides the `content` value, the same content may eventually
        be available through the `filename` or `url` parameters.
        This is useful for renderers that embed objects, using <object> or
        <img> instead of including the content inline.

        Can return the generated XHTML text as a single string or as an
        iterable that yields strings. In the latter case, the list will
        be considered to correspond to lines of text in the original content.

        """


class IHTMLPreviewAnnotator(Interface):
    """Extension point interface for components that can annotate an XHTML
    representation of file contents with additional information."""

    @abstractmethod
    def get_annotation_type(self):
        """Return a (type, label, description) tuple
        that defines the type of annotation and provides human readable names.
        The `type` element should be unique to the annotator.
        The `label` element is used as column heading for the table,
        while `description` is used as a display name to let the user
        toggle the appearance of the annotation type.
        """

    @abstractmethod
    def get_annotation_data(self, context):
        """Return some metadata to be used by the `annotate_row` method below.

        This will be called only once, before lines are processed.
        If this raises an error, that annotator won't be used.
        """

    @abstractmethod
    def annotate_row(self, context, row, number, line, data):
        """Return the XHTML markup for the table cell that contains the
        annotation data.

        `context` is the context corresponding to the content being annotated,
        `row` is the tr Element being built, `number` is the line number being
        processed and `line` is the line's actual content.
        `data` is whatever additional data the `get_annotation_data` method
        decided to provide.
        """


class IContentConverter(Interface):
    """An extension point interface for generic MIME based content
    conversion.

    .. note:: This api will likely change in the future (see :teo:`#3332`)

    """

    @abstractmethod
    def get_supported_conversions(self):
        """Return an iterable of tuples in the form (key, name, extension,
        in_mimetype, out_mimetype, quality) representing the MIME conversions
        supported and
        the quality ratio of the conversion in the range 0 to 9, where 0 means
        no support and 9 means "perfect" support. eg. ('latex', 'LaTeX', 'tex',
        'text/x-trac-wiki', 'text/plain', 8)"""

    @abstractmethod
    def convert_content(self, req, mimetype, content, key):
        """Convert the given content from mimetype to the output MIME type
        represented by key. Returns a tuple in the form (content,
        output_mime_type) or None if conversion is not possible.

        content must be a `bytes` instance or an iterable instance which
        iterates `bytes` instances."""


class Content:
    """A lazy file-like object that only reads `input` if necessary."""

    def __init__(self, input, max_size):
        self.input = input
        self.max_size = max_size
        self.content = None

    def read(self, size=-1):
        if size == 0:
            return ""
        if self.content is None:
            self.content = io.BytesIO(self.input.read(self.max_size))
        return self.content.read(size)

    def reset(self):
        if self.content is not None:
            self.content.seek(0)


_MimeConversion = namedtuple(
    "MimeConversion",
    (
        "key",
        "name",
        "extension",
        "in_mimetype",
        "out_mimetype",
        "quality",
        "converter",
    ),
)


def _join_lines(lines):
    """Join lines of markup or text with newlines, escaping the text as
    `markupsafe.Markup.join` does in Trac."""

    def escape_line(line):
        if hasattr(line, "__html__"):
            return escape(line)
        return escape(line).replace("'", "&#39;")

    return Markup("\n".join(escape_line(line) for line in lines))


class Mimeview(Component):
    """Generic HTML renderer for data, typically source code."""

    required = True

    renderers = ExtensionPoint(IHTMLPreviewRenderer)
    annotators = ExtensionPoint(IHTMLPreviewAnnotator)
    converters = ExtensionPoint(IContentConverter)

    default_charset = Option(
        "trac", "default_charset", "utf-8", """Charset to be used when in doubt."""
    )

    tab_width = IntOption(
        "mimeviewer", "tab_width", 8, """Displayed tab width in file preview."""
    )

    max_preview_size = IntOption(
        "mimeviewer",
        "max_preview_size",
        262144,
        """Maximum file size for HTML preview.""",
    )

    # The value of the next two options is available in parsed form as
    # the `mime_map` and `mime_map_patterns` properties.

    _mime_map_option = ListOption(
        "mimeviewer",
        "mime_map",
        "text/x-dylan:dylan, text/x-idl:ice, text/x-ada:ads:adb",
        doc="""List of additional MIME types and keyword mappings.
        Mappings are comma-separated, and for each MIME type,
        there's a colon (":") separated list of associated keywords
        or file extensions.
        """,
    )

    _mime_map_patterns_option = ListOption(
        "mimeviewer",
        "mime_map_patterns",
        r"text/plain:README(?!\.rst)|INSTALL(?!\.rst)|COPYING.*",
        doc="""List of additional MIME types associated to filename patterns.
        Mappings are comma-separated, and each mapping consists of a MIME type
        and a Python regexp used for matching filenames, separated by a colon
        (":"). (''since 1.0'')
        """,
    )

    treat_as_binary = ListOption(
        "mimeviewer",
        "treat_as_binary",
        "application/octet-stream, application/pdf, application/postscript, "
        "application/msword, application/rtf",
        doc="""Comma-separated list of MIME types that should be treated as
        binary data.
        """,
    )

    def __init__(self):
        self._mime_map = None
        self._mime_map_patterns = None

    # Public API

    def get_supported_conversions(self, mimetype):
        """Return a list of target MIME types as instances of the `namedtuple`
        `MimeConversion`. Output is ordered from best to worst quality.

        The `MimeConversion` `namedtuple` has fields: key, name, extension,
        in_mimetype, out_mimetype, quality, converter.
        """
        converters = []
        for c in self.converters:
            for k, n, e, im, om, q in c.get_supported_conversions() or []:
                if im == mimetype and q > 0:
                    converters.append(_MimeConversion(k, n, e, im, om, q, c))
        converters = sorted(converters, key=lambda i: i.quality, reverse=True)
        return converters

    def convert_content(
        self, req, mimetype, content, key, filename=None, url=None, iterable=False
    ):
        """Convert the given content to the target MIME type represented by
        `key`, which can be either a MIME type or a key. Returns a tuple of
        (content, output_mime_type, extension)."""
        if not content:
            return "", "text/plain;charset=utf-8", ".txt"

        # Ensure we have a MIME type for this content
        full_mimetype = mimetype
        if not full_mimetype:
            if hasattr(content, "read"):
                content = content.read(self.max_preview_size)
            full_mimetype = self.get_mimetype(filename, content)
        if full_mimetype:
            mimetype = ct_mimetype(full_mimetype)  # split off charset
        else:
            mimetype = full_mimetype = "text/plain"  # fallback if not binary

        # Choose best converter
        candidates = [
            c
            for c in self.get_supported_conversions(mimetype)
            if key in (c.key, c.out_mimetype)
        ]
        if not candidates:
            raise TracError(
                _(
                    "No available MIME conversions from %(old)s to %(new)s",
                    old=mimetype,
                    new=key,
                )
            )

        # First successful conversion wins
        for conversion in candidates:
            output = conversion.converter.convert_content(
                req, mimetype, content, conversion.key
            )
            if not output:
                continue
            content, content_type = output
            is_iterable = not isinstance(content, (str, bytes))
            if iterable:
                if not is_iterable:
                    content = (content,)
            else:
                if is_iterable:
                    content = iter(content)
                    try:
                        first = next(content)
                    except StopIteration:
                        content = b""  # the iterable is empty
                    else:
                        join = "".join if isinstance(first, str) else b"".join
                        content = join([first, *content])
            return content, content_type, conversion.extension
        raise TracError(
            _(
                "No available MIME conversions from %(old)s to %(new)s",
                old=mimetype,
                new=key,
            )
        )

    def get_annotation_types(self):
        """Generator that returns all available annotation types."""
        for annotator in self.annotators:
            yield annotator.get_annotation_type()

    def render(
        self,
        context,
        mimetype,
        content,
        filename=None,
        url=None,
        annotations=None,
        force_source=False,
    ):
        """Render an XHTML preview of the given `content`.

        `content` is the same as an `IHTMLPreviewRenderer.render`'s
        `content` argument.

        The specified `mimetype` will be used to select the most appropriate
        `IHTMLPreviewRenderer` implementation available for this MIME type.
        If not given, the MIME type will be inferred from the filename or the
        content.

        Return a string containing the XHTML text.

        When rendering with an `IHTMLPreviewRenderer` fails, a warning is added
        to the request associated with the context (if any), unless the
        `disable_warnings` hint is set to `True`.
        """
        if not content:
            return ""

        req = getattr(context, "req", None)

        # Ensure we have a MIME type for this content
        full_mimetype = mimetype
        if not full_mimetype:
            if hasattr(content, "read"):
                content = content.read(self.max_preview_size)
            full_mimetype = self.get_mimetype(filename, content)
        if full_mimetype:
            mimetype = ct_mimetype(full_mimetype)  # split off charset
        else:
            mimetype = full_mimetype = "text/plain"  # fallback if not binary

        # Determine candidate `IHTMLPreviewRenderer`s
        candidates = []
        for renderer in self.renderers:
            qr = renderer.get_quality_ratio(mimetype)
            if qr > 0:
                candidates.append((qr, renderer))
        candidates.sort(key=lambda item: -item[0])

        # Wrap file-like object so that it can be read multiple times
        if hasattr(content, "read"):
            content = Content(content, self.max_preview_size)

        # First candidate which renders successfully wins.
        # Also, we don't want to expand tabs more than once.
        expanded_content = None
        for _qr, renderer in candidates:
            if force_source and not getattr(renderer, "returns_source", False):
                continue  # skip non-source renderers in force_source mode
            if isinstance(content, Content):
                content.reset()
            ann_names = ", ".join(annotations) if annotations else "no annotations"
            self.log.debug(
                "Trying to render HTML preview using %s [%s]",
                renderer.__class__.__name__,
                ann_names,
            )

            # check if we need to perform a tab expansion
            rendered_content = content
            if getattr(renderer, "expand_tabs", False):
                if expanded_content is None:
                    content = content_to_unicode(content, full_mimetype)
                    expanded_content = content.expandtabs(self.tab_width)
                rendered_content = expanded_content
            try:
                result = renderer.render(
                    context, full_mimetype, rendered_content, filename, url
                )
            except Exception as e:
                self.log.warning(
                    "HTML preview using %s with %r failed: %s",
                    renderer.__class__.__name__,
                    context,
                    exception_to_unicode(e, traceback=True),
                )
                if req and not context.get_hint("disable_warnings"):
                    from tracjo.web.chrome import add_warning

                    add_warning(
                        req,
                        _(
                            "HTML preview using %(renderer)s failed (%(err)s)",
                            renderer=renderer.__class__.__name__,
                            err=exception_to_unicode(e),
                        ),
                    )
            else:
                if not result:
                    continue

                if not (force_source or getattr(renderer, "returns_source", False)):
                    # Direct rendering of content
                    if isinstance(result, str):
                        return Markup(result)
                    elif isinstance(result, Fragment):
                        return result.__html__()
                    else:
                        return result

                # Render content as source code
                if annotations:
                    marks = req.args.get("marks") if req else None
                    if marks:
                        context.set_hints(marks=marks)
                    return self._render_source(context, result, annotations)
                else:
                    if isinstance(result, list):
                        result = _join_lines(result)
                    return tag.div(class_="code")(tag.pre(result))

    def _render_source(self, context, lines, annotations):
        from tracjo.web.chrome import add_warning

        req = getattr(context, "req", None)
        annotators, labels, titles = {}, {}, {}
        for annotator in self.annotators:
            atype, alabel, atitle = annotator.get_annotation_type()
            if atype in annotations:
                labels[atype] = alabel
                titles[atype] = atitle
                annotators[atype] = annotator
        annotations = [a for a in annotations if a in annotators]

        if isinstance(lines, str):
            is_markup = isinstance(lines, SafeData)
            lines = lines.splitlines(True)
            if is_markup:
                # the lines of markup are markup too
                lines = [Markup(line) for line in lines]
        # elif isinstance(lines, list):
        #    pass # assume these are lines already

        annotator_datas = []
        for a in annotations:
            annotator = annotators[a]
            try:
                data = (annotator, annotator.get_annotation_data(context))
            except TracError as e:
                self.log.warning("Can't use annotator '%s': %s", a, e)
                if req:
                    add_warning(
                        req,
                        tag.strong(
                            tag_(
                                "Can't use %(annotator)s annotator: %(error)s",
                                annotator=tag.em(a),
                                error=tag.pre(e),
                            )
                        ),
                    )
                data = None, None
            annotator_datas.append(data)

        def _head_row():
            return tag.tr(
                [tag.th(labels[a], class_=a, title=titles[a]) for a in annotations]
                + [tag.th("\xa0", class_="content")]
            )

        def _body_rows():
            for idx, line in enumerate(lines):
                row = tag.tr()
                for annotator, data in annotator_datas:
                    if annotator:
                        annotator.annotate_row(context, row, idx + 1, line, data)
                    else:
                        row.append(tag.td())
                row.append(tag.td(line))
                yield row

        return tag.table(class_="code")(tag.thead(_head_row()), tag.tbody(_body_rows()))

    def get_charset(self, content="", mimetype=None):
        """Infer the character encoding from the `content` or the `mimetype`.

        `content` is either a `bytes` or a `str` object.

        The charset will be determined using this order:
         * from the charset information present in the `mimetype` argument
         * auto-detection of the charset from the `content`
         * the configured `default_charset`
        """
        if mimetype:
            ctpos = mimetype.find("charset=")
            if ctpos >= 0:
                return mimetype[ctpos + 8 :].strip()
        if isinstance(content, bytes):
            utf = detect_unicode(content)
            if utf is not None:
                return utf
        return self.default_charset

    @property
    def mime_map(self):
        """The mapping from keywords and file extensions to MIME types:
        the default one (`MIME_MAP`), extended by the renderers and by the
        ``[mimeviewer] mime_map`` option."""
        # Extend default extension to MIME type mappings with configured ones
        if not self._mime_map:
            self._mime_map = MIME_MAP.copy()
            # augment mime_map from `IHTMLPreviewRenderer`s
            for renderer in self.renderers:
                if hasattr(renderer, "get_extra_mimetypes"):
                    for mimetype, kwds in renderer.get_extra_mimetypes() or []:
                        self._mime_map[mimetype] = mimetype
                        for keyword in kwds:
                            self._mime_map[keyword] = mimetype
            # augment/override mime_map from the configuration
            for mapping in self.config["mimeviewer"].getlist("mime_map"):
                if ":" in mapping:
                    assocations = mapping.split(":")
                    for keyword in assocations:  # Note: [0] kept on purpose
                        self._mime_map[keyword] = assocations[0]
        return self._mime_map

    def get_mimetype(self, filename, content=None):
        """Infer the MIME type from the `filename` or the `content`.

        `content` is either a `bytes` or a `str` object.

        Return the detected MIME type, augmented by the
        charset information (i.e. "<mimetype>; charset=..."),
        or `None` if detection failed.
        """

        mimetype = get_mimetype(
            filename, content, self.mime_map, self.mime_map_patterns
        )
        charset = None
        if mimetype:
            charset = self.get_charset(content, mimetype)
        if mimetype and charset and "charset" not in mimetype:
            mimetype += "; charset=" + charset
        return mimetype

    @property
    def mime_map_patterns(self):
        """The mapping from MIME types to the compiled regular expressions
        of the ``[mimeviewer] mime_map_patterns`` option."""
        if not self._mime_map_patterns:
            self._mime_map_patterns = {}
            for mapping in self.config["mimeviewer"].getlist("mime_map_patterns"):
                if ":" not in mapping:
                    continue
                mimetype, regexp = mapping.split(":", 1)
                try:
                    self._mime_map_patterns[mimetype] = re.compile(regexp)
                except re.error as e:
                    self.log.warning(
                        "mime_map_patterns contains invalid "
                        "regexp '%s' for mimetype '%s' (%s)",
                        regexp,
                        mimetype,
                        exception_to_unicode(e),
                    )
        return self._mime_map_patterns

    def is_binary(self, mimetype=None, filename=None, content=None):
        """Check if a file must be considered as binary."""
        if not mimetype and filename:
            mimetype = self.get_mimetype(filename, content)
        if mimetype:
            mimetype = ct_mimetype(mimetype)
            if mimetype in self.treat_as_binary:
                return True
        return bool(content is not None and is_binary(content))

    def to_unicode(self, content, mimetype=None, charset=None):
        """Convert `content` (an encoded `bytes` object) to a `str` object.

        This calls `tracjo.utils.text.to_unicode` with the `charset`
        provided, or the one obtained by `Mimeview.get_charset()`.
        """
        if not charset:
            charset = self.get_charset(content, mimetype)
        return to_unicode(content, charset)

    def configured_modes_mapping(self, renderer):
        """Return a MIME type to `(mode,quality)` mapping for given `option`"""
        types, option = {}, f"{renderer}_modes"
        for mapping in self.config["mimeviewer"].getlist(option):
            if not mapping:
                continue
            try:
                mimetype, mode, quality = mapping.split(":")
                types[mimetype] = (mode, int(quality))
            except TypeError, ValueError:
                self.log.warning(
                    "Invalid mapping '%s' specified in '%s' option.", mapping, option
                )
        return types

    def preview_data(
        self,
        context,
        content,
        length,
        mimetype,
        filename,
        url=None,
        annotations=None,
        force_source=False,
    ):
        """Prepares a rendered preview of the given `content`.

        Note: `content` will usually be an object with a `read` method.

        The result is the ``preview`` variable of ``preview_file.html``.
        """
        data = {
            "raw_href": url,
            "size": length,
            "max_file_size": self.max_preview_size,
            "max_file_size_reached": False,
            "rendered": None,
        }
        if length >= self.max_preview_size:
            data["max_file_size_reached"] = True
        else:
            result = self.render(
                context,
                mimetype,
                content,
                filename,
                url,
                annotations,
                force_source=force_source,
            )
            data["rendered"] = result
        return data

    def send_converted(self, req, in_type, content, selector, filename="file"):
        """Helper method for converting `content` and sending it directly.

        `selector` can be either a key or a MIME Type.

        Trac sends the response itself and raises ``RequestDone``. Here
        the response is returned, for the view to return in turn::

            return Mimeview().send_converted(request, mimetype, content, key)

        It is a `StreamingHttpResponse` without ``Content-Length`` if
        ``[trac] use_chunked_encoding`` is enabled (the default, as in
        Trac), and otherwise an `HttpResponse` with the whole content.
        """
        # The option is Chrome's in Trac.
        iterable = self.config.getbool("trac", "use_chunked_encoding", True)
        content, output_type, ext = self.convert_content(
            req, in_type, content, selector, iterable=iterable
        )
        if iterable:

            def encoder(content):
                for chunk in content:
                    if isinstance(chunk, str):
                        chunk = chunk.encode("utf-8")
                    yield chunk

            response = StreamingHttpResponse(encoder(content), content_type=output_type)
        else:
            if isinstance(content, str):
                content = content.encode("utf-8")
            response = HttpResponse(content, content_type=output_type)
            response["Content-Length"] = len(content)
        if filename:
            response["Content-Disposition"] = content_disposition(
                "attachment", f"{filename}.{ext}"
            )
        return response


# -- Default annotators


class LineNumberAnnotator(Component, IHTMLPreviewAnnotator):
    """Text annotator that adds a column with line numbers."""

    # IHTMLPreviewAnnotator methods

    def get_annotation_type(self):
        return "lineno", _("Line"), _("Line numbers")

    def get_annotation_data(self, context):
        try:
            marks = Ranges(context.get_hint("marks"))
        except ValueError:
            marks = None
        return {
            "id": context.get_hint("id", "") + "L%s",
            "marks": marks,
            "offset": context.get_hint("lineno", 1) - 1,
        }

    def annotate_row(self, context, row, lineno, line, data):
        lineno += data["offset"]
        id = data["id"] % lineno
        if data["marks"] and lineno in data["marks"]:
            row(class_="hilite")
        row.append(tag.th(id=id)(tag.a(lineno, href="#" + id)))


# -- Default renderers


class PlainTextRenderer(Component, IHTMLPreviewRenderer):
    """HTML preview renderer for plain text, and fallback for any kind of text
    for which no more specific renderer is available.
    """

    expand_tabs = True
    returns_source = True

    def get_quality_ratio(self, mimetype):
        if mimetype in Mimeview().treat_as_binary:
            return 0
        return 1

    def render(self, context, mimetype, content, filename=None, url=None):
        if is_binary(content):
            self.log.debug("Binary data; no preview available")
            return

        self.log.debug("Using default plain text mimeviewer")
        return content_to_unicode(content, mimetype)


class ImageRenderer(Component, IHTMLPreviewRenderer):
    """Inline image display.

    This component doesn't need the `content` at all.
    """

    def get_quality_ratio(self, mimetype):
        if mimetype.startswith("image/"):
            return 8
        return 0

    def render(self, context, mimetype, content, filename=None, url=None):
        if url:
            return tag.div(tag.img(src=url, alt=filename), class_="image-file")


class WikiTextRenderer(Component, IHTMLPreviewRenderer):
    """HTML renderer for files containing Trac's own Wiki formatting markup."""

    def get_quality_ratio(self, mimetype):
        if mimetype in ("text/x-trac-wiki", "application/x-trac-wiki"):
            return 8
        return 0

    def render(self, context, mimetype, content, filename=None, url=None):
        from tracjo.wiki.formatter import format_to_html

        return format_to_html(context, content_to_unicode(content, mimetype))
