from pathlib import Path

import pytest

from tracjo.mimeview.api import Mimeview
from tracjo.mimeview.patch import PatchRenderer
from tracjo.web.chrome import web_context
from tracjo.web.testing import MockRequest

pytestmark = pytest.mark.django_db


def load_expected(filename):
    """Read a file of expected outputs: each one follows a ``# name``
    line."""
    expected = {}
    testcase = []
    path = Path(__file__).with_name(filename)
    with path.open(encoding="utf-8") as f:
        for line in f.readlines():
            if line.startswith("#"):
                expected[line[1:].strip()] = testcase = []
            else:
                testcase.append(line.rstrip())
    return expected


@pytest.fixture(scope="module")
def patch_html():
    return load_expected("patch.data")


@pytest.fixture
def context():
    return web_context(MockRequest())


@pytest.fixture
def patch():
    return PatchRenderer()


def _test(patch_html, expected_id, result):
    expected = patch_html[expected_id]
    result = result.splitlines()
    for exp, res in zip(expected, result, strict=False):
        assert res == exp
    assert len(result) == len(expected)


# -- Trac's PatchRendererTestCase


def test_simple(patch, context, patch_html):
    """
    Simple patch rendering
    """
    result = patch.render(
        context,
        None,
        """
--- README.orig 2006-10-27 14:42:04.062500000 +0200
+++ README      2006-10-27 14:42:28.125000000 +0200
@@ -1,5 +1,5 @@
 ----
-base
-base
-base
+be
+the base
+base modified
 .
""",
    )
    assert result
    _test(patch_html, "simple", result)


def test_no_newline_in_base(patch, context, patch_html):
    """
    Simple regression test for #4027 ("No newline at end of file")
    """
    result = patch.render(
        context,
        None,
        r"""
--- nonewline   2006-10-27 08:36:48.453125000 +0200
+++ newline     2006-10-27 08:36:57.187500000 +0200
@@ -1 +1 @@
-ONELINE
\ No newline at end of file
+ONELINE
""",
    )
    assert result
    _test(patch_html, "no_newline_in_base", result)


def test_no_newline_in_changed(patch, context, patch_html):
    """
    Another simple regression test for #4027 ("No newline at end of file")
    """
    result = patch.render(
        context,
        None,
        r"""
--- newline     2006-10-27 08:36:57.187500000 +0200
+++ nonewline   2006-10-27 08:36:48.453125000 +0200
@@ -1 +1 @@
-ONELINE
+ONELINE
\ No newline at end of file
""",
    )
    assert result
    _test(patch_html, "no_newline_in_changed", result)


def test_diff_to_hdf_expandtabs(patch):
    """Regression test related to #4557"""
    changes = patch._diff_to_hdf(
        ["--- hello.c 1", "+++ hello.c 2", "@@ -1 +1 @@", "-aa\tb", "+aaxb"], 8
    )
    assert str(changes[0]["diffs"][0][0]["base"]["lines"][0]) == (
        "aa<del>&nbsp; &nbsp; &nbsp; </del>b"
    )
    assert str(changes[0]["diffs"][0][0]["changed"]["lines"][0]) == "aa<ins>x</ins>b"


def test_diff_to_hdf_leading_ws(patch):
    """Regression test related to #5795"""
    changes = patch._diff_to_hdf(
        ["--- hello.c 1", "+++ hello.c 2", "@@ -1 +1 @@", "-*a", "+ *a"], 8
    )
    assert str(changes[0]["diffs"][0][0]["base"]["lines"][0]) == "<del></del>*a"
    assert str(changes[0]["diffs"][0][0]["changed"]["lines"][0]) == (
        "<ins>&nbsp;</ins>*a"
    )


def test_range_information_with_no_lines(patch, context, patch_html):
    result = patch.render(
        context,
        None,
        """
Index: filename.txt
===================================================================
--- filename.txt
+++ filename.txt
@@ -14,7 +14,7 @@
""",
    )
    assert result
    _test(patch_html, "range_information_with_no_lines", result)


# -- not covered by Trac's tests

GIT_PATCH = """\
From 0123456789abcdef Mon Sep 17 00:00:00 2001
Subject: [PATCH] Sample <change>

diff --git a/src/hello.c b/src/hello.c
index 8f3a..1e5c 100644
--- a/src/hello.c
+++ b/src/hello.c
@@ -1,3 +1,4 @@ int main()
 #include <stdio.h>
+#include <stdlib.h>

 int x;
@@ -10,2 +11,1 @@
 return 0;
-}
diff --git a/new.txt b/new.txt
new file mode 100644
--- /dev/null
+++ b/new.txt
@@ -0,0 +1 @@
+new
"""


def test_render_through_mimeview(context):
    """The renderer is the one chosen for patches, and its style sheet
    and script are added to the page."""
    mimeview = Mimeview()
    assert mimeview.get_mimetype("fix.patch") == "text/x-diff; charset=utf-8"
    assert PatchRenderer().get_quality_ratio("text/x-patch") == 8
    assert PatchRenderer().get_quality_ratio("text/plain") == 0

    result = mimeview.render(context, "text/x-diff", GIT_PATCH.encode(), "fix.patch")
    assert hasattr(result, "__html__")
    assert result.startswith('\n<div class="diff">')
    links = context.req.chrome["links"]["stylesheet"]
    assert "/chrome/common/css/diff.css" in [link["href"] for link in links]
    scripts = context.req.chrome["scripts"]
    assert "/chrome/common/js/diff.js" in [s["attrs"]["src"] for s in scripts]


def test_render_git_patch(patch, context):
    result = patch.render(context, "text/x-diff", GIT_PATCH)
    # the lines before the first file are its comments
    assert (
        "<pre>From 0123456789abcdef Mon Sep 17 00:00:00 2001\n"
        "Subject: [PATCH] Sample &lt;change&gt;\n"
        "\n"
        "diff --git a/src/hello.c b/src/hello.c\n"
        "index 8f3a..1e5c 100644</pre>"
    ) in result
    assert "<a>src/hello.c</a>" in result
    assert '<th title="File a/src/hello.c">' in result
    assert "<em> int main()</em>" in result
    assert '<td class="l"><span>#include &lt;stdio.h&gt;</span></td>' in result
    assert (
        '<tr class="first last">\n'
        '            <th>&nbsp;</th><th>2</th><td class="r">'
        "<ins>#include &lt;stdlib.h&gt;</ins></td>"
    ) in result
    # the lines between two hunks are skipped
    assert (
        '<tbody class="skipped">\n'
        "          <tr>\n"
        '            <th><a href="#L10">&hellip;</a></th>\n'
        '            <th><a href="#L11">&hellip;</a></th>\n'
        "            <td>\n"
        "              <em></em>\n"
        "              &nbsp;\n"
        "            </td>\n"
        "          </tr>\n"
        "        </tbody>\n"
    ) in result
    assert (
        '<tbody class="rem">\n'
        "\n"
        '          <tr class="first last">\n'
        '            <th>11</th><th>&nbsp;</th><td class="l"><del>}</del></td>\n'
        "          </tr>\n"
        "        </tbody>\n"
    ) in result
    assert "<a>new file new.txt</a>" in result
    assert result.count('<li class="entry">') == 2


def test_diff_to_hdf_changes(patch):
    changes = patch._diff_to_hdf(GIT_PATCH.splitlines(), 8)
    assert [change["old"] for change in changes] == [
        {"path": "src/hello.c", "rev": "a/src/hello.c", "shortrev": "a"},
        {"path": "new file new.txt", "rev": "/dev/null", "shortrev": "-"},
    ]
    assert [change["new"] for change in changes] == [
        {"path": "src/hello.c", "rev": "b/src/hello.c", "shortrev": "b"},
        {"path": "new file new.txt", "rev": "b/new.txt", "shortrev": "+"},
    ]
    assert changes[0]["diffs_title"] == [" int main()", ""]
    assert [[block["type"] for block in group] for group in changes[0]["diffs"]] == [
        ["unmod", "add", "unmod"],
        ["unmod", "rem"],
    ]
    assert changes[0]["diffs"][1][1]["base"] == {"offset": 10, "lines": ["}"]}
    assert changes[1]["comments"] == (
        "diff --git a/new.txt b/new.txt\nnew file mode 100644"
    )
    assert changes[1]["binary"] is False


def test_diff_to_hdf_deleted_file_and_short_hunk(patch):
    changes = patch._diff_to_hdf(
        [
            "--- a/old.txt",
            "+++ /dev/null",
            "@@ -1,3 +0,0 @@",
            "-one",
            "@@ -7 +0,0 @@ title",
            "-seven",
        ],
        8,
    )
    assert changes[0]["old"] == {
        "path": "deleted file old.txt",
        "rev": "a/old.txt",
        "shortrev": "+",
    }
    assert changes[0]["new"]["shortrev"] == "-"
    assert changes[0]["diffs_title"] == [
        " (this hunk was shorter than expected)",
        " title",
    ]
    assert [[block["type"] for block in group] for group in changes[0]["diffs"]] == [
        ["rem"],
        ["rem"],
    ]


def test_diff_to_hdf_git_binary_patch(patch):
    changes = patch._diff_to_hdf(
        [
            "diff --git a/logo.png b/logo.png",
            "new file mode 100644",
            "index 0000000..1e5c8f3",
            "GIT binary patch",
            "literal 12",
            "TcmZQzU|?imU}9im00II60RR91",
            "",
            "literal 0",
            "HcmV?d00001",
            "",
        ],
        8,
    )
    assert len(changes) == 1
    change = changes[0]
    assert change["binary"] is True
    assert change["diffs"] == []
    assert change["old"] == {
        "path": "new file logo.png",
        "rev": "/dev/null 0000000",
        "shortrev": "-",
    }
    assert change["new"]["rev"] == "b/logo.png 1e5c8f3"
    assert change["comments"].endswith(
        "GIT binary patch\nliteral 12\nTcmZQzU|?imU}9im00II60RR91"
    )


def test_invalid_patches(patch, context):
    assert patch._diff_to_hdf(["--- a", "no plus line"], 8) is None
    assert patch._diff_to_hdf(["--- a", "+++ b", "@@ -1 +1 @@", "?what"], 8) is None
    # the "\" line comes before any line of a side
    assert patch._diff_to_hdf(["--- a", "+++ b", "@@ -1 +1 @@", "\\ No"], 8) is None
    assert patch._diff_to_hdf(["just some text"], 8) == []
    assert patch.render(context, "text/x-diff", "just some text") is None
    assert patch.render(context, "text/x-diff", "--- a\nno plus line") is None
    # nothing was added to the page
    links = context.req.chrome["links"]["stylesheet"]
    assert "/chrome/common/css/diff.css" not in [link["href"] for link in links]

    # the plain text renderer takes over
    rendered = Mimeview().render(context, "text/x-diff", "just some text")
    assert '<div class="code"><pre>' in str(rendered)
