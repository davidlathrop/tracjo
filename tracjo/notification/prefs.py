"""The notification preferences and the ``[[SubscriberList]]`` macro
(ported from ``trac.notification.prefs``).

The subscription rules of a visitor belong to their session, as in Trac:
to the user name of a logged-in user, to the key of the Django session of
an anonymous visitor.
"""

from operator import itemgetter

from django.shortcuts import redirect

from tracjo.core.components import Component, ExtensionPoint
from tracjo.prefs.api import IPreferencePanelProvider
from tracjo.utils import as_int
from tracjo.utils.html import tag
from tracjo.utils.translation import _, cleandoc_
from tracjo.web.chrome import Chrome, add_notice
from tracjo.wiki.macros import WikiMacroBase

from .api import (
    INotificationDistributor,
    INotificationFormatter,
    INotificationSubscriber,
    NotificationSystem,
    get_session_attribute,
)

__all__ = [
    "NotificationPreferences",
    "SubscriberListMacro",
    "get_preferred_format",
    "get_session_id",
]


def get_preferred_format(sid, authenticated, transport):
    """Return the format of the notifications sent by `transport` that the
    session prefers, or `None`."""
    return get_session_attribute(sid, authenticated, f"notification.format.{transport}")


def get_session_id(request, create=False):
    """Return the session id and the authenticated flag that identify the
    subscriptions of the visitor making `request`: the user name of a
    logged-in user, the key of the Django session of an anonymous visitor.

    An anonymous visitor may have no session yet: then the sid is `None`,
    unless `create` is true, which creates the session.
    """
    prefs = request.prefs
    if prefs.authenticated:
        return prefs.sid, 1
    session = request.session
    if session.session_key is None and create:
        # The key identifies the subscriptions: they need a session that
        # is kept.
        session.create()
    return session.session_key, 0


class NotificationPreferences(Component, IPreferencePanelProvider):
    subscribers = ExtensionPoint(INotificationSubscriber)
    distributors = ExtensionPoint(INotificationDistributor)
    formatters = ExtensionPoint(INotificationFormatter)

    def __init__(self):
        self.post_handlers = {
            "add-rule": self._add_rule,
            "delete-rule": self._delete_rule,
            "move-rule": self._move_rule,
            "replace": self._replace_rules,
        }

    # IPreferencePanelProvider methods

    def get_preference_panels(self, request):
        yield ("notification", _("Notifications"))

    def render_preference_panel(self, request, panel):
        if request.method == "POST":
            action_arg = request.args.getfirst("action", "").split("_", 1)
            if len(action_arg) == 2:
                action, arg = action_arg
                handler = self.post_handlers.get(action)
                if handler:
                    handler(arg, request)
                    add_notice(request, _("Your preferences have been saved."))
            return redirect(request.href.prefs("notification"))

        rules = {}
        subscribers = []
        formatters = {}
        selected_format = {}
        default_format = {}
        defaults = []

        for i in self.subscribers:
            description = i.description()
            if not description:
                continue
            if not request.prefs.authenticated and i.requires_authentication():
                continue
            subscribers.append(
                {"class": i.__class__.__name__, "description": description}
            )
            if hasattr(i, "default_subscriptions"):
                defaults.extend(i.default_subscriptions())
        desc_map = {s["class"]: s["description"] for s in subscribers}

        ns = NotificationSystem()
        for t in self._iter_transports():
            rules[t] = []
            formatters[t] = self._get_supported_styles(t)
            selected_format[t] = request.prefs.get(f"notification.format.{t}")
            default_format[t] = ns.get_default_format(t)
            for r in self._iter_rules(request, t):
                description = desc_map.get(r["class"])
                if description:
                    values = {"description": description}
                    values.update(
                        (key, r[key]) for key in ("id", "adverb", "class", "priority")
                    )
                    rules[t].append(values)

        default_rules = {}
        for r in sorted(defaults, key=itemgetter(3)):  # sort by priority
            klass, dist, _format, _priority, adverb = r
            default_rules.setdefault(dist, [])
            description = desc_map.get(klass)
            if description:
                default_rules[dist].append(
                    {"adverb": adverb, "description": description}
                )

        data = {
            "rules": rules,
            "subscribers": subscribers,
            "formatters": formatters,
            "selected_format": selected_format,
            "default_format": default_format,
            "default_rules": default_rules,
            "adverbs": ("always", "never"),
            "adverb_labels": {"always": _("Notify"), "never": _("Never notify")},
        }
        Chrome().add_jquery_ui(request)
        return "prefs_notification.html", {"data": data}

    # Internal methods

    def _add_rule(self, arg, request):
        sid, authenticated = get_session_id(request, create=True)
        Subscription = _subscription_model()
        rule = Subscription()
        rule["sid"] = sid
        rule["authenticated"] = authenticated
        rule["distributor"] = arg
        rule["format"] = request.args.get(f"format-{arg}", "")
        rule["adverb"] = request.args[f"new-adverb-{arg}"]
        rule["class"] = request.args[f"new-rule-{arg}"]
        Subscription.add(rule)

    def _delete_rule(self, arg, request):
        sid, authenticated = get_session_id(request)
        if sid is None:
            return
        _subscription_model().remove(arg, sid, authenticated)

    def _move_rule(self, arg, request):
        tokens = [as_int(val, 0) for val in arg.split("-", 1)]
        if len(tokens) == 2:
            rule_id, priority = tokens
            if rule_id > 0 and priority > 0:
                sid, authenticated = get_session_id(request)
                if sid is None:
                    return
                _subscription_model().move(rule_id, priority, sid, authenticated)

    def _replace_rules(self, arg, request):
        from django.db import transaction

        subscriptions = []
        for transport in self._iter_transports():
            format_ = request.args.getfirst("format-" + transport)
            format_ = self._normalize_format(format_, transport)
            request.prefs.set(f"notification.format.{transport}", format_, "")
            adverbs = request.args.getlist("adverb-" + transport)
            classes = request.args.getlist("class-" + transport)
            for idx in range(min(len(adverbs), len(classes))):
                subscriptions.append(
                    {
                        "distributor": transport,
                        "format": format_,
                        "adverb": adverbs[idx],
                        "class": classes[idx],
                    }
                )

        sid, authenticated = get_session_id(request, create=bool(subscriptions))
        if sid is None:
            return
        with transaction.atomic():
            _subscription_model().replace_all(sid, authenticated, subscriptions)

    def _iter_rules(self, request, transport):
        sid, authenticated = get_session_id(request)
        if sid is None:
            return
        yield from _subscription_model().find_by_sid_and_distributor(
            sid, authenticated, transport
        )

    def _iter_transports(self):
        for distributor in self.distributors:
            yield from distributor.transports()

    def _get_supported_styles(self, transport):
        styles = set()
        for formatter in self.formatters:
            for style, _realm in formatter.get_supported_styles(transport):
                styles.add(style)
        return sorted(styles)

    def _normalize_format(self, format_, transport):
        if format_:
            styles = self._get_supported_styles(transport)
            if format_ in styles:
                return format_
        return ""


def _subscription_model():
    from .models import Subscription

    return Subscription


class SubscriberListMacro(WikiMacroBase):
    _domain = "messages"
    _description = cleandoc_(
        """Display a list of all installed notification subscribers, including
    documentation if available.

    Optionally, the name of a specific subscriber can be provided as an
    argument. In that case, only the documentation for that subscriber will
    be rendered.

    Note that this macro will not be able to display the documentation of
    subscribers if the `PythonOptimize` option is enabled for mod_python!
    """
    )

    def expand_macro(self, formatter, name, content, args=None):
        content = content.strip() if content else ""
        name_filter = content.strip("*")
        items = {}
        for subscriber in NotificationSystem().subscribers:
            name = subscriber.__class__.__name__
            if not name_filter or name.startswith(name_filter):
                items[name] = subscriber.description()

        return tag.div(class_="trac-subscriberlist")(
            tag.table(class_="wiki")(
                tag.thead(tag.tr(tag.th(_("Subscriber")), tag.th(_("Description")))),
                tag.tbody(
                    tag.tr(
                        tag.td(tag.code(name)),
                        tag.td(items[name]),
                        class_="odd" if idx % 2 else "even",
                    )
                    for idx, name in enumerate(sorted(items))
                ),
            )
        )
