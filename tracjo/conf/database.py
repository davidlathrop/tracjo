"""Database connection strings.

Tracjo accepts the same connection strings as Trac's ``[trac] database``
option and turns them into a Django ``DATABASES`` entry::

    sqlite:db/tracjo.db                    (relative to the environment directory)
    sqlite:/var/lib/tracjo/tracjo.db
    postgres://user:password@host:5432/dbname?schema=tracjo
    postgres://user:password@/dbname?host=/var/run/postgresql
    mysql://user:password@host:3306/dbname
"""

import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

__all__ = ["parse_database_url"]

_SQLITE_INIT = (
    "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=10000;"
)


def parse_database_url(url, env_dir):
    """Return the Django database settings for a connection string."""
    scheme, sep, rest = url.partition(":")
    if not sep:
        raise ImproperlyConfigured(f"Invalid database connection string: {url!r}")
    scheme = scheme.lower()
    try:
        if scheme == "sqlite":
            return _parse_sqlite(rest, env_dir)
        if scheme in ("postgres", "postgresql", "mysql"):
            return _parse_server(scheme, url)
    except ValueError as e:  # an invalid port or query string
        raise ImproperlyConfigured(
            f"Invalid database connection string: {url!r} ({e})"
        ) from e
    raise ImproperlyConfigured(f"Unsupported database type: {scheme!r}")


def _parse_query(query):
    """The parameters of a query string; a parameter without a value is an
    error, as in Trac."""
    return dict(parse_qsl(query, strict_parsing=True))


def _parse_sqlite(rest, env_dir):
    path, _, query = rest.partition("?")
    if not path:
        raise ValueError("no database path")
    params = _parse_query(query)
    if path.startswith("///"):  # sqlite:///absolute/path, as in SQLAlchemy URLs
        path = path[2:]
    if path == ":memory:":
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
    drive = path.lstrip("/")
    if os.name == "nt" and len(drive) > 1 and drive[1] == "|":
        # Trac's syntax for the drive letters of Windows: sqlite:C|/path
        name = f"{drive[0]}:{drive[2:]}"
    else:
        name = Path(path)
        if not name.is_absolute():
            name = Path(env_dir) / name
    options = {"transaction_mode": "IMMEDIATE", "init_command": _SQLITE_INIT}
    if "timeout" in params:
        # Trac expresses the timeout in milliseconds, sqlite3 in seconds.
        options["timeout"] = float(params["timeout"]) / 1000
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(name),
        "OPTIONS": options,
    }


def _parse_server(scheme, url):
    parts = urlsplit(url)
    params = _parse_query(parts.query)
    name = unquote(parts.path.lstrip("/"))
    if not name:
        raise ImproperlyConfigured(f"Database name missing in {url!r}")
    settings = {
        "NAME": name,
        "USER": unquote(parts.username or ""),
        "PASSWORD": unquote(parts.password or ""),
        "HOST": parts.hostname or "",
        "PORT": str(parts.port or ""),  # ValueError if not a number
        "OPTIONS": {},
    }
    if scheme == "mysql":
        settings["ENGINE"] = "django.db.backends.mysql"
        settings["OPTIONS"]["charset"] = "utf8mb4"
        if "unix_socket" in params:
            settings["HOST"] = params.pop("unix_socket")
    else:
        settings["ENGINE"] = "django.db.backends.postgresql"
        if "host" in params:  # a Unix socket directory
            settings["HOST"] = params.pop("host")
        schema = params.pop("schema", None)
        if schema:
            settings["OPTIONS"]["options"] = f"-c search_path={schema}"
    settings["OPTIONS"].update(params)
    return settings
