"""Template tags and filters of the version control pages:
``{% load versioncontrol %}``.

They do what Trac's templates do with Jinja2 expressions: calling the
``display_rev`` function of the page, deriving rendering contexts and
resources, coloring the age column, building the links of the sortable
columns::

    {% display_rev entry.created_rev %}
    {% child_context context 'changeset' change.rev parent=repos.resource as ctx %}
    {% if change|viewable_by:perm %}...{% endif %}
    <td class="age"{% age_style dir change.date %}>
    {% for branch, head in changeset|visible_branches %}...{% endfor %}
"""

from datetime import datetime, timedelta
from itertools import groupby

from django import template

from tracjo.utils import pathjoin, presentation
from tracjo.utils.datefmt import utc
from tracjo.utils.text import shorten_line
from tracjo.utils.translation import _
from tracjo.versioncontrol.web_ui.util import is_xhr as _is_xhr

register = template.Library()


# -- requests


@register.filter
def is_xhr(request):
    """Whether the request was made by a script (``req.is_xhr`` in Trac's
    templates)."""
    return request is not None and _is_xhr(request)


# -- revisions


@register.simple_tag(takes_context=True)
def display_rev(context, rev):
    """Display a revision as the repository of the page does
    (``display_rev(rev)`` in Trac's templates)."""
    func = context.get("display_rev")
    if callable(func):
        return func(rev)
    repos = context.get("repos")
    if repos is not None:
        return repos.display_rev(rev)
    return rev


@register.filter
def display_rev_in(rev, repos):
    """Display a revision as `repos` does: ``{{ change.rev|display_rev_in:repos }}``
    (``repos.display_rev(rev)``)."""
    return repos.display_rev(rev) if repos else rev


@register.filter
def viewable_by(obj, perm):
    """Whether a changeset or a node can be seen with the permissions
    `perm`: ``{% if change|viewable_by:perm %}``."""
    return bool(obj) and obj.is_viewable(perm)


@register.filter
def visible_branches(changeset):
    """The ``(name, head)`` pairs of the branches of a changeset that the
    pages show: all but ``default`` and ``master``."""
    if not changeset:
        return []
    return [
        (name, head)
        for name, head in changeset.get_branches()
        if name not in ("default", "master")
    ]


# -- contexts, resources and paths


@register.simple_tag
def child_context(context, realm=None, id=False, version=False, parent=False):
    """Derive a rendering context, as Trac's ``context.child(realm, id,
    parent=...)``: ``{% child_context context 'source' '/'
    parent=repos.resource as ctx %}``. A `parent` that the template could
    not resolve (the resource of a missing repository) is no parent."""
    if parent == "":
        parent = None
    return context.child(realm, id, version=version, parent=parent)


@register.simple_tag
def resource_child(resource, realm, id=False, version=False):
    """Return a resource having `resource` as parent, as Trac's
    ``resource.child(realm, id, version=...)``."""
    return resource.child(realm, id, version)


@register.filter
def full_path(reponame, path):
    """The repository name and the path joined by a slash, the empty
    repository name included: ``{{ reponame|full_path:path }}``."""
    return "/".join(p.strip("/") for p in (reponame, path) if p is not None)


@register.filter
def rooted_path(reponame, path):
    """``'/' + pathjoin(reponame, path)``: the path below the root of all
    the repositories."""
    return "/" + pathjoin(reponame, path)


@register.filter
def strip_location(path, location):
    """The part of `path` below `location`, without its leading slash."""
    return path and path[len(location or "") :].strip("/")


@register.filter
def link_names(path_links, start=1):
    """Join the names of the path links from `start` on by slashes; with
    ``"dir"``, those of the parent directory (the links between the
    first and the last)."""
    names = [link["name"] for link in path_links or ()]
    if start == "dir":
        return "/".join(names[1:-1])
    return "/".join(names[int(start) :])


# -- the browser


@register.filter
def none_if(value, other):
    """`None` if `value` equals `other`, `value` otherwise:
    ``{% href 'browser' path order=order|none_if:'name' %}``."""
    return None if value == other else value


@register.simple_tag(takes_context=True)
def sort_href(context, column):
    """The link of the header of a sortable column of a directory listing
    (``sortable_th.html``): sorting by `column`, in descending order if
    the listing is already sorted by it in ascending order."""
    order = context.get("order")
    desc = context.get("desc")
    return context["request"].href.browser(
        context.get("reponame"),
        context.get("path"),
        rev=context.get("stickyrev"),
        order=column if column != "name" else None,
        desc=1 if column == order and not desc else None,
    )


@register.simple_tag
def age_style(data, date):
    """The ``style`` attribute coloring the age column of a directory
    listing or of the repository index by the age of `date`; `data` is
    the ``dir`` or ``repo`` data of the page, which has the
    ``timerange`` and the ``colorize_age`` function."""
    timerange = data.get("timerange") if data else None
    if not timerange or not date:
        return ""
    color = data["colorize_age"](timerange.relative(date))
    return presentation.htmlattr(
        {"style": "border-color: rgb({},{},{})".format(*color)}
    )


@register.filter
def group_first(entries):
    """Group the quick jump entries by their first item (the category),
    sorted by it, as Jinja2's ``groupby('0')`` does."""
    entries = sorted(entries or (), key=lambda entry: entry[0])
    return [
        (category, list(locations))
        for category, locations in groupby(entries, key=lambda entry: entry[0])
    ]


# -- the changesets


#: The CSS class of each kind of change.
_CHANGE_CLASSES = {
    "add": "add",
    "delete": "rem",
    "copy": "cp",
    "move": "mv",
    "edit": "mod",
}


@register.filter
def change_class(change):
    """The CSS class of a kind of change: ``add``, ``rem``, ``cp``, ``mv``
    or ``mod``."""
    return _CHANGE_CLASSES.get(change, "")


@register.filter
def change_label(change):
    """The translated label of a kind of change ("added", "deleted"...)."""
    labels = {
        "add": _("added"),
        "delete": _("deleted"),
        "copy": _("copied"),
        "move": _("moved"),
        "edit": _("modified"),
    }
    return labels.get(change, "")


@register.filter
def within_the_hour(date):
    """Whether `date` is less than one hour ago."""
    return datetime.now(utc) - date < timedelta(0, 3600)


# -- the log


@register.filter
def log_message(message, verbose):
    """The message of a changeset in the ChangeLog: whole if `verbose`,
    else its first line, shortened."""
    return message if verbose else shorten_line(message)


@register.simple_tag
def graph_style(graph, index):
    """The ``style`` attribute value of the summary of the log entry at
    `index`: a left border of the color of its branch in the graph."""
    if not graph:
        return ""
    colors = graph["colors"]
    color = colors[graph["vertices"][index][1] % len(colors)]
    return presentation.styles({"border-left": "2px solid " + color})
