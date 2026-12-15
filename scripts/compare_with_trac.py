#!/usr/bin/env python3
"""Compare the pages of a Trac 1.6 site with those of a Tracjo site.

Both sites must serve the same data: a Trac environment, and a Tracjo
environment into which that Trac environment was imported. The script logs
in to both, fetches the same list of pages on each (as ``anonymous`` and as
an administrator), normalizes the two documents and prints a structural
diff for every page that differs.

Setting up the two sites
========================

1. Copy a Trac environment (never the one of ``scripts/reference-trac.sh``
   itself) and fill it with data through ``trac-admin`` or Trac's Python
   API: wiki pages with history and attachments, tickets with comments,
   changes, custom fields and attachments, milestones, versions, reports, a
   Git repository in ``[repositories]`` with ``tracopt.versioncontrol.git.*``
   enabled, permissions. Set ``[trac] default_timezone`` (to ``UTC``, say):
   without it, Trac shows dates in the time zone of the server and Tracjo
   in Django's ``TIME_ZONE``. The pages listed in ``PAGES`` expect this data:
   a wiki page ``ProjectNotes`` with three versions and the attachments
   ``notes.txt`` and ``diagram.png``, pages ``Guide`` and ``Guide/Install``,
   tickets 1 to 5 (ticket 2 with an edited comment and a changed
   description, ticket 3 with the attachment ``farewell.diff``), milestones
   ``milestone1`` (completed) and ``milestone2`` (due), version ``1.0``,
   report 9, users ``alice`` and ``bob``, and a Git repository named
   ``project`` holding ``src/main.py`` and ``docs/``, with commits
   ``38f9cae``, ``a65eece``, ``bc90511`` and ``bf44813``. Adjust ``PAGES``
   to other data.
2. Serve it with Trac::

       PYTHONPATH=../Trac-1.6 PYTHONDONTWRITEBYTECODE=1 \\
       .reference/venv/bin/python -m trac.web.standalone --port 8012 \\
           --hostname 127.0.0.1 --single-env \\
           --basic-auth="*,.reference/htpasswd,Reference Trac" /path/to/copy

3. Import it into a new Tracjo environment and serve that::

       export TRACJO_ENV_DIR=/path/to/tracjo-env
       uv run tracjo-admin initenv --no-default-data "Reference Trac"
       uv run tracjo-admin import_trac /path/to/copy --htpasswd .reference/htpasswd
       TRACJO_ALLOWED_HOSTS=127.0.0.1 uv run tracjo-admin runserver 127.0.0.1:8013

   ``import_trac`` maps ``tracopt.versioncontrol.git.*`` to
   ``tracjo.contrib.versioncontrol.git.*``, which enables the Git connector.
   Do not run ``wiki upgrade``: the documentation pages would differ.

Running
=======

::

    uv run python scripts/compare_with_trac.py              # every page
    uv run python scripts/compare_with_trac.py --only ticket --as admin
    uv run python scripts/compare_with_trac.py --summary    # one line per page
    uv run python scripts/compare_with_trac.py --out /tmp/cmp  # keep the documents
    uv run python scripts/compare_with_trac.py --list-normalizations

Trac is logged in to with HTTP basic authentication on ``/login``, Tracjo
with its login form. Redirects are not followed for the comparison: their
status and target are compared, then the target is fetched once (and not
compared), as a browser would, so that the notices stored for it are
consumed. The exit status is 1 when a page differs.

What is compared
================

HTML pages are parsed with ``html.parser`` into an element tree, which is
written one node per line: ``<tag attr="value">`` for elements (attributes
sorted), quoted text for text nodes, ``| line`` for the lines of ``<pre>``
and ``<textarea>``, ``{...}`` for the text of inline scripts, indented by
depth. Comments are dropped. RSS and other XML documents are read the same
way, without HTML's void elements. CSV, TSV and other text documents are
compared line by line, binary documents by checksum. The status code, the
content type and the redirect target are compared for every page, and the
diff of the normalized documents is printed.

Everything the normalizations remove or rewrite is ignored; anything else
that differs is reported. ``NORMALIZATIONS`` lists them, with the reason
for each; ``--list-normalizations`` prints that list. Pages known to differ
for a reason recorded in ``docs/PORTING.md`` say so in their ``note``.
"""

import argparse
import base64
import difflib
import hashlib
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

# -- Pages ----------------------------------------------------------------

ANON = "anonymous"
ADMIN = "admin"
BOTH = (ANON, ADMIN)


@dataclass
class Page:
    name: str
    path: str
    #: ``html``, ``xml``, ``text`` or ``binary``.
    kind: str = "html"
    users: tuple = BOTH
    #: Why the page is known to differ (see "Known differences from Trac"
    #: in docs/PORTING.md).
    note: str = ""


MCP_PANEL = "tab of the AI Applications panel, for administrators"

PAGES = [
    # Start page and wiki
    Page("start page", "/"),
    Page("wiki view", "/wiki/ProjectNotes"),
    Page("wiki view, old version", "/wiki/ProjectNotes?version=1"),
    Page("wiki subpage", "/wiki/Guide/Install"),
    Page("wiki TitleIndex macro", "/wiki/Guide"),
    Page("wiki missing page", "/wiki/NoSuchPage"),
    Page("wiki history", "/wiki/ProjectNotes?action=history"),
    Page("wiki diff", "/wiki/ProjectNotes?action=diff&version=3"),
    Page("wiki diff, range", "/wiki/ProjectNotes?action=diff&version=3&old_version=1"),
    Page("wiki diff, inline", "/wiki/Guide/Install?action=diff&version=2&style=inline"),
    Page("wiki edit", "/wiki/ProjectNotes?action=edit"),
    Page("wiki new page form", "/wiki/NoSuchPage?action=edit"),
    Page("wiki rename", "/wiki/ProjectNotes?action=rename"),
    Page("wiki delete", "/wiki/ProjectNotes?action=delete"),
    Page("wiki delete version", "/wiki/ProjectNotes?action=delete&version=3"),
    Page("wiki text export", "/wiki/ProjectNotes?format=txt", "text"),
    Page("wiki TitleIndex", "/wiki/TitleIndex"),
    Page("wiki RecentChanges", "/wiki/RecentChanges"),
    Page(
        "wiki macro list",
        "/wiki/WikiMacros",
        note="macros of Tracjo, with their documentation",
    ),
    # Tickets
    Page("ticket view", "/ticket/2"),
    Page("ticket with attachment", "/ticket/3"),
    Page("ticket closed, completed milestone", "/ticket/4"),
    Page("ticket view, version", "/ticket/2?version=2"),
    Page("ticket history", "/ticket/2?action=history"),
    Page("ticket description diff", "/ticket/2?action=diff&version=2"),
    Page("ticket comment history", "/ticket/2?cnum_hist=1"),
    Page("ticket comment diff", "/ticket/2?action=comment-diff&cnum=1&version=1"),
    Page("new ticket", "/newticket"),
    Page("new ticket, type", "/newticket?type=enhancement&milestone=milestone2"),
    Page("ticket CSV", "/ticket/2?format=csv", "text"),
    Page("ticket TSV", "/ticket/2?format=tab", "text"),
    Page("ticket RSS", "/ticket/2?format=rss", "xml"),
    # Query
    Page(
        "query",
        "/query",
        note="Trac 1.6 shows the batch modify form without TICKET_BATCH_MODIFY",
    ),
    Page(
        "query, grouped",
        "/query?status=!closed&group=milestone&order=priority",
        note="Trac 1.6 shows the batch modify form without TICKET_BATCH_MODIFY",
    ),
    Page(
        "query, columns",
        "/query?id=1-5&col=id&col=summary&col=risk&col=estimate&col=reviewed"
        "&row=description&order=id&desc=1",
        note="Trac 1.6 shows the batch modify form without TICKET_BATCH_MODIFY",
    ),
    Page("query CSV", "/query?status=!closed&format=csv", "text"),
    Page("query TSV", "/query?status=!closed&format=tab", "text"),
    Page("query RSS", "/query?status=!closed&format=rss", "xml"),
    # Reports
    Page("report list", "/report"),
    Page("report view", "/report/1"),
    Page(
        "report view, grouped",
        "/report/3",
        note="Trac 1.6 shows the column headers above the first group only",
    ),
    Page("report view, custom", "/report/9"),
    Page(
        "report view, user",
        "/report/7",
        note="Trac 1.6 shows the column headers above the first group only",
    ),
    Page("report edit", "/report/9?action=edit"),
    Page("report new", "/report?action=new"),
    Page("report delete", "/report/9?action=delete"),
    Page("report CSV", "/report/1?format=csv", "text"),
    Page("report TSV", "/report/1?format=tab", "text"),
    Page("report RSS", "/report/1?format=rss", "xml"),
    Page(
        "report SQL",
        "/report/9?format=sql",
        "text",
        note="Trac 1.6 fails with an internal error (TypeError)",
    ),
    Page("report list RSS", "/report?format=rss", "xml"),
    # Roadmap
    Page("roadmap", "/roadmap"),
    Page("roadmap, completed", "/roadmap?show=completed&show=noduedate"),
    Page("milestone view", "/milestone/milestone2"),
    Page("milestone view, completed", "/milestone/milestone1"),
    Page("milestone view, by owner", "/milestone/milestone2?by=owner"),
    Page("milestone edit", "/milestone/milestone2?action=edit"),
    Page("milestone new", "/milestone?action=new"),
    Page("milestone delete", "/milestone/milestone2?action=delete"),
    # Timeline
    Page(
        "timeline",
        "/timeline?from=2026-11-27&daysback=30",
        note="order of the event filters (order of the components)",
    ),
    Page(
        "timeline, filters",
        "/timeline?from=2026-11-27&daysback=30&ticket=on&changeset=on&authors=bob",
        note="order of the event filters (order of the components)",
    ),
    Page("timeline RSS", "/timeline?from=2026-11-27&daysback=30&format=rss", "xml"),
    # Search
    Page("search form", "/search"),
    Page("search results", "/search?q=greeting"),
    Page("search results, filtered", "/search?q=greeting&wiki=on"),
    Page("search, too short", "/search?q=gr"),
    Page("search quick jump", "/search?q=%232"),
    Page("search quick jump, wiki", "/search?q=wiki%3AProjectNotes"),
    Page("opensearch", "/search/opensearch", "xml"),
    # Version control
    Page("browser root", "/browser"),
    Page("browser repository", "/browser/project"),
    Page("browser directory", "/browser/project/src"),
    Page("browser directory, old rev", "/browser/project/docs?rev=a65eece"),
    Page("browser file", "/browser/project/src/main.py"),
    Page("browser file, old rev", "/browser/project/src/main.py?rev=38f9cae"),
    Page("browser blame", "/browser/project/src/main.py?annotate=blame"),
    Page(
        "browser binary file",
        "/browser/project/docs/logo.bin?rev=a65eece",
        note="Trac 1.6 misses a space ('handle it.Try')",
    ),
    Page("browser text file", "/browser/project/README.txt"),
    Page("browser branch", "/browser/project?rev=bc90511"),
    Page("browser missing path", "/browser/project/nosuchfile"),
    Page("browser file, plain text", "/browser/project/src/main.py?format=txt", "text"),
    Page("export file", "/export/a65eece/project/src/util.py", "text"),
    Page("changeset", "/changeset/38f9cae/project"),
    Page("changeset with changes", "/changeset/a65eece/project"),
    Page("changeset, restricted", "/changeset/a65eece/project/docs"),
    Page("changeset diff", "/changeset/a65eece/project?format=diff", "text"),
    Page("changeset zip", "/changeset/a65eece/project?format=zip", "binary"),
    Page(
        "diff between paths",
        "/changeset?old_path=%2Fproject%2Fsrc%2Fmain.py&old=38f9cae"
        "&new_path=%2Fproject%2Fsrc%2Fmain.py&new=bf44813",
    ),
    Page("log", "/log/project"),
    Page("log of a file", "/log/project/src/main.py"),
    Page("log, limited", "/log/project?limit=2&mode=stop_on_copy"),
    Page("log RSS", "/log/project?format=rss", "xml"),
    Page("log ChangeLog", "/log/project?format=changelog", "text"),
    # Attachments
    Page("attachment list", "/attachment/wiki/ProjectNotes/"),
    Page("attachment view, text", "/attachment/wiki/ProjectNotes/notes.txt"),
    Page("attachment view, image", "/attachment/wiki/ProjectNotes/diagram.png"),
    Page("attachment view, diff", "/attachment/ticket/3/farewell.diff"),
    Page("attachment new", "/attachment/ticket/3/?action=new"),
    Page("attachment delete", "/attachment/wiki/ProjectNotes/notes.txt?action=delete"),
    Page("raw attachment", "/raw-attachment/wiki/ProjectNotes/notes.txt", "binary"),
    Page("zip of attachments", "/zip-attachment/wiki/ProjectNotes/", "binary"),
    # Preferences
    Page("prefs general", "/prefs", note=MCP_PANEL),
    Page("prefs localization", "/prefs/localization", note=MCP_PANEL),
    Page("prefs notification", "/prefs/notification", note=MCP_PANEL),
    Page("prefs pygments", "/prefs/pygments", note=MCP_PANEL),
    Page("prefs user interface", "/prefs/userinterface", note=MCP_PANEL),
    Page(
        "prefs advanced",
        "/prefs/advanced",
        note="the session key is shown read-only",
    ),
    # Administration
    Page("admin", "/admin"),
    Page("admin basics", "/admin/general/basics"),
    Page("admin logging", "/admin/general/logging"),
    Page("admin permissions", "/admin/general/perm", note="MCP_ACCESS permission"),
    Page(
        "admin plugins",
        "/admin/general/plugin",
        users=(ADMIN,),
        note="Tracjo's own modules and components; single-file plugins only",
    ),
    Page("admin components", "/admin/ticket/components"),
    Page("admin component", "/admin/ticket/components/component1"),
    Page("admin milestones", "/admin/ticket/milestones"),
    Page("admin milestone", "/admin/ticket/milestones/milestone2"),
    Page("admin priorities", "/admin/ticket/priority"),
    Page("admin priority", "/admin/ticket/priority/major"),
    Page("admin resolutions", "/admin/ticket/resolution"),
    Page("admin severities", "/admin/ticket/severity"),
    Page("admin types", "/admin/ticket/type"),
    Page("admin versions", "/admin/ticket/versions"),
    Page("admin version", "/admin/ticket/versions/1.0"),
    Page("admin repositories", "/admin/versioncontrol/repository"),
    Page("admin repository", "/admin/versioncontrol/repository/project"),
    # Others
    Page(
        "about",
        "/about",
        note="Tracjo's description, system information and options",
    ),
    Page("404, no handler", "/no/such/page"),
    Page("404, missing ticket", "/ticket/999"),
    Page("404, missing milestone", "/milestone/nosuchmilestone"),
    Page("403, anonymous edit", "/wiki/ProjectNotes?action=edit", users=(ANON,)),
    Page("403, anonymous new ticket", "/newticket", users=(ANON,)),
    Page("404, anonymous admin", "/admin/general/basics", users=(ANON,)),
]

# -- Normalizations -------------------------------------------------------
#
# Every normalization is listed here, with what it ignores and why. The
# functions applying them follow.

NORMALIZATIONS = [
    (
        "whitespace",
        "Runs of whitespace in text and attribute values are collapsed to "
        "one space, and leading and trailing whitespace is dropped; text "
        "made only of whitespace is dropped. In <pre> and <textarea>, lines "
        "are kept and only trailing whitespace is dropped. (Jinja2 and "
        "Django lay out templates differently.)",
    ),
    (
        "comments",
        "HTML comments are dropped (Trac's templates emit debugging comments).",
    ),
    (
        "entities",
        "Character references are decoded before comparing (&#x27; and "
        '&#39;, &quot; and ", &nbsp; and U+00A0 are the same).',
    ),
    (
        "attributes",
        "Attributes are sorted, class tokens are sorted, an empty class "
        "attribute is the same as none (Jinja2's htmlattr writes "
        'class=""), and boolean attributes (checked, selected, disabled, '
        "readonly, multiple...) are compared by presence, not value "
        '(checked="checked" and checked are the same).',
    ),
    (
        "form tokens",
        "Trac's __FORM_TOKEN and Django's csrfmiddlewaretoken hidden inputs "
        "are dropped, and the value of the form_token JavaScript variable "
        "is replaced by <TOKEN>: both protect forms against CSRF, with "
        "different tokens.",
    ),
    (
        "dates",
        "Absolute dates and times are replaced by <DATE>, in text, attribute "
        "values and URLs: ISO 8601 (as in ?from=), RFC 2822 (RSS), and the "
        "formats of Babel and of Django, which differ ('Nov 20, 2026, "
        "2:30:00 PM' and '11/20/2026 2:30 p.m.'). Tracjo's localized formats "
        "are Django's (docs/PORTING.md). In CSV and TSV exports, a quoted "
        "date is the same as an unquoted one (Babel's formats have commas).",
    ),
    (
        "date formats",
        "The locale data of the date pickers (the jquery_ui script "
        "variable: date and time formats, names of days and periods, "
        "separator), the title and size of date picker inputs and the "
        "'Format: ...' hints are replaced by <DATE_FORMAT>, for the same "
        "reason. Tracjo's hour_names entry of jquery_ui (how Django's "
        "English format writes noon and midnight, for the time picker) "
        "is dropped.",
    ),
    (
        "relative times",
        "Relative times ('3 days ago', '2 weeks', 'in 5 days', '7 days "
        "late') are replaced by <RELTIME>, and the current time that ends "
        "the age colour scale of the repository browser (range_max_secs) "
        "by <NOW>: they depend on the moment of the request.",
    ),
    (
        "time zones and languages",
        "The options of the time zone and language selectors (preferences, "
        "basic settings) are dropped, as is Trac's 'Install pytz' hint: "
        "Tracjo lists the time zones of zoneinfo and the languages under "
        "Django's names and locale codes, Trac those of pytz (or its short "
        "fallback list) and Babel.",
    ),
    (
        "generator",
        "In the footer, the About page, the RSS <generator> and the ChangeLog "
        "header, 'Tracjo' is rewritten 'Trac' and the version numbers "
        "<VERSION>: Tracjo names itself.",
    ),
    (
        "language",
        "The lang attribute of <html> and the <language> of RSS feeds are "
        "compared by language only ('en-US' and 'en' are the same): Django "
        "names the default language 'en', Babel 'en_US'.",
    ),
    (
        "login links",
        "In links to /login, Django's next= is the same as Trac's referer=: "
        "Tracjo's login accepts both and writes next= (docs/PORTING.md).",
    ),
    (
        "empty version argument",
        "Trac 1.6 writes the link to edit the latest version of a wiki page "
        "with an empty version= argument (a Jinja2 'x if c' without else); "
        "Tracjo leaves it out. An empty version= argument is dropped.",
    ),
    (
        "message close handler",
        "The statement binding the close buttons of warnings and notices "
        '($(".trac-close-msg")...) is removed from the inline script of the '
        "page head. Trac writes it only when the page has messages; "
        "Tracjo's messages are Django messages, read after the head is "
        "rendered, so it always writes it (without messages, it does "
        "nothing).",
    ),
    (
        "error report",
        "On error pages, the script filling in the #JQUERY#, #JQUERYUI# and "
        "#JQUERYTP# placeholders of the error report is reduced to its "
        "#USER_AGENT# part: Tracjo's error report has no such placeholders.",
    ),
    (
        "session keys",
        "The session key shown in the advanced preferences is replaced by <SESSION>.",
    ),
    (
        "environment paths",
        "The directories of the two environments (--trac-env, --tracjo-env) "
        "are replaced by <ENV>.",
    ),
    (
        "host names",
        "The base URLs of the two sites are replaced by <SITE> (absolute "
        "URLs of RSS, OpenSearch, CSV exports).",
    ),
    (
        "content type",
        "Content types are compared without spaces and in lower case "
        "('text/html;charset=utf-8' and 'text/html; charset=utf-8').",
    ),
    (
        "redirects",
        "Redirects are compared by status and target path and query: the "
        "host part differs between the two sites, and their content type "
        "and body are ignored.",
    ),
    (
        "zip archives",
        "Zip archives are compared by status and content type only: their "
        "entries carry modification times.",
    ),
]

BOOLEAN_ATTRS = {
    "async",
    "autofocus",
    "checked",
    "defer",
    "disabled",
    "hidden",
    "multiple",
    "novalidate",
    "readonly",
    "required",
    "selected",
}
HTML_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
# Elements closed implicitly by a sibling of the same kind.
SELF_CLOSING_SIBLINGS = {
    "li": {"li"},
    "option": {"option"},
    "tr": {"tr"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "p": {"p"},
}
PRESERVE_SPACE = {"pre", "textarea"}
TOKEN_INPUTS = {"__FORM_TOKEN", "csrfmiddlewaretoken"}
ZONE_AND_LANGUAGE_SELECTS = {"tz", "default_timezone", "language", "default_language"}
PYTZ_HINT = "Install pytz for a complete list of timezones."

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_DAY = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\.?"
_TIME = (
    r"(?:\d{1,2}(?::\d{2}){1,2}(?:\s*[AaPp]\.?\s?[Mm]\.?)?"
    r"|\d{1,2}\s*[AaPp]\.?\s?[Mm]\.?|noon|midnight)"
)
_TZ = r"(?:\s*(?:UTC|GMT|Z|[+-]\d{2}:?\d{2}))?"
_AT_TIME = rf"(?:,?\s+(?:at\s+)?{_TIME}{_TZ})?"
DATE_PATTERNS = [
    # ISO 8601, possibly URL-encoded (2026-11-20T14:30:00Z, 2026-11-20).
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}(?::|%3A)\d{2}(?:(?::|%3A)\d{2})?(?:\.\d+)?"
    r"(?:Z|(?:[+-]|%2B)\d{2}(?::|%3A)?\d{2})?)?",
    # RFC 2822 (Fri, 20 Nov 2026 14:30:00 GMT)
    rf"(?:{_DAY},?\s+)?\d{{1,2}}\s+{_MONTH}\s+\d{{4}}(?:\s+{_TIME}{_TZ})?",
    # Babel and Django: Nov 20, 2026, 2:30:00 PM / Nov. 20, 2026 at noon
    rf"(?:{_DAY},?\s+)?{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}{_AT_TIME}",
    # Numeric dates: 11/20/26, 11/20/2026 2:30 p.m., 11/20/2026 at noon
    rf"\b\d{{1,2}}/\d{{1,2}}/\d{{2,4}}{_AT_TIME}",
    # A time alone (2:30:00 PM, 2:30 p.m.)
    rf"\b{_TIME}{_TZ}(?=$|[\s,;)<\]])",
]
DATE_RE = re.compile("|".join(f"(?:{p})" for p in DATE_PATTERNS))
_UNIT = r"(?:second|minute|hour|day|week|month|year)s?"
RELTIME_RE = re.compile(
    rf"(?:\b(?:in\s+)?(?:\d+|an?|one)\s+{_UNIT}(?:\s+(?:ago|late|left|early))?)"
    rf"|(?:\bless than an?\s+{_UNIT})"
)
GENERATOR_RE = re.compile(r"\bTrac(?:jo)?\b(\s+v?)?(\d+(?:\.\d+)+\S*)?")
LOGIN_NEXT_RE = re.compile(r"(/login\?)next=")
EMPTY_VERSION_RE = re.compile(r"&version=(?=&|$)")
FORM_TOKEN_JS_RE = re.compile(r"""(form_token\W{1,4}["'])[^"']*(["'])""")
CLOSE_MSG_RE = re.compile(
    r"""\$\("\.trac-close-msg"\)\.show\(\)\.click\(function \(\) \{ """
    r"""\$\(this\)\.closest\("\.system-message"\)\.hide\(\); return false; \}\); """
)
ERROR_REPORT_RE = re.compile(
    r"\s*\.replace\(/#JQUERY#/m, \$\(\)\.jquery\)"
    r"\s*\.replace\(/#JQUERYUI#/m, \$\.ui\.version\)"
    r"\s*\.replace\(/#JQUERYTP#/m, \$\.timepicker\.version\)"
)
RANGE_MAX_RE = re.compile(r"(range_max_secs: ')\d+(')")
JQUERY_UI_RE = re.compile(r"var jquery_ui=(\{.*?\});")
JQUERY_UI_LOCALE_KEYS = {
    "ampm",
    "date_format",
    "day_names",
    "month_names",
    "period_names",
    "time_format",
    "timepicker_separator",
}
DATE_HINT_RE = re.compile(r"\b(Format:?)\s.*$")

#: Set by main(): the base URLs and environment directories.
SUBSTITUTIONS = []


def substitute(text):
    for pattern, replacement in SUBSTITUTIONS:
        text = pattern.sub(replacement, text)
    return text


def normalize_text(text, scope=()):
    """Normalizations of text and attribute values."""
    text = substitute(text)
    text = DATE_RE.sub("<DATE>", text)
    text = RELTIME_RE.sub("<RELTIME>", text)
    text = FORM_TOKEN_JS_RE.sub(r"\1<TOKEN>\2", text)
    text = LOGIN_NEXT_RE.sub(r"\1referer=", text)
    text = EMPTY_VERSION_RE.sub("", text)
    if "generator" in scope:
        text = GENERATOR_RE.sub(
            lambda m: "Trac" + (m.group(1) or "") + ("<VERSION>" if m.group(2) else ""),
            text,
        )
    return text


def normalize_script(text):
    """Normalizations of inline scripts (whitespace already collapsed)."""
    text = CLOSE_MSG_RE.sub("", text)
    text = ERROR_REPORT_RE.sub("", text)
    text = RANGE_MAX_RE.sub(r"\1<NOW>\2", text)
    text = re.sub(r"\)\s+\.replace\(", ").replace(", text)

    def jquery_ui(match):
        try:
            data = json.loads(match.group(1))
        except ValueError:
            return match.group()
        for key in JQUERY_UI_LOCALE_KEYS & data.keys():
            data[key] = "<DATE_FORMAT>"
        data.pop("hour_names", None)  # Tracjo's only
        return "var jquery_ui=" + json.dumps(data, sort_keys=True) + ";"

    return JQUERY_UI_RE.sub(jquery_ui, text)


def is_date_picker(node):
    return bool(re.search(r"\btrac-date(time)?picker\b", node.attrs.get("class") or ""))


# -- Document trees -------------------------------------------------------


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)


class TreeBuilder(HTMLParser):
    """Builds a `Node` tree; ``xml=True`` treats no element as void."""

    def __init__(self, xml=False):
        super().__init__(convert_charrefs=True)
        self.void = set() if xml else HTML_VOID
        self.root = Node("#document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        closes = SELF_CLOSING_SIBLINGS.get(tag)
        if closes and self.stack[-1].tag in closes:
            self.stack.pop()
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.void:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        children = self.stack[-1].children
        if children and isinstance(children[-1], str):
            children[-1] += data
        else:
            children.append(data)

    def handle_decl(self, decl):
        self.root.children.append(Node("!" + decl.split()[0].lower()))


def parse(text, xml=False):
    builder = TreeBuilder(xml=xml)
    builder.feed(text)
    builder.close()
    return builder.root


def attributes(node, scope):
    parts = []
    for name in sorted(node.attrs):
        value = node.attrs[name]
        if name in BOOLEAN_ATTRS:
            parts.append(name)
            continue
        value = " ".join((value or "").split())
        if name == "class":
            if not value:
                continue
            value = " ".join(sorted(value.split()))
        elif name in ("title", "size") and is_date_picker(node):
            value = "<DATE_FORMAT>"
        elif name == "value" and node.attrs.get("id") == "newsid":
            value = "<SESSION>"
        elif name == "lang" or (node.tag == "html" and name == "xml:lang"):
            value = re.split("[-_]", value)[0]
        parts.append(f'{name}="{normalize_text(value, scope)}"')
    return (" " + " ".join(parts)) if parts else ""


def text_of(node):
    return "".join(c if isinstance(c, str) else text_of(c) for c in node.children)


def render_tree(root, page_scope=()):
    """Write a tree as normalized lines."""
    lines = []

    def text_line(text, node, scope):
        text = normalize_text(" ".join(text.split()), scope)
        if node is not None and node.tag == "language":
            text = re.split("[-_]", text)[0]
        if node is not None and "hint" in (node.attrs.get("class") or ""):
            text = DATE_HINT_RE.sub(r"\1 <DATE_FORMAT>", text)
        return text

    def walk(node, depth, scope, preserve):
        indent = "  " * depth
        for child in node.children:
            if isinstance(child, str):
                if preserve:
                    text_lines = [line.rstrip() for line in child.split("\n")]
                    while text_lines and not text_lines[0]:
                        text_lines.pop(0)
                    while text_lines and not text_lines[-1]:
                        text_lines.pop()
                    for line in text_lines:
                        lines.append(f"{indent}| {normalize_text(line, scope)}")
                else:
                    text = text_line(child, node, scope)
                    if text:
                        lines.append(f'{indent}"{text}"')
                continue
            if child.tag == "input" and child.attrs.get("name") in TOKEN_INPUTS:
                continue
            if " ".join(text_of(child).split()) == PYTZ_HINT:
                continue
            child_scope = scope
            if child.attrs.get("id") == "footer" or child.tag == "generator":
                child_scope = (*scope, "generator")
            head = f"{indent}<{child.tag}{attributes(child, child_scope)}>"
            if child.tag == "script" and child.children:
                text = normalize_script(" ".join(text_of(child).split()))
                lines.append(head)
                if text:
                    lines.append(f"{indent}  {{{normalize_text(text, child_scope)}}}")
                continue
            if (
                child.tag == "select"
                and child.attrs.get("name") in ZONE_AND_LANGUAGE_SELECTS
            ):
                lines.append(head)
                lines.append(f"{indent}  <OPTIONS>")
                continue
            only_text = (
                len(child.children) == 1
                and isinstance(child.children[0], str)
                and child.tag not in PRESERVE_SPACE
            )
            if only_text:
                text = text_line(child.children[0], child, child_scope)
                lines.append(f'{head} "{text}"' if text else head)
            else:
                lines.append(head)
                walk(
                    child,
                    depth + 1,
                    child_scope,
                    preserve or child.tag in PRESERVE_SPACE,
                )

    walk(root, 0, tuple(page_scope), False)
    return lines


def normalize_lines(text):
    """Normalizations of text documents (CSV, TSV, diffs, plain text)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    result = []
    for line in lines:
        scope = ("generator",) if line.startswith("# Generated by ") else ()
        line = normalize_text(line.rstrip(), scope).replace('"<DATE>"', "<DATE>")
        result.append(line)
    return result


# -- HTTP -----------------------------------------------------------------


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class Response:
    status: int
    content_type: str
    location: str
    body: bytes

    @property
    def text(self):
        charset = "utf-8"
        match = re.search(r"charset=([\w-]+)", self.content_type, re.I)
        if match:
            charset = match.group(1)
        return self.body.decode(charset, "replace")

    @property
    def is_redirect(self):
        return self.status in (301, 302, 303, 307, 308)


class Site:
    """One visitor of a site, logged in or anonymous."""

    def __init__(self, base):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()
        )

    def get(self, path, headers=None, data=None):
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers or {}
        )
        for attempt in range(3):
            try:
                response = self.opener.open(request, timeout=60)
                break
            except urllib.error.HTTPError as error:
                response = error
                break
            except ConnectionError, urllib.error.URLError:
                # A development server restarting (its autoreloader).
                if attempt == 2:
                    raise
                time.sleep(2)
        body = response.read()
        location = response.headers.get("Location", "")
        if location:
            parsed = urllib.parse.urlsplit(location)
            location = parsed.path + ("?" + parsed.query if parsed.query else "")
        return Response(
            response.status,
            response.headers.get("Content-Type", ""),
            location,
            body,
        )

    def login_trac(self, user, password):
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        response = self.get("/login", {"Authorization": f"Basic {token}"})
        if not response.is_redirect:
            raise SystemExit(f"Trac login failed: {response.status}")

    def login_tracjo(self, user, password):
        form = self.get("/login").text
        match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form)
        if not match:
            raise SystemExit("Tracjo login form not found")
        data = urllib.parse.urlencode(
            {
                "csrfmiddlewaretoken": match.group(1),
                "username": user,
                "password": password,
                "next": "/",
            }
        ).encode()
        response = self.get("/login", {"Referer": self.base + "/login"}, data)
        if not response.is_redirect:
            raise SystemExit(f"Tracjo login failed: {response.status}")


# -- Comparison -----------------------------------------------------------


def document_lines(page, response):
    """The normalized lines of a response."""
    lines = [f"status: {response.status}"]
    if response.is_redirect:
        return [*lines, "location: " + normalize_text(response.location)]
    content_type = response.content_type.replace(" ", "").lower()
    lines.append("content-type: " + content_type)
    if page.kind == "binary":
        if "zip" not in content_type:
            lines.append(f"sha256: {hashlib.sha256(response.body).hexdigest()}")
        return lines
    if page.kind == "text" or not ("html" in content_type or "xml" in content_type):
        return lines + normalize_lines(response.text)
    scope = ("generator",) if page.path.startswith("/about") else ()
    xml = page.kind == "xml" or "html" not in content_type
    return lines + render_tree(parse(response.text, xml=xml), scope)


def slug(text):
    return re.sub(r"\W+", "-", text).strip("-").lower()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--trac", default="http://127.0.0.1:8012", help="Trac site")
    parser.add_argument("--tracjo", default="http://127.0.0.1:8013", help="Tracjo site")
    parser.add_argument("--user", default="admin", help="administrator to log in as")
    parser.add_argument("--password", default="admin")
    parser.add_argument("--trac-env", help="directory of the Trac environment")
    parser.add_argument("--tracjo-env", help="directory of the Tracjo environment")
    parser.add_argument(
        "--as",
        dest="visitors",
        choices=["anonymous", "admin", "all"],
        default="all",
        help="compare as anonymous, as the administrator, or both (default)",
    )
    parser.add_argument("--only", help="only the pages whose name or path matches")
    parser.add_argument("--context", type=int, default=2, help="diff context lines")
    parser.add_argument(
        "--max-lines", type=int, default=200, help="diff lines shown per page"
    )
    parser.add_argument("--summary", action="store_true", help="one line per page")
    parser.add_argument("--out", type=Path, help="save the normalized documents there")
    parser.add_argument("--list-pages", action="store_true")
    parser.add_argument("--list-normalizations", action="store_true")
    args = parser.parse_args(argv)

    if args.list_normalizations:
        for name, text in NORMALIZATIONS:
            print(f"- {name}: {text}")
        return 0
    pages = [
        page
        for page in PAGES
        if not args.only
        or re.search(args.only, page.name)
        or re.search(args.only, page.path)
    ]
    if args.list_pages:
        for page in pages:
            print(f"{page.name:40} {page.path}")
        return 0

    SUBSTITUTIONS[:] = [
        (re.compile(re.escape(base.rstrip("/"))), "<SITE>")
        for base in (args.trac, args.tracjo)
    ] + [
        (re.compile(re.escape(str(Path(env).resolve()))), "<ENV>")
        for env in (args.trac_env, args.tracjo_env)
        if env
    ]
    visitors = [ANON, ADMIN] if args.visitors == "all" else [args.visitors]
    total = differing = 0
    for visitor in visitors:
        trac, tracjo = Site(args.trac), Site(args.tracjo)
        if visitor == ADMIN:
            trac.login_trac(args.user, args.password)
            tracjo.login_tracjo(args.user, args.password)
        for page in pages:
            if visitor not in page.users:
                continue
            total += 1
            documents = []
            for site in (trac, tracjo):
                response = site.get(page.path)
                documents.append(document_lines(page, response))
                if response.is_redirect and response.location.startswith("/"):
                    site.get(response.location)  # as a browser would
            left, right = documents
            diff = list(
                difflib.unified_diff(
                    left, right, "trac", "tracjo", n=args.context, lineterm=""
                )
            )[2:]
            changed = sum(1 for line in diff if line[:1] in "+-")
            if args.out:
                base = args.out / visitor / slug(page.name)
                base.parent.mkdir(parents=True, exist_ok=True)
                base.with_suffix(".trac.txt").write_text("\n".join(left) + "\n")
                base.with_suffix(".tracjo.txt").write_text("\n".join(right) + "\n")
                base.with_suffix(".diff").write_text("\n".join(diff) + "\n")
            status = left[0].split()[1] + "/" + right[0].split()[1]
            differing += bool(changed)
            label = f"[{visitor}] {page.name} ({page.path}) {status}"
            note = f" [known: {page.note}]" if page.note and changed else ""
            if args.summary or not changed:
                result = f"{changed} lines differ" if changed else "same"
                print(f"{label}: {result}{note}")
                continue
            print(f"=== {label}: {changed} lines differ{note}")
            for line in diff[: args.max_lines]:
                print(line)
            if len(diff) > args.max_lines:
                print(f"... {len(diff) - args.max_lines} more lines")
            print()
    print(f"{differing} of {total} pages differ.")
    return 1 if differing else 0


if __name__ == "__main__":
    sys.exit(main())
