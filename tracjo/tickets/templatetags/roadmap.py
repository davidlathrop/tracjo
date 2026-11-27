"""Template filters of the roadmap and milestone pages and of the progress
bars: ``{% load roadmap %}``.

They do what Trac's templates write as Python expressions, which Django's
template language cannot express: indexing a list with the loop counter,
formatting a number into a style.
"""

from django import template

register = template.Library()


@register.filter
def zip_with(items, others):
    """Pair the items of two lists, as Trac's templates do with
    ``others[loop.index0]``: ``{% for milestone, mstats in
    milestones|zip_with:milestone_stats %}``."""
    others = list(others or ())
    return [
        (item, others[index] if index < len(others) else None)
        for index, item in enumerate(items or ())
    ]


@register.filter
def with_hrefs(intervals, interval_hrefs):
    """Pair the intervals of a progress bar with their links, `None` when
    there are none (``interval_hrefs[loop.index0] if interval_hrefs``)."""
    return zip_with(intervals, interval_hrefs)


@register.filter
def capitalize(text):
    """Python's ``str.capitalize``, which Trac's templates use: the first
    character in upper case, the others in lower case (Django's
    ``capfirst`` leaves the others alone)."""
    return str(text).capitalize()


@register.filter
def interval_style(interval):
    """The style of an interval of a progress bar: its width, or hidden
    when it is empty."""
    if interval["percent"] > 0:
        return f"width: {int(interval['percent'])}%"
    return "display: none"


@register.filter
def group_style(percent_of_max_total):
    """The style of the progress bar of a group, which is 80% wide for the
    largest group."""
    return f"width: {int(percent_of_max_total * 0.8)}%"
