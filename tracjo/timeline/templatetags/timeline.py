"""Template tags of the timeline templates: ``{% load timeline %}``.

They do what Trac's templates do with Jinja2 expressions: calling the
``render`` function of an event, grouping the events by day and telling
which ones the ``from`` date of the request points at::

    {% for day in events|group_by_day %}
      {% for group in day.groups %}
        {% for event in group.events %}
          {% render_event event 'title' context as title %}
          {% event_highlight event precisedate precision as highlight %}

and, for the feeds, ``{% rss_title event context %}``,
``{{ locale|language_tag }}`` and ``{{ author|author_email }}``.
"""

from datetime import timedelta

from django import template
from django.utils import translation

from tracjo.utils.html import plaintext
from tracjo.web.chrome import Chrome

register = template.Library()


def _render(event, field, context):
    """Call the ``render`` function of an event. `None` is rendered as
    nothing, as Trac's templates do."""
    rendered = event["render"](field, context)
    return "" if rendered is None else rendered


@register.simple_tag
def render_event(event, field, context):
    """Render a field of a timeline event, ``'url'``, ``'title'`` or
    ``'description'``, in a rendering context (``event.render(field,
    context)`` in Trac's templates)."""
    return _render(event, field, context)


@register.simple_tag
def rss_title(event, context):
    """Return the title of the feed item for a timeline event: its
    ``'summary'``, or else its ``'title'``, as plain text unless the
    provider rendered it to a string."""
    title = _render(event, "summary", context) or _render(event, "title", context)
    if not isinstance(title, str):
        title = plaintext(title, keeplinebreaks=False)
    return title


@register.simple_tag
def event_highlight(event, precisedate, precision):
    """Tell whether an event happened at the date the request asked for
    (``from``), within its ``precision``."""
    if not precision or not precisedate:
        return False
    return timedelta(0) <= event["datetime"] - precisedate < precision


@register.filter
def group_by_day(events):
    """Group timeline events by day, the most recent day first, and those
    of a day by whether they are new since the last visit, new ones first.

    Returns a list of dicts with a ``date`` and its ``groups``, which are
    dicts with ``unread`` and the ``events``. The order of the events is
    kept.
    """
    days = {}
    for event in events or ():
        days.setdefault(event["date"], {}).setdefault(bool(event["unread"]), []).append(
            event
        )
    return [
        {
            "date": date,
            "groups": [
                {"unread": unread, "events": groups[unread]}
                for unread in sorted(groups, reverse=True)
            ],
        }
        for date, groups in sorted(days.items(), key=lambda item: item[0], reverse=True)
    ]


@register.filter
def language_tag(locale):
    """Write a language code as feeds expect it: ``en-US`` for Django's
    ``en-us``."""
    if not locale:
        return "en-US"
    return translation.to_locale(str(locale)).replace("_", "-")


@register.filter
def author_email(author):
    """Return the e-mail address of an author who is a known user, if the
    site shows addresses (``[trac] show_email_addresses``), and the
    author unchanged otherwise."""
    if not author:
        return author
    chrome = Chrome()
    return chrome.author_email(author, chrome.get_email_map())
