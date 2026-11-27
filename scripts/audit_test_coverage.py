"""Audit Tracjo's test coverage against Trac's test suite.

Lists every test of Trac 1.6's suite, read statically from Trac's sources
(nothing of Trac is imported or run), and matches each one against the
tests pytest collects in Tracjo. Standard library only.

Run from the root of the repository::

    uv run python scripts/audit_test_coverage.py             # summary
    uv run python scripts/audit_test_coverage.py --unmatched # and what is missing
    uv run python scripts/audit_test_coverage.py --all       # every test

Options: ``--trac PATH`` (Trac's sources, ``../Trac-1.6`` by default),
``--collected FILE`` (the output of ``uv run pytest --collect-only -q``,
which the script runs itself otherwise), ``--not-ported`` (list the tests
deliberately not ported, with their reasons), ``--matches`` (list each
match), ``--module PATH`` (only the Trac test modules under that path),
``--no-tables`` (match by name only, ignoring the tables below),
``--extra FILE`` (a Python file adding entries to the tables).
The exit status is 1 when a Trac test is missing or a table below names a
test or a Tracjo test that does not exist.

**What counts as a Trac test** (what Trac's ``python -m trac.test`` runs):

- ``test*`` methods of the ``unittest.TestCase`` subclasses of the test
  modules (``trac/**/tests/*.py``, ``tracopt/**/tests/*.py``), and of the
  mixins that ``test_suite()`` combines with a ``TestCase`` (``type(...)``).
  Inherited methods run in each subclass but are listed once, for the class
  defining them; a class that no ``*suite*`` function of its module refers
  to (directly or through a subclass) is not run by Trac, and not listed.
- functional scenarios: the classes defining ``runTest``, named after the
  class.
- golden wiki cases: each case of ``wiki-tests.txt``, ``wikicreole-tests.txt``
  and of the strings that test modules give to ``formatter.test_suite`` /
  ``wikisyntax_test_suite`` (``TICKET_TEST_CASES``...), once per flavour
  Trac checks (``html``, ``oneliner``, ``escape_newlines``, ``outline``).
- the sections of the other golden files (``console-tests.txt``,
  ``attachment-console-tests.txt``, ``patch.data``, ``pygments.data``) are
  the expected output of the test method of the same name: they are counted
  with that method (a section that no method reads is only mentioned).
- doctests: each docstring with examples of the modules given to
  ``doctest.DocTestSuite`` (``trac.util``, ``trac.util.html``,
  ``trac.wiki.parser``...).

**Tracjo's tests** are the items pytest collects, plus the test functions
of the modules it skips while collecting (the Subversion tests without the
bindings), read from their source.

**Matching.** In order:

1. ``RENAMED`` maps a Trac test to the Tracjo test that ports it under
   another name.
2. ``NOT_PORTED`` gives the reason a Trac test, class or module is
   deliberately not ported.
3. Golden cases by title and flavour; doctests by the same qualified name
   having examples in a Tracjo module that a ``test_*doctest*`` function
   runs ``doctest.testmod`` on (``DOCTEST_MODULES`` names the module porting
   Trac's, tried first).
4. By name, in the Tracjo test files ``MODULE_MAP`` gives for the Trac
   module: names are compared once split into words (``CamelCase``,
   ``snake_case`` and digits), lowercase, without the words "test",
   "tests", "a", "an", "the", "is" and "are" (``RegressionTestTicket8976``
   matches ``test_regression_ticket8976``). A Tracjo name may add words
   before or after Trac's (``test_milestone_get_history`` for
   ``test_get_history``) when the added words come from the name of Trac's
   class (``MilestoneTestCase``), or when Trac's name has at least three
   words. A Tracjo test function serves at most as many Trac tests as
   pytest collects items for it (parametrized cases), and a Tracjo module
   or class named like Trac's class is preferred.
5. By exactly the same name, of at least three words, anywhere else in
   Tracjo (reported as such).
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# -- What Tracjo test files port each Trac test module ----------------------
#
# Keys are paths in Trac's sources (a file or a directory, the longest
# matching one wins), values the Tracjo test paths to look in (files or
# directories), most likely first.

MODULE_MAP = {
    "trac/admin/tests/": ["tracjo/admin/tests/"],
    "trac/admin/tests/console.py": [
        "tracjo/core/tests/test_console.py",
        "tracjo/core/tests/test_commands.py",
        "tracjo/core/tests/test_env_commands.py",
        "tracjo/core/tests/",
    ],
    "trac/db/tests/": ["tracjo/core/tests/"],
    "trac/mimeview/tests/": ["tracjo/mimeview/tests/"],
    "trac/notification/tests/": ["tracjo/notification/tests/"],
    "trac/prefs/tests/": ["tracjo/prefs/tests/", "tracjo/accounts/tests/"],
    "trac/search/tests/": ["tracjo/search/tests/"],
    "trac/tests/attachment.py": ["tracjo/attachments/tests/"],
    "trac/tests/config.py": ["tracjo/core/tests/"],
    "trac/tests/core.py": ["tracjo/core/tests/"],
    "trac/tests/env.py": ["tracjo/core/tests/"],
    "trac/tests/loader.py": ["tracjo/core/tests/"],
    "trac/tests/notification.py": ["tracjo/notification/tests/"],
    "trac/tests/perm.py": ["tracjo/perm/tests/"],
    "trac/tests/resource.py": ["tracjo/core/tests/"],
    "trac/tests/wikisyntax.py": [
        "tracjo/wiki/tests/",
        "tracjo/search/tests/",
        "tracjo/attachments/tests/",
    ],
    "trac/tests/functional/": [
        "tracjo/web/tests/",
        "tracjo/wiki/tests/test_functional.py",
        "tracjo/admin/tests/test_functional.py",
        "tracjo/prefs/tests/test_functional.py",
        "tracjo/accounts/tests/",
    ],
    "trac/ticket/tests/": ["tracjo/tickets/tests/"],
    "trac/timeline/tests/": ["tracjo/timeline/tests/"],
    "trac/upgrades/tests/": [],
    "trac/util/tests/": ["tracjo/utils/tests/"],
    "trac/util/tests/__init__.py": ["tracjo/utils/tests/test_utils.py"],
    "trac/util/tests/datefmt.py": ["tracjo/utils/tests/test_datefmt.py"],
    "trac/util/tests/html.py": ["tracjo/utils/tests/test_html.py"],
    "trac/util/tests/presentation.py": ["tracjo/utils/tests/test_presentation.py"],
    "trac/util/tests/text.py": ["tracjo/utils/tests/test_text.py"],
    "trac/util/tests/translation.py": ["tracjo/web/tests/test_translations.py"],
    "trac/versioncontrol/tests/": ["tracjo/versioncontrol/tests/"],
    "trac/versioncontrol/web_ui/tests/": [
        "tracjo/versioncontrol/tests/web_ui/",
        "tracjo/versioncontrol/tests/",
    ],
    "trac/web/tests/": ["tracjo/web/tests/", "tracjo/accounts/tests/"],
    "trac/web/tests/auth.py": ["tracjo/accounts/tests/", "tracjo/web/tests/"],
    "trac/web/tests/session.py": ["tracjo/accounts/tests/", "tracjo/web/tests/"],
    "trac/wiki/tests/": ["tracjo/wiki/tests/"],
    # the modules whose doctests Trac runs
    "trac/mimeview/": ["tracjo/mimeview/tests/", "tracjo/web/tests/"],
    "trac/resource.py": ["tracjo/core/tests/"],
    "trac/test.py": ["tracjo/core/tests/"],
    "trac/ticket/": ["tracjo/tickets/tests/"],
    "trac/util/": ["tracjo/utils/tests/"],
    "trac/web/": ["tracjo/web/tests/", "tracjo/core/tests/"],
    "trac/wiki/": ["tracjo/wiki/tests/"],
    "tracopt/perm/tests/": ["tracjo/contrib/perm/tests/"],
    "tracopt/ticket/tests/": ["tracjo/contrib/ticket/tests/"],
    "tracopt/versioncontrol/git/tests/": ["tracjo/contrib/versioncontrol/git/tests/"],
    "tracopt/versioncontrol/svn/tests/": ["tracjo/contrib/versioncontrol/svn/tests/"],
}

#: Trac modules whose doctests Trac runs: the Tracjo module porting each.
DOCTEST_MODULES = {
    "trac.test": None,
    "trac.util": "tracjo.utils",
    "trac.util.html": "tracjo.utils.html",
    "trac.util.presentation": "tracjo.utils.presentation",
    "trac.web.href": "tracjo.core.href",
    "trac.resource": "tracjo.core.resource",
    "trac.mimeview.api": "tracjo.mimeview.api",
    "trac.wiki.api": "tracjo.wiki.api",
    "trac.wiki.formatter": "tracjo.wiki.formatter",
    "trac.wiki.parser": "tracjo.wiki.parser",
    "trac.ticket.api": "tracjo.tickets.api",
    "trac.ticket.report": "tracjo.tickets.report",
    "trac.ticket.roadmap": "tracjo.tickets.roadmap",
}

#: Golden data files whose sections are the expected output of the test
#: methods of the same name: (file, section pattern).
DATA_FILES = [
    ("trac/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/tests/attachment-console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/admin/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/ticket/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/versioncontrol/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/web/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/wiki/tests/console-tests.txt", r"^===== (test_[^ ]+) =====$"),
    ("trac/mimeview/tests/patch.data", r"^# (\w+)$"),
    ("trac/mimeview/tests/pygments.data", r"^# ([\w.]+)$"),
]

# -- Trac tests ported under another name -----------------------------------
#
# (Test ids are often longer than a line.)
# ruff: noqa: E501
#
# Trac test id -> Tracjo test ("path::function", "path::Class::method"), or a
# list of them. Ids are those the script prints: "file::Class::method",
# "file::FunctionalClass", "file[::VARIABLE]::golden title [flavour]" (with
# " #2"... when a title repeats), "doctest::module.qualname".

RENAMED: dict[str, str | list[str]] = {
    # trac/db/tests/api.py
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_sqlite_relative": "tracjo/conf/tests/test_conf.py::test_sqlite_relative_path_is_inside_the_environment",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_sqlite_absolute": "tracjo/conf/tests/test_conf.py::test_sqlite_absolute_paths",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_sqlite_with_timeout_param": "tracjo/conf/tests/test_conf.py::test_sqlite_memory_and_timeout",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_postgres_simple": "tracjo/conf/tests/test_conf.py::test_postgres",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_postgres_with_port": "tracjo/conf/tests/test_conf.py::test_postgres",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_postgres_with_creds": "tracjo/conf/tests/test_conf.py::test_postgres",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_postgres_with_quoted_password": "tracjo/conf/tests/test_conf.py::test_postgres",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_mysql_simple": "tracjo/conf/tests/test_conf.py::test_mysql",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_mysql_with_creds": "tracjo/conf/tests/test_conf.py::test_mysql",
    "trac/db/tests/api.py::ParseConnectionStringTestCase::test_invalid_schema": "tracjo/conf/tests/test_conf.py::test_invalid_connection_strings",
    "trac/db/tests/api.py::StringsTestCase::test_quote": "tracjo/tickets/tests/test_sql.py::test_quote",
    "trac/db/tests/api.py::StringsTestCase::test_quoted_id_with_percent": "tracjo/tickets/tests/test_sql.py::test_quoted_id_with_percent",
    # trac/db/tests/functional.py
    "trac/db/tests/functional.py::DatabaseBackupTestCase": "tracjo/core/tests/test_env_commands.py::test_backup_database_default_location",
    # trac/db/tests/util.py
    "trac/db/tests/util.py::SQLEscapeTestCase::test_sql_escape_percent": "tracjo/tickets/tests/test_sql.py::test_sql_escape_percent",
    # trac/tests/config.py
    "trac/tests/config.py::IntegrationTestCase::test_set_raises": "tracjo/core/tests/test_config.py::test_option_descriptors",
    "trac/tests/config.py::IntegrationTestCase::test_set_and_save_inherit_remove_matching": "tracjo/core/tests/test_config.py::test_value_equal_to_the_inherited_one_is_not_stored",
    "trac/tests/config.py::TracAdminTestCase::test_config_remove_mising_option_raises_error": "tracjo/core/tests/test_commands.py::test_config_remove_missing_option_raises_error",
    "trac/tests/config.py::TracAdminTestCase::test_config_remove_mising_section_raises_error": "tracjo/core/tests/test_commands.py::test_config_remove_missing_section_raises_error",
    "trac/tests/config.py::TracAdminComponentTestCase::test_config_component_enable": "tracjo/core/tests/test_commands.py::test_config_set_component_stores_its_defaults",
    # trac/tests/core.py
    "trac/tests/core.py::ComponentTestCase::test_component_registration": "tracjo/core/tests/test_components.py::test_component_is_a_singleton",
    "trac/tests/core.py::ComponentTestCase::test_component_identity": "tracjo/core/tests/test_components.py::test_component_is_a_singleton",
    "trac/tests/core.py::ComponentTestCase::test_component_initializer": [
        "tracjo/core/tests/test_components.py::test_init_runs_once_without_arguments",
        "tracjo/core/tests/test_components.py::test_component_is_a_singleton",
    ],
    "trac/tests/core.py::ComponentTestCase::test_extension_point_with_one_extension": "tracjo/core/tests/test_components.py::test_extension_point_lists_implementations_in_registration_order",
    "trac/tests/core.py::ComponentTestCase::test_extension_point_with_two_extensions": "tracjo/core/tests/test_components.py::test_extension_point_lists_implementations_in_registration_order",
    # trac/tests/env.py
    "trac/tests/env.py::EnvironmentWithoutDataTestCase::test_environment_data": "tracjo/core/tests/test_env.py::test_environment_data_without_data",
    "trac/tests/env.py::EnvironmentTestCase::test_log_format": "tracjo/core/tests/test_log.py::test_setup_log_absolute_path_and_format",
    "trac/tests/env.py::EnvironmentTestCase::test_invalid_log_type_raises_exception": [
        "tracjo/core/tests/test_log.py::test_options_choices",
        "tracjo/core/tests/test_log.py::test_setup_log_invalid_option_keeps_django_logging",
    ],
    "trac/tests/env.py::EnvironmentDataTestCase::test_environment_data": "tracjo/core/tests/test_env.py::test_environment_data",
    "trac/tests/env.py::EnvironmentDataTestCase::test_tracguide_is_readonly": "tracjo/wiki/tests/test_admin.py::test_environment_created_installs_the_default_pages",
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_log_file_path_is_relative_path": "tracjo/core/tests/test_log.py::test_options_defaults",
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_log_file_path_is_absolute_path": "tracjo/core/tests/test_log.py::test_log_file_path",
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_log_level_not_case_sensitive": "tracjo/core/tests/test_log.py::test_options_choices",
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_log_type_not_case_sensitive": "tracjo/core/tests/test_log.py::test_options_choices",
    "trac/tests/env.py::KnownUsersTestCase::test_get_known_users_as_list_of_tuples": "tracjo/accounts/tests/test_models.py::test_get_known_users",
    "trac/tests/env.py::KnownUsersTestCase::test_get_known_users_as_dict": "tracjo/accounts/tests/test_models.py::test_get_known_users",
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_from_sqlite_inplace": "tracjo/core/tests/test_env_commands.py::test_convert_db_sqlite_to_sqlite",
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_to_sqlite_inplace": "tracjo/core/tests/test_env_commands.py::test_convert_db_sqlite_to_sqlite",
    # trac/tests/perm.py
    "trac/tests/perm.py::PermissionSystemTestCase::test_actions": "tracjo/perm/tests/test_api.py::test_actions_is_lazy",
    "trac/tests/perm.py::PermissionCacheTestCase::test_cache": "tracjo/perm/tests/test_api.py::test_cache_keeps_decisions_for_the_request",
    "trac/tests/perm.py::PermissionPolicyTestCase::test_grant_revoke_permissions": "tracjo/perm/tests/test_api.py::test_policy_grant",
    # trac/ticket/tests/admin.py
    "trac/ticket/tests/admin.py::TicketTypeAdminPanelTestCase::test_save_severity": "tracjo/tickets/tests/test_admin.py::test_save_type",
    # trac/util/tests/__init__.py
    "trac/util/tests/__init__.py::SetuptoolsUtilsTestCase::test_get_pkginfo_babel": "tracjo/utils/tests/test_utils.py::test_get_pkginfo_optional_dependency",
    "trac/util/tests/__init__.py::SetuptoolsUtilsTestCase::test_get_pkginfo_pymysql": "tracjo/utils/tests/test_utils.py::test_get_pkginfo_optional_dependency",
    "trac/util/tests/__init__.py::SetuptoolsUtilsTestCase::test_get_pkginfo_psycopg2": "tracjo/utils/tests/test_utils.py::test_get_pkginfo_optional_dependency",
    "trac/util/tests/__init__.py::FileTestCase::test_missing": "tracjo/utils/tests/test_utils.py::test_touch_file_missing",
    # trac/util/tests/datefmt.py
    "trac/util/tests/datefmt.py::ParseISO8601TestCase::test_hint_iso8601_locale_none": "tracjo/utils/tests/test_datefmt.py::test_hint_iso8601",
    "trac/util/tests/datefmt.py::ParseISO8601TestCase::test_hint_iso8601_locale_iso8601": "tracjo/utils/tests/test_datefmt.py::test_hint_iso8601",
    "trac/util/tests/datefmt.py::ParseISO8601TestCase::test_hint_iso8601_locale_en": "tracjo/utils/tests/test_datefmt.py::test_hint_iso8601",
    "trac/util/tests/datefmt.py::ISO8601TestCase::test_with_babel_format_before_1900": "tracjo/utils/tests/test_datefmt.py::test_with_babel_format",
    # trac/util/tests/text.py
    "trac/util/tests/text.py::ToUtf8TestCase::test_exception_with_utf8_message": "tracjo/utils/tests/test_text.py::test_to_utf8_exception_with_unicode_message",
    "trac/util/tests/text.py::WhitespaceTestCase::test_default": "tracjo/utils/tests/test_text.py::test_normalize_whitespace_default",
    # trac/util/tests/translation.py
    "trac/util/tests/translation.py::TranslationsProxyTestCase::test_activate": "tracjo/web/tests/test_translations.py::test_page_in_the_language_of_the_browser",
    "trac/util/tests/translation.py::TranslationsProxyTestCase::test_activate_unavailable_locale": "tracjo/web/tests/test_translations.py::test_language_without_catalog_falls_back_to_english",
    # trac/web/tests/api.py
    "trac/web/tests/api.py::RequestTestCase::test_get": "tracjo/web/tests/test_api.py::test_get_returns_the_first_value",
    "trac/web/tests/api.py::RequestTestCase::test_getfirst": "tracjo/web/tests/test_api.py::test_get_returns_the_first_value",
    "trac/web/tests/api.py::RequestTestCase::test_get_list": "tracjo/web/tests/test_api.py::test_getlist",
    "trac/web/tests/api.py::RequestTestCase::test_is_xhr_true": "tracjo/web/tests/test_api.py::test_is_xhr",
    "trac/web/tests/api.py::RequestTestCase::test_is_xhr_false": "tracjo/web/tests/test_api.py::test_is_xhr",
    # trac/web/tests/auth.py
    "trac/web/tests/auth.py::LoginModuleTestCase::test_known_cookie_access": "tracjo/accounts/tests/test_auth.py::test_login",
    "trac/web/tests/auth.py::LoginModuleTestCase::test_known_cookie_ip_check_enabled": "tracjo/accounts/tests/test_auth.py::test_check_auth_ip",
    "trac/web/tests/auth.py::LoginModuleTestCase::test_known_cookie_ip_check_disabled": "tracjo/accounts/tests/test_auth.py::test_check_auth_ip",
    "trac/web/tests/auth.py::LoginModuleTestCase::test_login_ignore_case": "tracjo/accounts/tests/test_auth.py::test_ignore_auth_case",
    "trac/web/tests/auth.py::LoginModuleTestCase::test_already_logged_in_same_user": "tracjo/accounts/tests/test_auth.py::test_login_when_already_logged_in",
    "trac/web/tests/auth.py::LoginModuleTestCase::test_logout_protect": "tracjo/accounts/tests/test_auth.py::test_logout_requires_post",
    # trac/web/tests/chrome.py
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_subject_is_anonymous": "tracjo/web/tests/test_chrome.py::test_format_author_special_subjects",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_subject_is_none": "tracjo/web/tests/test_chrome.py::test_format_author_special_subjects",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_has_email_view": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_no_email_view": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_no_email_view_show_email_addresses": "tracjo/web/tests/test_chrome.py::test_format_author_show_email_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_no_email_view_no_req": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_has_email_view_for_resource": "tracjo/web/tests/test_chrome.py::test_format_author_email_view_for_resource",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_actor_has_email_view_for_resource_negative": "tracjo/web/tests/test_chrome.py::test_format_author_email_view_for_resource",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_full_names_true": "tracjo/web/tests/test_chrome.py::test_format_author_show_full_names",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_full_names_false": "tracjo/web/tests/test_chrome.py::test_format_author_show_full_names",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_email_true": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_email_false": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_full_names_true_actor_has_email_view": "tracjo/web/tests/test_chrome.py::test_format_author_show_full_names",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_full_names_false_actor_has_email_view": "tracjo/web/tests/test_chrome.py::test_format_author_show_full_names",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_email_addresses_true": "tracjo/web/tests/test_chrome.py::test_format_author_show_email_addresses",
    "trac/web/tests/chrome.py::FormatAuthorTestCase::test_show_email_addresses_false": "tracjo/web/tests/test_chrome.py::test_format_author_obfuscates_addresses",
    "trac/web/tests/chrome.py::AuthorInfoTestCase::test_actor_has_email_view_for_resource": "tracjo/web/tests/test_chrome.py::test_authorinfo_email_view_for_resource",
    "trac/web/tests/chrome.py::AuthorInfoTestCase::test_actor_has_email_view_for_resource_negative": "tracjo/web/tests/test_chrome.py::test_authorinfo_email_view_for_resource",
    "trac/web/tests/chrome.py::ChromeTemplateRenderingTestCase::test_render_template_late_data": "tracjo/web/tests/test_views.py::test_late_additions_are_loaded_by_script",
    # trac/web/tests/main.py
    "trac/web/tests/main.py::PreProcessRequestTestCase::test_trac_error_raises_http_internal_server_error": "tracjo/web/tests/test_middleware.py::test_pre_process_request_trac_error_raises_http_internal_server_error",
    "trac/web/tests/main.py::ProcessRequestTestCase::test_trac_error_raises_http_internal_server_error": "tracjo/web/tests/test_middleware.py::test_process_request_trac_error_raises_http_internal_server_error",
    # trac/web/tests/session.py
    "trac/web/tests/session.py::SessionTestCase::test_anonymous_session": "tracjo/accounts/tests/test_prefs.py::test_anonymous_preferences_live_in_the_session",
    "trac/web/tests/session.py::SessionTestCase::test_add_anonymous_session_var": "tracjo/accounts/tests/test_prefs.py::test_anonymous_preferences_live_in_the_session",
    "trac/web/tests/session.py::SessionTestCase::test_delete_anonymous_session_var": "tracjo/accounts/tests/test_prefs.py::test_anonymous_preferences_live_in_the_session",
    "trac/web/tests/session.py::SessionTestCase::test_delete_empty_session": "tracjo/accounts/tests/test_prefs.py::test_empty_anonymous_preferences_are_dropped",
    "trac/web/tests/session.py::SessionTestCase::test_add_authenticated_session_var": "tracjo/accounts/tests/test_prefs.py::test_authenticated_preferences_live_in_the_database",
    "trac/web/tests/session.py::SessionTestCase::test_modify_authenticated_session_var": "tracjo/accounts/tests/test_prefs.py::test_save_user_preferences",
    "trac/web/tests/session.py::SessionTestCase::test_delete_authenticated_session_var": "tracjo/accounts/tests/test_prefs.py::test_save_user_preferences",
    "trac/web/tests/session.py::SessionTestCase::test_modify_detached_session": "tracjo/accounts/tests/test_prefs.py::test_save_user_preferences",
    "trac/web/tests/session.py::SessionTestCase::test_delete_detached_session_var": "tracjo/accounts/tests/test_prefs.py::test_save_user_preferences",
    # trac/wiki/tests/functional.py
    "trac/wiki/tests/functional.py::ReStructuredTextWikiTest": "tracjo/wiki/tests/test_functional.py::test_restructured_text_wiki",
    "trac/wiki/tests/functional.py::ReStructuredTextCodeBlockTest": "tracjo/wiki/tests/test_functional.py::test_restructured_text_code_block",
    # doctests
    "doctest::trac.test.Mock": "tracjo/core/tests/test_core.py::test_mock_doctest",
    "doctest::trac.util.Ranges.__nonzero__": "tracjo/utils/tests/test_utils.py::test_doctests",
    "doctest::trac.resource.Resource.__new__": "tracjo/core/tests/test_resource.py::test_doctests",
    "doctest::trac.resource.Resource.child": "tracjo/core/tests/test_resource.py::test_doctests",
    "doctest::trac.wiki.api.WikiSystem.get_resource_description": "tracjo/wiki/tests/test_api.py::test_resource_description",
    "doctest::trac.ticket.api.TicketSystem.resource_exists": "tracjo/tickets/tests/test_api.py::test_resource_exists_valid_resource_id",
    "doctest::trac.ticket.roadmap.MilestoneModule.resource_exists": "tracjo/tickets/tests/test_roadmap.py::test_resource_exists_doctest",
}

# -- Trac tests deliberately not ported -------------------------------------
#
# Keys: a Trac test id, "file::Class" (all of the class), or a file or
# directory (all of its tests). Values: (category, reason); the reason says
# where the port documents it.

DB = "trac.db: Django's database layer replaces it"
UPGRADES = "trac.upgrades: Django migrations replace them"
ENVIRONMENT = "Trac environments: one Django project per deployment"
WEB = "Trac's request, dispatcher and front ends: Django replaces them"
SESSION = "Trac's sessions and authentication: Django's replace them"
CONFIG_FILES = "trac.ini files: the configuration lives in the database"
TEMPLATES = "Jinja2 and Genshi specifics: Django templates replace them"
PYTHON = "Python 2, Babel, pytz, setuptools and eggs specifics"
OTHER = "other"

NOT_PORTED: dict[str, tuple[str, str]] = {
    # trac/admin/tests/console.py
    "trac/admin/tests/console.py::TracAdminNoEnvTestCase::test_help": (
        ENVIRONMENT,
        (
            "no trac-admin mode without an environment: tracjo-admin console "
            "works on TRACJO_ENV_DIR (docstring of "
            "tracjo/core/tests/test_console.py)"
        ),
    ),
    # trac/db/tests/api.py
    "trac/db/tests/api.py::StringsTestCase::test_insert_unicode": (
        DB,
        (
            "inserting values is the ORM's job (docs/PORTING.md, 'How Trac "
            "maps onto Tracjo': env.db_query and env.db_transaction are the "
            "Django ORM; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/api.py::StringsTestCase::test_insert_empty": (
        DB,
        (
            "inserting values is the ORM's job (docs/PORTING.md, 'How Trac "
            "maps onto Tracjo': env.db_query and env.db_transaction are the "
            "Django ORM; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/api.py::StringsTestCase::test_insert_markup": (
        DB,
        (
            "inserting values is the ORM's job (docs/PORTING.md, 'How Trac "
            "maps onto Tracjo': env.db_query and env.db_transaction are the "
            "Django ORM; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/api.py::ConnectionTestCase": (
        DB,
        (
            "connection API (drop_column, get_last_id, update_sequence, "
            "introspection, nested transactions): Django's database layer and "
            "migrations (docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "env.db_query and env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/api.py::DatabaseManagerTestCase": (
        DB,
        (
            "DatabaseManager (tables, sequences, database versions): Django's "
            "database layer and migrations (docs/PORTING.md, 'How Trac maps "
            "onto Tracjo': env.db_query and env.db_transaction are the Django "
            "ORM; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/api.py::ModifyTableTestCase": (
        DB,
        (
            "schema changes are migrations (docs/PORTING.md, 'How Trac maps "
            "onto Tracjo': trac.upgrades and IEnvironmentSetupParticipant are "
            "migrations; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    # trac/db/tests/mysql_test.py
    "trac/db/tests/mysql_test.py": (
        DB,
        (
            "the MySQL connector (DDL, column changes): Django's MySQL "
            "backend and migrations (docs/PORTING.md, 'How Trac maps onto "
            "Tracjo': env.db_query and env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    # trac/db/tests/postgres_test.py
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_quote_table_name": (
        DB,
        (
            "CREATE TABLE statements are migrations' (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_quote_column_names": (
        DB,
        (
            "CREATE TABLE statements are migrations' (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_quote_compound_primary_key_declaration": (
        DB,
        (
            "CREATE TABLE statements are migrations' (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_quote_index_declaration": (
        DB,
        (
            "CREATE INDEX statements are migrations' (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_quote_index_declaration_for_multiple_indexes": (
        DB,
        (
            "CREATE INDEX statements are migrations' (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_assemble_dsn": (
        DB,
        (
            "psycopg connection strings: Django's PostgreSQL backend connects "
            "(docs/PORTING.md, 'How Trac maps onto Tracjo': env.db_query and "
            "env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableCreationSQLTest::test_assemble_dsn_quoting": (
        DB,
        (
            "psycopg connection strings: Django's PostgreSQL backend connects "
            "(docs/PORTING.md, 'How Trac maps onto Tracjo': env.db_query and "
            "env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresTableAlterationSQLTest": (
        DB,
        (
            "the PostgreSQL connector (column changes): Django's backend and "
            "migrations (docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "env.db_query and env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/postgres_test.py::PostgresConnectionTestCase": (
        DB,
        (
            "the PostgreSQL connector (column changes): Django's backend and "
            "migrations (docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "env.db_query and env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    # trac/db/tests/schema.py
    "trac/db/tests/schema.py": (
        DB,
        (
            "trac.db.schema: models and migrations (docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': env.db_query and env.db_transaction are "
            "the Django ORM; tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    # trac/db/tests/sqlite_test.py
    "trac/db/tests/sqlite_test.py::DatabaseFileTestCase": (
        DB,
        (
            "checks of the SQLite file by Trac's connector: Django's backend "
            "opens (and creates) it (tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    "trac/db/tests/sqlite_test.py::SQLiteConnectionTestCase": (
        DB,
        (
            "the SQLite connector (column changes): Django's backend and "
            "migrations (docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "env.db_query and env.db_transaction are the Django ORM; "
            "tracjo/core/tests/test_db.py docstring)"
        ),
    ),
    # trac/prefs/tests/web_ui.py
    "trac/prefs/tests/web_ui.py::AdvancedPreferencePanelTestCase::test_change_session_key": (
        SESSION,
        (
            "the session key is Django's: the panel shows it read-only "
            "(docs/PORTING.md, notes; docstring of "
            "tracjo/prefs/tests/test_web_ui.py)"
        ),
    ),
    "trac/prefs/tests/web_ui.py::AdvancedPreferencePanelTestCase::test_change_to_invalid_session_key_raises_exception": (
        SESSION,
        (
            "the session key is Django's: the panel shows it read-only "
            "(docs/PORTING.md, notes; docstring of "
            "tracjo/prefs/tests/test_web_ui.py)"
        ),
    ),
    # trac/tests/config.py
    "trac/tests/config.py::UnicodeParserTestCase": (
        CONFIG_FILES,
        (
            "UnicodeConfigParser reads and writes trac.ini: Tracjo writes no "
            "ini file and reads the inherited ones with the standard "
            "configparser (docstring of tracjo/core/tests/test_config.py)"
        ),
    ),
    "trac/tests/config.py::IntegrationTestCase::test_touch_changes_mtime": (
        CONFIG_FILES,
        (
            "Configuration.touch changes the mtime of trac.ini to have the "
            "other processes reload the environment; Tracjo's learn of "
            "changes through the cache generations (docstring of "
            "tracjo/core/tests/test_config.py)"
        ),
    ),
    # trac/tests/core.py
    "trac/tests/core.py::ComponentTestCase::test_implements_called_outside_classdef": (
        OTHER,
        (
            "no implements(): components derive from their interfaces "
            "(docs/PORTING.md, How Trac maps onto Tracjo; docstring of "
            "tracjo/core/tests/test_components.py)"
        ),
    ),
    "trac/tests/core.py::ComponentTestCase::test_component_manager_component": (
        ENVIRONMENT,
        (
            "one process-wide component registry, no ComponentManager per "
            "environment (docstring of tracjo/core/tests/test_components.py)"
        ),
    ),
    "trac/tests/core.py::ComponentTestCase::test_component_manager_component_isolation": (
        ENVIRONMENT,
        (
            "one process-wide component registry, no ComponentManager per "
            "environment (docstring of tracjo/core/tests/test_components.py)"
        ),
    ),
    "trac/tests/core.py::ComponentTestCase::test_invalid_argument_raises": (
        ENVIRONMENT,
        (
            "components take no ComponentManager argument: Foo() instead of "
            "Foo(env) (docs/PORTING.md; docstring of "
            "tracjo/core/tests/test_components.py)"
        ),
    ),
    # trac/tests/env.py
    "trac/tests/env.py::EnvironmentWithoutDataTestCase::test_database_version": (
        UPGRADES,
        (
            "database versions: docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "trac.upgrades and IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_env.py docstring"
        ),
    ),
    "trac/tests/env.py::EnvironmentWithoutDataTestCase::test_create_nonexistent_parent_directory": (
        ENVIRONMENT,
        (
            "initenv creates the environment directory with its parents, "
            "before Django loads the settings (tracjo/core/tests/test_env.py "
            "docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentWithoutDataTestCase::test_create_in_existing_environment": (
        ENVIRONMENT,
        (
            "initenv runs again on an existing environment, applying the "
            "missing migrations (docs/DEPLOYMENT.md, 'Creating an "
            "environment'; tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentTestCase::test_invalid_version_raises_trac_error": (
        ENVIRONMENT,
        (
            "no environment is opened: the settings give the environment "
            "directory, whose VERSION file nothing reads "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentTestCase::test_version_file_empty": (
        ENVIRONMENT,
        (
            "no environment is opened: the settings give the environment "
            "directory, whose VERSION file nothing reads "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentTestCase::test_version_file_not_found": (
        ENVIRONMENT,
        (
            "no environment is opened: the settings give the environment "
            "directory, whose VERSION file nothing reads "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentTestCase::test_missing_config_file_raises_trac_error": (
        CONFIG_FILES,
        (
            "no trac.ini: the configuration is in the database "
            "(docs/PORTING.md, 'How Trac maps onto Tracjo'; "
            "tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentDataTestCase::test_database_version": (
        UPGRADES,
        (
            "database versions: docs/PORTING.md, 'How Trac maps onto Tracjo': "
            "trac.upgrades and IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_env.py docstring"
        ),
    ),
    "trac/tests/env.py::EnvironmentDataTestCase::test_is_component_enabled": (
        ENVIRONMENT,
        (
            "there is no Environment component (docs/PORTING.md: there is no "
            "env; tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentDataTestCase::test_dumped_values_in_tracini": (
        CONFIG_FILES,
        (
            "no trac.ini, and defaults are not stored (docs/PORTING.md; "
            "tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentDataTestCase::test_dumped_values_in_tracini_sample": (
        CONFIG_FILES,
        (
            "no trac.ini.sample: the configuration is in the database "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_is_component_enabled": (
        ENVIRONMENT,
        (
            "there is no EnvironmentStub component (docs/PORTING.md: there is "
            "no env; tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_db_exc": (
        DB,
        (
            "env.db_exc: the exceptions are Django's django.db ones "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_abs_href": (
        ENVIRONMENT,
        (
            "env.abs_href: request.abs_href "
            "(tracjo/web/tests/test_middleware.py) or [trac] base_url outside "
            "requests (tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentAttributesTestCase::test_href": (
        ENVIRONMENT,
        (
            "env.href: request.href, from Django's script prefix "
            "(tracjo/web/tests/test_middleware.py; "
            "tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::EnvironmentUpgradeTestCase": (
        UPGRADES,
        (
            "IEnvironmentSetupParticipant upgrades: docs/PORTING.md, 'How "
            "Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; "
            "tracjo/core/tests/test_env.py docstring"
        ),
    ),
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_from_sqlite_to_env": (
        ENVIRONMENT,
        (
            "convert_db to a new environment: TRACJO_DATABASE gives the "
            "database, convert_db only copies the data "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_to_sqlite_env": (
        ENVIRONMENT,
        (
            "convert_db to a new environment: TRACJO_DATABASE gives the "
            "database, convert_db only copies the data "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_with_plugin_py_to_sqlite_env": (
        ENVIRONMENT,
        (
            "convert_db to a new environment, whose setup participants must "
            "not run: not supported (tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::ConvertDatabaseTestCase::test_convert_with_plugin_egg_to_sqlite_env": (
        ENVIRONMENT,
        (
            "convert_db to a new environment (not supported, "
            "tracjo/core/tests/test_env.py docstring), with a plugin egg (the "
            "plugins directory holds single-file plugins only: "
            "tracjo/core/loader.py docstring)"
        ),
    ),
    "trac/tests/env.py::TracAdminInitenvTestCase::test_config_argument": (
        CONFIG_FILES,
        (
            "initenv --config writes options into trac.ini: options live in "
            "the database, TRACJO_CONFIG(_FILES) give site-wide ones "
            "(tracjo/core/tests/test_env.py docstring)"
        ),
    ),
    "trac/tests/env.py::TracAdminInitenvTestCase::test_config_argument_has_invalid_path": (
        CONFIG_FILES,
        ("initenv has no --config option (tracjo/core/tests/test_env.py docstring)"),
    ),
    "trac/tests/env.py::TracAdminInitenvTestCase::test_config_argument_has_invalid_value": (
        CONFIG_FILES,
        ("initenv has no --config option (tracjo/core/tests/test_env.py docstring)"),
    ),
    # trac/tests/functional/testcases.py
    "trac/tests/functional/testcases.py::RegressionTestTicket5572": (
        OTHER,
        (
            "the scenario is empty in Trac, a TODO (docstring of "
            "tracjo/web/tests/test_functional.py)"
        ),
    ),
    "trac/tests/functional/testcases.py::RegressionTestTicket3663": (
        WEB,
        (
            "Django decodes the path itself and percent-encodes bytes that "
            "are not UTF-8 again, without keeping the bytes received: no "
            "'Invalid URL encoding' 404 (docstring of "
            "tracjo/web/tests/test_functional.py)"
        ),
    ),
    "trac/tests/functional/testcases.py::RegressionTestTicket11434": (
        OTHER,
        (
            "the form reporting a plugin's internal error on trac-hacks.org "
            "is not ported (docs/PORTING.md, notes; docstring of "
            "tracjo/web/tests/test_functional.py)"
        ),
    ),
    # trac/tests/loader.py
    "trac/tests/loader.py::LoadComponentsTestCase::test_entry_point_with_extras": (
        PYTHON,
        (
            "eggs and setuptools entry point extras: Tracjo loads entry "
            "points with importlib.metadata and no eggs (docstring of "
            "tracjo/core/tests/test_loader.py)"
        ),
    ),
    # trac/upgrades/tests/db31.py
    "trac/upgrades/tests/db31.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db32.py
    "trac/upgrades/tests/db32.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db39.py
    "trac/upgrades/tests/db39.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db41.py
    "trac/upgrades/tests/db41.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db42.py
    "trac/upgrades/tests/db42.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db44.py
    "trac/upgrades/tests/db44.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/upgrades/tests/db45.py
    "trac/upgrades/tests/db45.py": (
        UPGRADES,
        (
            "docs/PORTING.md, 'How Trac maps onto Tracjo': trac.upgrades and "
            "IEnvironmentSetupParticipant are migrations; import_trac takes "
            "Trac 1.6 databases only (schema version 45: docs/PORTING.md, "
            "'Importing a Trac environment')"
        ),
    ),
    # trac/util/tests/concurrency.py
    "trac/util/tests/concurrency.py": (
        OTHER,
        (
            "trac.util.concurrency (ThreadLocal) is not ported: Django's "
            "database layer and translations keep their per-thread state "
            "themselves (docstring of tracjo/utils/tests/test_utils.py)"
        ),
    ),
    # trac/util/tests/html.py
    "trac/util/tests/html.py::FormTokenInjectorTestCase": (
        WEB,
        (
            "__FORM_TOKEN injection into forms: Django's CSRF ({% csrf_token "
            "%}) replaces it (docs/PORTING.md, How Trac maps onto Tracjo)"
        ),
    ),
    # trac/util/tests/text.py
    "trac/util/tests/text.py::Jinja2TemplateTestCase": (
        TEMPLATES,
        (
            "jinja2template: Tracjo has no Jinja2; the notification subject "
            "snippets it renders in Trac are evaluated by "
            "tracjo.notification.snippets (docs/PORTING.md, notes; docstring "
            "of tracjo/notification/snippets.py)"
        ),
    ),
    # trac/util/tests/translation.py
    "trac/util/tests/translation.py::TranslationsProxyTestCase::test_activate_with_non_existent_catalogs": (
        PYTHON,
        (
            "Babel translation domains (add_domain): Django finds the "
            "catalogs of each app (docstring of "
            "tracjo/web/tests/test_translations.py)"
        ),
    ),
    # trac/web/tests/api.py
    "trac/web/tests/api.py::RequestTestCase::test_repr_with_path": (
        WEB,
        ("repr of Django's request (tracjo/web/tests/test_api.py docstring)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_repr_with_path_and_query_string": (
        WEB,
        ("repr of Django's request (tracjo/web/tests/test_api.py docstring)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_getfile": (
        WEB,
        (
            "uploaded files are Django's request.FILES, not part of "
            "request.args (RequestArgs docstring) "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_getfilelist": (
        WEB,
        (
            "uploaded files are Django's request.FILES, not part of "
            "request.args (RequestArgs docstring) "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_is_authenticated_as_none": (
        SESSION,
        (
            "req.is_authenticated is Django's request.user.is_authenticated "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_is_authenticated_as_anonymous": (
        SESSION,
        (
            "req.is_authenticated is Django's request.user.is_authenticated "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_is_authenticated_as_valid_user": (
        SESSION,
        (
            "req.is_authenticated is Django's request.user.is_authenticated "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_languages": (
        WEB,
        (
            "req.languages: Django negotiates the Accept-Language header "
            "(get_language_from_request) (tracjo/web/tests/test_api.py "
            "docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_redirect": (
        WEB,
        ("req.redirect(url) is Django's `return redirect(url)` (docs/PORTING.md)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_redirect_absolute": (
        WEB,
        ("req.redirect(url) is Django's `return redirect(url)` (docs/PORTING.md)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_redirect_with_post_and_hash_for_msie": (
        WEB,
        (
            "Django's redirect, without Trac's workaround for MSIE 9 and "
            "older (tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_write_iterable": (
        WEB,
        (
            "req.write: views return Django's HttpResponse "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_write_unicode": (
        WEB,
        (
            "req.write: views return Django's HttpResponse "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_send_iterable": (
        WEB,
        (
            "req.send: views return Django's HttpResponse "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_invalid_cookies": (
        WEB,
        ("Django parses the cookies (tracjo/web/tests/test_api.py docstring)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_multiple_cookies": (
        WEB,
        ("Django parses the cookies (tracjo/web/tests/test_api.py docstring)"),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_read": (
        WEB,
        (
            "reading the body is Django's request.read "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_read_size": (
        WEB,
        (
            "reading the body is Django's request.read "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_post_with_null_bytes_for_filename": (
        WEB,
        (
            "Django's upload parser removes non-printable characters (null "
            "bytes included) from the names of uploaded files "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_qs_invalid_value_bytes": (
        WEB,
        (
            "Django decodes the query string, replacing invalid UTF-8 "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_qs_invalid_name_bytes": (
        WEB,
        (
            "Django decodes the query string, replacing invalid UTF-8 "
            "(tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    "trac/web/tests/api.py::RequestTestCase::test_post_text_html_disables_xss": (
        WEB,
        (
            "no X-XSS-Protection header: browsers no longer have the filter "
            "it disables (tracjo/web/tests/test_api.py docstring)"
        ),
    ),
    # trac/web/tests/auth.py
    "trac/web/tests/auth.py::LoginModuleTestCase::test_login_no_username": (
        SESSION,
        (
            "Tracjo's /login is a login form, not an error without web-server "
            "credentials (docstring of tracjo/accounts/tests/test_auth.py)"
        ),
    ),
    "trac/web/tests/auth.py::LoginModuleTestCase::test_already_logged_in_different_user": (
        SESSION,
        (
            "Django's RemoteUserMiddleware logs in the user the web server "
            "names (docstring of tracjo/accounts/tests/test_auth.py)"
        ),
    ),
    "trac/web/tests/auth.py::DigestAuthenticationTestCase::test_extra_entries_ignored": (
        WEB,
        (
            "tracd's HTTP digest authentication: the web server "
            "authenticates, and htdigest files are not read (docstring of "
            "tracjo/accounts/tests/test_hashers.py, docs/DEPLOYMENT.md)"
        ),
    ),
    # trac/web/tests/cgi_frontend.py
    "trac/web/tests/cgi_frontend.py": (
        WEB,
        (
            "CGI front end and project index: Tracjo is served by WSGI or "
            "ASGI, one project per deployment (docs/DEPLOYMENT.md, "
            "docs/PORTING.md)"
        ),
    ),
    # trac/web/tests/chrome.py
    "trac/web/tests/chrome.py::ChromeTemplateRenderingTestCase::test_load_template": (
        TEMPLATES,
        (
            "Django's template loaders load and cache the templates "
            "(docstring of tracjo/web/tests/test_chrome.py)"
        ),
    ),
    "trac/web/tests/chrome.py::ChromeTemplateRenderingTestCase::test_render_template_string": (
        TEMPLATES,
        (
            "Django's template engine renders the templates (docstring of "
            "tracjo/web/tests/test_chrome.py)"
        ),
    ),
    "trac/web/tests/chrome.py::ChromeTemplateRenderingTestCase::test_render_template": (
        TEMPLATES,
        (
            "views return Django's TemplateResponse (docs/PORTING.md, "
            "docstring of tracjo/web/tests/test_chrome.py)"
        ),
    ),
    # trac/web/tests/main.py
    "trac/web/tests/main.py::AuthenticateTestCase": (
        SESSION,
        (
            "IAuthenticator: authentication is Django's "
            "(AUTHENTICATION_BACKENDS, tracjo.accounts middleware) "
            "(tracjo/web/tests/test_middleware.py docstring)"
        ),
    ),
    "trac/web/tests/main.py::EnvironmentsTestCase": (
        ENVIRONMENT,
        (
            "get_environments and .tracignore: one project per deployment "
            "(docs/PORTING.md, decision 2)"
        ),
    ),
    "trac/web/tests/main.py::PostProcessRequestTestCase::test_redirect_on_permission_error": (
        WEB,
        (
            "a filter cannot redirect with req.redirect (RequestDone) while "
            "an error is handled: Django middleware's process_exception does "
            "it (tracjo/web/tests/test_middleware.py docstring); the call of "
            "the filters with (None, None, None) is "
            "test_filters_get_none_values_when_the_view_fails"
        ),
    ),
    "trac/web/tests/main.py::RequestDispatcherTestCase::test_get_session_returns_session": (
        SESSION,
        ("Trac's sessions: request.prefs and Django sessions (docs/PORTING.md)"),
    ),
    "trac/web/tests/main.py::RequestDispatcherTestCase::test_get_session_returns_fake_session": (
        SESSION,
        ("Trac's sessions: request.prefs and Django sessions (docs/PORTING.md)"),
    ),
    "trac/web/tests/main.py::RequestDispatcherTestCase::test_invalid_session_id_returns_fake_session": (
        SESSION,
        ("Trac's sessions: request.prefs and Django sessions (docs/PORTING.md)"),
    ),
    "trac/web/tests/main.py::SendErrorTestCase::test_environment_not_found": (
        ENVIRONMENT,
        (
            "the environment is not chosen per request: one project per "
            "deployment (docs/PORTING.md, decision 2)"
        ),
    ),
    # trac/web/tests/session.py
    "trac/web/tests/session.py::SessionTestCase::test_new_session": (
        SESSION,
        (
            "Django sends the session cookie only once the session holds data "
            "(docstring of tracjo/accounts/tests/test_prefs.py)"
        ),
    ),
    "trac/web/tests/session.py::SessionTestCase::test_change_anonymous_session": (
        SESSION,
        (
            "the key of an anonymous session is Django's: loading another "
            "session copies its attributes (AdvancedPreferencePanel, "
            "docs/PORTING.md, docstring of "
            "tracjo/accounts/tests/test_prefs.py)"
        ),
    ),
    "trac/web/tests/session.py::SessionTestCase::test_session_change_id_with_invalid_sid": (
        SESSION,
        (
            "the key of an anonymous session cannot be changed "
            "(AdvancedPreferencePanel, docs/PORTING.md, docstring of "
            "tracjo/accounts/tests/test_prefs.py)"
        ),
    ),
}


# ---------------------------------------------------------------------------
# Words of a test name


_CAMEL = re.compile(
    r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-zA-Z])(?=[0-9])"
    r"|(?<=[0-9])(?=[a-zA-Z])"
)
_STOP = {"test", "tests", "testcase", "a", "an", "the", "is", "are"}


def words(name: str) -> tuple[str, ...]:
    """The words of a test or class name, lowercase, without "test"."""
    name = _CAMEL.sub("_", name)
    return tuple(
        w for w in re.split(r"[^a-z0-9]+", name.lower()) if w and w not in _STOP
    )


def class_words(name: str) -> set[str]:
    return set(words(re.sub(r"(Test(Case)?(Base)?|Tests)$", "", name)))


# ---------------------------------------------------------------------------
# Inventory of Trac's tests


@dataclass
class TracTest:
    id: str
    file: str  # the Trac file the test is in
    kind: str  # method, functional, golden, doctest
    name: str  # what the name matching works on
    cls: str = ""
    flavour: str = ""
    data: list[str] = field(default_factory=list)  # golden sections it reads
    # filled by the matching
    status: str = ""  # matched, renamed, not-ported, elsewhere, missing
    target: str = ""
    reason: tuple[str, str] | None = None


@dataclass
class ClassInfo:
    module: str
    name: str
    bases: list[ast.expr]
    methods: list[str]
    node: ast.ClassDef


class Module:
    def __init__(self, path: Path, dotted: str, rel: str):
        self.path = path
        self.dotted = dotted
        self.rel = rel
        self.tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        self.classes: dict[str, ClassInfo] = {}
        self.imports: dict[str, str] = {}  # local name -> "module" or "module:attr"
        self.strings: dict[str, str] = {}  # module-level string constants
        for node in top_level(self.tree.body):
            if isinstance(node, ast.ClassDef):
                # unittest calls test methods without arguments: a "test"
                # method with parameters is a helper of the subclasses
                methods = [
                    n.name
                    for n in node.body
                    if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
                    and len(n.args.args) - len(n.args.defaults) <= 1
                ]
                self.classes[node.name] = ClassInfo(
                    dotted, node.name, node.bases, methods, node
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        self.imports[alias.asname] = alias.name
                    else:
                        top = alias.name.split(".")[0]
                        self.imports[top] = top
            elif isinstance(node, ast.ImportFrom):
                base = self._absolute(node.module, node.level)
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = f"{base}:{alias.name}"
            elif isinstance(node, ast.Assign):
                value = constant_string(node.value, self.strings)
                if value is not None:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.strings[target.id] = value

    def _absolute(self, module: str | None, level: int) -> str:
        if not level:
            return module or ""
        package = self.dotted.split(".")
        if not self.rel.endswith("__init__.py"):
            package = package[:-1]
        if level > 1:
            package = package[: -(level - 1)]
        return ".".join(package + ([module] if module else []))

    def suite_names(self) -> set[str]:
        """Names used in the module's suite functions (and at module level,
        outside classes and other functions)."""
        names = set()

        def visit(node):
            if isinstance(node, ast.ClassDef):
                return
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
                "suite" not in node.name.lower()
            ):
                return
            if isinstance(node, ast.Name):
                names.add(node.id)
            for child in ast.iter_child_nodes(node):
                visit(child)

        for node in self.tree.body:
            visit(node)
        return names


def top_level(body: list[ast.stmt]):
    """The statements of a module body, including those of its top-level
    ``if`` and ``try`` blocks (Trac defines some test classes only when
    pytz or Babel are there)."""
    for node in body:
        if isinstance(node, ast.If):
            yield from top_level(node.body)
            yield from top_level(node.orelse)
        elif isinstance(node, ast.Try):
            yield from top_level(node.body)
            for handler in node.handlers:
                yield from top_level(handler.body)
            yield from top_level(node.orelse)
            yield from top_level(node.finalbody)
        else:
            yield node


def constant_string(node: ast.expr, strings: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Mod):
            return constant_string(node.left, strings)
        if isinstance(node.op, ast.Add):
            left = constant_string(node.left, strings)
            right = constant_string(node.right, strings)
            if left is not None and right is not None:
                return left + right
    if isinstance(node, ast.Name):
        return strings.get(node.id)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("replace", "format", "strip", "lstrip")
    ):
        return constant_string(node.func.value, strings)
    return None


class Trac:
    """Trac's sources, parsed."""

    def __init__(self, root: Path):
        self.root = root
        self.modules: dict[str, Module] = {}
        for top in ("trac", "tracopt"):
            for path in sorted((root / top).rglob("*.py")):
                rel = path.relative_to(root).as_posix()
                dotted = rel[:-3].replace("/", ".")
                if dotted.endswith(".__init__"):
                    dotted = dotted[: -len(".__init__")]
                self.modules[dotted] = Module(path, dotted, rel)

    def resolve(self, module: Module, expr: ast.expr, depth=0) -> ClassInfo | str:
        """The class a base class expression names: a `ClassInfo`, or the
        dotted name of a class outside Trac."""
        if depth > 10:
            return "?"
        if isinstance(expr, ast.Name):
            if expr.id in module.classes:
                return module.classes[expr.id]
            imported = module.imports.get(expr.id)
            if imported and ":" in imported:
                mod, attr = imported.split(":")
                if mod in self.modules:
                    target = self.modules[mod]
                    if attr in target.classes:
                        return target.classes[attr]
                    return self.resolve(target, ast.Name(attr), depth + 1)
                return f"{mod}.{attr}"
            return expr.id
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            imported = module.imports.get(expr.value.id, expr.value.id)
            mod = imported.replace(":", ".")
            if mod in self.modules and expr.attr in self.modules[mod].classes:
                return self.modules[mod].classes[expr.attr]
            return f"{mod}.{expr.attr}"
        return "?"

    def mro(self, cls: ClassInfo) -> list[ClassInfo | str]:
        result, seen = [], set()

        def visit(c):
            key = c if isinstance(c, str) else (c.module, c.name)
            if key in seen:
                return
            seen.add(key)
            result.append(c)
            if isinstance(c, ClassInfo):
                for base in c.bases:
                    visit(self.resolve(self.modules[c.module], base))

        visit(cls)
        return result

    # -- the tests

    def test_modules(self) -> list[Module]:
        return [
            m
            for m in self.modules.values()
            if "/tests/" in m.rel or m.rel.endswith("/tests/__init__.py")
        ]

    def inventory(self) -> list[TracTest]:
        tests: list[TracTest] = []
        listed: set[tuple[str, str, str]] = set()
        for module in self.test_modules():
            used = module.suite_names()
            for cls in module.classes.values():
                run = cls.name in used
                if not run:
                    continue
                if "runTest" in cls.methods:
                    tests.append(
                        TracTest(
                            f"{module.rel}::{cls.name}",
                            module.rel,
                            "functional",
                            cls.name,
                            cls=cls.name,
                        )
                    )
                for c in self.mro(cls):
                    if not isinstance(c, ClassInfo):
                        continue
                    owner = self.modules[c.module]
                    if "/tests/" not in owner.rel and "test" not in owner.rel:
                        continue
                    for method in c.methods:
                        if not method.startswith("test"):
                            continue
                        key = (c.module, c.name, method)
                        if key in listed:
                            continue
                        listed.add(key)
                        tests.append(
                            TracTest(
                                f"{owner.rel}::{c.name}::{method}",
                                owner.rel,
                                "method",
                                method,
                                cls=c.name,
                            )
                        )
            tests.extend(self.golden(module, used))
        tests.extend(self.golden_files())
        self.attach_data(tests)
        tests.extend(self.doctests())
        return tests

    def golden(self, module: Module, used: set[str]) -> list[TracTest]:
        tests = []
        for name, text in module.strings.items():
            if name not in used or not re.search(r"^={30}", text, re.MULTILINE):
                continue
            tests.extend(golden_cases(text, f"{module.rel}::{name}", module.rel))
        return tests

    def golden_files(self) -> list[TracTest]:
        tests = []
        for name in ("wiki-tests.txt", "wikicreole-tests.txt"):
            rel = f"trac/wiki/tests/{name}"
            text = (self.root / rel).read_text(encoding="utf-8")
            tests.extend(golden_cases(text, rel, rel))
        return tests

    def attach_data(self, tests: list[TracTest]) -> None:
        self.orphan_sections: list[str] = []
        self.data_counts: dict[str, int] = {}
        for rel, pattern in DATA_FILES:
            text = (self.root / rel).read_text(encoding="utf-8")
            sections = re.findall(pattern, text, re.MULTILINE)
            self.data_counts[rel] = len(sections)
            directory = rel.rsplit("/", 1)[0] + "/"
            methods = [
                t
                for t in tests
                if t.kind == "method"
                and t.file.startswith(directory)
                and "/" not in t.file[len(directory) :]
            ]
            for section in sections:
                name = section if section.startswith("test") else f"test_{section}"
                owners = [t for t in methods if t.name == name] or [
                    t
                    for t in methods
                    if name.startswith(t.name + "_") or name.startswith(t.name + ".")
                ]
                if owners:
                    for t in owners:
                        t.data.append(f"{rel}#{section}")
                else:  # data that no test reads
                    self.orphan_sections.append(f"{rel}::{section}")

    def doctests(self) -> list[TracTest]:
        tests = []
        for dotted in DOCTEST_MODULES:
            module = self.modules[dotted]
            for qualname in doctest_names(module.tree):
                name = f"{dotted}.{qualname}" if qualname else dotted
                cls, _, short = qualname.rpartition(".")
                tests.append(
                    TracTest(
                        f"doctest::{name}",
                        module.rel,
                        "doctest",
                        short or dotted.rsplit(".", 1)[-1],
                        cls=cls,
                    )
                )
        return tests


_FLAVOURS = ("html", "oneliner", "escape_newlines", "outline")


def golden_cases(text: str, prefix: str, rel: str) -> list[TracTest]:
    """The golden wiki cases of `text`, split as Trac's
    ``wikisyntax_test_suite`` splits them."""
    tests = []
    seen = Counter()
    parts = re.compile(r"^(={30}.*)$", re.MULTILINE).split(text)
    for title, test in zip(parts[1::2], parts[2::2], strict=True):
        title = title.lstrip("=").strip()
        if not test or test == "\n" or "SKIP" in title or "WONTFIX" in title:
            continue
        blocks = test.split("-" * 30 + "\n")
        blocks.extend([None] * (5 - len(blocks)))
        _input, page, oneliner, page_escape_nl, outline = blocks[:5]
        expected = (page, oneliner and oneliner[:-1], page_escape_nl, outline)
        seen[title] += 1
        repeat = f" #{seen[title]}" if seen[title] > 1 else ""
        for flavour, value in zip(_FLAVOURS, expected, strict=True):
            if value:
                tests.append(
                    TracTest(
                        f"{prefix}::{title} [{flavour}]{repeat}",
                        rel,
                        "golden",
                        title,
                        flavour=flavour,
                    )
                )
    return tests


def doctest_names(tree: ast.Module) -> list[str]:
    """The qualified names of the docstrings with examples that
    ``doctest.DocTestFinder`` finds in a module."""
    names = []

    def has_examples(node) -> bool:
        doc = ast.get_docstring(node, clean=False)
        return bool(doc and re.search(r"^\s*>>>", doc, re.MULTILINE))

    if has_examples(tree):
        names.append("")

    def visit(body, prefix):
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                qualname = f"{prefix}{node.name}"
                if has_examples(node):
                    names.append(qualname)
                if isinstance(node, ast.ClassDef):
                    visit(node.body, qualname + ".")

    visit(tree.body, "")
    return names


# ---------------------------------------------------------------------------
# Tracjo's tests


@dataclass
class TracjoFunction:
    path: str
    name: str
    cls: str = ""
    items: list[str] = field(default_factory=list)  # parameter ids
    claims: int = 0

    @property
    def context(self) -> set[str]:
        """The words of the test's class and module names."""
        return class_words(self.cls) | set(words(Path(self.path).stem))

    @property
    def ref(self) -> str:
        if self.cls:
            return f"{self.path}::{self.cls}::{self.name}"
        return f"{self.path}::{self.name}"


class Tracjo:
    def __init__(self, collected: str):
        self.functions: dict[str, TracjoFunction] = {}
        self.skipped: set[str] = set()
        for line in collected.splitlines():
            line = line.strip()
            if "::" not in line or not line.startswith("tracjo/"):
                continue
            path, _, rest = line.partition("::")
            name, _, param = rest.partition("[")
            cls, _, name = name.rpartition("::")
            fn = TracjoFunction(path, name, cls)
            fn = self.functions.setdefault(fn.ref, fn)
            fn.items.append(param[:-1] if param else "")
        self.by_words: dict[tuple[str, ...], list[TracjoFunction]] = defaultdict(list)
        self.add_skipped_modules(collected)

    def in_paths(self, paths: list[str]) -> list[TracjoFunction]:
        seen, result = set(), []
        for p in paths:
            for fn in self.functions.values():
                if fn.ref not in seen and (
                    fn.path == p or (p.endswith("/") and fn.path.startswith(p))
                ):
                    seen.add(fn.ref)
                    result.append(fn)
        return result

    def doctested_modules(self) -> dict[str, tuple[str, set[str]]]:
        """The Tracjo modules a test runs ``doctest.testmod`` on, as
        ``{module: (test, qualified names of the docstrings with
        examples)}``: the modules that the test functions whose name
        mentions doctests import."""
        result = {}
        for fn in self.functions.values():
            if "doctest" not in fn.name:
                continue
            tree = ast.parse((ROOT / fn.path).read_text(encoding="utf-8"))
            modules = []
            for node in tree.body:
                if isinstance(node, ast.ImportFrom) and node.module:
                    modules.extend(f"{node.module}.{a.name}" for a in node.names)
                elif isinstance(node, ast.Import):
                    modules.extend(a.name for a in node.names)
            for module in modules:
                if not module.startswith("tracjo.") or module in result:
                    continue
                path = ROOT / (module.replace(".", "/") + ".py")
                if not path.exists():
                    path = ROOT / module.replace(".", "/") / "__init__.py"
                if path.exists():
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                    result[module] = (fn.ref, set(doctest_names(tree)))
        return result

    def add_skipped_modules(self, collected: str) -> None:
        """Add the test functions of the modules that pytest skipped while
        collecting them (``pytest.importorskip``, a ``skip`` at module
        level), read from their source."""
        skipped = r"^SKIPPED \[\d+\] (tracjo/\S+\.py):\d+:"
        for match in re.finditer(skipped, collected, re.M):
            path = match.group(1)
            tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
            found = [("", node) for node in tree.body]
            found += [
                (node.name, child)
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name.startswith("Test")
                for child in node.body
            ]
            for cls, node in found:
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                    fn = TracjoFunction(path, node.name, cls, [""])
                    self.functions.setdefault(fn.ref, fn)
                    self.skipped.add(fn.ref)
        self.by_words.clear()
        for fn in self.functions.values():
            self.by_words[words(fn.name)].append(fn)


# ---------------------------------------------------------------------------
# Matching


def dotted_name(rel: str) -> str:
    """The dotted name of the module of a ``.py`` file."""
    return rel[:-3].replace("/", ".").removesuffix(".__init__")


def mapped_paths(rel: str) -> list[str]:
    best = None
    for key in MODULE_MAP:
        if (rel == key or (key.endswith("/") and rel.startswith(key))) and (
            best is None or len(key) > len(best)
        ):
            best = key
    return MODULE_MAP[best] if best is not None else []


def not_ported(test: TracTest) -> tuple[str, str] | None:
    keys = [test.id]
    if test.cls:
        keys.append(f"{test.file}::{test.cls}")
    if test.kind == "golden":
        keys.append(test.id.rsplit("::", 1)[0])
    keys.append(test.file)
    parts = test.file.split("/")
    keys.extend("/".join(parts[:i]) + "/" for i in range(len(parts) - 1, 0, -1))
    for key in keys:
        if key in NOT_PORTED:
            return NOT_PORTED[key]
    return None


_GOLDEN_ID = re.compile(r"^\d+: (.*) \[(\w+)\]\d*$")


def escaped(text: str) -> str:
    """`text` as pytest writes it in test ids."""
    return text.encode("unicode_escape").decode("ascii")


def match(tests: list[TracTest], tracjo: Tracjo) -> list[str]:
    errors = []
    by_id = {t.id: t for t in tests}
    for key, target in RENAMED.items():
        if key not in by_id:
            errors.append(f"RENAMED names an unknown Trac test: {key}")
            continue
        targets = [target] if isinstance(target, str) else target
        for ref in targets:
            if ref.split("[")[0] not in tracjo.functions:
                errors.append(f"RENAMED names an unknown Tracjo test: {ref}")
        by_id[key].status = "renamed"
        by_id[key].target = ", ".join(targets)
    for key in NOT_PORTED:
        trac_path = key.split("::")[0]
        if (
            "::" in key
            and key not in by_id
            and not any(t.id.startswith(key + "::") for t in tests)
        ):
            errors.append(f"NOT_PORTED names an unknown Trac test: {key}")
        elif "::" not in key and not any(t.file.startswith(trac_path) for t in tests):
            errors.append(f"NOT_PORTED names an unknown Trac path: {key}")

    pending = [t for t in tests if not t.status]
    for t in pending:
        reason = not_ported(t)
        if reason:
            t.status, t.reason = "not-ported", reason
    pending = [t for t in pending if not t.status]

    # golden cases: by title and flavour
    golden_items: dict[str, list[tuple[TracjoFunction, str, str, str]]] = {}
    for t in pending:
        if t.kind != "golden":
            continue
        paths = tuple(mapped_paths(t.file))
        if paths not in golden_items:
            items = []
            for fn in tracjo.in_paths(list(paths)):
                for param in fn.items:
                    m = _GOLDEN_ID.match(param)
                    if m:
                        items.append([fn, param, m.group(1), m.group(2)])
            golden_items[paths] = items
        title = escaped(t.name)
        for item in golden_items[paths]:
            if item[2] == title and item[3] == t.flavour and item[1] is not None:
                t.status, t.target = "matched", f"{item[0].ref}[{item[1]}]"
                item[1] = None  # each item matches one case
                break

    # doctests: the same docstring examples in a Tracjo module whose
    # doctests a test runs, the module porting Trac's first
    doctested = tracjo.doctested_modules()
    for t in pending:
        if t.kind != "doctest" or t.status:
            continue
        trac_module = dotted_name(t.file)
        qualname = t.id[len(f"doctest::{trac_module}.") :]
        preferred = DOCTEST_MODULES.get(trac_module)
        for module in sorted(doctested, key=lambda m: m != preferred):
            if qualname in doctested[module][1]:
                t.status, t.target = "matched", doctested[module][0]
                break

    # methods, functional scenarios and the rest of the doctests: by name,
    # exact matches first
    named = [t for t in pending if not t.status]
    candidates = {id(t): tracjo.in_paths(mapped_paths(t.file)) for t in named}

    def claim(t: TracTest, fn: TracjoFunction, status="matched") -> None:
        fn.claims += 1
        t.status, t.target = status, fn.ref

    def free(fn: TracjoFunction) -> bool:
        return fn.claims < max(1, len(fn.items))

    for t in named:
        w = words(t.name)
        cw = class_words(t.cls)
        # a Tracjo test class or module named like Trac's class first
        for fn in sorted(candidates[id(t)], key=lambda f: -len(cw & f.context)):
            if words(fn.name) == w and free(fn):
                claim(t, fn)
                break
    for t in named:
        if t.status:
            continue
        w = words(t.name)
        cw = class_words(t.cls)
        best = None
        for fn in candidates[id(t)]:
            fw = words(fn.name)
            if len(fw) <= len(w) or not free(fn):
                continue
            for i in range(len(fw) - len(w) + 1):
                if fw[i : i + len(w)] == w:
                    extra = set(fw[:i] + fw[i + len(w) :])
                    if (len(w) >= 3 or extra <= cw) and (
                        best is None or len(fw) < len(words(best.name))
                    ):
                        best = fn
                    break
        if best:
            claim(t, best)
    for t in named:
        if t.status:
            continue
        for fn in tracjo.by_words.get(words(t.name), []):
            if free(fn) and len(words(t.name)) >= 3:
                claim(t, fn, "elsewhere")
                break
    for t in tests:
        if not t.status:
            t.status = "missing"
    return errors


# ---------------------------------------------------------------------------
# Report


def report(tests: list[TracTest], trac: Trac, tracjo: Tracjo, args) -> None:
    per_module: dict[str, Counter] = defaultdict(Counter)
    for t in tests:
        per_module[t.file][t.status] += 1
    statuses = ("matched", "renamed", "elsewhere", "not-ported", "missing")
    width = max(len(m) for m in per_module)
    header = f"{'Trac test module':<{width}}  total " + " ".join(
        f"{s:>10}" for s in statuses
    )
    print(header)
    print("-" * len(header))
    totals = Counter()
    for module in sorted(per_module):
        c = per_module[module]
        totals.update(c)
        print(
            f"{module:<{width}}  {sum(c.values()):5} "
            + " ".join(f"{c[s]:>10}" for s in statuses)
        )
    print("-" * len(header))
    print(
        f"{'total':<{width}}  {sum(totals.values()):5} "
        + " ".join(f"{totals[s]:>10}" for s in statuses)
    )
    print()
    kinds = Counter(t.kind for t in tests)
    print(
        "Trac tests: "
        + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))
        + f"; {sum(trac.data_counts.values())} sections of golden data files,"
        " counted with the test methods reading them"
    )
    for section in trac.orphan_sections:
        print(f"  (no Trac test reads the golden data {section})")
    ported = totals["matched"] + totals["renamed"] + totals["elsewhere"]
    print(
        f"ported: {ported} ({totals['matched']} by name, {totals['renamed']}"
        f" renamed, {totals['elsewhere']} elsewhere); deliberately not ported:"
        f" {totals['not-ported']}; missing: {totals['missing']}"
    )
    if tracjo.skipped:
        paths = sorted({ref.split("::")[0] for ref in tracjo.skipped})
        print(
            f"({len(tracjo.skipped)} Tracjo tests read from the source of modules"
            f" pytest skips here: {', '.join(paths)})"
        )
    reasons = Counter(t.reason[0] for t in tests if t.reason)
    if reasons:
        print("not ported, by category:")
        for category, n in reasons.most_common():
            print(f"  {n:5}  {category}")
    if args.not_ported:
        print()
        for t in tests:
            if t.status == "not-ported":
                print(f"NOT PORTED {t.id}: {t.reason[1]}")
    if args.matches or args.all:
        print()
        for t in tests:
            if t.status in ("matched", "renamed", "elsewhere"):
                print(f"{t.status.upper():9} {t.id} -> {t.target}")
    if args.unmatched or args.all:
        print()
        for t in tests:
            if t.status == "missing":
                print(f"MISSING {t.id}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--trac", type=Path, default=ROOT.parent / "Trac-1.6")
    parser.add_argument("--collected", type=Path)
    parser.add_argument("--unmatched", action="store_true")
    parser.add_argument("--not-ported", action="store_true")
    parser.add_argument("--matches", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--module", default="")
    parser.add_argument(
        "--extra",
        type=Path,
        action="append",
        default=[],
        help="a Python file adding entries to RENAMED and NOT_PORTED",
    )
    parser.add_argument(
        "--no-tables",
        action="store_true",
        help="ignore RENAMED and NOT_PORTED: match by name only",
    )
    args = parser.parse_args(argv)

    if args.no_tables:
        RENAMED.clear()
        NOT_PORTED.clear()
    for extra in args.extra:
        namespace = dict(globals(), RENAMED={}, NOT_PORTED={})
        exec(extra.read_text(encoding="utf-8"), namespace)
        RENAMED.update(namespace["RENAMED"])
        NOT_PORTED.update(namespace["NOT_PORTED"])

    if args.collected:
        collected = args.collected.read_text(encoding="utf-8")
    else:
        collected = subprocess.run(
            ["uv", "run", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    trac = Trac(args.trac)
    tests = trac.inventory()
    tracjo = Tracjo(collected)
    errors = match(tests, tracjo)
    if args.module:
        tests = [t for t in tests if t.file.startswith(args.module)]
    report(tests, trac, tracjo, args)
    for error in errors:
        print("ERROR:", error, file=sys.stderr)
    return 1 if errors or any(t.status == "missing" for t in tests) else 0


if __name__ == "__main__":
    sys.exit(main())
