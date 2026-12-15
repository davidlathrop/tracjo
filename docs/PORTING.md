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
| 2 | Web chrome: layout, navigation, notices, errors, dates, template tags, static assets | done |
| 3 | Wiki rendering engine: parser, formatters, processors, macros and link resolvers | done |
| 4 | Mimeview and attachments | done |
| 5 | Wiki app: pages, history, diff, rename, built-in macros, import/export | done |
| 6 | Ticket core: models, custom fields, workflow, ticket pages | done |
| 7 | Query, reports, batch modify | done |
| 8 | Roadmap, milestones, ticket admin panels | done |
| 9 | Site modules: timeline, search, preferences, about, general admin panels | done |
| 10 | Notifications | done |
| 11 | Version control core and Git | done |
| 12 | Version control web UI | done |
| 13 | Subversion and optional integrations (`tracopt`) | done; the Subversion backend could not be run here (see the notes) |
| 14 | Interactive admin shell, backup, Trac environment importer, translations, deployment docs, parity audit | done |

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
| `req.href`, `req.abs_href` | `request.href`, `request.abs_href` (`tracjo.core.href.Href`) |
| `req.args` | `request.args` (`tracjo.web.api.RequestArgs`: the query string, or the form data of a POST, as in Trac) |
| `req.locale`, `req.lc_time`, `req.tz` | `request.locale` (a Django language code), `request.lc_time`, `request.tz` |
| `req.chrome`, `add_stylesheet`, `add_script`, `add_ctxtnav`... | same names in `tracjo.web.chrome` |
| `add_warning`, `add_notice` | same; stored as Django messages, so they survive redirects |
| `req.redirect(url)` | `return redirect(url)` |
| `req.send_file`, `req.check_modified` | `send_file(request, ...)`, `check_modified(request, ...)` in `tracjo.web.api` |
| `req.is_xhr` | `is_xhr(request)` in `tracjo.web.api`; `req\|is_xhr` in templates |
| `req.form_token`, `__FORM_TOKEN` | Django CSRF: `{% csrf_token %}`, `csrfmiddlewaretoken` |
| `IRequestHandler.match_request` | URL pattern; the view is tagged `@handled_by(Component)` |
| `IRequestHandler.process_request` returning `(template, data)` | view returning `TemplateResponse(request, template, data)` |
| `IRequestFilter` | same interface (`tracjo.web.api`), applied by `TracRequestMiddleware` |
| `INavigationContributor` | same interface (`tracjo.web.api`) |
| `HTTPNotFound`, `HTTPBadRequest`, `HTTPForbidden` | same names in `tracjo.web.api`; subclasses of Django's `Http404`, `BadRequest`, `PermissionDenied` |
| `web_context(req, ...)`, `RenderingContext` | `tracjo.web.chrome.web_context`, `tracjo.web.context.RenderingContext` |
| `trac.util.html.tag`, `Markup` | `tracjo.utils.html.tag`; markup is Django's `SafeString` |
| `_("... %(x)s", x=...)`, `tag_`, `ngettext` | `tracjo.utils.translation` (same calling conventions, Django gettext underneath) |
| `trac.util.datefmt`, pytz, Babel | `tracjo.utils.datefmt` on `zoneinfo` and Django's formats |
| `MockRequest(env, ...)` in tests | `tracjo.web.testing.MockRequest(...)` |
| twill's `tc` in functional tests, `trac.tests.contentgen` | `tracjo.web.testing.Browser`, `random_page`... |
| `self._testenv.enable_authz_permpolicy(...)` | `tracjo.contrib.perm.testing.enable_authz_permpolicy(...)` |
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

**Models.** Domain tables are Django models that keep Trac's schema:

- `db_table` and column names are Trac's.
- Where Trac has a composite primary key, the model has Django's surrogate
  `id` plus a `UniqueConstraint` on the original key.
- Timestamps are `tracjo.core.fields.UTimestampField`: integer microseconds
  in the database, aware `datetime` in Python. Pass `zero_is_null=True` for
  the columns in which Trac stores "no date" as 0; declare those with
  `default=None`, and find the empty ones with `filter(field=None)`
  (`field__isnull=True` looks for SQL `NULL`).
- Text columns that Trac leaves `NULL` when empty are `null=True`, because
  SQL reports rely on it (`ORDER BY (t.milestone IS NULL)`). Columns that
  are part of a key or an index are `CharField(max_length=255)`; free text
  is `TextField`.
- User names stored in domain tables (`owner`, `reporter`, `author`) stay
  plain text, as in Trac: they need not match an account.
- One exception to the surrogate key: Trac's `repository` table has a
  column named `id` in its key `(id, name)`, which Django only accepts as a
  composite primary key (`RepositoryAttribute`). Such a model cannot be
  registered in Django's admin.
- References between domain tables stay by name (`ticket.milestone` holds
  the milestone's name), as reports expect.

Trac's model classes are the Django models themselves; there is no second
layer. Django's own `save()` and `delete()` keep their meaning (one row);
Trac's operations become additional methods and managers:

| Trac | Tracjo |
|---|---|
| `WikiPage(env, name, version)` | `WikiPage.fetch(name, version)`: the page at that version, or an unsaved instance with `exists == False` |
| `Ticket(env, id)` raising `ResourceNotFound` | `Ticket.fetch(id)`, raising `ResourceNotFound` with Trac's message |
| `page.save(author, comment, t)` | `page.save_changes(author, comment, t)` |
| `page.delete(version)` (the only Trac `delete` with arguments) | `page.remove(version)` |
| `ticket.delete()`, `milestone.delete()`, `attachment.delete()`... | Django's `delete()`, overridden to do what Trac's does |
| `insert()`, `update()`, `rename()`, `get_history()`, `select(env)` | same names; `select` is a classmethod or a manager method |
| `model.resource`, `model.exists` | same |
| change listener calls | Django signals declared in `<app>/signals.py` |

**Caches follow the data.** Anything cached with `@cached` is invalidated
from `post_save` / `post_delete` signal handlers of the model it derives
from, so changes made through the Django admin or the shell are seen too.
Bulk operations (`bulk_create`, `QuerySet.update`) send no signals and must
invalidate explicitly.

**Requests.** Views take Django's `request`, extended by middleware with
`authname`, `perm` and `prefs`. Coarse permission checks use
`@permission_required` or `PermissionRequiredMixin`; fine-grained ones call
`request.perm(resource).require(...)`.

**Views.** A view belongs to a component and says so with
`@handled_by("tracjo.wiki.web_ui.WikiModule")`, or with a `handler`
attribute on a class-based view. The middleware sets `request.handler`,
answers 404 if the component is disabled, and asks the handler for the
active navigation item. Views return `TemplateResponse`, not `render()`, so
that request filters can adjust the template data. Trac handlers read
`req.args` directly, and so do the ported views through `request.args`;
Django forms are used where a page is a plain form (login, preferences,
admin panels).

**Templates.** Django template language. Template names are Trac's, without
an app prefix (`wiki_view.html`, `ticket.html`), because sites and plugins
override them by name. Page templates extend `layout.html` and use its
`title`, `head` and `content` blocks exactly as Trac's do:

```django
{% extends "layout.html" %}
{% load i18n trac %}
{% block title %}{{ page.name }} {{ block.super }}{% endblock %}
{% block content %}
<div id="content" class="wiki">...</div>
{{ block.super }}
{% endblock %}
```

Jinja2 constructs map as follows:

| Trac template | Tracjo template |
|---|---|
| `${href.wiki(name, action='edit')}` | `{% href 'wiki' name action='edit' %}` |
| `${_("Text")}` | `{% translate "Text" %}` |
| `# trans x ... # endtrans` | `{% blocktranslate trimmed %}...{{ x }}...{% endblocktranslate %}` (same message id) |
| `# set x ... # endset` | `{% setblock x %}...{% endsetblock %}` |
| `'ACTION' in perm(resource)` | `'ACTION' in perm\|on:resource` |
| `${pretty_dateinfo(date)}`, `${format_datetime(date)}` | `{% pretty_dateinfo date %}`, `{% format_datetime date %}` |
| `${authorinfo(author)}` | `{% authorinfo author %}` |
| `${{'class': {...}}\|htmlattr}` | `{% class_attr name flag=condition %}`, or `{{ attrs\|htmlattr }}` with a dict built in the view |
| `${jmacros.form_token_input()}` | `{% csrf_token %}` |
| `# call(note, page) jmacros.wikihelp('TracWiki')` | `{% wikihelp 'TracWiki' %}...{{ note }}...{{ page }}...{% endwikihelp %}` |
| `${wiki_to_html(context, text)}` | `{% load wiki %}{% wiki_to_html context text %}` |
| `${to_json(value)\|safe}` | `{{ value\|to_json }}` |
| `# include 'x.html' ignore missing` | `{% include "x.html" %}` with an empty default template |

Where the exact whitespace of the output matters (a template compared with
Trac's output line by line), start the template with
`{% load mimeview %}{% trimblocks %}`: it applies Jinja2's `trim_blocks`
and `lstrip_blocks` rules, so the template can mirror Trac's line for line.

Request filters may replace the `pretty_dateinfo` and `dateinfo` functions
of the template data (the timeline makes dates link to it): the
`{% pretty_dateinfo %}` and `{% dateinfo %}` tags use those functions when
they are there.

Markup built in Python with `tag` or returned by the wiki formatter is
output with plain `{{ value }}`: it implements `__html__`, so Django does
not escape it again. Logic that Jinja2 allowed in templates (dict literals,
method calls with arguments, comprehensions) moves into the view or a
template tag: in `tracjo/web/templatetags/trac.py` when it is generic
(`zip_with`, `item`, `child_context`, `warnings`...), in the library of
the app (`{% load ticket %}`) when it serves only that app's pages.

**Static files.** Trac's `htdocs` are in `tracjo/web/static/common/`; other
apps use `static/<prefix>/`. `add_stylesheet(request, "common/css/x.css")`
resolves through Django's static files storage.

**Text.** User-visible strings go through Django's gettext and keep Trac's
wording and `%(name)s` placeholders, so that Trac's translations can be
converted. Option documentation stays in wiki markup.

**Prefix matching.** Trac matches prefixes case-sensitively (wiki page
prefixes, repository paths); SQLite's `LIKE` does not. `tracjo/core/
lookups.py` makes Django's `startswith` lookup case-sensitive on SQLite, for
every model; use `istartswith` where case must not matter.

**Ticket modules.** The ticket subsystem is one app, `tracjo.tickets`,
whose modules are ported independently: `apps.py` imports the component
modules listed in `OPTIONAL_MODULES` when they exist, and `urls.py`
includes `urls_<module>.py` when it exists. A new module adds its own URL
file and does not edit the shared ones.

**Optional components.** Trac's `tracopt` is `tracjo.contrib`: its
components are disabled by default, and `tracjo/contrib/apps.py` imports
its modules only when the library they need is installed.

**Translations.** `tracjo/locale/<locale>/LC_MESSAGES/django.po` are
Trac's `messages.po` and `tracini.po` merged by
`scripts/import_trac_catalogs.py`, which also compiles them and measures
the coverage of Tracjo's messages (`--coverage fr --list-missing`). Do not
run `makemessages` on these catalogs: it does not see Trac's keywords
(`N_`, `tag_`, `tagn_`, `cleandoc_`) or the option documentation, and would
mark their messages obsolete. The compiled `.mo` files are committed, as
Django commits its own. Locales keep Trac's names except Chinese
(`zh_CN` is Django's `zh_Hans`, `zh_TW` is `zh_Hant`); `LANGUAGES` lists the
languages that have a catalog, as Trac lists its locales. The JavaScript
catalogs are Trac's, in `tracjo/web/static/common/js/messages/`.

**Request filters choosing another handler.** As in Trac, a request filter
may return another component from `pre_process_request`; the middleware
then has that component's `process_request` serve the request instead of
the view (the ticket deleter takes over `/ticket/<id>?action=delete` this
way).

**The MCP server.** `tracjo/mcp` is not a port. Its tools call the
`process_request` of the ported modules with the arguments that the forms of
the pages send (`McpContext.submit`), or read what the templates get
(`McpContext.visit`), instead of repeating the rules: a module whose form
changes must keep the tools working, which `tracjo/mcp/tests` checks. What
lives longer than a request (the streams, `tracjo-admin mcp serve`) goes
through `request_scope`, without which it would not see the configuration and
the permissions change.

**Importing a Trac environment.** `tracjo-admin import_trac <trac-env>`
(`tracjo/core/importer.py`) fills a new, empty environment from a Trac 1.6
environment (schema version 45): the 16 domain tables row for row,
keeping every id Trac has (tickets, reports, node changes, subscriptions)
and resetting the sequences; authenticated sessions as user accounts with
their preferences; `trac.ini` as configuration, with component names mapped
by `TRAC_MODULES` and options that are Django settings reported instead of
stored; attachments, `htdocs` and the files named by path options. It does
not import anonymous sessions (nor their notification rules), plugins'
tables, or users found only in the htpasswd file, and it does not store
options equal to Tracjo's defaults (Trac writes its defaults into
`trac.ini`, which would otherwise override settings such as `MAILERS`).
With `--htpasswd`, users keep their passwords: `tracjo.accounts.hashers`
verifies Apache's MD5, SHA1, crypt and (with the `bcrypt` package) bcrypt
hashes, listed after Django's in `PASSWORD_HASHERS`, so Django replaces
them with its own at the first login. Only SQLite sources and targets
have been run.

**The administration console.** `tracjo-admin console` is `trac-admin`'s
interactive shell, and `tracjo-admin console <command>` runs one line of
it. Command groups built on `TracAdminCommand` (Trac's
`(command, args, help, complete, execute)` declarations) or
`SubcommandCommand` (with optional `complete_<subcommand>` methods) appear
in it with their help and completion; `AdminCommand` is the base of
commands without subcommands (`deploy`, `hotcopy`), all in
`tracjo/core/management/base.py`. The environment commands of
`trac-admin` are `deploy`, `hotcopy`, `upgrade` and `convert_db`.

**Commands.** One management command per `trac-admin` command group, with
subcommands (`permission add`, `wiki export`). Output goes through
`self.stdout` and matches `trac-admin`'s, which the ported console tests
check.

**Tests.** Per-app `tests/` packages. Trac's tests are ported under their
original names where they still apply. Component classes used by tests are
defined inside fixtures and enabled with `registry.enable_component`; the
autouse fixture in `tracjo/conftest.py` deregisters them and empties the
process-level caches after every test. Trac's functional scenarios are
played with Django's test client through `tracjo.web.testing.Browser`, a
form-filling browser with real CSRF checks; where Trac's tests use
`AuthzPolicy` or `ExtraPermissionsProvider`, so do Tracjo's (the authz
file is written with `tracjo/contrib/perm/testing.py`).

**Style.** `ruff format` and `ruff check` must pass.

**Test coverage audit.** `scripts/audit_test_coverage.py` lists every test
of Trac's suite, read from `../Trac-1.6` without running it: the `test*`
methods of its test cases (once per defining class), the functional
`runTest` scenarios, each golden wiki case and flavour, and the doctests
Trac runs. It matches each one against what `pytest --collect-only`
collects here: by name in the Tracjo files porting that Trac module, then
through two tables in the script, `RENAMED` (Trac test → Tracjo test) and
`NOT_PORTED` (category and reason, saying where the port documents it).
Run `uv run python scripts/audit_test_coverage.py` for a summary per Trac
module, with `--unmatched` for the missing tests and `--not-ported` for the
reasons. It exits with status 1 if a Trac test is missing. A test ported
under Trac's name in the right file is matched without editing the script.
Last run: 2874 Trac tests (2098 methods, 212 scenarios, 518 golden cases,
46 doctests); 2691 ported (2587 matched by name, 103 renamed, 1 in another
app), 183 deliberately not ported, none missing. Most of the tests not
ported are for `trac.db` and `trac.upgrades` (83), Trac's request,
sessions and authentication (44), environments (23) and `trac.ini`
files (20).

**Parity audit.** `scripts/compare_with_trac.py` compares the pages of a
Trac 1.6 site with those of a Tracjo site into which the same Trac
environment was imported (its docstring says how to set both up). It logs
in to both, fetches 132 pages as anonymous and as an administrator (wiki
pages and their history, diff, edit, rename and delete forms; tickets,
their history and diffs, new ticket; query; reports; roadmap and
milestones; timeline; search and quick jump; browser, blame, changesets,
logs; attachments; preferences and administration panels; About; 403 and
404 pages; the CSV, TSV, RSS, text and ChangeLog exports), parses both
documents with `html.parser` and prints the diff of their element trees
after the normalizations listed in its `NORMALIZATIONS` (form tokens,
dates and date formats, relative times, the product name and version...;
`--list-normalizations`). Last run, on a copy of the reference environment
holding wiki pages with history and attachments, tickets of three types
with comments, an edited comment, custom fields of every type and an
attachment, a completed and a due milestone, versions, a report, users,
groups and a Git repository: 260 page loads, 242 identical, 18 differing
for the reasons of "Known differences from Trac" below (each such page
says so in the script). The JavaScript behaviours were checked in Chrome
on the Tracjo site: folding, comment order and filters of the ticket page,
its auto-preview and date picker; query filters (adding, removing, "Or"
clauses, date pickers) and the submitted query; side-by-side wiki editing
with live preview; directory expansion in the browser; blame with the
changeset pop-up; tabular, unified and side-by-side diffs; the date-time
picker of milestones. No console error came from the pages.

## Where the utilities differ from Trac's

`tracjo/utils` keeps the names of `trac.util`, with these differences that
ported code must take into account:

- Markup is Django's `SafeString`. It has none of markupsafe's
  conveniences: `Markup("<em>%s</em>") % value` returns a plain, unescaped
  `str`. Use `format_html`, `format_html_join` or the `tag` builder
  instead, and the functions `striptags`, `stripentities`, `unescape` and
  `plaintext` of `tracjo.utils.html` instead of `Markup` methods.
- `str(fragment)` and `fragment.__html__()` return safe markup, so a
  rendered fragment is not escaped again when it is reused, in Python or
  in a template.
- The `tag` builder omits attributes whose value is `None` or `False`
  (Trac renders `False` as `"False"` for non-boolean attributes), and
  `tag(False)` renders nothing.
- `escape(None)` is the empty string.
- `to_list(text, sep)` treats a one-character separator literally and a
  longer one as a regular expression.
- `lazy` is `functools.cached_property` that also tolerates `del` before
  the first access.
- `htmlattr` and `groupattr` take no Jinja2 context argument.
- Dates: no pytz and no Babel. Time zones come from `zoneinfo` (`utc` is
  `datetime.UTC`; there is no `.localize()` or `.normalize()`, use
  `to_datetime(dt, tz)`), and arithmetic on zone-aware datetimes moves the
  wall clock. Localized formats are Django's: the default date and time
  formats have no seconds, and English times read "1:45 p.m.", "noon".
  `parse_date` reads back whatever `format_datetime` prints.

## Notes for later chunks

- Eight Pygments golden tests in `tracjo/mimeview/tests/test_pygments.py`
  are strict expected failures: Pygments 2.21 writes quotes unescaped and
  wraps whitespace in a `<span class="w">`, unlike the version Trac's
  expected data was recorded with. Each test first checks equality after
  adjusting for exactly those two differences, as a hard assertion.
- The provider interfaces `ITimelineEventProvider` (`tracjo/timeline/api.py`)
  and `ISearchSource` (`tracjo/search/api.py`) exist ahead of the timeline
  and search pages, so that modules can implement them as they are ported.
  `search_to_q` replaces Trac's `search_to_sql`.
- `[trac] permission_policies` defaults to Trac's chain: `DefaultWikiPolicy,
  DefaultTicketPolicy, DefaultPermissionPolicy, LegacyAttachmentPolicy`.
- All of Trac's golden wiki syntax cases pass (`tracjo/wiki/tests/
  test_formatter.py`).
- Tests that need modules not ported yet are strict expected failures
  (`xfail(strict=True)`), which fail loudly once the module lands: remove
  the marker then. Find them all with `grep -rn "xfail" tracjo`.
- Django's upload parser keeps only what follows the last backslash of an
  uploaded file's name (`back\slash.txt` becomes `slash.txt`); Trac keeps
  the whole name. One wiki scenario is an expected failure for this.
- The commit ticket updater (chunk 13) listens to the `changeset_added`
  and `changeset_modified` signals of `tracjo/versioncontrol/signals.py`.
- **The Subversion backend has never run.** Its SWIG Python bindings could
  not be installed for Python 3.15 on the development machine, so
  `tracjo/contrib/versioncontrol/svn/svn_fs.py` is ported from Trac's code
  but untested: its repository tests (Trac's, on Trac's dump) and its
  functional scenarios are written and skipped without the bindings and
  `svnadmin`. The property renderers and the pure helpers (`util.py`) are
  tested. Run `uv run pytest tracjo/contrib/versioncontrol/svn` on a
  machine with the bindings before relying on Subversion support.
- As in Trac, the bindings are imported when `SubversionConnector` is
  created: without them, the connector loads and explains that Subversion
  is not supported.
- Version control API changes beyond the dropped `env`: `BlameAnnotator`
  takes only the rendering context, and `render_zip` returns a streaming
  response instead of raising `RequestDone`.
- The `changeset added|modified` command (the commit hook entry point)
  prints exactly what `trac-admin` prints and exits with status 2 on
  invalid arguments, as hooks may rely on it.
- `ticket_change.ticket` and `ticket_custom.ticket` are foreign keys without
  database constraint, as in Trac's schema, so that databases holding rows
  of deleted tickets can be imported. Django still cascades deletes.
- Attachments follow their parent through signals: wiki page deleted or
  renamed, ticket deleted, milestone deleted or renamed. Bulk deletes
  through a queryset send no signal and leave the attachments behind:
  delete tickets and milestones one by one.
- Reports run user-written SQL, and `Query` builds SQL as Trac does: both go
  through `tracjo/tickets/sql.py`, which writes Trac's SQL for each backend
  (quoting, `CAST`, concatenation, `LIKE`/`ILIKE`, MySQL collations). Only
  SQLite has run it; PostgreSQL and MySQL are untested.
- The commit ticket updater (chunk 13) sends its notifications with
  `NotificationSystem().notify(TicketChangeEvent("changed", ticket, when,
  author, comment))`, as `TicketModule._notify` does.
- `tracjo/tickets/web_ui.py` keeps a fallback `_group_milestones` for when
  the roadmap module is missing; the roadmap is ported, so it can go.
- `tracjo-admin version ...` is routed to the ticket `version` command by
  `tracjo/console.py`, because Django answers `version` itself;
  `tracjo-admin version` alone and `--version` still print Django's version.
- Errors of a command: `tracjo-admin console` prints them as `trac-admin`
  does (`Error: ...`, `ResourceNotFound: ...`, status 2); a command run
  directly (`tracjo-admin wiki remove X`) prints Django's
  `AdminCommandError: ...` and exits with status 1.
- In templates, wiki text is rendered with `{% load wiki %}` and
  `{% wiki_to_html context text %}` / `{% wiki_to_oneliner context text %}`.

- The error page for internal errors shows administrators the traceback and
  the system information. Trac's offer to file the error on
  trac.edgewall.org or with a plugin's maintainer is not ported: those
  trackers are about Trac, not Tracjo. The form creating a ticket in the
  administrators' own Trac (`[project] admin_trac_url`) is kept.
- Plugins can be uploaded as single `.py` files only (Trac also accepts
  eggs). The preference panel for the session key shows it read-only: an
  anonymous visitor can restore another session's settings by typing its
  key, but cannot rename their own.
- Notifications send through Django 6.1's `MAILERS` setting (it replaces the
  `EMAIL_*` settings): messages are built exactly as Trac builds them and
  passed to the default mailer unchanged. When it is Django's SMTP backend,
  Trac's `[notification] smtp_*`, `use_tls` and `use_ssl` options, when set,
  override its `OPTIONS` (see `SmtpEmailSender`). `use_ssl` is not in Trac.
- Notification subject templates (`[notification] ticket_subject_template`)
  are Jinja2 expressions in Trac; Tracjo renders `${expression}` with
  Jinja2's lookup rules and a few filters, without depending on Jinja2. A
  template using `{% %}` statements or other filters is an error.
- `tracjo.notification.testing` (`Outbox`, `parse_smtp_message`) reads sent
  messages from Django's locmem outbox the way Trac's tests read their
  fake SMTP server.
- Anonymous visitors' notification rules and e-mail addresses live in their
  Django session, so they need a server-side session engine (the default).
- Django's JSON serializer truncates datetimes to milliseconds, which would
  corrupt Trac's microsecond keys (`ticket_change.time`). Backup and
  database conversion (chunk 14) must not go through `dumpdata` in JSON.
- A time custom field holding seconds (imported data) is displayed without
  them; the ticket pages keep the stored value when the submitted text is
  what the stored value displays as, so re-saving records no change.
- `[ticket] preserve_newlines = default` means yes, Tracjo environments
  being new; `import_trac` sets it to no for databases created before
  Trac 0.11, as Trac's own default does.
- Static files are served by Tracjo itself under `/chrome/`, as Trac does,
  unless `TRACJO_SERVE_STATIC` is false (`docs/DEPLOYMENT.md`).
- `convert_db` copies every model's raw field values between databases, not
  model instances: some models turn NULL into `''` when they are loaded.
- Found by the parity audit, and kept: the page head always binds the
  close buttons of warnings and notices (Trac only when there are some):
  Tracjo's messages are Django messages, read after the head is rendered.
  The script of the error page fills in the user agent of the error
  report only: Tracjo's report has no `#JQUERY#` placeholders. Ticket
  changes keep the order Trac saved their fields in (`import_trac` reads
  `ticket_change` from SQLite in `rowid` order), which the timeline shows.

## Known differences from Trac

The differences that users or administrators can see, in one place. Each
is deliberate unless it says otherwise; the sections above and
`docs/DEPLOYMENT.md` give the details.

**Deployment and administration**

- One project per site; `trac.ini` is in the database, and the options
  listed in "Options that became Django settings" are Django settings
  (Decisions, `docs/DEPLOYMENT.md`).
- Users log in with Tracjo's login form and the password of their
  account; HTTP authentication by the web server is optional
  (`TRACJO_REMOTE_USER`). Links to `/login` name the page to return to
  `next`, as Django does; Trac's `referer` argument is accepted too, so
  feed readers' links made by Trac keep working.
- Forms are protected by Django's CSRF token, not Trac's `__FORM_TOKEN`.
- Anonymous visitors' preferences and notification rules live in their
  Django session; `import_trac` does not import anonymous sessions
  (Conventions, Notes).
- When `[trac] default_timezone` is empty, dates are shown in Django's
  `TIME_ZONE` (UTC by default), not in the time zone of the server.
- `[logging] log_type` defaults to `none`: Tracjo logs through Django's
  `LOGGING` until it is set (`docs/DEPLOYMENT.md`).
- `tracjo-admin` replaces `trac-admin <env>` (`tracjo-admin console` for the
  interactive shell); `deploy` writes WSGI and ASGI scripts, no CGI or
  FastCGI ones; errors of a command run directly print as Django's do
  (Notes).
- Plugins are single `.py` files, not eggs. The plugins panel and the About
  page list Tracjo's own modules, components, packages (Django) and
  options. Tracjo's docstrings are written in reStructuredText for
  developers; the plugins panel turns their literals, roles and literal
  blocks into wiki text (`tracjo.core.loader.rst_to_wiki`) before
  rendering them, and shows plugins' docstrings as they are, as Trac does.
- Notifications go through Django's `MAILERS`; Tracjo adds
  `[notification] use_ssl`; subject templates are `${expression}` only
  (Notes).
- The Subversion backend is ported but has never run (Notes).
- Tracjo has an MCP server for AI applications (`tracjo/mcp`,
  `docs/MCP.md`), which Trac does not: hence the `MCP_ACCESS` permission, the
  `mcp` command, the `[mcp]` options, and the *AI Applications* preference
  panel of the users who have the permission, administrators included.

**Pages**

- Dates, times and their input formats are Django's: "11/20/2026 2:30
  p.m.", "noon", "Format: MM/dd/YYYY h:mm a" where Trac writes "Nov 20,
  2026, 2:30:00 PM". The date-time picker reads "noon", "midnight" and
  "1 p.m." (Where the utilities differ from Trac's).
- The time zones offered are those of `zoneinfo`, backward-compatible
  names included; Trac offers pytz's common zones (or a short list without
  pytz). Languages carry Django's names and codes (`zh_Hans` for `zh_CN`).
- Footers, the About page, RSS generators and ChangeLogs name Tracjo and
  its version.
- The session key of the advanced preferences is read-only (Notes).
- The error page does not offer to report internal errors to
  trac.edgewall.org; its report of an error has no jQuery versions (Notes).
- Lists built from extension points follow the order in which Tracjo's apps
  register their components. Visible in the timeline: its filters read
  Milestones, Wiki, Tickets, Changesets, where Trac's read Milestones,
  Tickets, Changesets, Wiki (not fixed: reordering the components of the
  whole site would change other orders, such as the wiki syntax
  providers').
- Trac 1.6 behaviours not reproduced: its query page shows the batch
  modify form to users without `TICKET_BATCH_MODIFY` (posting it fails);
  its grouped reports show the column headers above the first group only
  (a Jinja2 scoping slip: the template means to repeat them above each
  group, and Tracjo does); its report SQL export
  (`/report/<id>?format=sql`) fails with a `TypeError`; its link to edit
  the latest version of a wiki page carries an empty `version=` argument;
  its message for binary files misses a space ("handle it.Try").
- Pygments 2.21 writes quotes unescaped and wraps whitespace (Notes); an
  uploaded file's name loses what precedes a backslash (Notes).
