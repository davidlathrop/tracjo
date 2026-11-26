"""Text helpers ported from ``trac.util.text``."""

import os
import re
import sys
import textwrap
from unicodedata import east_asian_width
from urllib.parse import quote, quote_plus

__all__ = [
    "empty",
    "print_table",
    "text_width",
    "to_unicode",
    "unicode_quote",
    "unicode_quote_plus",
    "unicode_urlencode",
    "wrap",
]


class _Empty(str):
    """A special tag object evaluating to the empty string."""

    __slots__ = ()


#: Marks a query-string parameter that is emitted as a bare key.
empty = _Empty()


def to_unicode(text, charset=None):
    """Convert input to a `str`.

    Bytes are decoded as `charset` (UTF-8 by default), falling back to
    latin1 so that the original byte sequence is at least preserved.
    """
    if isinstance(text, bytes):
        try:
            return str(text, charset or "utf-8")
        except UnicodeDecodeError:
            return str(text, "latin1")
    if isinstance(text, Exception):
        return str(text) or type(text).__name__
    return str(text)


def unicode_quote(value, safe="/"):
    """A `urllib.parse.quote` that accepts any value."""
    return quote(value if isinstance(value, bytes) else str(value), safe)


def unicode_quote_plus(value, safe=""):
    """A `urllib.parse.quote_plus` that accepts any value."""
    return quote_plus(value if isinstance(value, bytes) else str(value), safe)


def unicode_urlencode(params, safe=""):
    """A `urllib.parse.urlencode` that accepts any value.

    Values set to `empty` are converted to the key alone, without the
    equal sign.
    """
    if isinstance(params, dict):
        params = sorted(params.items(), key=lambda i: i[0])
    parts = []
    for k, v in params:
        if v is empty:
            parts.append(unicode_quote_plus(k, safe))
        else:
            parts.append(
                unicode_quote_plus(k, safe) + "=" + unicode_quote_plus(v, safe)
            )
    return "&".join(parts)


def text_width(text, ambiwidth=1):
    """Return the terminal column width of `text`.

    East Asian Fullwidth and Wide characters occupy two columns.
    `ambiwidth` gives the width of East Asian Ambiguous characters.
    """
    twice = "FWA" if ambiwidth == 2 else "FW"
    return sum(2 if east_asian_width(ch) in twice else 1 for ch in to_unicode(text))


def print_table(data, headers=None, sep="  ", out=None, ambiwidth=1):
    """Print `data` (a sequence of equal-length rows) as a text table."""
    if out is None:
        out = sys.stdout
    data = list(data)
    if headers:
        data.insert(0, headers)
    elif not data:
        return

    def to_text(val):
        return "" if val is None else to_unicode(val)

    def tw(text):
        return text_width(text, ambiwidth=ambiwidth)

    lines = []
    for row in data:
        row = [to_text(cell) for cell in row]
        if any("\n" in cell for cell in row):
            cells = [cell.splitlines() for cell in row]
            max_lines = max(len(cell) for cell in cells)
            for cell in cells:
                cell += [""] * (max_lines - len(cell))
            lines.extend([cell[idx] for cell in cells] for idx in range(max_lines))
        else:
            lines.append(row)

    num_cols = len(lines[0])
    col_width = [max(tw(row[idx]) for row in lines) for idx in range(num_cols)]

    out.write("\n")
    for ridx, row in enumerate(lines):
        for cidx, cell in enumerate(row):
            if cidx + 1 == num_cols:
                line = cell  # no separator after the last column
            else:
                # no separator characters in the header row
                sp = " " * tw(sep) if headers and ridx == 0 else sep
                width = col_width[cidx] - tw(cell) + len(cell)
                line = f"{cell:<{width}}{sp}"
            out.write(line)
        out.write("\n")
        if ridx == 0 and headers:
            out.write("-" * (tw(sep) * (num_cols - 1) + sum(col_width)))
            out.write("\n")
    out.write("\n")


class UnicodeTextWrapper(textwrap.TextWrapper):
    """A text wrapper that measures East Asian widths and can break
    between CJK characters."""

    breakable_char_ranges = [
        (0x1100, 0x11FF),  # Hangul Jamo
        (0x2E80, 0x2EFF),  # CJK Radicals Supplement
        (0x3000, 0x303F),  # CJK Symbols and Punctuation
        (0x3040, 0x309F),  # Hiragana
        (0x30A0, 0x30FF),  # Katakana
        (0x3130, 0x318F),  # Hangul Compatibility Jamo
        (0x3190, 0x319F),  # Kanbun
        (0x31C0, 0x31EF),  # CJK Strokes
        (0x3200, 0x32FF),  # Enclosed CJK Letters and Months
        (0x3300, 0x33FF),  # CJK Compatibility
        (0x3400, 0x4DBF),  # CJK Unified Ideographs Extension A
        (0x4E00, 0x9FFF),  # CJK Unified Ideographs
        (0xA960, 0xA97F),  # Hangul Jamo Extended-A
        (0xAC00, 0xD7AF),  # Hangul Syllables
        (0xD7B0, 0xD7FF),  # Hangul Jamo Extended-B
        (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
        (0xFE30, 0xFE4F),  # CJK Compatibility Forms
        (0xFF00, 0xFFEF),  # Halfwidth and Fullwidth Forms
        (0x20000, 0x2FFFF),  # Plane 2
        (0x30000, 0x3FFFF),  # Plane 3
    ]

    split_re = None
    breakable_re = None

    @classmethod
    def _init_patterns(cls):
        char_ranges = "".join(
            f"{chr(low)}-{chr(high)}" for low, high in cls.breakable_char_ranges
        )
        pattern = f"[{char_ranges}]+"
        cls.split_re = re.compile(
            r"(\s+|"  # any whitespace
            + pattern  # breakable text
            + r"|[^\s\w]*\w+[^0-9\W]-(?=\w+[^0-9\W])|"  # hyphenated words
            r"(?<=[\w\!\"\'\&\.\,\?])-{2,}(?=\w))"  # em-dash
        )
        cls.breakable_re = re.compile(r"\A" + pattern)

    def __init__(
        self,
        cols,
        replace_whitespace=0,
        break_long_words=0,
        initial_indent="",
        subsequent_indent="",
        ambiwidth=1,
    ):
        super().__init__(
            cols,
            replace_whitespace=False,
            break_long_words=False,
            initial_indent=initial_indent,
            subsequent_indent=subsequent_indent,
        )
        self.ambiwidth = ambiwidth
        if self.split_re is None:
            self._init_patterns()

    def _split(self, text):
        return [chunk for chunk in self.split_re.split(to_unicode(text)) if chunk]

    def _text_width(self, text):
        return text_width(text, ambiwidth=self.ambiwidth)

    def _wrap_chunks(self, chunks):
        lines = []
        chunks.reverse()
        width_of = self._text_width

        while chunks:
            cur_line = []
            cur_width = 0
            indent = self.subsequent_indent if lines else self.initial_indent
            width = self.width - width_of(indent)

            if chunks[-1].strip() == "" and lines:
                del chunks[-1]

            w = 0
            while chunks:
                chunk = chunks[-1]
                w = width_of(chunk)
                if cur_width + w <= width:
                    cur_line.append(chunks.pop())
                    cur_width += w
                elif self.breakable_re.match(chunk):
                    left_space = width - cur_width
                    i = 0
                    for i in range(len(chunk)):
                        w = width_of(chunk[i])
                        if left_space < w:
                            break
                        left_space -= w
                    if i > 0:
                        cur_line.append(chunk[:i])
                        chunk = chunk[i:]
                        chunks[-1] = chunk
                    w = width_of(chunk)
                    break
                else:
                    break

            if chunks and w > width:
                self._handle_long_word(chunks, cur_line, cur_width, width)

            if cur_line and cur_line[-1].strip() == "":
                del cur_line[-1]

            if cur_line:
                lines.append(indent + "".join(cur_line))

        return lines


def wrap(
    t,
    cols=75,
    initial_indent="",
    subsequent_indent="",
    linesep=os.linesep,
    ambiwidth=1,
):
    """Wrap the single paragraph in `t` so that every line is at most
    `cols` columns wide."""
    t = t.strip().replace("\r\n", "\n").replace("\r", "\n")
    wrapper = UnicodeTextWrapper(
        cols,
        initial_indent=initial_indent,
        subsequent_indent=subsequent_indent,
        ambiwidth=ambiwidth,
    )
    wrapped = []
    for line in t.split("\n"):
        wrapped += wrapper.wrap(line.rstrip()) or [""]
    return linesep.join(wrapped)
