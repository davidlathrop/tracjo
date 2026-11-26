"""Reference output of ``diff_div.html``.

``diff_div.data`` holds what Trac's own ``trac/templates/diff_div.html``
gives for the template data of `cases`: the template was rendered by
Jinja2 set up as Trac sets it up (``trac.util.text.jinja2env``).
``test_templates.py`` checks that Tracjo's template gives the same
output, whitespace included.

To produce the file again (Jinja2 is not a dependency of Tracjo)::

    uv run --with jinja2 python -m tracjo.mimeview.tests.diff_div_reference \\
        ../Trac-1.6/trac/templates

The property changes of an entry (``props``) are not part of the cases:
Trac renders them with translation blocks whose whitespace depends on its
translation functions.
"""

from pathlib import Path

from tracjo.versioncontrol.diff import diff_blocks

__all__ = ["cases"]

DATA_FILE = Path(__file__).with_name("diff_div.data")

OLD = [f"line {i}" for i in range(1, 31)]
NEW = list(OLD)
NEW[2] = "line three"  # a line replaced by another
NEW[9:11] = ["ten", "eleven", "eleven and a half <&>"]  # two lines by three
del NEW[20:24]  # four lines removed
NEW[24:24] = ["new a", "new b", "new c"]  # three lines added


def _diffs(context):
    return diff_blocks(list(OLD), list(NEW), context=context)


def cases():
    """Yield ``(name, data)`` pairs, `data` being template data for
    ``diff_div.html``."""
    plain = {"path": "trunk/file.txt", "rev": "1", "shortrev": "1"}
    linked_old = {
        **plain,
        "href": "/browser/trunk/file.txt?rev=1",
        "title": "Show revision 1",
    }
    linked_new = {
        "path": "trunk/file.txt",
        "rev": "2",
        "shortrev": "2",
        "href": "/browser/trunk/file.txt?rev=2",
        "title": "Show revision 2 & more",
    }
    # hunks with a line of context, and links to both files
    entry = {"diffs": _diffs(1), "props": [], "old": linked_old, "new": linked_new}
    # the whole files, without any link
    full = {
        "diffs": _diffs(None),
        "props": [],
        "old": plain,
        "new": {**plain, "rev": "2", "shortrev": "2"},
    }
    # hunks without context, with titles, a comment and a link of its own
    titled = {
        "diffs": _diffs(0),
        "diffs_title": [" first", "", " third <b>", "", ""],
        "props": [],
        "href": "/changeset/2/trunk/file.txt",
        "title": 'The "title"',
        "old": plain,
        "new": linked_new,
        "comments": "A comment <with> markup\nover two lines",
    }
    # entries with missing parts
    odd = [
        {
            "diffs": [],
            "props": [],
            "comments": "only a comment",
            "old": plain,
            "new": {"path": "", "rev": None, "shortrev": None},
        },
        {"diffs": [[]], "props": [], "old": plain, "new": plain},
        {"diffs": [], "props": [], "old": plain, "new": plain},
        {
            "diffs": _diffs(0)[:1],
            "props": [],
            "old": {
                "path": "a",
                "rev": None,
                "shortrev": None,
                "href": None,
                "title": None,
            },
            "new": {"path": "b"},
        },
    ]
    for style in ("inline", "sidebyside"):
        diff = {"style": style, "options": {}}
        yield (
            f"{style}_context",
            {"changes": [entry], "diff": diff, "longcol": "Revision", "shortcol": "r"},
        )
        yield (
            f"{style}_full",
            {
                "changes": [full, full],
                "diff": diff,
                "longcol": "File",
                "shortcol": "",
                "no_id": True,
            },
        )
        yield (
            f"{style}_titled",
            {
                "changes": [titled],
                "diff": diff,
                "longcol": "",
                "shortcol": None,
                "no_id": False,
            },
        )
        yield (
            f"{style}_odd",
            {"changes": odd, "diff": diff, "longcol": None, "shortcol": "r"},
        )
    yield (
        "no_changes",
        {"changes": [], "diff": {"style": "inline"}, "longcol": "File", "shortcol": ""},
    )


def render_with_trac(templates_dir):
    """Yield ``(name, output)`` pairs: the output of Trac's template for
    each of the `cases`."""
    import jinja2
    from django.utils.safestring import SafeData
    from markupsafe import Markup

    from tracjo.utils import presentation
    from tracjo.utils.html import html_attribute

    # As `trac.util.text.jinja2env`.
    jenv = jinja2.Environment(
        loader=jinja2.FileSystemLoader(templates_dir),
        variable_start_string="${",
        variable_end_string="}",
        line_statement_prefix="#",
        line_comment_prefix="##",
        trim_blocks=True,
        lstrip_blocks=True,
        extensions=["jinja2.ext.do", "jinja2.ext.i18n"],
        finalize=lambda v: "" if v is None else v,
        autoescape=True,
    )

    def htmlattr(d, autospace=True):  # trac.util.presentation.htmlattr_filter
        if not d:
            return ""
        attrs = []
        for key in sorted(d):
            val = d[key]
            if isinstance(val, jinja2.Undefined):
                val = None
            val = html_attribute(key, val)
            if val is not None:
                attrs.append(f'{key}="{val}"')
        rv = " ".join(attrs)
        if autospace and rv:
            rv = " " + rv
        return Markup(rv)

    jenv.filters["htmlattr"] = htmlattr
    jenv.globals.update(len=len, first_last=presentation.first_last)

    def to_markup(value):
        """Turn Django's safe strings into those of Jinja2."""
        if isinstance(value, SafeData):
            return Markup(str.__str__(value))
        if isinstance(value, dict):
            return {key: to_markup(item) for key, item in value.items()}
        if isinstance(value, list):
            return [to_markup(item) for item in value]
        return value

    template = jenv.get_template("diff_div.html")
    for name, data in cases():
        yield name, template.render(**to_markup(data))


def main(templates_dir):
    with DATA_FILE.open("w", encoding="utf-8") as f:
        for name, output in render_with_trac(templates_dir):
            f.write(f"# {name}\n{output}\n")
            print(name, len(output.splitlines()), "lines")


if __name__ == "__main__":
    import sys

    main(sys.argv[1])
