# Porting Trac 1.6 to Django

This is the working document of the port: the decisions taken, the
conventions every chunk follows, and what is done. The original sources are
expected next to this repository, in `../Trac-1.6`.

## Decisions

1. **Schema.** Domain tables keep Trac's table and column names, and
   timestamps stay integer microseconds since the epoch, so that SQL reports
   written for Trac keep working and an existing database can be imported
   nearly as is. They are ordinary Django models with migrations.
2. **One project per deployment.** Trac can serve several environments from
   one process; Tracjo runs one Django site per project.
3. **Toolchain.** Python 3.15, Django 6.1, `uv` for environments, `pytest`
   with `pytest-django` for tests, `ruff` for formatting and lint.

## Chunks

| # | Chunk | Status |
|---|---|---|
| 0 | Scaffold: project metadata, settings, test and lint setup, reference Trac | done |
| 1 | Platform core: components, config, cache, resources, permissions, accounts | done |
| 2 | Web chrome: layout, navigation, notices, errors, dates, template tags, static assets | |
| 3 | Wiki rendering engine: parser, formatters, processors, macros and link resolvers | |
| 4 | Mimeview and attachments | |
| 5 | Wiki app: pages, history, diff, rename, built-in macros, import/export | |
| 6 | Ticket core: models, custom fields, workflow, ticket pages | |
| 7 | Query, reports, batch modify | |
| 8 | Roadmap, milestones, ticket admin panels | |
| 9 | Site modules: timeline, search, preferences, about, general admin panels | |
| 10 | Notifications | |
| 11 | Version control core and Git | |
| 12 | Version control web UI | |
| 13 | Subversion and optional integrations (`tracopt`) | |
| 14 | Interactive admin shell, backup, Trac environment importer, translations, deployment docs, parity audit | |

Chunks 0 to 4 are sequential. After that, wiki (5), tickets (6, 7, 8, 10)
and version control (11, 12, 13) are independent; 9 can start after 3.

A chunk is done when the matching Trac tests, ported to pytest, pass and
its pages match the reference instance (`scripts/reference-trac.sh`).

## How Trac maps onto Tracjo

| Trac | Tracjo |
|---|---|
| `trac.core.Component`, `implements(IFoo)` | `class Foo(Component, IFoo)` in `tracjo.core.components`; interfaces are ABCs |
| `Foo(env)` | `Foo()` returns the singleton; there is no `env` |
| `ExtensionPoint(IFoo)` | same, usable as class attribute or on its own |
| `env.config`, `Option(...)` | `tracjo.core.config.config`, same `Option` descriptors and option names |
| `trac.ini` | `ConfigOption` rows, inheriting from `TRACJO_CONFIG` / `TRACJO_CONFIG_FILES` |
| `@cached` | `tracjo.core.cache.cached` (database-generation cache) |
| `env.db_query`, `env.db_transaction` | Django ORM, `transaction.atomic()` |
| `trac.upgrades`, `IEnvironmentSetupParticipant` | migrations; default data on the `environment_created` signal |
| `Resource`, `IResourceManager` | `tracjo.core.resource` (no `env` argument) |
| `req.href`, `req.abs_href` | `tracjo.core.href.Href`; fixed routes may also use `reverse()` |
| `PermissionSystem(env)`, `req.perm` | `tracjo.perm.api.PermissionSystem()`, `request.perm` |
| `PermissionError` | `tracjo.perm.api.PermissionDenied` (a Django `PermissionDenied`: 403) |
| `ResourceNotFound` | same name, also a Django `Http404` |
| `req.authname` | `request.authname` (`'anonymous'` when logged out) |
| `req.session` | `request.prefs` (`tracjo.accounts.prefs`); `request.session` is Django's |
| `DetachedSession(env, sid)` | `UserPreferences(username)` |
| `env.get_known_users()` | `tracjo.accounts.api.get_known_users()` |
| session and auth cookie tables | `accounts.User`, `UserPreference`, Django sessions |
| `I*ChangeListener` | Django signals |
| `IRequestFilter` | middleware |
| `IRequestHandler` | URL patterns and views |
| `ITemplateProvider` | app `templates/` and `static/<prefix>/` directories |
| `IAdminCommandProvider` | management commands deriving from `SubcommandCommand` |
| `AdminCommandError` | `tracjo.core.management.base.AdminCommandError` |
| `tracopt.*` | `tracjo.contrib.*`, disabled by default |
| `/chrome/<prefix>/...` | `STATIC_URL = "chrome/"` |
| Web admin at `/admin` | same; Django's admin is at `/django-admin/` |

### Options that became Django settings

| Trac option | Django setting |
|---|---|
| `[trac] database` | `DATABASES` (`TRACJO_DATABASE`) |
| `[trac] secure_cookies` | `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` (`TRACJO_SECURE_COOKIES`) |
| `[trac] auth_cookie_lifetime`, `auth_cookie_path`, `auth_cookie_domain` | `SESSION_COOKIE_AGE`, `SESSION_COOKIE_PATH`, `SESSION_COOKIE_DOMAIN` |
| `[inherit] file` | `TRACJO_CONFIG_FILES` |
| `[inherit] plugins_dir` | `TRACJO_SHARED_PLUGINS_DIR` |
| `[inherit] templates_dir` | `TEMPLATES[0]["DIRS"]` |
| `[inherit] htdocs_dir` | `STATICFILES_DIRS` |

## Conventions

**Layout.** One Django app per Trac subsystem, in `tracjo/<app>/`. The
public API of an app lives in `<app>/api.py`, as in Trac. Modules defining
components are imported from `AppConfig.ready()`, which is what registers
them. `api.py` must be importable before the app registry is ready, so it
imports models inside functions.

**Models.** `db_table` and column names are Trac's. Where Trac has a
composite primary key, the model has Django's surrogate `id` plus a
`UniqueConstraint` on the original key. User names stored in domain tables
(`owner`, `reporter`, `author`) stay plain text, as in Trac: they need not
match an account.

**Caches follow the data.** Anything cached with `@cached` is invalidated
from `post_save` / `post_delete` signal handlers of the model it derives
from, so changes made through the Django admin or the shell are seen too.
Bulk operations (`bulk_create`, `QuerySet.update`) send no signals and must
invalidate explicitly.

**Requests.** Views take Django's `request`, extended by middleware with
`authname`, `perm` and `prefs`. Coarse permission checks use
`@permission_required` or `PermissionRequiredMixin`; fine-grained ones call
`request.perm(resource).require(...)`.

**Text.** User-visible strings go through Django's gettext and keep Trac's
wording and `%(name)s` placeholders, so that Trac's translations can be
converted. Option documentation stays in wiki markup.

**Commands.** One management command per `trac-admin` command group, with
subcommands (`permission add`, `wiki export`). Output goes through
`self.stdout` and matches `trac-admin`'s, which the ported console tests
check.

**Tests.** Per-app `tests/` packages. Trac's tests are ported under their
original names where they still apply. Component classes used by tests are
defined inside fixtures and enabled with `registry.enable_component`; the
autouse fixture in `tracjo/conftest.py` deregisters them and empties the
process-level caches after every test.

**Style.** `ruff format` and `ruff check` must pass.

## Notes for later chunks

- `[trac] permission_policies` defaults to `DefaultPermissionPolicy` only.
  Trac's default is `DefaultWikiPolicy, DefaultTicketPolicy,
  DefaultPermissionPolicy, LegacyAttachmentPolicy`; extend it as chunks 4,
  5 and 6 add those policies.
- `tracjo-admin session set default_handler` does not validate the handler
  name yet, and `session purge` parses only ISO dates and "N units ago".
  Both wait for chunk 2 (request handlers, `datefmt`).
- The login page is a bare template until chunk 2 provides the layout.
- Django 6.1 replaces the `EMAIL_*` settings with `MAILERS`; chunk 10 must
  send through `django.core.mail.mailers`.
- The development server does not serve static files unless `TRACJO_DEBUG`
  is set; chunk 2 decides how `/chrome/` is served in production.
