# Deploying Tracjo

This guide covers installing Tracjo, creating an environment, serving it with
a WSGI or ASGI server behind a web server, and maintaining it: hooks,
upgrades, backups, logging. It plays the part of Trac's TracInstall,
TracModWSGI, TracUpgrade, TracBackup and TracRepositoryAdmin pages.

A Tracjo site serves one project. Its local files live in an *environment
directory*, as a Trac environment does; its project options (everything Trac
keeps in `trac.ini`) live in the database; its deployment settings are Django
settings, read from environment variables or from a settings module of the
site. `tracjo-admin` is the administration command, Tracjo's `trac-admin`.

The examples use this layout; adapt the paths:

| Path | Contents |
|---|---|
| `/srv/tracjo/src` | a checkout of Tracjo, with its virtual environment in `.venv` |
| `/srv/tracjo/env` | the environment directory (`TRACJO_ENV_DIR`) |
| `/srv/tracjo/site` | the settings module of the site, if any |
| `/srv/tracjo/www` | what `tracjo-admin deploy` writes for the web server |

## Installing

Tracjo needs Python 3.15. Install it from a checkout, with
[uv](https://docs.astral.sh/uv/):

```sh
cd /srv/tracjo/src
uv sync --no-dev --extra postgresql --extra pygments
```

which creates `.venv` with `tracjo-admin` in `.venv/bin`, or with pip, in
a virtual environment of your choice:

```sh
pip install "/srv/tracjo/src[postgresql,pygments]"
```

The optional dependencies ("extras"):

| Extra | Installs | For |
|---|---|---|
| `postgresql` | psycopg 3 | a PostgreSQL database |
| `mysql` | mysqlclient | a MySQL or MariaDB database; building it needs the MySQL client development files (`pkg-config mysqlclient`) |
| `pygments` | Pygments | syntax highlighting |
| `rest` | docutils | reStructuredText in wiki pages |
| `textile` | textile | Textile in wiki pages |

Git repositories need the `git` program. Subversion repositories need the
Python bindings of Subversion, which are not on PyPI (see
[Optional components](#optional-components)).

The examples below run `tracjo-admin` from the virtual environment: put
`/srv/tracjo/src/.venv/bin` in the `PATH`, or call it by its full path.

## Creating an environment

```sh
export TRACJO_ENV_DIR=/srv/tracjo/env
tracjo-admin initenv "My Project"
tracjo-admin createsuperuser
```

`initenv` creates the environment directory, a secret key in
`conf/secret_key`, the database schema and Trac's default data (components,
milestones, reports, wiki pages, permissions); `--no-default-data` leaves
the sample data out. Run again on an existing environment, it applies the
migrations that are missing and leaves the data alone. `createsuperuser`
creates an administrator account: superusers hold `TRAC_ADMIN`.

Without `TRACJO_ENV_DIR`, the environment directory is `./tracjo-env`. Every
`tracjo-admin` command and the web server must see the same environment
variables (the environment directory and the settings below).

The environment directory holds:

| Directory | Contents |
|---|---|
| `conf/` | the secret key |
| `db/` | the SQLite database (`db/tracjo.db`), when SQLite is used, and the backups made by `upgrade` |
| `files/` | the attachments |
| `htdocs/` | static files of the site, served under `/chrome/site/` |
| `log/` | log files |
| `plugins/` | single-file plugins |
| `templates/` | templates of the site, overriding Tracjo's |
| `static/` | where `collectstatic` collects the static files |

For a quick look, `TRACJO_DEBUG=1 tracjo-admin runserver` serves the site on
<http://127.0.0.1:8000/>; Django's development server is not for production.

## Settings

### Environment variables

`tracjo.conf.settings`, the default settings module, reads these variables:

| Variable | Meaning |
|---|---|
| `TRACJO_ENV_DIR` | Environment directory (default `./tracjo-env`) |
| `TRACJO_DATABASE` | Database connection string, as Trac's `[trac] database` (default `sqlite:db/tracjo.db`, relative to the environment directory); `postgres://user:password@host:5432/dbname?schema=tracjo`, `postgres://user@/dbname?host=/var/run/postgresql` (Unix socket), `mysql://user:password@host:3306/dbname` |
| `TRACJO_SECRET_KEY` | Secret key (default: read from `conf/secret_key`) |
| `TRACJO_DEBUG` | `1` enables Django's debug mode; never in production |
| `TRACJO_ALLOWED_HOSTS` | Comma-separated host names the site answers to (Django's `ALLOWED_HOSTS`); required when debug mode is off |
| `TRACJO_REMOTE_USER` | `1` trusts the user name set by the web server (see [Authentication](#authentication)) |
| `TRACJO_SERVE_STATIC` | `0` when the web server serves `/chrome/` (see [Static files](#static-files)) |
| `TRACJO_SECURE_COOKIES` | `1` sends the session and CSRF cookies over HTTPS only (Trac's `[trac] secure_cookies`) |
| `TRACJO_LOG_LEVEL` | Level of the `tracjo` logger in Django's logging configuration (default `INFO`) |

### A settings module for the site

Anything else is set in a settings module of the site, which starts from
Tracjo's:

```python
# /srv/tracjo/site/tracjo_site.py
from tracjo.conf.settings import *  # noqa: F403

# The web server serves the static files (see "Static files").
TRACJO_SERVE_STATIC = False

# Behind a proxy terminating HTTPS, which sets X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Site-wide defaults of the project options.
TRACJO_CONFIG = {"notification": {"smtp_enabled": "true"}}
TRACJO_CONFIG_FILES = ["/srv/tracjo/site/global.ini"]

# How e-mail is sent (see "E-mail").
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {"host": "smtp.example.org", "port": 587, "use_tls": True},
    }
}
```

Select it for `tracjo-admin` and for the web server with:

```sh
export PYTHONPATH=/srv/tracjo/site DJANGO_SETTINGS_MODULE=tracjo_site
```

(`tracjo-admin deploy` writes both into the scripts it creates.) The
environment variables above still apply, since the module imports Tracjo's.
Classes such as middleware cannot be defined in the settings module itself:
put them in another module of the same directory.

### Project options

The project options, Trac's `trac.ini`, are stored in the database: edit them
with `tracjo-admin config set <section> <option> <value>` or in the web
administration (`/admin`). Their defaults can be given by the site:
`TRACJO_CONFIG` holds `{section: {option: value}}`, and `TRACJO_CONFIG_FILES`
lists ini files (Trac's `[inherit] file`), in which values are read as in
`trac.ini`. A value stored in the database wins over these.

```sh
tracjo-admin config set project name "My Project"
tracjo-admin config get project descr
```

## Running the site

### `tracjo-admin deploy`

```sh
tracjo-admin deploy /srv/tracjo/www
```

collects the static files into `/srv/tracjo/www/htdocs` (as Django's
`collectstatic` does, with Trac's layout: `common/`, `site/`, one directory
per plugin) and writes two scripts into `/srv/tracjo/www/cgi-bin`:

- `tracjo_wsgi.py`, a WSGI application;
- `tracjo_asgi.py`, an ASGI application.

Both set `TRACJO_ENV_DIR` and `DJANGO_SETTINGS_MODULE` to the values the
command ran with (and put the directory of a site settings module on the
Python path); the other variables, `TRACJO_DATABASE` and
`TRACJO_ALLOWED_HOSTS` for example, must be set in the environment of the
server, and the command lists those it ran with. Trac's `deploy` also writes
CGI and FastCGI scripts: Tracjo does not support those front ends. Run
`deploy` again after upgrading Tracjo or changing the files of the
environment's `htdocs/`.

Tracjo can also be served without `deploy`: its own entry points are
`tracjo.conf.wsgi:application` and `tracjo.conf.asgi:application`, which
read the environment variables only.

### gunicorn (WSGI)

```sh
pip install gunicorn          # or: uv pip install gunicorn
export TRACJO_ALLOWED_HOSTS=trac.example.org
gunicorn --pythonpath /srv/tracjo/www/cgi-bin --bind 127.0.0.1:8000 \
    --workers 4 tracjo_wsgi:application
```

### uvicorn (ASGI)

```sh
pip install uvicorn
export TRACJO_ALLOWED_HOSTS=trac.example.org
uvicorn --app-dir /srv/tracjo/www/cgi-bin --host 127.0.0.1 --port 8000 \
    --workers 4 tracjo_asgi:application
```

Tracjo's views are synchronous: under ASGI, Django runs them in threads.

Run the server under a process supervisor (systemd, for example), as the
user owning the environment directory: it writes to the database, `files/`
and `log/`.

### Behind nginx

nginx serves the static files and passes the other requests to the
application server:

```nginx
server {
    listen 443 ssl;
    server_name trac.example.org;
    # ssl_certificate ...;

    location /chrome/ {
        alias /srv/tracjo/www/htdocs/;
        expires 7d;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 10m;  # [attachment] max_size
    }
}
```

With HTTPS, set `SECURE_PROXY_SSL_HEADER` as in the settings module above,
so that Django knows the request was secure (its CSRF checks compare the
origin of forms with it), and `TRACJO_SECURE_COOKIES=1`.

### Behind Apache

With `mod_proxy`, likewise:

```apache
<VirtualHost *:443>
    ServerName trac.example.org
    Alias /chrome/ /srv/tracjo/www/htdocs/
    <Directory /srv/tracjo/www/htdocs>
        Require all granted
    </Directory>
    ProxyPass /chrome/ !
    ProxyPass / http://127.0.0.1:8000/
    ProxyPassReverse / http://127.0.0.1:8000/
    RequestHeader set X-Forwarded-Proto "https"
</VirtualHost>
```

With `mod_wsgi` (built for the Python of the virtual environment), Apache
runs the WSGI script itself:

```apache
WSGIDaemonProcess tracjo python-home=/srv/tracjo/src/.venv
WSGIProcessGroup tracjo
WSGIScriptAlias / /srv/tracjo/www/cgi-bin/tracjo_wsgi.py
Alias /chrome/ /srv/tracjo/www/htdocs/
<Directory /srv/tracjo/www>
    Require all granted
</Directory>
```

`mod_wsgi` does not copy Apache's `SetEnv` values into `os.environ`: set
the other variables of the site (`TRACJO_DATABASE`, `TRACJO_ALLOWED_HOSTS`)
in the environment Apache starts with, or add them to the script.

## Static files

Tracjo serves its static files itself under `/chrome/`, as Trac does, which
is convenient but slow. In production, have the web server serve them:

1. collect them, with `tracjo-admin deploy /srv/tracjo/www` (into
   `/srv/tracjo/www/htdocs`) or with `tracjo-admin collectstatic` (into the
   environment's `static/` directory, Django's `STATIC_ROOT`);
2. serve that directory under `/chrome/` (see the nginx and Apache
   examples);
3. set the environment variable `TRACJO_SERVE_STATIC=0`, or
   `TRACJO_SERVE_STATIC = False` in the settings module of the site.

The files of the environment's `htdocs/` directory are collected under
`site/` (`/chrome/site/...`) when that directory exists. Collect again after
changing them.

## Authentication

**The login form.** By default, users log in at `/login` with the password of
their account. Accounts are created by `tracjo-admin createsuperuser`, in
Django's administration (`/django-admin/`), or imported from Trac
(`import_trac`); `tracjo-admin changepassword <user>` sets a password.
`tracjo-admin session add <user>` creates an account without a password, for
web-server authentication. Trac's `[trac] ignore_auth_case` and
`check_auth_ip` options apply.

**Web-server authentication.** With `TRACJO_REMOTE_USER=1`, Tracjo trusts the
user name that the web server sets in the `REMOTE_USER` variable of the WSGI
request, as Trac does with HTTP authentication, and creates the account on
the first login. As with Trac, the web server need only authenticate
`/login`: the user then stays logged in on the other pages until they log
out (Django's `PersistentRemoteUserMiddleware`). Protecting the whole site
works too. `REMOTE_USER` is set by servers that run the application
themselves, such as Apache with `mod_wsgi`:

```apache
<Location /login>
    AuthType Basic
    AuthName "Tracjo"
    AuthUserFile /srv/tracjo/htpasswd
    Require valid-user
</Location>
```

A proxy cannot set it for gunicorn or uvicorn. There, the proxy can pass the
user name in a header, which a middleware of the site reads instead; the
proxy must then remove that header from the requests of clients, so that
they cannot supply their own:

```python
# /srv/tracjo/site/tracjo_site_auth.py
from django.contrib.auth.middleware import PersistentRemoteUserMiddleware


class ProxyRemoteUserMiddleware(PersistentRemoteUserMiddleware):
    header = "HTTP_X_REMOTE_USER"
```

```python
# in /srv/tracjo/site/tracjo_site.py, with TRACJO_REMOTE_USER=1
MIDDLEWARE = [
    "tracjo_site_auth.ProxyRemoteUserMiddleware"
    if name == "django.contrib.auth.middleware.PersistentRemoteUserMiddleware"
    else name
    for name in MIDDLEWARE  # noqa: F405
]
```

```nginx
location / {
    auth_basic "Tracjo";
    auth_basic_user_file /srv/tracjo/htpasswd;
    proxy_set_header X-Remote-User $remote_user;
    # ... as above
}
```

## E-mail

Notifications are sent when `[notification] smtp_enabled` is true:

```sh
tracjo-admin config set notification smtp_enabled true
tracjo-admin config set notification smtp_from trac@example.org
```

They go through the default mailer of Django's `MAILERS` setting (Django
6.1), an SMTP server on `localhost` unless the settings module of the site
says otherwise. Trac's `[notification] smtp_server`, `smtp_port`,
`smtp_user`, `smtp_password`, `use_tls` (and Tracjo's `use_ssl`) options,
when set, replace the `OPTIONS` of that mailer. Set `[notification]
email_sender = SendmailEmailSender` to use a `sendmail` program instead
(`[notification] sendmail_path`). `tracjo-admin sendtestemail <address>`
checks the mailer.

## Optional components

The components of `tracjo.contrib` (Trac's `tracopt`) are disabled until
enabled in the `[components]` section, in the web administration (*Plugins*)
or with `config set`:

| Components | For |
|---|---|
| `tracjo.contrib.versioncontrol.git.*` | Git repositories (needs the `git` program; `[git] git_bin`) |
| `tracjo.contrib.versioncontrol.svn.*` | Subversion repositories (needs the Python bindings of Subversion; this backend is still being ported) |
| `tracjo.contrib.ticket.commit_updater.*` | ticket comments and closing from commit messages (`Refs #123`, `Fixes #123`); needs the hooks below |
| `tracjo.contrib.perm.authz_policy.*` | fine-grained permissions from an authz file (`[authz_policy] authz_file`); add `AuthzPolicy` in front of `[trac] permission_policies` |
| `tracjo.contrib.perm.config_perm_provider.*` | extra permissions declared in `[extra-permissions]` |
| `tracjo.contrib.ticket.clone.*`, `tracjo.contrib.ticket.deleter.*` | the ticket *Clone* button, deleting tickets and comments |

```sh
tracjo-admin config set components "tracjo.contrib.versioncontrol.git.*" enabled
tracjo-admin config set trac permission_policies \
    "AuthzPolicy, DefaultWikiPolicy, DefaultTicketPolicy, DefaultPermissionPolicy, LegacyAttachmentPolicy"
```

Single-file plugins go into the environment's `plugins/` directory.

## AI applications

AI applications use the site through the Model Context Protocol, at `/mcp`,
on behalf of the users who have the `MCP_ACCESS` permission. The web server
must not ask for a password there and must pass on the `Authorization` header
(`WSGIPassAuthorization On` with `mod_wsgi`). [MCP.md](MCP.md) has the details.

## Repositories and hooks

Repositories are declared with `tracjo-admin repository`:

```sh
tracjo-admin repository add project /srv/git/project.git git
tracjo-admin repository resync project
tracjo-admin repository list
```

As in Trac, repositories are synchronized explicitly, by hooks calling
`tracjo-admin changeset added <repos> <rev> [rev] [...]` after commits and
`tracjo-admin changeset modified <repos> <rev> [rev] [...]` after changes of
revision properties; the commit ticket updater only works this way.
`<repos>` is the name of the repository (`"(default)"` for the default one)
or its directory. The command exits with status 2 and prints the errors when
it fails. Alternatively, `tracjo-admin repository set <repos>
sync_per_request true` synchronizes the repository at the start of each
request, without notifying the commit ticket updater.

The hooks run `tracjo-admin` as the user running them, who must be able to
write to the database and to the environment's `log/` directory, and with
the environment variables of the site (`TRACJO_ENV_DIR`, and
`TRACJO_DATABASE` or `DJANGO_SETTINGS_MODULE` and `PYTHONPATH` if used).

**Subversion.** `contrib/tracjo-svn-hook` (adapted from Trac's
`trac-svn-hook`) runs `tracjo-admin` in the background and logs to
`log/svn-hooks-<repository>.log` in the environment. Read its header, then
call it from the repository's `hooks/post-commit`:

```sh
#!/bin/sh
export TRACJO_ENV=/srv/tracjo/env
export TRACJO_PATH=/srv/tracjo/src/.venv/bin
/srv/tracjo/src/contrib/tracjo-svn-hook "$1" "$2"
```

and, if revision properties may be changed, from `hooks/post-revprop-change`:

```sh
#!/bin/sh
export TRACJO_ENV=/srv/tracjo/env
export TRACJO_PATH=/srv/tracjo/src/.venv/bin
if [ "$4" = "svn:log" -o "$4" = "svn:author" ]; then
    /srv/tracjo/src/contrib/tracjo-svn-hook "$1" "$2" "$3" "$4"
fi
```

**Git.** For a repository that is pushed to, copy
`contrib/tracjo-git-post-receive` to its `hooks/post-receive`, make it
executable, and set `TRACJO_ENV_DIR`, `TRACJO_REPOS` (the name of the
repository in Tracjo) and `TRACJO_PATH` at its top or in the environment of
the hook. It notifies Tracjo of every commit pushed. For a repository
committed to on the machine hosting Tracjo, a `hooks/post-commit` does:

```sh
#!/bin/sh
export TRACJO_ENV_DIR=/srv/tracjo/env
/srv/tracjo/src/.venv/bin/tracjo-admin changeset added project "$(git rev-parse HEAD)"
```

## The administration console

`tracjo-admin console` opens the interactive console of `trac-admin <env>`:
the commands of `trac-admin` without the `tracjo-admin` prefix, `help` and
`help <command>`, completion of commands and arguments with the Tab key,
and a history kept in `~/.tracjo_admin_history`. `quit`, `exit` or the end
of input leave it.

```text
$ tracjo-admin console
Welcome to tracjo-admin 0.1.0
Interactive Tracjo administration console.

Type:  '?' or 'help' for help on commands.

Tracjo [/srv/tracjo/env]> component list
```

`tracjo-admin console <command>` runs one command of the console and exits
with `trac-admin`'s status (2 on error): `tracjo-admin console help` lists
the commands. The same commands are management commands of their own:
`tracjo-admin component list`.

## Upgrading

1. Make a backup: `tracjo-admin hotcopy /srv/backups/tracjo-$(date +%F)`.
2. Update Tracjo: `git pull` in the checkout and `uv sync --no-dev --extra
   ...` again (or `pip install` the new version).
3. Upgrade the database: `tracjo-admin upgrade`. It applies the migrations
   that are missing, after backing up the database into the `[trac]
   backup_dir` directory (`db/` of the environment by default; `--no-backup`
   or `-b` skips the backup), and says when there was nothing to do.
4. Update the documentation pages: `tracjo-admin wiki upgrade`.
5. Collect the static files again: `tracjo-admin deploy /srv/tracjo/www`.
6. Restart the server.

`tracjo-admin console` refuses to run commands while the database needs to
be upgraded, as `trac-admin` does.

## Backups

```sh
tracjo-admin hotcopy /srv/backups/tracjo-2026-11-27
```

copies the environment directory to a new directory (an existing one is
refused) while the database is locked against writes, and backs up the
database into the copy:

- SQLite: with the SQLite backup API, at the same place in the copy when the
  database is inside the environment directory (the copy is then a complete
  environment), else in its `db/` directory; journal files are not copied;
- PostgreSQL: with `pg_dump` (`[trac] pg_dump_path`) into
  `db/postgres-db-backup.sql.gz`;
- MySQL: with `mysqldump` (`[trac] mysqldump_path`) into
  `db/mysql-db-backup.sql`.

`--no-database` copies the files only. The database settings are not in the
environment directory: keep the settings module and the environment
variables of the site with the backups.

## Changing the database

```sh
tracjo-admin convert_db postgres://tracjo:secret@localhost/tracjo
```

creates the schema in the new, empty database (for SQLite, a file that does
not exist yet; relative paths are relative to the environment directory) and
copies every row to it, keeping the primary keys and resetting the
sequences. The current database is left unchanged; set `TRACJO_DATABASE` to
the new connection string afterwards. Make a backup first, and stop the site
during the copy.

## Logging

By default, Tracjo logs through Django's `LOGGING` setting: messages of the
`tracjo` loggers at `TRACJO_LOG_LEVEL` and above go to the standard error,
where the application server collects them. The `[logging]` options, set in
the *Logging* panel of the web administration or with `config set`, take
over the `tracjo` logger when `log_type` is not `none`:

```sh
tracjo-admin config set logging log_type file      # file, stderr, syslog, winlog
tracjo-admin config set logging log_file tracjo.log  # relative to log/
tracjo-admin config set logging log_level INFO
```

They apply to the web server's processes at their next request, and to the
`tracjo-admin` commands.

## Translations

Tracjo carries Trac's translations, and offers the languages it has a
catalog for. Users choose their language in their preferences; otherwise
`[trac] default_language` is used if set, else the language of their
browser. `tracjo-admin` answers in English.

## Importing a Trac environment

A Trac 1.6 environment is imported into a new Tracjo environment:

```sh
tracjo-admin initenv --no-default-data
tracjo-admin import_trac /path/to/trac-env --dry-run
tracjo-admin import_trac /path/to/trac-env --htpasswd /path/to/htpasswd
```

It brings the database tables, the authenticated sessions as user accounts
(with their passwords from an htpasswd file, if given), `trac.ini`, the
attachments and the site files. See `tracjo-admin import_trac --help` for
the details.
