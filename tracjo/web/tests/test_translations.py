"""Trac's translations in Tracjo: the catalogs converted from Trac's by
``scripts/import_trac_catalogs.py`` (``tracjo/locale``), the languages
offered and the pages rendered in a language.

Django's translation machinery replaces Trac's ``TranslationsProxy``
(``trac/util/tests/translation.py``): activating a language is tested
through the pages (`test_page_in_the_language_of_the_browser`, and
`test_language_without_catalog_falls_back_to_english` for a language
without catalog). Trac's translation domains (``add_domain``, the Babel
catalogs of plugins) have no counterpart: Django finds the catalogs of
every installed app in its ``locale`` directory, so
``test_activate_with_non_existent_catalogs`` is not ported.
"""

import gettext
import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.utils import translation

import tracjo
from tracjo.accounts.models import User
from tracjo.core.config import Option
from tracjo.perm.api import PermissionSystem
from tracjo.utils.datefmt import datetime_now, pretty_timedelta
from tracjo.wiki.models import WikiPage

pytestmark = pytest.mark.django_db

LOCALE_DIR = Path(tracjo.__file__).resolve().parent / "locale"
SCRIPT = LOCALE_DIR.parent.parent / "scripts" / "import_trac_catalogs.py"


def text(response):
    assert response.status_code == 200, response.status_code
    return response.content.decode()


@pytest.fixture
def visitor():
    """Let anonymous visitors see the wiki, the timeline and the search."""
    for action in ("WIKI_VIEW", "WIKI_CREATE", "TIMELINE_VIEW", "SEARCH_VIEW"):
        PermissionSystem().grant_permission("anonymous", action)


@pytest.fixture
def joe(visitor):
    return User.objects.create(username="joe")


# -- catalogs and settings


def test_languages_are_those_of_the_catalogs():
    codes = dict(settings.LANGUAGES)
    assert codes["en"] == "English"
    assert codes["fr"] == "French"
    assert codes["pt-br"] == "Brazilian Portuguese"
    assert codes["zh-hans"] == "Simplified Chinese"  # Trac's zh_CN
    assert codes["zh-hant"] == "Traditional Chinese"  # Trac's zh_TW
    assert "en-us" not in codes  # Trac's en_US has no translations
    assert "af" not in codes  # Django has a catalog, Trac has none
    for code in codes:
        if code != "en":
            locale = translation.to_locale(code)
            assert (LOCALE_DIR / locale / "LC_MESSAGES" / "django.mo").is_file()
    assert LOCALE_DIR in [Path(path) for path in settings.LOCALE_PATHS]


@pytest.mark.skipif(not SCRIPT.is_file(), reason="not run from a source tree")
def test_compiled_catalogs_match_their_sources():
    """Each ``django.mo`` holds the translations of its ``django.po``: the
    catalogs have been compiled after the last conversion or edit."""
    spec = importlib.util.spec_from_file_location("import_trac_catalogs", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    po_files = sorted(LOCALE_DIR.glob("*/LC_MESSAGES/django.po"))
    assert len(po_files) >= 38
    for po_path in po_files:
        header, *entries = script.read_po(po_path)
        expected = {}
        for entry in entries:
            if entry.translated:
                if isinstance(entry.msgstr, list):
                    for index, msgstr in enumerate(entry.msgstr):
                        expected[(entry.msgid, index)] = msgstr
                else:
                    expected[entry.msgid] = entry.msgstr
        with po_path.with_suffix(".mo").open("rb") as mo:
            compiled = gettext.GNUTranslations(mo)
        catalog = {key: value for key, value in compiled._catalog.items() if key}
        assert catalog == expected, po_path
        assert "plural-forms" in compiled.info(), po_path
        assert "Plural-Forms:" in header.msgstr


def test_option_documentation_is_translated():
    option = Option.registry[("trac", "default_language")]
    with translation.override("fr"):
        assert option.doc.startswith("La langue par défaut si l'utilisateur")
    with translation.override("en"):
        assert option.doc == (
            "The preferred language to use if no user preference has been set."
        )


def test_plural_forms():
    now = datetime_now()
    with translation.override("en"):
        assert pretty_timedelta(now, now) == "0 seconds"
        assert pretty_timedelta(now, now + timedelta(hours=2)) == "2 hours"
    with translation.override("fr"):  # nplurals=2; plural=(n > 1)
        assert pretty_timedelta(now, now) == "0 seconde"
        assert pretty_timedelta(now, now + timedelta(seconds=1)) == "1 seconde"
        assert pretty_timedelta(now, now + timedelta(hours=2)) == "2 heures"
    with translation.override("ru"):  # three forms
        assert pretty_timedelta(now, now + timedelta(hours=2)) == "2 часа"
        assert pretty_timedelta(now, now + timedelta(hours=5)) == "5 часов"
        assert pretty_timedelta(now, now + timedelta(hours=21)) == "21 час"


# -- pages


def test_page_in_the_language_of_the_browser(client, visitor):
    html = text(client.get("/wiki", headers={"accept-language": "fr,en;q=0.5"}))
    assert '<html lang="fr">' in html
    # the navigation, from Python
    assert '<a href="/wiki">Wiki</a>' in html
    assert '<a href="/timeline">Activité</a>' in html
    assert '<a href="/search">Recherche</a>' in html
    assert '<a href="/prefs">Préférences</a>' in html
    assert '<a href="/about">À propos de Trac</a>' in html
    # the layout
    assert '<label for="proj-search">Recherche\xa0:</label>' in html
    # the page
    assert (
        "La page <strong>WikiStart</strong> n'existe pas. "
        "Vous pouvez la créer ici." in html
    )
    # the JavaScript catalog
    assert '<script src="/chrome/common/js/messages/fr.js"></script>' in html


def test_error_message_from_python(client):
    PermissionSystem().grant_permission("anonymous", "WIKI_VIEW")
    response = client.get("/wiki/NoSuchPage", headers={"accept-language": "fr"})
    html = response.content.decode()
    assert response.status_code == 404
    assert "<h1>Erreur Trac</h1>" in html
    assert "La page NoSuchPage est introuvable" in html


def test_page_in_the_language_of_the_preferences(client, joe):
    joe.preferences.create(name="language", value="fr")
    client.force_login(joe)
    html = text(client.get("/wiki", headers={"accept-language": "de"}))
    assert '<html lang="fr">' in html
    assert '<a href="/timeline">Activité</a>' in html
    assert "/chrome/common/js/messages/fr.js" in html


def test_chinese_locale_names_of_trac(client, joe):
    """Trac's zh_CN is Django's zh-hans, whose JavaScript catalog keeps
    Trac's name."""
    joe.preferences.create(name="language", value="zh_CN")
    client.force_login(joe)
    html = text(client.get("/wiki"))
    assert '<html lang="zh-hans">' in html
    assert '<a href="/timeline">时间线</a>' in html
    assert '<script src="/chrome/common/js/messages/zh_CN.js"></script>' in html
    html = text(client.get("/wiki", headers={"accept-language": "zh-TW"}))
    assert '<html lang="zh-hans">' in html  # the preference wins
    client.logout()
    html = text(client.get("/wiki", headers={"accept-language": "zh-TW"}))
    assert '<html lang="zh-hant">' in html
    assert '<a href="/timeline">時間軸</a>' in html
    assert "/chrome/common/js/messages/zh_TW.js" in html


def test_notice_after_choosing_a_language(client, joe):
    client.force_login(joe)
    response = client.post("/prefs/localization", {"action": "save", "language": "fr"})
    assert response.status_code == 302
    html = text(client.get(response.url))
    assert '<html lang="fr">' in html
    assert "Vos préférences ont été enregistrées." in html


def test_option_documentation_in_a_page(client, visitor):
    page = WikiPage.fetch("TracIni")
    page.text = "[[TracIni(trac)]]"
    page.save_changes("joe", "")
    html = text(client.get("/wiki/TracIni", headers={"accept-language": "fr"}))
    assert "La langue par défaut si" in html
    assert "The preferred language to use" not in html


def test_about_page_with_config_view(client):
    PermissionSystem().grant_permission("anonymous", "CONFIG_VIEW")
    html = text(client.get("/about", headers={"accept-language": "fr"}))
    assert '<th class="name">Nom</th>' in html
    assert '<th class="value">Valeur</th>' in html


@pytest.mark.parametrize("language", ["af", "xx", "en-US"])
def test_language_without_catalog_falls_back_to_english(client, visitor, language):
    html = text(client.get("/wiki", headers={"accept-language": language}))
    assert '<html lang="en">' in html
    assert '<a href="/timeline">Timeline</a>' in html
    assert '<label for="proj-search">Search:</label>' in html
    assert "/chrome/common/js/messages/" not in html
