import textwrap

import pytest

from tracjo.versioncontrol import diff
from tracjo.web.testing import MockRequest


def get_opcodes(*args, **kwargs):
    for hunk in diff.get_filtered_hunks(*args, **kwargs):
        yield from hunk


def assert_exhausted(iterator):
    with pytest.raises(StopIteration):
        next(iterator)


# -- Trac's DiffTestCase


def testget_change_extent():
    assert diff.get_change_extent("xxx", "xxx") == (3, 0)
    assert diff.get_change_extent("", "xxx") == (0, 0)
    assert diff.get_change_extent("xxx", "") == (0, 0)
    assert diff.get_change_extent("xxx", "yyy") == (0, 0)
    assert diff.get_change_extent("xxx", "xyx") == (1, -1)
    assert diff.get_change_extent("xxx", "xyyyx") == (1, -1)
    assert diff.get_change_extent("xy", "xzz") == (1, 0)
    assert diff.get_change_extent("xyx", "xzzx") == (1, -1)
    assert diff.get_change_extent("xzzx", "xyx") == (1, -1)


def test_insert_blank_line():
    opcodes = get_opcodes(["A", "B"], ["A", "B", ""], ignore_blank_lines=0)
    assert next(opcodes) == ("equal", 0, 2, 0, 2)
    assert next(opcodes) == ("insert", 2, 2, 2, 3)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B"], ["A", "B", ""], ignore_blank_lines=1)
    assert next(opcodes) == ("equal", 0, 2, 0, 3)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A"], ["A", "B", ""], ignore_blank_lines=0)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("insert", 1, 1, 1, 3)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A"], ["A", "B", ""], ignore_blank_lines=1)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("insert", 1, 1, 1, 3)
    assert_exhausted(opcodes)


def test_delete_blank_line():
    opcodes = get_opcodes(["A", "B", ""], ["A", "B"], ignore_blank_lines=0)
    assert next(opcodes) == ("equal", 0, 2, 0, 2)
    assert next(opcodes) == ("delete", 2, 3, 2, 2)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B", ""], ["A", "B"], ignore_blank_lines=1)
    assert next(opcodes) == ("equal", 0, 3, 0, 2)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B", ""], ["A"], ignore_blank_lines=0)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("delete", 1, 3, 1, 1)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B", ""], ["A"], ignore_blank_lines=1)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("delete", 1, 3, 1, 1)
    assert_exhausted(opcodes)


def test_space_changes():
    opcodes = get_opcodes(["A", "B b"], ["A", "B  b"], ignore_space_changes=0)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("replace", 1, 2, 1, 2)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B b"], ["A", "B  b"], ignore_space_changes=1)
    assert next(opcodes) == ("equal", 0, 2, 0, 2)
    assert_exhausted(opcodes)


def test_space_changes_2():
    left = textwrap.dedent("""\
        try:
            try:
                func()
                commit()
            except:
                rollback()
        finally:
            cleanup()
        """)
    left = left.splitlines()
    right = textwrap.dedent("""\
        try:
            func()
            commit()
        except:
            rollback()
        finally:
            cleanup()
        """)
    right = right.splitlines()
    opcodes = get_opcodes(left, right, ignore_space_changes=0)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("replace", 1, 6, 1, 5)
    assert next(opcodes) == ("equal", 6, 8, 5, 7)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(left, right, ignore_space_changes=1)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("delete", 1, 2, 1, 1)
    assert next(opcodes) == ("equal", 2, 4, 1, 3)
    assert next(opcodes) == ("replace", 4, 5, 3, 4)
    assert next(opcodes) == ("equal", 5, 8, 4, 7)
    assert_exhausted(opcodes)


def test_case_changes():
    opcodes = get_opcodes(["A", "B b"], ["A", "B B"], ignore_case=0)
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("replace", 1, 2, 1, 2)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(["A", "B b"], ["A", "B B"], ignore_case=1)
    assert next(opcodes) == ("equal", 0, 2, 0, 2)
    assert_exhausted(opcodes)


def test_space_and_case_changes():
    opcodes = get_opcodes(
        ["A", "B b"], ["A", "B  B"], ignore_case=0, ignore_space_changes=0
    )
    assert next(opcodes) == ("equal", 0, 1, 0, 1)
    assert next(opcodes) == ("replace", 1, 2, 1, 2)
    assert_exhausted(opcodes)

    opcodes = get_opcodes(
        ["A", "B b"], ["A", "B  B"], ignore_case=1, ignore_space_changes=1
    )
    assert next(opcodes) == ("equal", 0, 2, 0, 2)
    assert_exhausted(opcodes)


def test_grouped_opcodes_context1():
    groups = diff.get_filtered_hunks(
        ["A", "B", "C", "D", "E", "F", "G", "H"],
        ["A", "B", "C", "d", "e", "f", "G", "H"],
        context=1,
    )
    group = next(groups)
    assert_exhausted(groups)
    assert group[0] == ("equal", 2, 3, 2, 3)
    assert group[1] == ("replace", 3, 6, 3, 6)
    assert group[2] == ("equal", 6, 7, 6, 7)


def test_grouped_opcodes_context1_ignorecase():
    old = ["A", "B", "C", "D", "E", "F", "G", "H"]
    new = ["X", "B", "C", "d", "e", "f", "G", "Y"]
    groups = diff.get_filtered_hunks(old, new, context=1, ignore_case=1)
    group = next(groups)
    assert group == [("replace", 0, 1, 0, 1), ("equal", 1, 2, 1, 2)]
    group = next(groups)
    assert_exhausted(groups)
    assert group == [("equal", 6, 7, 6, 7), ("replace", 7, 8, 7, 8)]


def test_grouped_opcodes_full_context():
    old = ["A", "B", "C", "D", "E", "F", "G", "H"]
    new = ["X", "B", "C", "d", "e", "f", "G", "Y"]
    groups = diff.get_filtered_hunks(old, new, context=None)
    group = next(groups)
    assert_exhausted(groups)
    assert group == [
        ("replace", 0, 1, 0, 1),
        ("equal", 1, 3, 1, 3),
        ("replace", 3, 6, 3, 6),
        ("equal", 6, 7, 6, 7),
        ("replace", 7, 8, 7, 8),
    ]

    groups = diff.get_filtered_hunks(old, new, context=None, ignore_case=1)
    group = next(groups)
    assert_exhausted(groups)
    assert group == [
        ("replace", 0, 1, 0, 1),
        ("equal", 1, 7, 1, 7),
        ("replace", 7, 8, 7, 8),
    ]


def test_grouped_opcodes_insert_blank_line_at_top():
    """
    Regression test for #2090. Make sure that the equal block following an
    insert at the top of a file is correct.
    """
    groups = diff.get_filtered_hunks(
        ["B", "C", "D", "E", "F", "G"], ["A", "B", "C", "D", "E", "F", "G"], context=3
    )
    assert next(groups) == [("insert", 0, 0, 0, 1), ("equal", 0, 3, 1, 4)]
    assert_exhausted(groups)


def test_unified_diff_no_context():
    diff_lines = list(diff.unified_diff(["a"], ["b"]))
    assert diff_lines == ["@@ -1,1 +1,1 @@", "-a", "+b"]


def test_quotes_not_marked_up():
    """Make sure that the escape calls leave quotes along, we don't need
    to escape them."""
    changes = diff.diff_blocks(["ab"], ['a"b'])
    assert len(changes) == 1
    blocks = changes[0]
    assert len(blocks) == 1
    block = blocks[0]
    assert block["type"] == "mod"
    assert str(block["base"]["lines"][0]) == "a<del></del>b"
    assert str(block["changed"]["lines"][0]) == 'a<ins>"</ins>b'


def test_whitespace_marked_up1():
    """Regression test for #5795"""
    changes = diff.diff_blocks(["*a"], [" *a"])
    block = changes[0][0]
    assert block["type"] == "mod"
    assert str(block["base"]["lines"][0]) == "<del></del>*a"
    assert str(block["changed"]["lines"][0]) == "<ins>&nbsp;</ins>*a"


def test_whitespace_marked_up2():
    """Related to #5795"""
    changes = diff.diff_blocks(["   a"], ["   b"])
    block = changes[0][0]
    assert block["type"] == "mod"
    assert str(block["base"]["lines"][0]) == "&nbsp; &nbsp;<del>a</del>"
    assert str(block["changed"]["lines"][0]) == "&nbsp; &nbsp;<ins>b</ins>"


def test_whitespace_marked_up3():
    """Related to #5795"""
    changes = diff.diff_blocks(["a   "], ["b   "])
    block = changes[0][0]
    assert block["type"] == "mod"
    assert str(block["base"]["lines"][0]) == "<del>a</del>&nbsp; &nbsp;"
    assert str(block["changed"]["lines"][0]) == "<ins>b</ins>&nbsp; &nbsp;"


def test_expandtabs_works_right():
    """Regression test for #4557"""
    changes = diff.diff_blocks(["aa\tb"], ["aaxb"])
    block = changes[0][0]
    assert block["type"] == "mod"
    assert str(block["base"]["lines"][0]) == "aa<del>&nbsp; &nbsp; &nbsp; </del>b"
    assert str(block["changed"]["lines"][0]) == "aa<ins>x</ins>b"


# -- not covered by Trac's tests


def test_diff_blocks_lines_are_markup():
    """The lines are markup: templates must not escape them again, and
    the text of the lines is escaped."""
    changes = diff.diff_blocks(
        ["<a> & b", "same  <i>", "gone"], ["<a> & c", "same  <i>", "", "new"]
    )
    blocks = changes[0]
    assert [block["type"] for block in blocks] == ["mod", "unmod", "mod"]
    assert blocks[0]["base"] == {"offset": 0, "lines": ["&lt;a&gt; &amp; <del>b</del>"]}
    assert blocks[0]["changed"]["lines"] == ["&lt;a&gt; &amp; <ins>c</ins>"]
    assert blocks[1]["base"]["lines"] == ["same&nbsp; &lt;i&gt;"]
    assert blocks[2]["base"] == {"offset": 2, "lines": ["gone"]}
    assert blocks[2]["changed"] == {"offset": 2, "lines": ["", "new"]}
    for block in blocks:
        for line in block["base"]["lines"] + block["changed"]["lines"]:
            assert hasattr(line, "__html__")


def test_diff_blocks_block_types_and_context():
    old = [f"line {i}" for i in range(1, 21)]
    new = list(old)
    del new[3]
    new.insert(14, "inserted")
    changes = diff.diff_blocks(old, new, context=1)
    assert [[block["type"] for block in blocks] for blocks in changes] == [
        ["unmod", "rem", "unmod"],
        ["unmod", "add", "unmod"],
    ]
    rem = changes[0][1]
    assert rem["base"] == {"offset": 3, "lines": ["line 4"]}
    assert rem["changed"] == {"offset": 3, "lines": []}
    add = changes[1][1]
    assert add["base"] == {"offset": 15, "lines": []}
    assert add["changed"] == {"offset": 14, "lines": ["inserted"]}


def test_diff_blocks_ignore_options():
    old = ["A", "B b", ""]
    new = ["a", "B  b"]
    blocks = diff.diff_blocks(list(old), list(new))[0]
    assert [block["type"] for block in blocks] == ["mod"]
    blocks = diff.diff_blocks(
        old, new, ignore_blank_lines=1, ignore_case=1, ignore_space_changes=1
    )[0]
    assert [block["type"] for block in blocks] == ["unmod"]


def test_unified_diff_with_context():
    old = ["a", "b", "c", "d", "e", "f"]
    new = ["a", "b", "C", "d", "e", "f", "g"]
    assert list(diff.unified_diff(old, new, context=1)) == [
        "@@ -2,3 +2,3 @@",
        " b",
        "-c",
        "+C",
        " d",
        "@@ -6,1 +6,2 @@",
        " f",
        "+g",
    ]
    assert list(diff.unified_diff(old, new, context=1, ignore_case=1)) == [
        "@@ -6,1 +6,2 @@",
        " f",
        "+g",
    ]
    # an added file
    assert list(diff.unified_diff([], ["a"], context=3)) == ["@@ -0,0 +1,1 @@", "+a"]


@pytest.mark.django_db
def test_get_diff_options_defaults():
    request = MockRequest()
    style, options, data = diff.get_diff_options(request)
    assert style == "inline"
    assert options == ["-U2"]
    assert data == {
        "style": "inline",
        "options": {
            "contextlines": 2,
            "contextall": 0,
            "ignoreblanklines": 0,
            "ignorecase": 0,
            "ignorewhitespace": 0,
        },
    }
    assert dict(request.prefs) == {}


@pytest.mark.django_db
def test_get_diff_options_from_request_arguments():
    """Without "update", the arguments apply to this request only; flags
    come from the preferences."""
    request = MockRequest(
        args={
            "style": "sidebyside",
            "contextlines": "5",
            "contextall": "1",
            "ignorecase": "on",
        }
    )
    request.prefs["diff_ignorewhitespace"] = "1"
    style, options, data = diff.get_diff_options(request)
    assert style == "sidebyside"
    assert options == ["-U-1", "-b"]
    assert data["options"] == {
        "contextlines": 5,
        "contextall": 1,
        "ignoreblanklines": 0,
        "ignorecase": 0,
        "ignorewhitespace": 1,
    }
    assert dict(request.prefs) == {"diff_ignorewhitespace": "1"}


@pytest.mark.django_db
def test_get_diff_options_update_saves_preferences():
    request = MockRequest(
        args={
            "update": "Update",
            "style": "sidebyside",
            "contextlines": "4",
            "ignoreblanklines": "on",
            "ignorecase": "on",
        }
    )
    request.prefs["diff_ignorewhitespace"] = "1"
    style, options, data = diff.get_diff_options(request)
    assert style == "sidebyside"
    assert options == ["-U4", "-B", "-i"]
    assert data["options"]["ignorewhitespace"] == 0
    assert dict(request.prefs) == {
        "diff_style": "sidebyside",
        "diff_contextlines": "4",
        "diff_ignoreblanklines": "1",
        "diff_ignorecase": "1",
    }

    # going back to the defaults removes the preferences
    request.args = MockRequest(
        args={"update": "Update", "style": "inline", "contextlines": "2"}
    ).args
    style, options, _data = diff.get_diff_options(request)
    assert (style, options) == ("inline", ["-U2"])
    assert dict(request.prefs) == {}


@pytest.mark.django_db
def test_get_diff_options_invalid_contextlines():
    request = MockRequest(args={"contextlines": "all"})
    request.prefs["diff_contextlines"] = "7"
    _style, options, data = diff.get_diff_options(request)
    assert options == ["-U7"]
    assert data["options"]["contextlines"] == 7
