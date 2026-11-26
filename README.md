# Tracjo

Tracjo is [Trac 1.6](https://trac.edgewall.org/) re-implemented on Django:
wiki, issue tracker, roadmap, timeline and repository browser, with Trac's
URL layout, permission model, configuration options and plugin architecture.

It targets Python 3.15 and Django 6.1.

> **Status: work in progress.** The port proceeds in the chunks listed in
> [docs/PORTING.md](docs/PORTING.md), which also records what is done.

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
