"""The SQL dialect helpers of the query and report modules.

The custom query builds its SQL as Trac does (`tracjo.tickets.query.Query.
get_sql`), and reports run SQL written by users against Trac's tables. Both
go through Django's database connection; this module provides what Trac's
database connections offer for that, for the database Django is connected
to (``connection.vendor``: SQLite, PostgreSQL or MySQL):

- `quote`, `cast`, `concat`, `like` and `like_escape`, Trac's ``db.quote``,
  ``db.cast``, ``db.concat``, ``db.like`` and ``db.like_escape``, which
  write the same SQL as Trac's backends;
- `execute`, which runs a statement with ``%s`` parameters as Trac's
  cursors do: the ``%`` signs inside literals and quoted identifiers are
  escaped when there are parameters, and a statement without parameters is
  sent as it is;
- `get_column_names`, the names of the columns of a result.
"""

import re

from django.db import connection

__all__ = [
    "cast",
    "concat",
    "escape_percent",
    "execute",
    "get_column_names",
    "like",
    "like_escape",
    "quote",
    "vendor",
]

#: SQL types of Trac's abstract column types, as Trac's backends map them.
_TYPE_MAPS = {
    "sqlite": {"int": "integer", "int64": "integer"},
    "postgresql": {"int64": "bigint"},
}

_like_escape_re = re.compile(r"([/_%])")

_sql_escape_percent_re = re.compile(
    r"""
    '(?:[^']+|'')*' |
    `(?:[^`]+|``)*` |
    "(?:[^"]+|"")*" """,
    re.VERBOSE,
)


def vendor():
    """The kind of database: ``'sqlite'``, ``'postgresql'`` or ``'mysql'``."""
    return connection.vendor


def quote(identifier):
    """Quote an identifier: double quotes for PostgreSQL, backquotes for
    SQLite and MySQL, as Trac's backends do."""
    if vendor() == "postgresql":
        return '"{}"'.format(identifier.replace('"', '""'))
    return "`{}`".format(identifier.replace("`", "``"))


def cast(column, type):
    """Return a clause casting `column` as `type` (Trac's abstract types
    ``int``, ``int64`` or ``text``)."""
    if vendor() == "mysql":
        if type in ("int", "int64"):
            type = "signed"
        elif type == "text":
            type = "char"
        return f"CAST({column} AS {type})"
    type = _TYPE_MAPS.get(vendor(), {}).get(type, type)
    return f"CAST({column} AS {type})"


def concat(*args):
    """Return a clause concatenating the SQL expressions `args`."""
    if vendor() == "mysql":
        return "concat({})".format(", ".join(args))
    return "||".join(args)


def like():
    """Return a case-insensitive ``LIKE`` clause, with ``/`` as escape
    character and a ``%s`` parameter for the pattern."""
    if vendor() == "postgresql":
        return "ILIKE %s ESCAPE '/'"
    if vendor() == "mysql":
        charset = connection.settings_dict.get("OPTIONS", {}).get("charset", "utf8mb4")
        return f"LIKE %s COLLATE {charset}_general_ci ESCAPE '/'"
    return "LIKE %s ESCAPE '/'"


def like_escape(text):
    """Escape the wildcards of a ``LIKE`` pattern, for `like`."""
    return _like_escape_re.sub(r"/\1", text)


def escape_percent(sql):
    """Double the ``%`` signs inside the literals and the quoted
    identifiers of `sql`, which would otherwise be taken for parameter
    markers."""

    def repl(match):
        return match.group(0).replace("%", "%%")

    return _sql_escape_percent_re.sub(repl, sql)


def execute(cursor, sql, args=None):
    """Execute `sql` with the ``%s`` parameters `args` on a cursor of
    Django's connection.

    As with Trac's cursors, ``%`` signs in literals need no escaping when
    there are parameters, and none at all is done when there are none: the
    statement is then sent as it is.
    """
    if args:
        return cursor.execute(escape_percent(sql), list(args))
    return cursor.execute(sql)


def get_column_names(cursor):
    """The names of the columns of the last result of `cursor`."""
    if not cursor.description:
        return []
    return [
        str(d[0], "utf-8") if isinstance(d[0], bytes) else d[0]
        for d in cursor.description
    ]
