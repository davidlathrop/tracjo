"""Administration API (ported from ``trac.admin.api``).

Panels of the web administration are contributed by `IAdminPanelProvider`
components. The commands of ``trac-admin`` are Django management commands
in Tracjo (see `tracjo.core.management.base`), so Trac's
``IAdminCommandProvider`` has no equivalent here; what remains are the
helpers that commands share.
"""

import os
import os.path
from abc import abstractmethod

from django.utils import translation

from tracjo.core.components import Interface
from tracjo.core.management.base import AdminCommandError

__all__ = [
    "AdminCommandError",
    "IAdminPanelProvider",
    "PathList",
    "PrefixList",
    "console_date_format",
    "console_date_format_hint",
    "console_datetime_format",
    "get_console_locale",
    "get_dir_list",
    "path_startswith",
]

console_date_format = "%Y-%m-%d"
console_datetime_format = "%Y-%m-%d %H:%M:%S"
console_date_format_hint = "YYYY-MM-DD"


class IAdminPanelProvider(Interface):
    """Extension point interface for adding panels to the web-based
    administration interface.
    """

    @abstractmethod
    def get_admin_panels(self, request):
        """Return a list of available admin panels.

        The items returned by this function must be tuples of the form
        `(category, category_label, page, page_label)`.
        """

    @abstractmethod
    def render_admin_panel(self, request, category, page, path_info):
        """Process a request for an admin panel.

        This function should return a tuple of the form `(template, data)`,
        where `template` is the name of the template to use and `data` is
        the data to use when rendering the template, or an `HttpResponse`
        (typically a redirect after the changes were saved).
        """


class PrefixList(list):
    """A list of prefixes for command argument auto-completion."""

    def complete(self, text):
        return list({a for a in self if a.startswith(text)})


def path_startswith(path, prefix):
    return os.path.normcase(path).startswith(os.path.normcase(prefix))


class PathList(list):
    """A list of paths for command argument auto-completion."""

    def complete(self, text):
        """Return the items in the list matching text."""
        matches = list({a for a in self if path_startswith(a, text)})
        if len(matches) == 1 and not os.path.isdir(matches[0]):
            matches[0] += " "
        return matches


def get_dir_list(path, dirs_only=False):
    """Return a list of paths to filesystem entries in the same directory
    as the given path."""
    dname = os.path.dirname(path)
    d = os.path.join(os.getcwd(), dname)
    result = PathList()
    try:
        dlist = os.listdir(d)
    except OSError:
        return result
    for entry in dlist:
        path = os.path.normpath(os.path.join(dname, entry))
        try:
            if os.path.isdir(path):
                result.append(os.path.join(path, ""))
            elif not dirs_only:
                result.append(path)
        except OSError:
            pass
    return result


def get_console_locale(
    lang=None,
    categories=("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"),
    use_config=True,
):
    """Return negotiated locale for console by locale environments and
    [trac] default_language.

    The result is a Django language code, as ``request.locale`` is, or
    `None` if none of the candidates is a language the site is available
    in. Pass a false `use_config` to leave the configuration, and hence
    the database, out of it.
    """

    def normalize(value):
        if not value:
            return None
        # "fr_FR.UTF-8@euro" names the language "fr_FR"
        value = value.partition(".")[0].partition("@")[0]
        if not value or value in ("C", "POSIX"):
            return None
        return translation.to_language(value.replace("-", "_"))

    locales = [lang]
    for category in categories:
        value = os.environ.get(category)
        if not value:
            continue
        if category == "LANGUAGE" and ":" in value:
            value = value.split(":")[0]
        locales.append(value)
    if use_config:
        from tracjo.core.config import config

        locales.append(config.get("trac", "default_language"))
    for locale in filter(None, map(normalize, locales)):
        try:
            return translation.get_supported_language_variant(locale)
        except LookupError:
            continue
    return None
