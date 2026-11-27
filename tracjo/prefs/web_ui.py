"""The preferences pages (ported from ``trac.prefs.web_ui``).

``/prefs`` shows a set of panels contributed by `IPreferencePanelProvider`
components. What the panels store are the attributes of the visitor,
``request.prefs`` (see `tracjo.accounts.prefs`), which Trac calls the
session.
"""

import math
import re

from django.contrib.auth import SESSION_KEY as AUTH_SESSION_KEY
from django.http import HttpResponse, HttpResponseBase
from django.shortcuts import redirect
from django.template import loader
from django.template.response import TemplateResponse
from django.utils import timezone, translation

from tracjo.accounts.prefs import SESSION_KEY
from tracjo.core.components import Component, ExtensionPoint
from tracjo.core.exceptions import TracValueError
from tracjo.utils import as_float
from tracjo.utils.datefmt import (
    all_timezones,
    datetime_now,
    format_time,
    get_timezone,
    to_datetime,
    utc,
)
from tracjo.utils.html import tag
from tracjo.utils.translation import _
from tracjo.web.api import (
    HTTPNotFound,
    INavigationContributor,
    IRequestHandler,
    handled_by,
    is_valid_default_handler,
    is_xhr,
)
from tracjo.web.chrome import add_notice, add_stylesheet, add_warning
from tracjo.web.main import RequestDispatcher

from .api import (
    IPreferencePanelProvider,
    get_available_locales,
    get_locale_id,
    get_locale_name,
)

__all__ = [
    "AdvancedPreferencePanel",
    "GeneralPreferencePanel",
    "LocalizationPreferencePanel",
    "PreferencesModule",
    "UserInterfacePreferencePanel",
    "prefs",
]


class PreferencesModule(Component, INavigationContributor, IRequestHandler):
    """Displays the preference panels and dispatch control to the
    individual panels"""

    panel_providers = ExtensionPoint(IPreferencePanelProvider)

    # INavigationContributor methods

    def get_active_navigation_item(self, request):
        return "prefs"

    def get_navigation_items(self, request):
        panels = self._get_panels(request)[0]
        if panels:
            yield (
                "metanav",
                "prefs",
                tag.a(_("Preferences"), href=request.href.prefs()),
            )

    # IRequestHandler methods

    def process_request(self, request, panel_id=None):
        if (
            is_xhr(request)
            and request.method == "POST"
            and "save_prefs" in request.args
        ):
            return self._do_save_xhr(request)

        panels, providers = self._get_panels(request)
        if not panels:
            raise HTTPNotFound(_("No preference panels available"))

        panels = []
        child_panels = {}
        providers = {}
        for provider in self.panel_providers:
            for panel in provider.get_preference_panels(request) or []:
                if len(panel) == 3:
                    name, label, parent = panel
                    child_panels.setdefault(parent, []).append((name, label))
                else:
                    name = panel[0]
                    panels.append(panel)
                providers[name] = provider
        panels = sorted(panels, key=lambda p: (p[0] or "", *p[1:]))

        if panel_id is None:
            panel_id = (
                panels[1][0]
                if len(panels) > 1 and panels[0][0] == "advanced"
                else panels[0][0]
            )
        chosen_provider = providers.get(panel_id)
        if not chosen_provider:
            raise HTTPNotFound(
                _("Unknown preference panel '%(panel)s'", panel=panel_id)
            )

        session_data = {"session": request.prefs}

        # Render child preference panels.
        children = []
        for name, label in child_panels.get(panel_id, ()):
            resp = providers[name].render_preference_panel(request, name)
            if isinstance(resp, HttpResponseBase):
                return resp
            ctemplate, cdata = resp[:2]
            cdata.update(session_data)
            rendered = loader.render_to_string(ctemplate, cdata, request)
            children.append((name, label, rendered))

        resp = chosen_provider.render_preference_panel(request, panel_id)
        if isinstance(resp, HttpResponseBase):
            return resp
        template, data = resp[:2]

        data.update(session_data)
        data.update(
            {
                "active_panel": panel_id,
                "panels": panels,
                "children": children,
            }
        )
        # After the panels, as in Trac: their style sheets come first.
        add_stylesheet(request, "common/css/prefs.css")
        return TemplateResponse(request, template, data)

    # Internal methods

    def _get_panels(self, request):
        """Return a list of available preference panels."""
        panels = []
        providers = {}
        for provider in self.panel_providers:
            p = list(provider.get_preference_panels(request) or [])
            for panel in p:
                providers[panel[0]] = provider
            panels += p

        return panels, providers

    def _do_save_xhr(self, request):
        for key in request.args:
            if key not in ("save_prefs", "panel_id", "csrfmiddlewaretoken"):
                request.prefs[key] = request.args[key]
        request.prefs.save()
        return HttpResponse(status=204)


@handled_by(PreferencesModule)
def prefs(request, panel_id=None):
    """``/prefs`` and ``/prefs/<panel>``."""
    return PreferencesModule().process_request(request, panel_id)


class AdvancedPreferencePanel(Component, IPreferencePanelProvider):
    """Shows anonymous visitors the key of their session and lets them
    load the settings they made in another one.

    The anonymous session is Django's, which generates its key: unlike in
    Trac, the key cannot be changed, and restoring a session copies its
    settings rather than switching to it.
    """

    _valid_sid_re = re.compile(r"[_A-Za-z0-9]+\Z")

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        if not request.user.is_authenticated:
            yield "advanced", _("Advanced")

    def render_preference_panel(self, request, panel):
        if request.method == "POST" and "restore" in request.args:
            self._do_load(request)
        session = request.session
        if session.session_key is None:
            # The key identifies stored data: there must be something to
            # identify.
            session.create()
        return "prefs_advanced.html", {
            "session_id": session.session_key,
            "prefpanel_has_own_submit": True,
        }

    def _do_load(self, request):
        if request.user.is_authenticated:
            return
        oldsid = request.args.get("loadsid")
        if not oldsid:
            return
        if not self._valid_sid_re.match(oldsid):
            raise TracValueError(_("Session ID must be alphanumeric."))
        attributes = self._get_session_attributes(request, oldsid)
        if attributes is None:
            add_warning(request, _("Session '%(sid)s' not found", sid=oldsid))
            return
        request.prefs.clear()
        request.prefs.update(attributes)
        add_notice(request, _("The session has been loaded."))

    @staticmethod
    def _get_session_attributes(request, sid):
        """Return the visitor attributes kept in the anonymous session
        with the key `sid`, or `None` if there is no such session."""
        store = type(request.session)(session_key=sid)
        if AUTH_SESSION_KEY in store or SESSION_KEY not in store:
            return None
        return {str(k): str(v) for k, v in store[SESSION_KEY].items()}


class GeneralPreferencePanel(Component, IPreferencePanelProvider):
    _form_fields = ("name", "email")

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        yield None, _("General")

    def render_preference_panel(self, request, panel):
        if request.method == "POST":
            return _do_save(request, panel, self._form_fields)
        return "prefs_general.html", {}


class LocalizationPreferencePanel(Component, IPreferencePanelProvider):
    _form_fields = ("tz", "lc_time", "dateinfo", "language")

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        yield "localization", _("Localization")

    def render_preference_panel(self, request, panel):
        if request.method == "POST":
            language = request.prefs.get("language")
            _save_fields(request, self._form_fields)
            if request.prefs.get("language") != language:
                # reactivate translations with new language setting
                # when changed
                self._activate_locale(request)
            return _saved(request, panel)

        default_timezone_id = self.config.get("trac", "default_timezone")
        default_timezone = (
            get_timezone(default_timezone_id) or timezone.get_default_timezone()
        )
        default_time_format = (
            self.config.get("trac", "default_dateinfo_format") or "relative"
        )
        default_date_format = self.config.get("trac", "default_date_format") or "locale"

        session_tzname = request.prefs.get("tz")
        selected_tz = (session_tzname and get_timezone(session_tzname)) or utc
        if session_tzname and session_tzname.startswith("Etc/"):
            # shown as the zone it stands for: "GMT +2:00" for "Etc/GMT-2"
            selected_tzname = str(selected_tz)
        else:
            selected_tzname = session_tzname
        now = datetime_now(utc)

        locale_ids = get_available_locales()
        # use locale identifiers from get_available_locales() instead
        # of str(locale) to prevent storing expanded locale identifier
        # to session, e.g. zh_Hans_CN and zh_Hant_TW, since Babel 1.0.
        # see #11258.
        languages = sorted((id_, get_locale_name(id_)) for id_ in locale_ids)
        default_language_id = self.config.get("trac", "default_language")
        default_language = get_locale_name(get_locale_id(default_language_id)) or _(
            "Browser's language"
        )

        data = {
            "timezones": all_timezones,
            "default_timezone": default_timezone,
            "default_time_format": default_time_format,
            "default_date_format": default_date_format,
            "session_tzname": session_tzname,
            "selected_tz": selected_tz,
            "selected_tzname": selected_tzname,
            "now": now,
            "now_utc": format_time(now, "iso8601", tzinfo=utc),
            "now_formatted": format_time(now, "iso8601", tzinfo=request.tz),
            "now_tzname": to_datetime(now, selected_tz).tzname(),
            "languages": languages,
            "default_language": default_language,
            "session_language": get_locale_id(request.prefs.get("language")),
        }
        return "prefs_localization.html", data

    @staticmethod
    def _activate_locale(request):
        dispatcher = RequestDispatcher()
        translation.activate(dispatcher.get_locale(request))
        request.LANGUAGE_CODE = request.locale = translation.get_language()
        request.lc_time = dispatcher.get_lc_time(request, request.locale)


class UserInterfacePreferencePanel(Component, IPreferencePanelProvider):
    _form_fields = (
        "accesskeys",
        "default_handler",
        "ui.auto_preview_timeout",
        "ui.hide_help",
        "ui.use_symbols",
        "wiki_fullwidth",
    )

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        yield "userinterface", _("User Interface")

    def render_preference_panel(self, request, panel):
        if request.method == "POST":
            return _do_save(request, panel, self._form_fields)

        data = {
            "project_default_handler": self._project_default_handler,
            "valid_default_handlers": self._valid_default_handlers,
            "default_auto_preview_timeout": self._auto_preview_timeout,
        }
        return "prefs_userinterface.html", data

    # Internal methods

    @property
    def _auto_preview_timeout(self):
        return self.config.getfloat("trac", "auto_preview_timeout") or 0

    @property
    def _project_default_handler(self):
        return self.config.get("trac", "default_handler") or "WikiModule"

    @property
    def _valid_default_handlers(self):
        return sorted(
            name
            for name, handler in RequestDispatcher().request_handlers.items()
            if is_valid_default_handler(handler)
        )


def _save_fields(request, form_fields):
    """Store the given fields of the submitted form in the preferences of
    the visitor."""
    for field in form_fields:
        val = request.args.get(field, "").strip()
        if val:
            if field == "ui.auto_preview_timeout":
                fval = as_float(val, default=None)
                if fval is None or math.isinf(fval) or math.isnan(fval) or fval < 0:
                    add_warning(
                        request,
                        _(
                            'Discarded invalid value "%(val)s" '
                            "for auto preview timeout.",
                            val=val,
                        ),
                    )
                    continue
            if field == "tz" and "tz" in request.prefs and val not in all_timezones:
                del request.prefs[field]
            else:
                request.prefs[field] = val
        elif (
            field in request.args or field + "_cb" in request.args
        ) and field in request.prefs:
            del request.prefs[field]


def _saved(request, panel):
    """Tell the visitor that the preferences were saved and return the
    redirect to the panel."""
    add_notice(request, _("Your preferences have been saved."))
    return redirect(request.href.prefs(panel))


def _do_save(request, panel, form_fields):
    """Store the given fields of the submitted form and return the
    response that a panel returns in turn: a redirect to itself.

    The preferences are written once the response is produced (see
    `tracjo.accounts.middleware.AccountMiddleware`).
    """
    _save_fields(request, form_fields)
    return _saved(request, panel)
