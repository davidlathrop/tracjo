"""Query lookups that give Django's the semantics of Trac's SQL.

Trac matches prefixes with ``db.prefix_match()``, which is case-sensitive
on every database: ``GLOB`` on SQLite, ``LIKE`` on PostgreSQL and MySQL
(``trac/db/tests/api.py``, ``test_prefix_match_case_sensitive``). The
``startswith`` lookup of Django, which replaces it (wiki page names,
repository paths), is case-sensitive on PostgreSQL and MySQL, but not on
SQLite, whose ``LIKE`` ignores the case of ASCII letters. `StartsWith`
makes it case-sensitive there too, with ``GLOB`` as Trac does; the
``CoreConfig`` app registers it for all fields. ``istartswith`` is left
alone.
"""

import re

from django.db.models import lookups

__all__ = ["StartsWith", "glob_escape"]

_glob_escape_re = re.compile(r"[*?\[]")


def glob_escape(text):
    """Escape the wildcards of a ``GLOB`` pattern (``*``, ``?`` and
    ``[``) so that `text` matches itself."""
    return _glob_escape_re.sub(lambda m: f"[{m.group(0)}]", text)


class StartsWith(lookups.StartsWith):
    """Django's ``startswith`` lookup, case-sensitive on SQLite as on the
    other databases."""

    def as_sqlite(self, compiler, connection):
        lhs_sql, lhs_params = self.process_lhs(compiler, connection)
        # The value or expression itself, without the `LIKE` escaping of
        # `PatternLookup.process_rhs`.
        rhs_sql, rhs_params = lookups.Lookup.process_rhs(self, compiler, connection)
        if self.is_simple_lookup:
            pattern = glob_escape(str(rhs_params[0])) + "*"
            return f"{lhs_sql} GLOB {rhs_sql}", (*lhs_params, pattern)
        # Another column or an expression: no pattern to escape.
        return f"instr({lhs_sql}, {rhs_sql}) = 1", (*lhs_params, *rhs_params)
