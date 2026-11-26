"""Wiki text parser (ported from ``trac.wiki.parser``).

`WikiParser` holds the regular expressions of the wiki syntax: the built-in
rules below, between which the rules contributed by the
`~tracjo.wiki.api.IWikiSyntaxProvider` components are inserted. The
formatters of `tracjo.wiki.formatter` apply them.
"""

import re

from tracjo.core.components import Component

__all__ = ["EMAIL_LOOKALIKE_PATTERN", "WikiParser", "parse_processor_args"]

#: What is taken for an e-mail address in wiki text. Trac defines it in
#: ``trac.notification.mail``.
EMAIL_LOOKALIKE_PATTERN = (
    # the local part
    r"[a-zA-Z0-9.'+_-]+"
    "@"
    # the domain name part (RFC:1035)
    r"(?:[a-zA-Z0-9_-]+\.)+"  # labels (but also allow '_')
    r"[a-zA-Z](?:[-a-zA-Z\d]*[a-zA-Z\d])?"  # TLD
)


def _lhref_relative_target(sep):
    return rf"[/\?#][^{sep}\]]*|\.\.?(?:[/\?#][^{sep}\]]*)?"


def _set_anchor(name, sep):
    return rf"=#(?P<anchorname>{name})(?:{sep}(?P<anchorlabel>[^\]]*))?"


class WikiParser(Component):
    """Wiki text parser."""

    # Some constants used for clarifying the Wiki regexps:

    BOLDITALIC_TOKEN = "'''''"
    BOLD_TOKEN = "'''"
    BOLD_TOKEN_WIKICREOLE = r"\*\*"
    ITALIC_TOKEN = "''"
    ITALIC_TOKEN_WIKICREOLE = "//"
    UNDERLINE_TOKEN = "__"
    STRIKE_TOKEN = "~~"
    SUBSCRIPT_TOKEN = ",,"
    SUPERSCRIPT_TOKEN = r"\^"
    INLINE_TOKEN = "`"  # must be a single char (see P<definition> below)
    STARTBLOCK_TOKEN = r"\{\{\{"
    STARTBLOCK = "{{{"
    ENDBLOCK_TOKEN = r"\}\}\}"
    ENDBLOCK = "}}}"
    BULLET_CHARS = "-*\u2022"

    LINK_SCHEME = r"[a-zA-Z][-a-zA-Z0-9+._]*"  # as per RFC 2396 + '_'
    INTERTRAC_SCHEME = r"[a-zA-Z.+-]*?"  # no digits (for shorthand links)

    QUOTED_STRING = r"'[^']+'|\"[^\"]+\""

    SHREF_TARGET_FIRST = r"[\w/?!#@](?<!_)"  # we don't want "_"
    SHREF_TARGET_MIDDLE = r"(?:\|(?=[^|\s])|[^|<>\s])"
    SHREF_TARGET_LAST = r"[\w/=](?<!_)"  # we don't want "_"

    LHREF_RELATIVE_TARGET = _lhref_relative_target(r"\s")

    XML_NAME = r"[\w:](?<!\d)[\w:.-]*?"  # See http://www.w3.org/TR/REC-xml/#id

    PROCESSOR = r"(\s*)#\!([\w+-][\w+-/]*)"
    PROCESSOR_PARAM = (
        r"""(?P<proc_pname>[-\w]+)"""
        r"""=(?P<proc_pval>".*?"|'.*?'|[-,\w]+)"""
    )

    # Sequence of regexps used by the engine

    _pre_rules = [
        # Font styles
        rf"(?P<bolditalic>!?{BOLDITALIC_TOKEN})",
        rf"(?P<bold>!?{BOLD_TOKEN})",
        rf"(?P<bold_wc>!?{BOLD_TOKEN_WIKICREOLE})",
        rf"(?P<italic>!?{ITALIC_TOKEN})",
        rf"(?P<italic_wc>!?{ITALIC_TOKEN_WIKICREOLE})",
        rf"(?P<underline>!?{UNDERLINE_TOKEN})",
        rf"(?P<strike>!?{STRIKE_TOKEN})",
        rf"(?P<subscript>!?{SUBSCRIPT_TOKEN})",
        rf"(?P<superscript>!?{SUPERSCRIPT_TOKEN})",
        rf"(?P<inlinecode>!?{STARTBLOCK_TOKEN}(?P<inline>.*?){ENDBLOCK_TOKEN})",
        rf"(?P<inlinecode2>!?{INLINE_TOKEN}(?P<inline2>.*?){INLINE_TOKEN})",
    ]

    # Rules provided by IWikiSyntaxProviders will be inserted here

    _post_rules = [
        # WikiCreole line breaks
        r"(?P<linebreak_wc>!?\\\\)",
        # e-mails
        rf"(?P<email>!?{EMAIL_LOOKALIKE_PATTERN})",
        # <wiki:Trac bracket links>
        rf"(?P<shrefbr>!?<(?P<snsbr>{LINK_SCHEME}):(?P<stgtbr>[^>]+)>)",
        # &, < and > to &amp;, &lt; and &gt;
        r"(?P<htmlescape>[&<>])",
        # wiki:TracLinks or intertrac:wiki:TracLinks
        rf"(?P<shref>!?((?P<sns>{LINK_SCHEME}):(?P<stgt>{LINK_SCHEME}:"
        rf"(?:{QUOTED_STRING})|{QUOTED_STRING}|{SHREF_TARGET_FIRST}"
        rf"(?:{SHREF_TARGET_MIDDLE}*{SHREF_TARGET_LAST})?)))",
        # [wiki:TracLinks with optional label] or [/relative label]
        (
            r"(?P<lhref>!?\[(?:"
            rf"(?P<rel>{LHREF_RELATIVE_TARGET})|"  # ./... or /...
            rf"(?P<lns>{LINK_SCHEME}):(?P<ltgt>{LINK_SCHEME}:"
            rf"(?:{QUOTED_STRING})|{QUOTED_STRING}|[^\]\s\u200b]*))"
            # wiki:TracLinks or wiki:"trac links" or intertrac:wiki:"trac links"
            rf"(?:[\s\u200b]+(?P<label>{QUOTED_STRING}|[^\]]*))?\])"
        ),  # trailing space, optional label
        # [=#anchor] creation
        r"(?P<anchor>!?\[{}\])".format(_set_anchor(XML_NAME, r"\s+")),
        # [[macro]] call or [[WikiCreole link]]
        r"(?P<macrolink>!?\[\[(?:[^]]|][^]])+\]\])",
        # == heading == #hanchor
        r"(?P<heading>^\s*(?P<hdepth>={1,6})\s(?P<htext>.*?)"
        rf"(?P<hanchor>#{XML_NAME})?\s*$)",
        #  * list
        r"(?P<list>^(?P<ldepth>\s*)"
        rf"(?:[{BULLET_CHARS}]|(?P<lstart>[0-9]+|[a-zA-Z]|[ivxIVX]{{1,5}})\.)\s)",
        # definition::
        r"(?P<definition>^\s+"
        rf"((?:{INLINE_TOKEN}[^{INLINE_TOKEN}]*{INLINE_TOKEN}"
        rf"|{STARTBLOCK_TOKEN}(?:{ENDBLOCK[0]}{{,2}}[^{ENDBLOCK[0]}])*?"
        rf"{ENDBLOCK_TOKEN}|[^{INLINE_TOKEN}{STARTBLOCK[0]}:]|:[^:])+::)"
        r"(?:\s+|$))",
        # |- row separator
        r"(?P<table_row_sep>!?\s*\|-+\s*"
        rf"(?P<table_row_params>{PROCESSOR_PARAM}\s*)*)",
        # (leading space)
        r"(?P<indent>^(?P<idepth>\s+)(?=\S))",
        # || table ||
        r"(?P<table_cell>!?(?P<table_cell_sep>=?(?:\|\|)+=?)"
        r"(?P<table_cell_last>\s*\\?$)?)",
    ]

    _processor_re = re.compile(PROCESSOR)
    _startblock_re = re.compile(rf"\s*{STARTBLOCK}(?:{PROCESSOR}|\s*$)")
    _processor_param_re = re.compile(PROCESSOR_PARAM)
    _anchor_re = re.compile(r"[^\w:.-]+", re.UNICODE)

    _macro_re = re.compile(
        r"""
        (?P<macroname> [\w/+-]+ \?? | \? )     # macro, macro? or ?
          (?: \( (?P<macroargs> .*? ) \) )? $  # optional arguments within ()
    """,
        re.VERBOSE,
    )

    _creolelink_re = re.compile(
        r"""
        (?:
          (?P<rel> {rel} )                # rel is "./..." or "/..."
        | (?: (?P<lns> {scheme} ) : )?    # lns is the optional "scheme:"
            (?P<ltgt>                       # ltgt is the optional target
              {scheme} : (?:{quoted})   #   - "scheme:'...quoted..'"
            | {quoted}                    #   - "'...quoted...'"
            | [^|]+                         #   - anything but a '|'
            )?
        )
        \s* (?: \| (?P<label> .* ) )?       # optional label after a '|'
        $
        """.format(
            rel=_lhref_relative_target(r"|"),
            scheme=LINK_SCHEME,
            quoted=QUOTED_STRING,
        ),
        re.VERBOSE,
    )

    _set_anchor_wc_re = re.compile(_set_anchor(XML_NAME, r"\|\s*") + r"$")

    def __init__(self):
        self._compiled_rules = None
        self._link_resolvers = None
        self._helper_patterns = None
        self._external_handlers = None

    @property
    def rules(self):
        self._prepare_rules()
        return self._compiled_rules

    @property
    def helper_patterns(self):
        self._prepare_rules()
        return self._helper_patterns

    @property
    def external_handlers(self):
        self._prepare_rules()
        return self._external_handlers

    def _prepare_rules(self):
        from .api import WikiSystem

        if not self._compiled_rules:
            helpers = []
            handlers = {}
            syntax = self._pre_rules[:]
            i = 0
            for resolver in WikiSystem().syntax_providers:
                for regexp, handler in resolver.get_wiki_syntax() or []:
                    handlers["i" + str(i)] = handler
                    syntax.append(f"(?P<i{i}>{regexp})")
                    i += 1
            syntax += self._post_rules[:]
            helper_re = re.compile(r"\?P<([a-z\d_]+)>")
            for rule in syntax:
                helpers += helper_re.findall(rule)[1:]
            rules = re.compile("(?:" + "|".join(syntax) + ")", re.UNICODE)
            self._external_handlers = handlers
            self._helper_patterns = helpers
            self._compiled_rules = rules

    @property
    def link_resolvers(self):
        if not self._link_resolvers:
            from .api import WikiSystem

            resolvers = {}
            for resolver in WikiSystem().syntax_providers:
                for namespace, handler in resolver.get_link_resolvers() or []:
                    resolvers[namespace] = handler
            self._link_resolvers = resolvers
        return self._link_resolvers

    def parse(self, wikitext):
        """Parse `wikitext` and produce a WikiDOM tree."""
        # obviously still some work to do here ;)
        return wikitext


_processor_pname_re = re.compile(r"[-\w]+$")


def parse_processor_args(processor_args):
    """Parse a string containing parameter assignments,
    and return the corresponding dictionary.

    Isolated keywords are interpreted as `bool` flags, `False` if the keyword
    is prefixed with "-", `True` otherwise.

    >>> parse_processor_args('ab="c de -f gh=ij" -')
    {'ab': 'c de -f gh=ij'}

    >>> sorted(parse_processor_args('ab=c de -f gh="ij klmn" p=q-r,s').items())
    [('ab', 'c'), ('de', True), ('f', False), ('gh', 'ij klmn'), ('p', 'q-r,s')]

    >>> args = 'data-name=foo-bar data-true -data-false'
    >>> sorted(parse_processor_args(args).items())
    [('data-false', False), ('data-name', 'foo-bar'), ('data-true', True)]
    """
    args = WikiParser._processor_param_re.split(processor_args)
    keys = [str(k) for k in args[1::3]]  # used as keyword parameters
    values = [v[1:-1] if v[:1] + v[-1:] in ('""', "''") else v for v in args[2::3]]
    for flags in args[::3]:
        for flag in flags.strip().split():
            if _processor_pname_re.match(flag):
                if flag[0] == "-":
                    if len(flag) > 1:
                        keys.append(str(flag[1:]))
                        values.append(False)
                else:
                    keys.append(str(flag))
                    values.append(True)
    return dict(zip(keys, values, strict=False))
