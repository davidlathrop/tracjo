"""Import Trac's message catalogs into Tracjo.

Usage, from the root of the repository::

    uv run python scripts/import_trac_catalogs.py [path/to/Trac-1.6]
        [--locale LOCALE ...] [--no-compile]
    uv run python scripts/import_trac_catalogs.py --coverage fr [--list-missing]

The Trac sources default to ``../Trac-1.6``, next to this repository. The
compiled catalogs (``django.mo``) are committed with their sources.

Trac keeps its translations in ``trac/locale/<locale>/LC_MESSAGES/``:
``messages.po`` for the code and the templates, ``tracini.po`` for the
documentation of the configuration options and ``messages-js.po`` for the
JavaScript (already compiled into ``tracjo/web/static/common/js/messages/``,
so it is not imported here). Tracjo has a single gettext domain, Django's
``django``, so for every locale this script merges ``messages.po`` and
``tracini.po`` into ``tracjo/locale/<locale>/LC_MESSAGES/django.po``:

- the header (with its ``Plural-Forms``) and the copyright and translator
  comments come from ``messages.po``; ``Language`` is set to the name of the
  Django locale;
- entries keep their flags (``python-format``, ``fuzzy``), their plural
  forms, their extracted and translator comments and the previous message
  id of fuzzy entries; fuzzy entries stay fuzzy (gettext ignores them);
- source references are dropped: they point to Trac's files;
- obsolete entries (``#~``) are dropped;
- a message id present in both catalogs keeps the best translation: a
  translated one over a fuzzy one over none, ``messages.po`` first.

Then each catalog is compiled with GNU gettext's ``msgfmt --check-format``,
as ``django-admin compilemessages`` does. Entries whose translation does not
pass the check (a placeholder renamed or missing in the translation) are
marked fuzzy and listed, so that they are not used. ``--no-compile`` skips
this step; the catalogs can then be compiled with ``cd tracjo && uv run
django-admin compilemessages`` (run from ``tracjo/``, otherwise Django
also walks ``.venv``).

Locale names: Django names its locale directories ``pt_BR``, ``en_GB``,
``es_AR``... as Trac does, with two exceptions: Chinese is ``zh_Hans``
(simplified, Trac's ``zh_CN``) and ``zh_Hant`` (traditional, Trac's
``zh_TW``); Django maps the ``zh-cn`` and ``zh-tw`` language codes that
browsers send to those. Trac's ``en_US`` catalog has no translations
(English is the language of the message ids), so no catalog is written for
it: English is Django's ``en``.

``--coverage LOCALE`` measures instead how many of Tracjo's message ids
have a translation in the converted catalog of a (Trac) locale, and
classifies the others; ``--list-missing`` lists them with their location.
Tracjo's message ids are gathered as they are looked up at run time,
including Trac's keywords (``N_``, ``tag_``, ``tagn_``, ``cleandoc_``) and
the option documentation, which Django's ``makemessages`` does not know:
do not run ``makemessages`` on these catalogs, it would declare obsolete
what it does not find.

Only the standard library and GNU gettext (``msgfmt``, and ``xgettext``
for ``--coverage``) are needed.
"""

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALE_DIR = ROOT / "tracjo" / "locale"
DEFAULT_TRAC = ROOT.parent / "Trac-1.6"

#: Trac locales whose Django locale directory is named differently.
LOCALE_MAP = {"zh_CN": "zh_Hans", "zh_TW": "zh_Hant"}

#: The catalogs merged into ``django.po``, by order of precedence.
DOMAINS = ("messages", "tracini")

WIDTH = 76


# -- reading and writing .po files


@dataclass
class Entry:
    msgid: str = ""
    msgid_plural: str | None = None
    msgctxt: str | None = None
    #: The translation, or the list of plural translations.
    msgstr: str | list[str] = ""
    comments: list[str] = field(default_factory=list)  # "# ..."
    extracted: list[str] = field(default_factory=list)  # "#. ..."
    references: list[str] = field(default_factory=list)  # "#: ..."
    flags: list[str] = field(default_factory=list)  # "#, ..."
    previous: list[str] = field(default_factory=list)  # "#| ..." (raw)
    obsolete: bool = False

    @property
    def key(self):
        return self.msgctxt, self.msgid

    @property
    def fuzzy(self):
        return "fuzzy" in self.flags

    @property
    def translated(self):
        """Whether gettext uses this entry: translated and not fuzzy."""
        if self.fuzzy or not self.msgid:
            return False
        if isinstance(self.msgstr, list):
            return all(self.msgstr)
        return bool(self.msgstr)

    def rank(self):
        """Order of preference between duplicates (higher is better)."""
        if self.translated:
            return 2
        strings = self.msgstr if isinstance(self.msgstr, list) else [self.msgstr]
        return 1 if any(strings) else 0


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "a": "\a"}
_escape_re = re.compile(r"\\(.)")
_keyword_re = re.compile(r"^(msgctxt|msgid_plural|msgid|msgstr(?:\[(\d+)\])?)\s+(.*)$")


def _unquote(text, filename, lineno):
    text = text.strip()
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        raise ValueError(f"{filename}:{lineno}: expected a quoted string")
    return _escape_re.sub(lambda m: _ESCAPES.get(m.group(1), m.group(0)), text[1:-1])


def read_po(path):
    """Return the entries of a .po file, the header first."""
    entries = []
    entry = Entry()
    target = None  # (attribute, plural index) the next string continues
    seen_string = False

    def finish():
        nonlocal entry, target, seen_string
        if seen_string:
            entries.append(entry)
        entry, target, seen_string = Entry(), None, False

    for lineno, line in enumerate(path.read_text("utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            finish()
            continue
        if line.startswith("#~"):
            if not entry.obsolete and target is not None and target[0] == "msgstr":
                finish()
            entry.obsolete = True
            seen_string = True
            continue
        if line.startswith("#"):
            if target is not None and target[0] == "msgstr":
                finish()  # comments start the next entry
            kind, text = line[:2], line[2:].strip()
            if kind == "#.":
                entry.extracted.append(text)
            elif kind == "#:":
                entry.references.append(text)
            elif kind == "#,":
                entry.flags.extend(f for f in re.split(r"[,\s]+", text) if f)
            elif kind == "#|":
                entry.previous.append(line)
            else:
                entry.comments.append(line[1:].removeprefix(" "))
            continue
        if line.startswith('"'):
            if target is None:
                raise ValueError(f"{path}:{lineno}: unexpected string")
            text = _unquote(line, path, lineno)
            name, index = target
            if name == "msgstr" and index is not None:
                entry.msgstr[index] += text
            else:
                setattr(entry, name, getattr(entry, name) + text)
            continue
        match = _keyword_re.match(line)
        if not match:
            raise ValueError(f"{path}:{lineno}: cannot parse {line!r}")
        keyword, index, rest = match.groups()
        if keyword in ("msgctxt", "msgid") and target and target[0] == "msgstr":
            finish()
        text = _unquote(rest, path, lineno)
        seen_string = True
        if index is not None:
            index = int(index)
            if not isinstance(entry.msgstr, list):
                entry.msgstr = []
            entry.msgstr.extend([""] * (index + 1 - len(entry.msgstr)))
            entry.msgstr[index] = text
            target = ("msgstr", index)
        else:
            setattr(entry, keyword, text)
            target = (keyword, None)
    finish()
    return entries


def _escape(text):
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )


def _wrap(text, width):
    """Split `text` into chunks after newlines, and at spaces so that each
    escaped chunk fits in `width` columns."""
    chunks = []
    for line in re.split(r"(?<=\n)", text):
        if not line:
            continue
        current = ""
        for word in re.split(r"(?<= )", line):
            if current and len(_escape(current + word)) > width:
                chunks.append(current)
                current = word
            else:
                current += word
        if current:
            chunks.append(current)
    return chunks


def _format_string(keyword, text):
    prefix = f"{keyword} "
    if "\n" not in text[:-1] and len(prefix) + len(_escape(text)) + 2 <= WIDTH + 3:
        return [f'{prefix}"{_escape(text)}"']
    return [f'{prefix}""', *(f'"{_escape(chunk)}"' for chunk in _wrap(text, WIDTH))]


def format_entry(entry):
    lines = [f"# {c}" if c else "#" for c in entry.comments]
    lines += [f"#. {c}" for c in entry.extracted]
    lines += [f"#: {r}" for r in entry.references]
    if entry.flags:
        lines.append("#, " + ", ".join(entry.flags))
    lines += entry.previous
    if entry.msgctxt is not None:
        lines += _format_string("msgctxt", entry.msgctxt)
    lines += _format_string("msgid", entry.msgid)
    if entry.msgid_plural is not None:
        lines += _format_string("msgid_plural", entry.msgid_plural)
    if isinstance(entry.msgstr, list):
        for index, text in enumerate(entry.msgstr):
            lines += _format_string(f"msgstr[{index}]", text)
    else:
        lines += _format_string("msgstr", entry.msgstr)
    return lines


def write_po(path, entries):
    """Write `entries` to `path`; return the range of line numbers of each
    entry, for mapping msgfmt's messages back to entries."""
    lines, spans = [], []
    for entry in entries:
        start = len(lines) + 1
        lines += format_entry(entry)
        spans.append((start, len(lines), entry))
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), "utf-8")
    return spans


# -- merging


def parse_header(text):
    fields = {}
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if sep:
            fields[name.strip()] = value.strip()
    return fields


def format_header(fields):
    return "".join(f"{name}: {value}\n" for name, value in fields.items())


def merge_catalogs(trac_locale_dir, django_locale):
    """Return the entries of the merged catalog of a Trac locale, the
    header first."""
    catalogs = []
    for domain in DOMAINS:
        path = trac_locale_dir / "LC_MESSAGES" / f"{domain}.po"
        if path.is_file():
            catalogs.append(read_po(path))
    if not catalogs:
        return None
    first = catalogs[0]
    if not first or first[0].msgid:
        raise ValueError(f"{trac_locale_dir}: messages.po has no header")
    header = first[0]
    fields = parse_header(header.msgstr)
    fields["Language"] = django_locale
    fields["Content-Type"] = "text/plain; charset=UTF-8"
    header.msgstr = format_header(fields)
    # A fuzzy header would be skipped by msgfmt, losing Plural-Forms.
    header.flags = [f for f in header.flags if f != "fuzzy"]
    header.comments = [
        *header.comments,
        "",
        "Converted for Tracjo from Trac's messages.po and tracini.po",
        "by scripts/import_trac_catalogs.py.",
    ]
    header.references = []

    merged = {}
    for catalog in catalogs:
        for entry in catalog:
            if entry.obsolete or not entry.msgid:
                continue
            entry.references = []
            if not entry.fuzzy:
                entry.previous = []
            known = merged.get(entry.key)
            if known is None or entry.rank() > known.rank():
                merged[entry.key] = entry
    return [header, *merged.values()]


# -- compiling


_msgfmt_line_re = re.compile(r"^.*?django\.po:(\d+):")


def compile_catalog(po_path, entries, spans, msgfmt):
    """Compile `po_path` into ``django.mo`` next to it, marking fuzzy the
    entries that msgfmt rejects. Return the message ids marked fuzzy."""
    rejected = []
    for _attempt in range(5):
        result = subprocess.run(
            [msgfmt, "--check-format", "-o", po_path.with_suffix(".mo"), po_path],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return rejected
        bad_lines = {
            int(m.group(1))
            for m in map(_msgfmt_line_re.match, result.stderr.splitlines())
            if m
        }
        bad = [
            entry
            for start, end, entry in spans
            if entry.msgid
            and not entry.fuzzy
            and any(start <= n <= end for n in bad_lines)
        ]
        if not bad:
            raise RuntimeError(f"msgfmt failed on {po_path}:\n{result.stderr}")
        for entry in bad:
            entry.flags.append("fuzzy")
            rejected.append(entry.msgid)
        spans = write_po(po_path, entries)
    raise RuntimeError(f"msgfmt keeps failing on {po_path}:\n{result.stderr}")


# -- coverage of Tracjo's messages
#
# Django's makemessages does not know Trac's keywords (N_, tag_, tagn_,
# cleandoc_) nor the option documentation, so the message ids are gathered
# here as they are looked up at run time: Python calls from the syntax tree
# (cleandoc_ applying `inspect.cleandoc`, as Trac's extractor does),
# templates through Django's `templatize` and xgettext, as makemessages
# does, and option documentation from the option registry.

#: Translation functions: name -> (msgid index, plural index, context index).
PY_KEYWORDS = {
    "_": (0, None, None),
    "gettext": (0, None, None),
    "gettext_lazy": (0, None, None),
    "gettext_noop": (0, None, None),
    "N_": (0, None, None),
    "tag_": (0, None, None),
    "tgettext": (0, None, None),
    "cleandoc_": (0, None, None),
    "ngettext": (0, 1, None),
    "ngettext_lazy": (0, 1, None),
    "tagn_": (0, 1, None),
    "tngettext": (0, 1, None),
    "pgettext": (1, None, 0),
    "pgettext_lazy": (1, None, 0),
    "npgettext": (1, 2, 0),
    "npgettext_lazy": (1, 2, 0),
}

TEMPLATE_SUFFIXES = (".html", ".txt", ".rss", ".xml")


@dataclass
class Message:
    msgid: str
    msgctxt: str | None = None
    msgid_plural: str | None = None
    kind: str = "python"
    locations: set = field(default_factory=set)

    @property
    def key(self):
        return self.msgctxt, self.msgid


def _source_files(root, suffixes):
    for path in sorted((root / "tracjo").rglob("*")):
        parts = path.relative_to(root).parts
        if "tests" in parts or "migrations" in parts or "__pycache__" in parts:
            continue
        if path.suffix in suffixes and path.is_file():
            yield path


def _add(messages, message, location):
    known = messages.setdefault(message.key, message)
    known.locations.add(location)


def _extract_python(root, messages):
    import ast

    from tracjo.utils.text import cleandoc

    for path in _source_files(root, (".py",)):
        tree = ast.parse(path.read_text("utf-8"), str(path))
        relpath = path.relative_to(root)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None)
            if name not in PY_KEYWORDS:
                continue

            def arg(index, node=node):
                if index is None or index >= len(node.args):
                    return None
                value = node.args[index]
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
                return None

            msgid_index, plural_index, context_index = PY_KEYWORDS[name]
            msgid = arg(msgid_index)
            if not msgid:
                continue
            if name == "cleandoc_":
                msgid = cleandoc(msgid)
            message = Message(msgid, arg(context_index), arg(plural_index))
            _add(messages, message, f"{relpath}:{node.lineno}")


#: Tracjo's ``{% gettext %}`` and ``{% ngettext %}`` tags (``wiki`` library),
#: for Trac's messages with ``%(name)d`` placeholders.
_gettext_tag_re = re.compile(
    r"""\{%\s*(gettext|ngettext)\s+(?P<q1>['"])(?P<msgid>.*?)(?P=q1)"""
    r"""(?:\s+(?P<q2>['"])(?P<plural>.*?)(?P=q2))?"""
)


def _extract_template_tags(path, relpath, messages):
    text = path.read_text("utf-8")
    for match in _gettext_tag_re.finditer(text):
        plural = match.group("plural") if match.group(1) == "ngettext" else None
        message = Message(match.group("msgid"), None, plural, "template")
        lineno = text.count("\n", 0, match.start()) + 1
        _add(messages, message, f"{relpath}:{lineno}")


def _extract_templates(root, messages, xgettext):
    import tempfile

    from django.utils.translation.template import templatize

    with tempfile.TemporaryDirectory() as tmp:
        sources = {}
        for index, path in enumerate(_source_files(root, TEMPLATE_SUFFIXES)):
            if "templates" not in path.parts:
                continue
            converted = Path(tmp) / f"t{index}.py"
            converted.write_text(templatize(path.read_text("utf-8"), str(path)))
            sources[converted.name] = path.relative_to(root)
            _extract_template_tags(path, path.relative_to(root), messages)
        pot = Path(tmp) / "templates.pot"
        subprocess.run(
            [
                xgettext,
                "--language=Python",
                "--from-code=UTF-8",
                "--keyword=gettext_noop",
                "--keyword=gettext_lazy",
                "--keyword=ngettext_lazy:1,2",
                "--keyword=pgettext:1c,2",
                "--keyword=npgettext:1c,2,3",
                "--keyword=pgettext_lazy:1c,2",
                "--keyword=npgettext_lazy:1c,2,3",
                f"--output={pot}",
                *sorted(sources),
            ],
            cwd=tmp,
            check=True,
        )
        for entry in read_po(pot)[1:]:
            message = Message(
                entry.msgid, entry.msgctxt, entry.msgid_plural, "template"
            )
            for reference in entry.references:
                for ref in reference.split():
                    name, _sep, line = ref.partition(":")
                    _add(messages, message, f"{sources[name]}:{line}")


def _extract_options(messages):
    from tracjo.core.config import ConfigSection, Option

    for (section, name), option in Option.registry.items():
        if option.__doc__:
            message = Message(option.__doc__, kind="option")
            _add(messages, message, f"[{section}] {name}")
    for name, section in ConfigSection.registry.items():
        if section.__doc__:
            _add(messages, Message(section.__doc__, kind="option"), f"[{name}]")


def extract_tracjo_messages(xgettext):
    """Return Tracjo's messages, by ``(msgctxt, msgid)``."""
    import os

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tracjo.conf.test_settings")
    import django

    django.setup()
    messages = {}
    _extract_python(ROOT, messages)
    _extract_templates(ROOT, messages, xgettext)
    _extract_options(messages)
    return messages


def _squeeze(text):
    return " ".join(text.split())


_placeholder_re = re.compile(r"%\((\w+)\)")


def django_catalog(django_locale):
    """Return the message ids that Django's own catalogs translate."""
    import gettext

    import django

    msgids = set()
    django_dir = Path(django.__file__).parent
    for path in django_dir.rglob(f"locale/{django_locale}/LC_MESSAGES/django.mo"):
        with path.open("rb") as mo:
            for key in gettext.GNUTranslations(mo)._catalog:
                msgids.add(key[0] if isinstance(key, tuple) else key)
    return msgids


def classify(message, catalog, by_shape, msgids):
    """Return why `message` has no translation in `catalog`."""
    import difflib

    entry = catalog.get(message.key)
    if entry is not None:
        return "fuzzy in the catalog" if entry.fuzzy else "untranslated in the catalog"
    shape = _placeholder_re.sub("%()", _squeeze(message.msgid))
    if _squeeze(message.msgid) in by_shape["squeezed"]:
        return "white-space differs"
    if shape in by_shape["placeholders"]:
        return "placeholder names differ"
    if shape.replace("Tracjo", "Trac") in by_shape["placeholders"]:
        return "Tracjo instead of Trac"
    if difflib.get_close_matches(message.msgid, msgids, n=1, cutoff=0.8):
        return "edited"
    return "not in Trac"


def report_coverage(locale, list_missing):
    xgettext = shutil.which("xgettext")
    if not xgettext:
        sys.exit("xgettext (GNU gettext) not found")
    django_locale = LOCALE_MAP.get(locale, locale)
    po_path = LOCALE_DIR / django_locale / "LC_MESSAGES" / "django.po"
    catalog = {entry.key: entry for entry in read_po(po_path)[1:]}
    by_shape = {"squeezed": {}, "placeholders": {}}
    for entry in catalog.values():
        by_shape["squeezed"][_squeeze(entry.msgid)] = entry
        shape = _placeholder_re.sub("%()", _squeeze(entry.msgid))
        by_shape["placeholders"][shape] = entry
    msgids = [entry.msgid for entry in catalog.values()]

    messages = extract_tracjo_messages(xgettext)
    from_django = django_catalog(django_locale)
    by_kind = {}
    missing = {}
    for message in messages.values():
        entry = catalog.get(message.key)
        ok = entry is not None and entry.translated
        counts = by_kind.setdefault(message.kind, [0, 0])
        counts[0] += 1
        counts[1] += ok
        if not ok:
            reason = classify(message, catalog, by_shape, msgids)
            if reason == "not in Trac" and message.msgid in from_django:
                reason = "translated by Django"
            missing.setdefault(reason, []).append(message)

    total = sum(n for n, _ok in by_kind.values())
    translated = sum(ok for _n, ok in by_kind.values())
    print(f"Tracjo messages translated in {django_locale}/django.po:")
    for kind, (n, ok) in sorted(by_kind.items()):
        print(f"  {kind:10} {ok:5} / {n:5}  ({100 * ok / n:.1f}%)")
    print(
        f"  {'total':10} {translated:5} / {total:5}  ({100 * translated / total:.1f}%)"
    )
    with_django = translated + len(missing.get("translated by Django", ()))
    print(
        f"  with Django's own catalogs: {with_django} / {total}"
        f"  ({100 * with_django / total:.1f}%)"
    )
    print("Messages without a translation, by reason:")
    for reason, items in sorted(missing.items(), key=lambda item: -len(item[1])):
        print(f"  {reason:28} {len(items):5}")
    if list_missing:
        for reason, items in sorted(missing.items()):
            print(f"\n== {reason}")
            for message in sorted(items, key=lambda m: sorted(m.locations)[0]):
                where = ", ".join(sorted(message.locations)[:3])
                print(f"{where}\n    {message.msgid[:160]!r}")


# -- command line


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert Trac's message catalogs into Tracjo's.",
    )
    parser.add_argument(
        "trac", nargs="?", type=Path, default=DEFAULT_TRAC, help="Trac sources"
    )
    parser.add_argument(
        "--locale",
        action="append",
        help="Trac locale to import (repeatable; default: all)",
    )
    parser.add_argument(
        "--no-compile", action="store_true", help="do not compile the catalogs"
    )
    parser.add_argument(
        "--coverage",
        metavar="LOCALE",
        help="instead of importing, measure how many of Tracjo's messages "
        "have a translation in the imported catalog of LOCALE",
    )
    parser.add_argument(
        "--list-missing",
        action="store_true",
        help="with --coverage, list the messages without a translation",
    )
    args = parser.parse_args(argv)

    if args.coverage:
        report_coverage(args.coverage, args.list_missing)
        return 0

    trac_locales = args.trac / "trac" / "locale"
    if not trac_locales.is_dir():
        parser.error(f"{trac_locales} is not a directory")
    msgfmt = None if args.no_compile else shutil.which("msgfmt")
    if not args.no_compile and not msgfmt:
        parser.error("msgfmt (GNU gettext) not found; use --no-compile")

    locales = sorted(
        path.name
        for path in trac_locales.iterdir()
        if (path / "LC_MESSAGES" / "messages.po").is_file()
    )
    if args.locale:
        unknown = set(args.locale) - set(locales)
        if unknown:
            parser.error(f"unknown locales: {', '.join(sorted(unknown))}")
        locales = [locale for locale in locales if locale in args.locale]

    print(f"{'Trac':8} {'Django':8} {'translated':>10} {'fuzzy':>6} {'empty':>6}")
    for locale in locales:
        django_locale = LOCALE_MAP.get(locale, locale)
        entries = merge_catalogs(trac_locales / locale, django_locale)
        messages = entries[1:]
        translated = sum(entry.translated for entry in messages)
        if not translated:
            print(f"{locale:8} {'-':8} no translations, skipped")
            continue
        po_path = LOCALE_DIR / django_locale / "LC_MESSAGES" / "django.po"
        spans = write_po(po_path, entries)
        rejected = []
        if msgfmt:
            rejected = compile_catalog(po_path, entries, spans, msgfmt)
        translated = sum(entry.translated for entry in messages)
        fuzzy = sum(entry.fuzzy for entry in messages)
        empty = len(messages) - translated - fuzzy
        print(f"{locale:8} {django_locale:8} {translated:10} {fuzzy:6} {empty:6}")
        for msgid in rejected:
            print(f"    rejected by msgfmt, marked fuzzy: {msgid!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
