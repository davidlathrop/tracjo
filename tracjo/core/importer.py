"""Import a Trac 1.6 environment into a new Tracjo environment.

``tracjo-admin import_trac <trac-env>`` (see
`tracjo.core.management.commands.import_trac`) fills the database and the
environment directory of a Tracjo site, created with ``tracjo-admin initenv
--no-default-data``, with the content of a Trac environment:

* the rows of the Trac tables that have a Tracjo model, copied as they are
  (Tracjo kept Trac's table and column names), in one transaction;
* the authenticated sessions, which become user accounts, with the
  passwords of an Apache htpasswd file if one is given;
* ``conf/trac.ini``, which becomes the stored configuration;
* the attachments, ``htdocs`` and the files the configuration refers to.

The Trac environment is only read. `TracImporter` does the work and returns
an `ImportReport`; `TracImportError` says why an import was refused or
failed, in which case nothing was changed in the database.
"""

import configparser
import importlib.util
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management.color import no_style
from django.db import DatabaseError, connection, connections, transaction
from django.db.utils import load_backend
from django.utils import timezone

from tracjo.conf.database import parse_database_url
from tracjo.utils.datefmt import to_utimestamp

from .config import (
    ConfigSection,
    ExtensionOption,
    Option,
    OrderedExtensionsOption,
    PathOption,
    config,
)
from .fields import UTimestampField

__all__ = [
    "TRAC_MODULES",
    "ImportReport",
    "TracEnvironment",
    "TracImportError",
    "TracImporter",
    "map_component_rule",
    "source_database_settings",
]

#: The version of the database schema of Trac 1.6.
TRAC_DATABASE_VERSION = 45
#: Trac 0.11's version, from which ``[ticket] preserve_newlines = default``
#: means yes.
TRAC_011_DATABASE_VERSION = 21
#: The ``system`` row recording the import.
IMPORT_KEY = "trac_import"
#: Rows fetched and inserted at once.
BATCH_SIZE = 1000

#: The Trac tables that are copied, in an order satisfying the foreign keys:
#: ``(table, model, columns the rows are read in the order of)``.
TABLES = (
    ("permission", "perm.PermissionRule", ("username", "action")),
    ("enum", "tickets.Enum", ("type", "name")),
    ("component", "tickets.Component", ("name",)),
    ("milestone", "tickets.Milestone", ("name",)),
    ("version", "tickets.Version", ("name",)),
    ("ticket", "tickets.Ticket", ("id",)),
    ("ticket_custom", "tickets.TicketCustom", ("ticket", "name")),
    ("ticket_change", "tickets.TicketChange", ("ticket", "time", "field")),
    ("report", "tickets.Report", ("id",)),
    ("wiki", "wiki.WikiPage", ("name", "version")),
    ("attachment", "attachments.Attachment", ("type", "id", "filename")),
    ("repository", "versioncontrol.RepositoryAttribute", ("id", "name")),
    ("revision", "versioncontrol.Revision", ("repos", "rev")),
    ("node_change", "versioncontrol.NodeChange", ("id",)),
    ("notify_subscription", "notification.Subscription", ("id",)),
    ("notify_watch", "notification.Watch", ("id",)),
)
#: Tables whose rows Trac reads in the order it saved them: read from
#: SQLite in that order (``rowid``).
SAVED_ORDER_TABLES = {"ticket_change"}
#: Trac tables that are deliberately not copied, and why.
SKIPPED_TABLES = {
    "system": "Trac's schema versions; Tracjo's schema is Django's migrations",
    "cache": "cache generations, rebuilt by Tracjo",
    "auth_cookie": "logins; users log in again",
    "session": "imported as user accounts (authenticated sessions only)",
    "session_attribute": "imported as user fields and preferences",
}
#: Session attributes that are not preferences.
USER_FIELD_ATTRIBUTES = ("name", "email")
#: A password hash kept as a session attribute by TracAccountManager.
PASSWORD_ATTRIBUTE = "password"

#: Options of ``trac.ini`` that are Django settings in Tracjo.
SETTINGS_OPTIONS = {
    ("trac", "database"): "DATABASES (TRACJO_DATABASE)",
    ("trac", "secure_cookies"): (
        "SESSION_COOKIE_SECURE and CSRF_COOKIE_SECURE (TRACJO_SECURE_COOKIES)"
    ),
    ("trac", "auth_cookie_lifetime"): "SESSION_COOKIE_AGE",
    ("trac", "auth_cookie_path"): "SESSION_COOKIE_PATH",
    ("trac", "auth_cookie_domain"): "SESSION_COOKIE_DOMAIN",
    ("inherit", "file"): "TRACJO_CONFIG_FILES",
    ("inherit", "plugins_dir"): "TRACJO_SHARED_PLUGINS_DIR",
    ("inherit", "templates_dir"): 'TEMPLATES[0]["DIRS"]',
    ("inherit", "htdocs_dir"): "STATICFILES_DIRS",
}
#: Options of Trac that Tracjo has no use for, with Trac's defaults: they
#: concern Trac's own database layer, templates and backups.
TRAC_ONLY_OPTIONS = {
    ("trac", "auto_reload"): "disabled",
    ("trac", "backup_dir"): "db",
    ("trac", "debug_sql"): "disabled",
    ("trac", "timeout"): "20",
    ("sqlite", "extensions"): "",
}
#: Path options whose relative files are copied along with ``trac.ini``,
#: besides the `PathOption` options declared in Tracjo (some of which are
#: declared by modules that may not be loaded).
PATH_OPTIONS = {
    ("authz_policy", "authz_file"),
    ("svn", "authz_file"),
    ("gitweb-repositories", "projects_list"),
}

#: Where Trac's modules went, for the names of the ``[components]`` rules:
#: Trac module or package -> Tracjo module or package, or `None` for those
#: whose components have no counterpart (Trac's database layer, which is
#: Django's, and ``trac-admin`` commands, which are management commands).
TRAC_MODULES = {
    "trac": "tracjo",
    "trac.about": "tracjo.web.about",
    "trac.admin": "tracjo.admin",
    "trac.admin.api": "tracjo.admin.api",
    "trac.admin.console": "tracjo.admin.console",
    "trac.admin.web_ui": "tracjo.admin.web_ui",
    "trac.attachment": "tracjo.attachments",
    "trac.cache": "tracjo.core.cache",
    "trac.config": "tracjo.core.config",
    "trac.core": "tracjo.core.components",
    "trac.db": None,
    "trac.env": None,
    "trac.loader": "tracjo.core.loader",
    "trac.log": "tracjo.core.log",
    "trac.mimeview": "tracjo.mimeview",
    "trac.mimeview.api": "tracjo.mimeview.api",
    "trac.mimeview.patch": "tracjo.mimeview.patch",
    "trac.mimeview.pygments": "tracjo.mimeview.pygments",
    "trac.mimeview.rst": "tracjo.mimeview.rst",
    "trac.mimeview.txtl": "tracjo.mimeview.txtl",
    "trac.notification": "tracjo.notification",
    "trac.notification.api": "tracjo.notification.api",
    "trac.notification.mail": "tracjo.notification.mail",
    "trac.notification.model": "tracjo.notification.models",
    "trac.notification.prefs": "tracjo.notification.prefs",
    "trac.perm": "tracjo.perm",
    "trac.prefs": "tracjo.prefs",
    "trac.prefs.api": "tracjo.prefs.api",
    "trac.prefs.web_ui": "tracjo.prefs.web_ui",
    "trac.resource": "tracjo.core.resource",
    "trac.search": "tracjo.search",
    "trac.search.api": "tracjo.search.api",
    "trac.search.web_ui": "tracjo.search.web_ui",
    "trac.ticket": "tracjo.tickets",
    "trac.ticket.admin": "tracjo.tickets.admin",
    "trac.ticket.api": "tracjo.tickets.api",
    "trac.ticket.batch": "tracjo.tickets.batch",
    "trac.ticket.default_workflow": "tracjo.tickets.default_workflow",
    "trac.ticket.model": "tracjo.tickets.models",
    "trac.ticket.notification": "tracjo.tickets.notification",
    "trac.ticket.query": "tracjo.tickets.query",
    "trac.ticket.report": "tracjo.tickets.report",
    "trac.ticket.roadmap": "tracjo.tickets.roadmap",
    "trac.ticket.web_ui": "tracjo.tickets.web_ui",
    "trac.timeline": "tracjo.timeline",
    "trac.timeline.api": "tracjo.timeline.api",
    "trac.timeline.web_ui": "tracjo.timeline.web_ui",
    "trac.versioncontrol": "tracjo.versioncontrol",
    "trac.versioncontrol.admin": "tracjo.versioncontrol.admin",
    "trac.versioncontrol.api": "tracjo.versioncontrol.api",
    "trac.versioncontrol.cache": "tracjo.versioncontrol.cache",
    "trac.versioncontrol.svn_authz": "tracjo.versioncontrol.svn_authz",
    "trac.versioncontrol.web_ui": "tracjo.versioncontrol.web_ui",
    "trac.versioncontrol.web_ui.browser": "tracjo.versioncontrol.web_ui.browser",
    "trac.versioncontrol.web_ui.changeset": "tracjo.versioncontrol.web_ui.changeset",
    "trac.versioncontrol.web_ui.log": "tracjo.versioncontrol.web_ui.log",
    "trac.web": "tracjo.web",
    "trac.web.api": "tracjo.web.api",
    "trac.web.auth": "tracjo.accounts.api",
    "trac.web.chrome": "tracjo.web.chrome",
    "trac.web.main": "tracjo.web.main",
    "trac.web.session": None,
    "trac.wiki": "tracjo.wiki",
    "trac.wiki.admin": "tracjo.wiki.admin",
    "trac.wiki.api": "tracjo.wiki.api",
    "trac.wiki.formatter": "tracjo.wiki.formatter",
    "trac.wiki.intertrac": "tracjo.wiki.intertrac",
    "trac.wiki.interwiki": "tracjo.wiki.interwiki",
    "trac.wiki.macros": "tracjo.wiki.macros",
    "trac.wiki.parser": "tracjo.wiki.parser",
    "trac.wiki.web_api": "tracjo.wiki.web_api",
    "trac.wiki.web_ui": "tracjo.wiki.web_ui",
    "tracopt": "tracjo.contrib",
    "tracopt.perm": "tracjo.contrib.perm",
    "tracopt.perm.authz_policy": "tracjo.contrib.perm.authz_policy",
    "tracopt.perm.config_perm_provider": "tracjo.contrib.perm.config_perm_provider",
    "tracopt.ticket": "tracjo.contrib.ticket",
    "tracopt.ticket.clone": "tracjo.contrib.ticket.clone",
    "tracopt.ticket.commit_updater": "tracjo.contrib.ticket.commit_updater",
    "tracopt.ticket.deleter": "tracjo.contrib.ticket.deleter",
    "tracopt.versioncontrol": "tracjo.contrib.versioncontrol",
    "tracopt.versioncontrol.git": "tracjo.contrib.versioncontrol.git",
    "tracopt.versioncontrol.git.git_fs": "tracjo.contrib.versioncontrol.git.git_fs",
    "tracopt.versioncontrol.git.PyGIT": "tracjo.contrib.versioncontrol.git.PyGIT",
    "tracopt.versioncontrol.svn": "tracjo.contrib.versioncontrol.svn",
    "tracopt.versioncontrol.svn.svn_fs": "tracjo.contrib.versioncontrol.svn.svn_fs",
    "tracopt.versioncontrol.svn.svn_prop": "tracjo.contrib.versioncontrol.svn.svn_prop",
}
_TRAC_MODULES_LOWER = {key.lower(): value for key, value in TRAC_MODULES.items()}


class TracImportError(Exception):
    """The import was refused or failed; nothing was imported."""


# -- the Trac environment


def read_ini(path):
    """Return the sections of an ini file as Trac reads them: option
    names in lower case, no interpolation."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as fileobj:
            parser.read_file(fileobj)
    except (OSError, UnicodeDecodeError, configparser.Error) as e:
        raise TracImportError(f"Cannot read {path}: {e}") from e
    return {section: dict(parser.items(section)) for section in parser.sections()}


def mask_url(url):
    """Hide the password of a database connection string."""
    try:
        parts = urlsplit(url)
        if parts.password:
            netloc = parts.netloc.replace(f":{parts.password}@", ":***@", 1)
            return urlunsplit(parts._replace(netloc=netloc))
    except ValueError:
        pass
    return url


def source_database_settings(url, env_dir):
    """Return the settings of a read-only Django connection to the Trac
    database whose connection string is `url`."""
    try:
        db = parse_database_url(url, env_dir)
    except ImproperlyConfigured as e:
        raise TracImportError(f"[trac] database: {e}") from e
    engine = db["ENGINE"]
    if engine.endswith("sqlite3"):
        name = db["NAME"]
        if name == ":memory:" or not Path(name).is_file():
            raise TracImportError(f"The Trac database {name} does not exist.")
        # Opened read-only, and without the options of Tracjo's own SQLite
        # databases, which would change its journal mode.
        db = {"ENGINE": engine, "NAME": f"file:{quote(name)}?mode=ro", "OPTIONS": {}}
    elif engine.endswith("postgresql"):
        options = db["OPTIONS"].get("options", "")
        db["OPTIONS"]["options"] = (
            f"{options} -c default_transaction_read_only=on".strip()
        )
    elif engine.endswith("mysql"):
        db["OPTIONS"]["init_command"] = "SET SESSION TRANSACTION READ ONLY"
    return connections.configure_settings({"default": db})["default"]


class TracEnvironment:
    """A Trac environment, read-only: its configuration and database."""

    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_dir():
            raise TracImportError(f"{self.path} is not a directory.")
        version = self.path / "VERSION"
        try:
            is_trac = version.read_text(encoding="utf-8").startswith(
                "Trac Environment Version"
            )
        except OSError:
            is_trac = False
        self.config_path = self.path / "conf" / "trac.ini"
        if not is_trac or not self.config_path.is_file():
            raise TracImportError(
                f"{self.path} is not a Trac environment (no VERSION file or "
                f"conf/trac.ini)."
            )
        self.config = read_ini(self.config_path)
        self.parents = []
        self._parent_configs = []
        self._read_parents(self.config_path, self.config, set())
        self.database_url = self.get("trac", "database", "sqlite:db/trac.db")
        self.connection = None

    def _read_parents(self, path, data, seen):
        """Read the files named by ``[inherit] file``, recursively, as Trac
        does: relative to the directory of the file naming them."""
        for name in data.get("inherit", {}).get("file", "").split(","):
            name = name.strip()
            if not name:
                continue
            parent = Path(name)
            if not parent.is_absolute():
                parent = path.parent / parent
            parent = parent.resolve()
            if parent in seen:
                continue
            seen.add(parent)
            self.parents.append(parent)
            if parent.is_file():
                parent_data = read_ini(parent)
                self._parent_configs.append(parent_data)
                self._read_parents(parent, parent_data, seen)

    def get(self, section, name, default=None):
        """Return an option of ``trac.ini`` or of the files it inherits."""
        for data in (self.config, *self._parent_configs):
            value = data.get(section, {}).get(name)
            if value is not None:
                return value
        return default

    # -- database

    def connect(self):
        """Open the database, read-only, and check its version."""
        db_settings = source_database_settings(self.database_url, self.path)
        try:
            backend = load_backend(db_settings["ENGINE"])
        except ImproperlyConfigured as e:  # the driver is not installed
            raise TracImportError(
                f"Cannot open the Trac database {mask_url(self.database_url)}: "
                f"{e}. Install the extra of Tracjo for it (tracjo[postgresql] "
                f"or tracjo[mysql])."
            ) from e
        self.connection = backend.DatabaseWrapper(db_settings, "trac_import")
        try:
            self.tables = {
                name
                for name in self.connection.introspection.table_names()
                if not name.startswith("sqlite_")
            }
        except DatabaseError as e:
            self.close()
            raise TracImportError(
                f"Cannot open the Trac database {mask_url(self.database_url)}: {e}"
            ) from e
        if "system" not in self.tables:
            self.close()
            raise TracImportError(
                f"{mask_url(self.database_url)} is not a Trac database: it has no "
                f"system table."
            )
        self.system = dict(self.query("SELECT name, value FROM system"))
        version = self.system.get("database_version")
        try:
            version = int(version)
        except TypeError, ValueError:
            version = None
        self.database_version = version
        if version != TRAC_DATABASE_VERSION:
            self.close()
            if version is not None and version < TRAC_DATABASE_VERSION:
                raise TracImportError(
                    f"The database of the Trac environment is at version {version}, "
                    f"that of Trac 1.6 is {TRAC_DATABASE_VERSION}. Upgrade the "
                    f"environment with Trac 1.6 first:\n\n"
                    f"    trac-admin {self.path} upgrade\n\n"
                    f"then import it again."
                )
            raise TracImportError(
                f"The database of the Trac environment is at version {version}; "
                f"only Trac 1.6 databases (version {TRAC_DATABASE_VERSION}) can be "
                f"imported. Upgrade the environment with Trac 1.6 "
                f"(trac-admin {self.path} upgrade) and import it again."
            )

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def quote(self, name):
        return self.connection.ops.quote_name(name)

    def query(self, sql, params=()):
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()

    def columns(self, table):
        with self.connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {self.quote(table)} WHERE 1=0")
            return [column[0] for column in cursor.description]

    def rows(self, table, columns, order_by):
        """Iterate over batches of rows of `table`."""
        sql = "SELECT {} FROM {} ORDER BY {}".format(
            ", ".join(map(self.quote, columns)),
            self.quote(table),
            ", ".join(map(self.quote, order_by)),
        )
        with self.connection.chunked_cursor() as cursor:
            cursor.execute(sql)
            while batch := cursor.fetchmany(BATCH_SIZE):
                yield batch

    def count(self, table, where="", params=()):
        sql = f"SELECT COUNT(*) FROM {self.quote(table)}"
        if where:
            sql += f" WHERE {where}"
        return self.query(sql, params)[0][0]


# -- the report


@dataclass
class ImportReport:
    """What an import did, or would do (`dry_run`)."""

    env_path: Path
    database: str = ""
    database_version: int | None = None
    dry_run: bool = False
    #: Rows copied, by Trac table.
    tables: dict = field(default_factory=dict)
    users: list = field(default_factory=list)
    configuration: list = field(default_factory=list)
    files: list = field(default_factory=list)
    not_imported: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    next_steps: list = field(default_factory=list)


# -- values


class _BadValue(ValueError):
    pass


_TIMESTAMP_MIN = to_utimestamp(datetime.min.replace(tzinfo=UTC))
_TIMESTAMP_MAX = to_utimestamp(datetime.max.replace(tzinfo=UTC))


def _to_text(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _to_int(value):
    if value is None or isinstance(value, int):
        return None if value is None else int(value)
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise _BadValue(value)
    text = _to_text(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            raise _BadValue(value) from None
        if number.is_integer():
            return int(number)
        raise _BadValue(value) from None


def _converter(model_field):
    if model_field.get_internal_type() in (
        "AutoField",
        "BigAutoField",
        "BigIntegerField",
        "ForeignKey",
        "IntegerField",
        "PositiveIntegerField",
        "SmallIntegerField",
    ):
        return _to_int
    return _to_text


def _empty_value(model_field):
    """The value replacing a NULL in a column that cannot hold it."""
    return 0 if _converter(model_field) is _to_int else ""


# -- component names


def _module_exists(name):
    try:
        return importlib.util.find_spec(name) is not None
    except ImportError, ValueError:
        return False


def _is_package(name):
    try:
        spec = importlib.util.find_spec(name)
    except ImportError, ValueError:
        return False
    return spec is not None and spec.submodule_search_locations is not None


def map_component_rule(name):
    """Map the name of a ``[components]`` rule of Trac to Tracjo.

    Returns ``(new_name, status)``: `status` is ``"mapped"``, ``"plugin"``
    (a name outside Trac, kept), ``"unknown"`` (a Trac name for which
    Tracjo has nothing, kept) or ``"dropped"`` (a Trac module with no
    counterpart; `new_name` is `None`).
    """
    from .components import registry

    wildcard = name.endswith(".*")
    parts = name.removesuffix(".*").lower().split(".")
    for i in range(len(parts), 0, -1):
        prefix = ".".join(parts[:i])
        if prefix in _TRAC_MODULES_LOWER:
            target = _TRAC_MODULES_LOWER[prefix]
            rest = parts[i:]
            break
    else:
        return name, "plugin"
    if target is None:
        return None, "dropped"

    suffix = ".*" if wildcard else ""
    if not rest:
        return target + suffix, "mapped"
    # A class, or a module of a package not in the table.
    candidate = ".".join([target, *rest])
    if _module_exists(candidate):
        return candidate + suffix, "mapped"
    module_prefix = ".".join([target, *rest[:-1]])
    for cls in registry.components:
        module = cls.__module__
        if cls.__name__.lower() == rest[-1] and (
            module == module_prefix or module.startswith(module_prefix + ".")
        ):
            return f"{module}.{cls.__name__}" + suffix, "mapped"
    if (
        len(rest) == 1
        and target not in sys.modules
        and _module_exists(target)
        and not _is_package(target)
    ):
        # A class of a module that Tracjo did not load, the library it needs
        # being missing (Subversion's bindings): it cannot be checked.
        return candidate + suffix, "mapped"
    return name, "unknown"


# -- the import


class TracImporter:
    """Import the Trac environment at `env_path` into the Tracjo database
    and environment directory.

    :param htpasswd: path of an Apache htpasswd file holding the users'
        passwords
    :param dry_run: do everything in the database, report, then roll back
        and copy no file
    :param progress: a function called with a message as each step starts
    """

    def __init__(self, env_path, htpasswd=None, dry_run=False, progress=None):
        self.env_path = env_path
        self.htpasswd = Path(htpasswd).expanduser() if htpasswd else None
        self.dry_run = dry_run
        self.progress = progress or (lambda message: None)
        self.tracjo_env = Path(settings.TRACJO_ENV_DIR)
        self._settings_to_set = False

    def run(self):
        """Do the import and return its `ImportReport`.

        :raises TracImportError: if the import is refused or fails
        """
        source = self.source = TracEnvironment(self.env_path)
        passwords = self._read_htpasswd() if self.htpasswd else {}
        report = self.report = ImportReport(
            source.path, mask_url(source.database_url), dry_run=self.dry_run
        )
        try:
            source.connect()
            report.database_version = source.database_version
            with transaction.atomic():
                self._check_target()
                self._import_tables()
                self._import_users(passwords)
                self._import_configuration()
                self._reset_sequences()
                self._record_import()
                self._invalidate_caches()
                self._import_files()
                self._list_not_imported()
                if self.dry_run:
                    transaction.set_rollback(True)
        except DatabaseError as e:
            raise TracImportError(
                f"The import failed, nothing was imported: {e}"
            ) from e
        finally:
            source.close()
            config.discard()
            from .cache import cache_manager

            cache_manager.clear()
        self._add_next_steps()
        return report

    # -- checks

    def _check_target(self):
        """Refuse to import into a database that holds data already."""
        from .models import System

        imported = System.objects.filter(name=IMPORT_KEY).first()
        if imported is not None:
            raise TracImportError(
                f"A Trac environment was already imported into this Tracjo "
                f"environment ({imported.value}).{self._start_over()}"
            )
        self._default_pages = self._default_wiki_pages()
        used = []
        for table, label, _order in TABLES:
            queryset = apps.get_model(label)._base_manager.all()
            if table == "wiki":
                queryset = queryset.exclude(pk__in=self._default_pages)
            count = queryset.count()
            if count:
                used.append(f"{table} ({count})")
        if used:
            raise TracImportError(
                f"The Tracjo database holds data already: {', '.join(used)}. "
                f"A Trac environment can only be imported into a new Tracjo "
                f"environment, created with 'tracjo-admin initenv "
                f"--no-default-data'.{self._start_over()}"
            )

    @staticmethod
    def _start_over():
        return (
            "\nTo start over, delete the Tracjo database (the SQLite file, or "
            "drop and create the PostgreSQL or MySQL database), run "
            "'tracjo-admin initenv --no-default-data', then import again."
        )

    def _default_wiki_pages(self):
        """The ids of the rows of the wiki pages that ``initenv`` installs,
        as long as nobody changed them: they make way for the Trac ones."""
        from tracjo.utils.text import unicode_unquote
        from tracjo.wiki.admin import WikiAdmin
        from tracjo.wiki.models import WikiPage

        names = {
            unicode_unquote(name) for name in os.listdir(WikiAdmin().default_pages_dir)
        }
        rows = WikiPage._base_manager.values_list("id", "name", "author")
        return [pk for pk, name, author in rows if name in names and author == "trac"]

    # -- tables

    def _import_tables(self):
        from tracjo.wiki.models import WikiPage

        if self._default_pages:
            WikiPage._base_manager.filter(pk__in=self._default_pages).delete()
            self.report.not_imported.append(
                f"Tracjo's default wiki pages ({_n(len(self._default_pages), 'row')}) "
                f"were replaced by the wiki of the Trac environment."
            )
        self._kept_ids = []
        for table, label, order_by in TABLES:
            model = apps.get_model(label)
            if table not in self.source.tables:
                self.report.warnings.append(f"The Trac database has no {table} table.")
                self.report.tables[table] = 0
                continue
            self.progress(f"Copying {table}")
            self.report.tables[table] = self._copy_table(table, model, order_by)

    def _copy_table(self, table, model, order_by):
        source = self.source
        trac_columns = source.columns(table)
        fields = [
            f
            for f in model._meta.concrete_fields
            if getattr(f, "column", None) in trac_columns
        ]
        columns = [f.column for f in fields]
        extra = [c for c in trac_columns if c not in columns]
        if extra:
            self.report.warnings.append(
                f"Columns of the {table} table that Tracjo does not have, not "
                f"imported: {', '.join(extra)}."
            )
        pk = model._meta.pk
        if pk in fields:
            self._kept_ids.append(model)
        converters = [_converter(f) for f in fields]
        anonymous = "authenticated" in columns and table.startswith("notify_")
        order_by = [c for c in order_by if c in trac_columns] or columns[:1]
        if table in SAVED_ORDER_TABLES and source.connection.vendor == "sqlite":
            # Trac reads these rows in the order the database returns them,
            # which is the order it saved them in (the fields of a ticket
            # change, in the timeline): copy them in that order.
            order_by = ["rowid"]
        is_sqlite = connection.vendor == "sqlite"

        copied = skipped = bad = nulls = 0
        too_long = {}
        for batch in source.rows(table, columns, order_by):
            objs = []
            for row in batch:
                values = {}
                for model_field, convert, value in zip(
                    fields, converters, row, strict=True
                ):
                    try:
                        value = convert(value)
                        if (
                            value is not None
                            and isinstance(model_field, UTimestampField)
                            and not _TIMESTAMP_MIN <= value <= _TIMESTAMP_MAX
                        ):
                            raise _BadValue(value)
                    except _BadValue:
                        bad += 1
                        value = None
                    if (
                        value is None
                        and not model_field.null
                        and not getattr(model_field, "zero_is_null", False)
                    ):
                        nulls += 1
                        value = _empty_value(model_field)
                    max_length = getattr(model_field, "max_length", None)
                    if (
                        max_length
                        and isinstance(value, str)
                        and len(value) > max_length
                    ):
                        too_long[model_field.column] = (
                            too_long.get(model_field.column, 0) + 1
                        )
                    values[model_field.attname] = value
                if anonymous and values["authenticated"] == 0:
                    skipped += 1
                    continue
                objs.append(model(**values))
            if too_long and not is_sqlite:
                details = ", ".join(f"{c} ({n})" for c, n in too_long.items())
                raise TracImportError(
                    f"Values of the {table} table are longer than the columns "
                    f"of Tracjo allow: {details}."
                )
            model._base_manager.bulk_create(objs)
            copied += len(objs)

        if bad:
            self.report.warnings.append(
                f"{table}: {_n(bad, 'value')} of numeric columns that are not numbers, "
                f"or not dates, were imported as NULL."
            )
        if nulls:
            self.report.warnings.append(
                f"{table}: {_n(nulls, 'NULL value')} in columns that Tracjo does not "
                f"allow to be NULL were imported as empty strings or 0."
            )
        if too_long:
            details = ", ".join(f"{c} ({n})" for c, n in too_long.items())
            self.report.warnings.append(
                f"{table}: values longer than Tracjo's columns allow, kept as "
                f"SQLite does not check, but which PostgreSQL and MySQL would "
                f"refuse: {details}."
            )
        if skipped:
            self.report.not_imported.append(
                f"{table}: {_n(skipped, 'row')} of anonymous sessions (anonymous "
                f"sessions are not imported)."
            )
        return copied

    def _reset_sequences(self):
        """Have the ids of new tickets, reports... follow the imported ones."""
        statements = connection.ops.sequence_reset_sql(no_style(), self._kept_ids)
        if statements:
            with connection.cursor() as cursor:
                for sql in statements:
                    cursor.execute(sql)

    # -- users

    def _read_htpasswd(self):
        """Return ``{user: hash}`` from the htpasswd file."""
        try:
            lines = self.htpasswd.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as e:
            raise TracImportError(f"Cannot read {self.htpasswd}: {e}") from e
        from tracjo.accounts.hashers import htpasswd_hasher

        passwords = {}
        self._htpasswd_problems = []
        for number, line in enumerate(lines, 1):
            # As Trac does, ignore comments and what follows the hash
            # ("user:hash:User Name #comment").
            line = line.split("#")[0].strip()
            if not line:
                continue
            user, *fields = line.split(":")
            if not fields or not user:
                self._htpasswd_problems.append(f"line {number} is not 'user:hash'")
            elif (
                len(fields) > 1
                and htpasswd_hasher(fields[0]) is None
                and re.fullmatch(r"[0-9a-fA-F]{32}", fields[1])
            ):
                self._htpasswd_problems.append(
                    f"line {number} ({user}) looks like an htdigest entry, which "
                    f"is not supported"
                )
            else:
                passwords[user] = fields[0]
        return passwords

    def _import_users(self, passwords):
        from tracjo.accounts.hashers import (
            HtpasswdBCryptPasswordHasher,
            htpasswd_hasher,
            installed_htpasswd_algorithms,
        )
        from tracjo.accounts.models import UserPreference

        self.progress("Creating the user accounts")
        report = self.report
        source = self.source
        user_model = get_user_model()
        username_field = user_model._meta.get_field(user_model.USERNAME_FIELD)
        password_length = user_model._meta.get_field("password").max_length
        email_length = user_model._meta.get_field("email").max_length
        name_length = user_model._meta.get_field("name").max_length
        installed = installed_htpasswd_algorithms()
        bcrypt_available = HtpasswdBCryptPasswordHasher.is_available()
        ignore_case = source.get("trac", "ignore_auth_case", "") in (
            "enabled",
            "true",
            "yes",
            "on",
            "1",
        )
        if ignore_case:
            passwords_lower = {user.lower(): h for user, h in passwords.items()}

        sessions = source.query(
            "SELECT sid, last_visit FROM session WHERE authenticated=1 ORDER BY sid"
        )
        attributes = {}
        for sid, name, value in source.query(
            "SELECT sid, name, value FROM session_attribute "
            "WHERE authenticated=1 ORDER BY sid, name"
        ):
            attributes.setdefault(sid, {})[name] = _to_text(value) or ""
        anonymous = source.count("session", "authenticated=0")

        existing = {u.get_username(): u for u in user_model._base_manager.all()}
        new_users, preferences, merged = [], {}, []
        with_password, unsupported, too_long_hashes = [], {}, []
        invalid_names, skipped = [], []
        session_password = 0

        for sid, last_visit in sessions:
            sid = _to_text(sid)
            if not sid or len(sid) > username_field.max_length:
                skipped.append(sid)
                continue
            attrs = dict(attributes.get(sid, {}))
            name = attrs.pop("name", "")
            email = attrs.pop("email", "")
            stored_hash = attrs.pop(PASSWORD_ATTRIBUTE, None)
            if len(email) > email_length:
                report.warnings.append(
                    f"The e-mail address of {sid} is too long and was not imported."
                )
                email = ""
            if len(name) > name_length:
                name = name[:name_length]
            try:
                last_visit = _to_int(last_visit)
            except _BadValue:
                last_visit = None
            last_login = datetime.fromtimestamp(last_visit, UTC) if last_visit else None

            htpasswd_hash = passwords.get(sid)
            if htpasswd_hash is None and ignore_case:
                htpasswd_hash = passwords_lower.get(sid.lower())
            if htpasswd_hash is None and stored_hash:
                htpasswd_hash = stored_hash
                session_password += 1
            encoded = None
            if htpasswd_hash:
                hasher = htpasswd_hasher(htpasswd_hash)
                if hasher is None or (
                    hasher is HtpasswdBCryptPasswordHasher and not bcrypt_available
                ):
                    kind = "unknown format" if hasher is None else "bcrypt"
                    unsupported.setdefault(kind, []).append(sid)
                else:
                    encoded = f"{hasher.algorithm}${htpasswd_hash}"
                    if hasher.algorithm not in installed:
                        unsupported.setdefault(
                            f"{hasher.algorithm}, not in PASSWORD_HASHERS", []
                        ).append(sid)
                    if len(encoded) > password_length:
                        too_long_hashes.append(sid)
                        encoded = None

            try:
                username_field.run_validators(sid)
            except ValidationError:
                invalid_names.append(sid)

            user = existing.get(sid)
            if user is not None:
                changed = []
                if name and not user.name:
                    user.name = name
                    changed.append("name")
                if email and not user.email:
                    user.email = email
                    changed.append("email")
                if encoded and not user.has_usable_password():
                    user.password = encoded
                    changed.append("password")
                    with_password.append(sid)
                if changed:
                    user.save(update_fields=changed)
                merged.append(sid)
                known = set(user.preferences.values_list("name", flat=True))
                preferences[sid] = {k: v for k, v in attrs.items() if k not in known}
                continue

            user = user_model(
                username=sid,
                name=name,
                email=email,
                last_login=last_login,
                is_active=True,
                password=encoded or make_password(None),
            )
            if encoded:
                with_password.append(sid)
            new_users.append(user)
            preferences[sid] = attrs

        for start in range(0, len(new_users), BATCH_SIZE):
            user_model._base_manager.bulk_create(new_users[start : start + BATCH_SIZE])
        ids = dict(
            user_model._base_manager.filter(
                **{f"{user_model.USERNAME_FIELD}__in": list(preferences)}
            ).values_list(user_model.USERNAME_FIELD, "id")
        )
        rows = [
            UserPreference(user_id=ids[sid], name=name, value=value)
            for sid, attrs in preferences.items()
            for name, value in sorted(attrs.items())
        ]
        UserPreference.objects.bulk_create(rows, batch_size=BATCH_SIZE)

        report.users.append(
            f"{_n(len(new_users), 'account')} created from the authenticated "
            f"sessions, with {_n(len(rows), 'preference')}."
        )
        if merged:
            report.users.append(
                f"{_n(len(merged), 'account')} existed already and were completed: "
                f"{', '.join(merged)}."
            )
        if with_password:
            origin = [str(self.htpasswd)] if self.htpasswd else []
            if session_password:
                origin.append("the password attribute of their session")
            others = len(new_users) + len(merged) - len(with_password)
            report.users.append(
                f"{_n(len(with_password), 'account')} got their password from "
                f"{' or '.join(origin)}"
                + (
                    f"; {_n(others, 'other')} have no usable password."
                    if others
                    else "."
                )
            )
        else:
            report.users.append(
                "The accounts have no usable password: Trac does not store "
                "passwords. Import them from the web server's htpasswd file "
                "with --htpasswd, or set them ('tracjo-admin changepassword', "
                "Django's admin)."
            )
        if self.htpasswd:
            session_users = set(existing) | {u.get_username() for u in new_users}
            outside = sorted(u for u in passwords if u not in session_users)
            if outside:
                report.not_imported.append(
                    f"{_n(len(outside), 'user')} of the htpasswd file never logged "
                    f"in to the Trac environment and got no account: "
                    f"{_some(outside)}."
                )
            for problem in self._htpasswd_problems:
                report.warnings.append(f"{self.htpasswd}: {problem}.")
        report.users.append(
            f"{_n(anonymous, 'anonymous session')} not imported: Tracjo keeps the "
            f"preferences of anonymous visitors in Django sessions."
        )
        for kind, users in sorted(unsupported.items()):
            if kind == "bcrypt":
                message = (
                    "bcrypt hashes need the bcrypt package (pip install bcrypt) "
                    "and were not imported"
                )
            elif kind == "unknown format":
                message = "hashes of a format Tracjo cannot verify were not imported"
            else:
                message = f"passwords use the {kind}: they cannot be checked"
            report.warnings.append(f"{message}: {_some(users)}.")
        if too_long_hashes:
            report.warnings.append(
                f"Password hashes too long for Django's password column "
                f"({password_length} characters) were not imported: "
                f"{_some(too_long_hashes)}."
            )
        if invalid_names:
            report.warnings.append(
                f"User names that Tracjo's forms would refuse (they can still "
                f"log in): {_some(invalid_names)}."
            )
        if skipped:
            report.warnings.append(
                f"Sessions whose name cannot be a user name were not imported: "
                f"{_some(map(repr, skipped))}."
            )
        orphans = set(attributes) - {_to_text(sid) for sid, _ in sessions}
        if orphans:
            report.not_imported.append(
                f"Attributes of {_n(len(orphans), 'authenticated session')} that "
                f"do not exist: {_some(sorted(orphans))}."
            )

    # -- configuration

    def _import_configuration(self):
        from .components import registry

        self.progress("Importing conf/trac.ini")
        report = self.report
        source = self.source
        lines = report.configuration
        values = {}
        settings_options = []
        trac_only = []
        rules = []
        for section, options in source.config.items():
            for name, value in options.items():
                if (section, name) in TRAC_ONLY_OPTIONS:
                    if value.strip() != TRAC_ONLY_OPTIONS[section, name]:
                        trac_only.append(f"[{section}] {name} = {value}")
                    else:
                        trac_only.append(f"[{section}] {name}")
                    continue
                if (section, name) in SETTINGS_OPTIONS or section == "inherit":
                    if value.strip():
                        if (section, name) == ("trac", "database"):
                            value = mask_url(value)
                        setting = SETTINGS_OPTIONS.get(
                            (section, name), "no counterpart"
                        )
                        settings_options.append(
                            f"[{section}] {name} = {value}  ->  {setting}"
                        )
                    continue
                if section == "components":
                    new_name, status = map_component_rule(name)
                    rules.append((name, new_name, value, status))
                    if new_name is None:
                        continue
                    name = new_name.lower()
                values.setdefault(section, {})[name] = value

        ticket = values.setdefault("ticket", {})
        preserve = source.get("ticket", "preserve_newlines", "default")
        initial = source.system.get("initial_database_version")
        try:
            initial = int(initial)
        except TypeError, ValueError:
            initial = None
        if preserve.strip().lower() == "default" and (
            initial is None or initial < TRAC_011_DATABASE_VERSION
        ):
            ticket["preserve_newlines"] = "no"
            lines.append(
                f"[ticket] preserve_newlines set to 'no': the Trac database was "
                f"created before Trac 0.11 (initial database version "
                f"{initial if initial is not None else 'unknown'}), for which "
                f"Trac's 'default' means no."
            )
        if not ticket:
            del values["ticket"]

        # The sections of trac.ini replace those of the new environment
        # (the default ticket workflow of `initenv`, for example).
        from .models import ConfigOption

        stored = {}
        for section, name in ConfigOption.objects.values_list("section", "name"):
            stored.setdefault(section, set()).add(name)
        for section in values:
            for name in stored.get(section, ()):
                if name not in values[section]:
                    config.remove(section, name)

        imported = defaults = 0
        for section, options in values.items():
            for name, value in options.items():
                option = Option.registry.get((section, name))
                inherited = config._parent_value(section, name)
                if (
                    option is not None
                    and inherited is None
                    and _normalize(option, value) == option.dumps(option.default)
                ):
                    defaults += 1
                    if name in stored.get(section, ()):
                        config.remove(section, name)
                    continue
                config.set(section, name, value)
                imported += 1
        config.save()
        registry.reset()

        lines.insert(
            0,
            f"{_n(imported, 'option')} imported from {source.config_path}; {defaults} "
            f"equal to Tracjo's defaults were not stored.",
        )
        if source.parents:
            lines.append(
                "The configuration inherits from "
                + ", ".join(map(str, source.parents))
                + ": list these files in TRACJO_CONFIG_FILES (they were not "
                "imported)."
            )
        if settings_options:
            self._settings_to_set = True
            lines.append("Options that are Django settings in Tracjo, not imported:")
            lines.extend(f"  {line}" for line in settings_options)
        if trac_only:
            lines.append(
                "Options of Trac that Tracjo has no use for, not imported: "
                + ", ".join(trac_only)
                + "."
            )
        if rules:
            lines.append("[components] rules:")
            for old, new, value, status in rules:
                if status == "mapped":
                    lines.append(f"  {old} -> {new} = {value}")
                elif status == "dropped":
                    lines.append(
                        f"  {old} = {value}: no counterpart in Tracjo, left out"
                    )
                elif status == "plugin":
                    lines.append(f"  {old} = {value}: not Trac's (a plugin?), kept")
                else:
                    lines.append(
                        f"  {old} = {value}: Tracjo has no such component, kept"
                    )
        unknown = sorted(
            section
            for section in values
            if section not in ConfigSection.registry
            and not any(s == section for s, _name in Option.registry)
        )
        if unknown:
            lines.append(
                "Sections that no Tracjo component reads, imported as they are: "
                + ", ".join(f"[{s}]" for s in unknown)
                + "."
            )
        self._check_extension_options(values)
        self._copy_configuration_files(values)

    def _check_extension_options(self, values):
        """Warn about options naming components that Tracjo lacks, which
        would make pages fail."""
        from tracjo.utils.html import plaintext

        for section, options in values.items():
            for name in options:
                option = Option.registry.get((section, name))
                if not isinstance(option, (ExtensionOption, OrderedExtensionsOption)):
                    continue
                try:
                    option.get()
                except Exception as e:  # reported, not raised
                    self.report.warnings.append(
                        f"[{section}] {name}: {plaintext(str(e), keeplinebreaks=False)}"
                    )

    def _copy_configuration_files(self, values):
        """Copy the files named by path options with relative paths."""
        path_options = set(PATH_OPTIONS) | {
            key
            for key, option in Option.registry.items()
            if isinstance(option, PathOption)
        }
        source_conf = self.source.path / "conf"
        target_conf = self.tracjo_env / "conf"
        self._conf_files = []
        for section, name in sorted(path_options):
            value = values.get(section, {}).get(name, "").strip()
            if not value:
                continue
            path = Path(value)
            if path.is_absolute():
                if path.resolve().is_relative_to(self.source.path):
                    self.report.warnings.append(
                        f"[{section}] {name} = {value} is in the Trac environment: "
                        f"copy the file and change the option."
                    )
                continue
            src = (source_conf / path).resolve()
            dst = (target_conf / path).resolve()
            if not src.is_file():
                self.report.warnings.append(
                    f"[{section}] {name}: {src} does not exist."
                )
            elif not dst.is_relative_to(self.tracjo_env):
                self.report.warnings.append(
                    f"[{section}] {name} = {value} points outside the environment "
                    f"directory: copy {src} yourself."
                )
            else:
                self._conf_files.append((f"[{section}] {name}", src, dst))

    # -- files

    def _import_files(self):
        report = self.report
        verb = "would be copied" if self.dry_run else "copied"
        attachments = self.source.path / "files" / "attachments"
        if attachments.is_dir():
            count, size = _tree_size(attachments)
            target = Path(settings.MEDIA_ROOT) / "attachments"
            self._copy_tree(attachments, target)
            report.files.append(
                f"{_n(count, 'attachment file')} ({_size(size)}) {verb} to {target}."
            )
            self._check_attachment_files(attachments)
        files = self.source.path / "files"
        if files.is_dir():
            others = sorted(p.name for p in files.iterdir() if p.name != "attachments")
            if others:
                report.not_imported.append(
                    "files/: " + ", ".join(others) + " (only attachments are imported)."
                )

        htdocs = self.source.path / "htdocs"
        if htdocs.is_dir() and any(htdocs.iterdir()):
            count, size = _tree_size(htdocs)
            target = self.tracjo_env / "htdocs"
            self._copy_tree(htdocs, target)
            report.files.append(
                f"{_n(count, 'file')} of htdocs ({_size(size)}) {verb} to {target}."
            )

        templates = self.source.path / "templates"
        if templates.is_dir():
            names = sorted(
                str(p.relative_to(templates))
                for p in templates.rglob("*")
                if p.is_file() and not p.name.endswith(".sample")
            )
            if names:
                target = self.tracjo_env / "templates" / "trac"
                self._copy_tree(
                    templates, target, ignore=shutil.ignore_patterns("*.sample")
                )
                report.files.append(
                    f"{_n(len(names), 'site template')} {verb} to {target}."
                )
                report.warnings.append(
                    "Trac's site templates (" + ", ".join(names) + ") are Jinja2 "
                    "templates, which Tracjo cannot use: they were copied to "
                    "templates/trac/ for reference. Write them again as Django "
                    "templates (site_head.html, site_header.html, "
                    "site_footer.html) in templates/."
                )

        for label, src, dst in self._conf_files:
            if not self.dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            report.files.append(f"{src.name} ({label}) {verb} to {dst}.")

    def _copy_tree(self, src, dst, ignore=None):
        if self.dry_run:
            return
        try:
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)
        except (OSError, shutil.Error) as e:
            raise TracImportError(
                f"Copying {src} to {dst} failed, nothing was imported in the "
                f"database (files copied so far are left in place, a new import "
                f"overwrites them): {e}"
            ) from e

    def _check_attachment_files(self, attachments_dir):
        """Warn about attachments whose file is missing."""
        from tracjo.attachments.models import Attachment

        missing = []
        for realm, parent_id, filename in Attachment._base_manager.values_list(
            "parent_realm", "parent_id", "filename"
        ):
            path = Attachment._get_path(
                str(attachments_dir), realm, parent_id, filename
            )
            if not os.path.isfile(path):
                missing.append(f"{realm}:{parent_id}:{filename}")
        if missing:
            self.report.warnings.append(
                f"{_n(len(missing), 'attachment')} without a file in the Trac "
                f"environment: {_some(missing)}."
            )

    def _list_not_imported(self):
        report = self.report
        source = self.source
        copied = {table for table, _label, _order in TABLES}
        for table in sorted(source.tables - copied):
            reason = SKIPPED_TABLES.get(table)
            if reason is None:
                count = source.count(table)
                report.not_imported.append(
                    f"Table {table} ({_n(count, 'row')}): not a Trac table (a "
                    f"plugin's?)."
                )
            elif table in ("cache", "auth_cookie", "system"):
                report.not_imported.append(f"Table {table}: {reason}.")
        other_rows = sorted(
            f"{name} = {value}"
            for name, value in source.system.items()
            if name not in ("database_version", "initial_database_version")
        )
        if other_rows:
            report.not_imported.append(
                "Rows of the system table written by plugins: "
                + ", ".join(other_rows)
                + "."
            )
        plugins = source.path / "plugins"
        if plugins.is_dir():
            names = sorted(p.name for p in plugins.iterdir())
            if names:
                report.not_imported.append(
                    "Plugins (Trac plugins do not work with Tracjo): "
                    + ", ".join(names)
                    + "."
                )

    # -- bookkeeping

    def _record_import(self):
        from .models import System

        System.objects.update_or_create(
            name=IMPORT_KEY,
            defaults={"value": f"{self.source.path} on {timezone.now().isoformat()}"},
        )

    def _invalidate_caches(self):
        """The rows were inserted in bulk, which sends no signal: tell the
        caches built from them."""
        from tracjo.accounts.api import invalidate_known_users_cache
        from tracjo.perm.api import DefaultPermissionStore, PermissionSystem
        from tracjo.tickets.models import invalidate_caches as invalidate_tickets
        from tracjo.versioncontrol.api import RepositoryManager
        from tracjo.versioncontrol.cache import invalidate_metadata
        from tracjo.versioncontrol.models import RepositoryAttribute
        from tracjo.wiki.api import WikiSystem
        from tracjo.wiki.interwiki import InterWikiMap

        from .components import registry

        invalidate_tickets(milestones=True)
        DefaultPermissionStore().invalidate()
        PermissionSystem().invalidate_superusers()
        WikiSystem().invalidate()
        InterWikiMap().invalidate()
        invalidate_known_users_cache()
        manager = registry[RepositoryManager]
        if manager is not None:
            manager.reload_repositories()
        for repos_id in set(
            RepositoryAttribute._base_manager.values_list("id", flat=True)
        ):
            invalidate_metadata(repos_id)

    def _add_next_steps(self):
        report = self.report
        if report.dry_run:
            return
        report.next_steps.append(
            "Run 'tracjo-admin wiki upgrade' to replace Trac's documentation "
            "pages with Tracjo's."
        )
        if self._settings_to_set or self.source.parents:
            report.next_steps.append(
                "Set the Django settings listed under Configuration."
            )
        if report.tables.get("repository"):
            report.next_steps.append(
                "Check the repositories ('tracjo-admin repository list') and "
                "resynchronize them if needed ('tracjo-admin repository resync "
                '"*"\').'
            )


def _n(count, word):
    """``"1 row"``, ``"2 rows"``."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _some(items, limit=10):
    items = list(items)
    text = ", ".join(map(str, items[:limit]))
    if len(items) > limit:
        text += f" and {len(items) - limit} more"
    return text


def _normalize(option, value):
    try:
        return option.normalize(value)
    except Exception:  # a value the option cannot read
        return value


def _tree_size(path):
    count = size = 0
    for item in path.rglob("*"):
        if item.is_file():
            count += 1
            size += item.stat().st_size
    return count, size


def _size(size):
    from tracjo.utils.text import pretty_size

    return pretty_size(size)
