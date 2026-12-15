# Tracjo

Tracjo is [Trac 1.6](https://trac.edgewall.org/) re-implemented on Django:
wiki, issue tracker, roadmap, timeline and repository browser, with Trac's
URL layout, permission model, configuration options and plugin architecture.

It targets Python 3.15 and Django 6.1.

> **Status:** every part of Trac 1.6 is ported, and Trac's test suite with
> it. [docs/PORTING.md](docs/PORTING.md) describes how the port maps onto
> Trac, its conventions, and the known differences from Trac. PostgreSQL,
> MySQL and the Subversion backend are implemented but have not been run
> against real servers yet.

## Quick start

```sh
uv sync                              # create .venv and install dependencies
uv run tracjo-admin initenv "My Project"
uv run tracjo-admin createsuperuser
TRACJO_DEBUG=1 uv run tracjo-admin runserver
```

`initenv` creates the *environment directory* (`./tracjo-env` unless
`TRACJO_ENV_DIR` says otherwise), the database schema and Trac's default
data. `tracjo-admin` is Django's `manage.py` with Tracjo's settings, and
also carries the commands of `trac-admin`:

```sh
uv run tracjo-admin permission list
uv run tracjo-admin permission add joe TICKET_ADMIN
uv run tracjo-admin config set project name "My Project"
uv run tracjo-admin session list
uv run tracjo-admin console          # trac-admin's interactive console
uv run tracjo-admin console help     # the commands of trac-admin
uv run tracjo-admin hotcopy /path/to/backup
```

`tracjo-admin help` lists all the commands, Django's included.
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) explains how to serve a site in
production (gunicorn or uvicorn behind nginx or Apache, `deploy`), and how to
set up repository hooks, upgrade, back up and import a Trac environment.

## AI applications

Tracjo is also a server of the Model Context Protocol (MCP), at `/mcp`: AI
applications can use the site on behalf of the users who have the
`MCP_ACCESS` permission. See [docs/MCP.md](docs/MCP.md).

```sh
uv run tracjo-admin permission add authenticated MCP_ACCESS
claude mcp add --transport http tracjo http://localhost:8000/mcp
```

## Configuration

Deployment settings are Django settings, read from environment variables by
`tracjo.conf.settings`:

| Variable | Meaning |
|---|---|
| `TRACJO_ENV_DIR` | Environment directory (default `./tracjo-env`) |
| `TRACJO_DATABASE` | `sqlite:db/tracjo.db`, `postgres://user:pass@host/db`, `mysql://user:pass@host/db` |
| `TRACJO_SECRET_KEY` | Secret key (default: `conf/secret_key` in the environment directory) |
| `TRACJO_DEBUG` | `1` enables Django's debug mode |
| `TRACJO_ALLOWED_HOSTS` | Comma-separated host names |
| `TRACJO_REMOTE_USER` | `1` trusts the web server's `REMOTE_USER`, as Trac does |
| `TRACJO_SECURE_COOKIES` | `1` restricts cookies to HTTPS |
| `TRACJO_SERVE_STATIC` | `0` when the web server serves the static files |
| `TRACJO_LOG_LEVEL` | Level of the `tracjo` logger (default `INFO`) |

Other settings go into a settings module of the site that imports
`tracjo.conf.settings` (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).
Project options — everything else Trac keeps in `trac.ini` — are stored in
the database and edited with `tracjo-admin config` or the admin pages.
Site-wide defaults can be given in the `TRACJO_CONFIG` setting or in ini
files listed in `TRACJO_CONFIG_FILES`.

## Development

```sh
uv run pytest                 # tests
uv run ruff format .          # formatting
uv run ruff check .           # lint
scripts/reference-trac.sh     # original Trac 1.6 on :8001, for comparison
```

## Licence

Tracjo is a derivative work of Trac, © 2003-2023 Edgewall Software, and is
distributed under the same BSD licence. See [LICENSE](LICENSE).
