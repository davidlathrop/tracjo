"""Preference panels (ported from ``trac.prefs.api``)."""

from abc import abstractmethod

from django.conf import settings
from django.utils import translation

from tracjo.core.components import Interface

__all__ = [
    "IPreferencePanelProvider",
    "get_available_locales",
    "get_locale_id",
    "get_locale_name",
]


class IPreferencePanelProvider(Interface):
    """Provides panels for managing user preferences."""

    @abstractmethod
    def get_preference_panels(self, request):
        """Return a list of available preference panels.

        The items returned by this function must be tuple of the form
        `(panel, label)`, or `(panel, label, parent_panel)` for child panels.
        """

    @abstractmethod
    def render_preference_panel(self, request, panel):
        """Process a request for a preference panel.

        This function should return a tuple of the form `(template,
        data)`, where `template` is the name of the template to use
        and `data` is the data used when rendering the template, or an
        `HttpResponse` (typically a redirect after the preferences were
        saved).
        """


# -- languages
#
# The ``language`` preference and the ``[trac] default_language`` option
# hold locale identifiers written as in Trac (``fr``, ``pt_BR``), where
# Django's language codes are written ``fr``, ``pt-br``.


def get_available_locales():
    """Return the identifiers of the languages the site can be shown in:
    those of Django's ``LANGUAGES`` setting, or none at all if
    translations are switched off (``USE_I18N``)."""
    if not settings.USE_I18N:
        return []
    return [translation.to_locale(code) for code, _name in settings.LANGUAGES]


def get_locale_id(value):
    """Return the identifier of the available language that a stored
    language name selects (``fr`` for ``fr-FR``), or an empty string."""
    if not value or not settings.USE_I18N:
        return ""
    code = translation.to_language(value.replace("-", "_"))
    try:
        code = translation.get_supported_language_variant(code)
    except LookupError:
        return ""
    return translation.to_locale(code)


def get_locale_name(locale_id):
    """Return the name of a language in that language, or `None` if the
    language is not available."""
    if not locale_id:
        return None
    code = translation.to_language(locale_id)
    for language_code, name in settings.LANGUAGES if settings.USE_I18N else ():
        if language_code == code:
            try:
                return translation.get_language_info(code)["name_local"]
            except KeyError:
                return str(name)
    return None
