"""Resource identifiers (ported from ``trac.resource``).

A `Resource` names *which* thing is being acted upon (wiki page
``WikiStart``, ticket 42, an attachment of that ticket) without loading it.
Resources are what fine-grained permission checks, links and descriptions
are expressed in.
"""

from abc import abstractmethod

from django.http import Http404
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext as _

from .components import Component, ExtensionPoint, Interface
from .exceptions import TracError
from .href import site_href

__all__ = [
    "IResourceManager",
    "Resource",
    "ResourceExistsError",
    "ResourceNotFound",
    "ResourceSystem",
    "get_relative_resource",
    "get_relative_url",
    "get_resource_description",
    "get_resource_name",
    "get_resource_shortname",
    "get_resource_summary",
    "get_resource_url",
    "render_resource_link",
    "resource_exists",
]


class ResourceExistsError(TracError):
    """Raised when attempting to insert an existing resource."""


class ResourceNotFound(TracError, Http404):
    """Raised when a non-existent resource is requested.

    Being an `Http404`, it turns into a "not found" response when it
    reaches Django's request handling.
    """


class Resource:
    """Resource identifier.

    A resource is identified by:

    - a `realm` (a string like ``'wiki'`` or ``'ticket'``),
    - an `id`, unique within the realm; without an id the resource
      stands for the realm as a whole,
    - an optional `version`; `None` refers to the latest version,
    - an optional `parent` resource (an attachment's parent is the page
      or ticket it is attached to).

    >>> main = Resource('wiki', 'WikiStart')
    >>> main
    <Resource 'wiki:WikiStart'>
    >>> Resource(main) is main
    True
    >>> main3 = Resource(main, version=3)
    >>> main3
    <Resource 'wiki:WikiStart@3'>
    >>> main3(version=0)
    <Resource 'wiki:WikiStart@0'>

    In a copy, overriding `id` drops the original `version`:

    >>> Resource(main3, id="WikiEnd")
    <Resource 'wiki:WikiEnd'>
    >>> Resource(None)
    <Resource ''>
    >>> Resource(None).child('attachment', 'file.txt')
    <Resource ', attachment:file.txt'>
    """

    __slots__ = ("id", "parent", "realm", "version")

    #: Django templates call callable variables; this object is one, but
    #: must be used as is.
    do_not_call_in_templates = True

    def __new__(cls, resource_or_realm=None, id=False, version=False, parent=False):
        realm = resource_or_realm
        if isinstance(resource_or_realm, Resource):
            if id is False and version is False and parent is False:
                return resource_or_realm
            realm = resource_or_realm.realm
            if id is False:
                id = resource_or_realm.id
            if version is False:
                if id == resource_or_realm.id:
                    version = resource_or_realm.version  # could be 0...
                else:
                    version = None
            if parent is False:
                parent = resource_or_realm.parent
        else:
            if id is False:
                id = None
            if version is False:
                version = None
            if parent is False:
                parent = None
        resource = super().__new__(cls)
        resource.realm = realm
        resource.id = id
        resource.version = version
        resource.parent = parent
        return resource

    def __repr__(self):
        path = []
        r = self
        while r:
            name = r.realm or ""
            if r.id:
                name += ":" + str(r.id)  # id can be numerical
            if r.version is not None:
                name += "@" + str(r.version)
            path.append(name)
            r = r.parent
        return f"<Resource {', '.join(reversed(path))!r}>"

    def __eq__(self, other):
        if not isinstance(other, Resource):
            return NotImplemented
        return (
            self.realm == other.realm
            and self.id == other.id
            and self.version == other.version
            and self.parent == other.parent
        )

    def __hash__(self):
        """Hash this resource identifier, including its hierarchy."""
        path = ()
        current = self
        while current:
            path += (current.realm, current.id, current.version)
            current = current.parent
        return hash(path)

    def __bool__(self):
        return True

    def __call__(self, realm=False, id=False, version=False, parent=False):
        """Create a new Resource using the current one as a template."""
        return Resource(self if realm is False else realm, id, version, parent)

    def child(self, realm, id=False, version=False):
        """Return a resource of another `realm` having this one as parent."""
        return Resource(realm, id, version, self)


class IResourceManager(Interface):
    """Extension point interface for components that manage the resources
    of one or more realms."""

    @abstractmethod
    def get_resource_realms(self):
        """Return the resource realms managed by the component."""

    def get_resource_url(self, resource, href, **kwargs):
        """Return the canonical URL for displaying the given resource.

        :param resource: a `Resource`
        :param href: the `Href` to build the URL with

        The default follows the ``/realm/id`` convention.
        """
        return _default_resource_url(resource, href, **kwargs)

    def get_resource_description(
        self, resource, format="default", context=None, **kwargs
    ):
        """Return a string representation of the resource.

        :param format: ``'default'``, ``'compact'`` or ``'summary'``; ticket
            123 is ``'Ticket #123'``, ``'#123'`` and ``'Ticket #123 (closed
            defect): the summary'`` respectively
        :param context: an optional rendering context, allowing rich output
            (markup containing links)
        """
        return _default_resource_description(resource, format)

    def resource_exists(self, resource):
        """Return whether the given `resource` exists physically, or `None`
        if that cannot be told without loading it."""
        return False if resource.id is None else None


class ResourceSystem(Component):
    """Links `Resource` identifiers to the component managing their realm."""

    resource_managers = ExtensionPoint(IResourceManager)

    def __init__(self):
        self._resource_managers_map = None

    def get_resource_manager(self, realm):
        """Return the component responsible for resources in `realm`, or
        `None`."""
        if not self._resource_managers_map:
            map = {}
            for manager in self.resource_managers:
                for manager_realm in manager.get_resource_realms() or []:
                    map[manager_realm] = manager
            self._resource_managers_map = map
        return self._resource_managers_map.get(realm)

    def get_known_realms(self):
        """Return the realm names of all resource managers."""
        return [
            realm
            for manager in self.resource_managers
            for realm in manager.get_resource_realms() or []
        ]


# -- Utilities for manipulating resources in a generic way


def _default_resource_url(resource, href, **kwargs):
    args = {"version": resource.version}
    args.update(kwargs)
    return href(resource.realm, resource.id, **args)


def _default_resource_description(resource, format="default"):
    name = f"{resource.realm}:{resource.id}"
    if format == "summary":
        name = _("%(name)s at version %(version)s") % {
            "name": name,
            "version": resource.version,
        }
    return name


def get_resource_url(resource, href=None, **kwargs):
    """Return the canonical URL for the given resource.

    The resource manager of the realm builds the URL; without one, the
    ``/realm/id`` convention applies. Extra keyword arguments become
    query parameters.

    :param href: the `Href` to build the URL with; defaults to one
        rooted at the mount point of the site

    >>> from tracjo.core.href import Href
    >>> href = Href('/trac')
    >>> main = Resource('generic', 'Main')
    >>> get_resource_url(main, href)
    '/trac/generic/Main'
    >>> get_resource_url(main(version=3), href)
    '/trac/generic/Main?version=3'
    >>> get_resource_url(main(version=3), href, action='diff')
    '/trac/generic/Main?action=diff&version=3'
    >>> get_resource_url(main(version=3), href, action='diff', version=5)
    '/trac/generic/Main?action=diff&version=5'
    """
    if href is None:
        href = site_href()
    manager = ResourceSystem().get_resource_manager(resource.realm)
    if manager:
        return manager.get_resource_url(resource, href, **kwargs)
    return _default_resource_url(resource, href, **kwargs)


def get_resource_description(resource, format="default", **kwargs):
    """Return a standardized description of the given resource.

    The resource manager of the realm provides it; without one, the
    realm and id are shown.

    >>> main = Resource('generic', 'Main')
    >>> get_resource_description(main)
    'generic:Main'
    >>> get_resource_description(main(version=3))
    'generic:Main'
    >>> get_resource_description(main(version=3), format='summary')
    'generic:Main at version 3'
    """
    manager = ResourceSystem().get_resource_manager(resource.realm)
    if manager:
        return manager.get_resource_description(resource, format, **kwargs)
    return _default_resource_description(resource, format)


def get_resource_name(resource):
    return get_resource_description(resource)


def get_resource_shortname(resource):
    return get_resource_description(resource, "compact")


def get_resource_summary(resource):
    return get_resource_description(resource, "summary")


def get_relative_resource(resource, path=""):
    """Build a Resource relative to a reference resource.

    :param path: path leading to another resource within the same realm.
    """
    if path in (None, "", "."):
        return resource
    base = str(resource.id if path[0] != "/" else "").split("/")
    for comp in path.split("/"):
        if comp == "..":
            if base:
                base.pop()
        elif comp and comp != ".":
            base.append(comp)
    return resource(id="/".join(base) if base else None)


def get_relative_url(resource, href=None, path="", **kwargs):
    """Build a URL relative to a resource given as reference.

    :param path: path leading to another resource within the same realm.

    >>> from tracjo.core.href import Href
    >>> href = Href('/trac')
    >>> main = Resource('wiki', 'Main', version=3)
    >>> get_relative_url(main, href)
    '/trac/wiki/Main?version=3'
    >>> get_relative_url(main, href, '.')
    '/trac/wiki/Main?version=3'
    >>> get_relative_url(main, href, './Sub')
    '/trac/wiki/Main/Sub'
    >>> get_relative_url(main, href, './Sub/Infra')
    '/trac/wiki/Main/Sub/Infra'
    >>> get_relative_url(main, href, './Sub/')
    '/trac/wiki/Main/Sub'
    >>> mainsub = main(id='Main/Sub')
    >>> get_relative_url(mainsub, href, '..')
    '/trac/wiki/Main'
    >>> get_relative_url(main, href, '../Other')
    '/trac/wiki/Other'

    References always stay within the realm of the resource:

    >>> get_relative_url(mainsub, href, '../..')
    '/trac/wiki'
    >>> get_relative_url(mainsub, href, '../../..')
    '/trac/wiki'
    >>> get_relative_url(mainsub, href, '/toplevel')
    '/trac/wiki/toplevel'
    >>> get_relative_url(main, href, action='diff')
    '/trac/wiki/Main?action=diff&version=3'
    """
    return get_resource_url(get_relative_resource(resource, path), href, **kwargs)


def render_resource_link(context, resource, format="default"):
    """Return a link to the given resource as safe HTML.

    A resource manager may return rich content directly, using the
    rendering `context`; plain text is wrapped in a link to the resource.
    """
    link = get_resource_description(resource, format, context=context)
    if isinstance(link, SafeString):
        return link
    missing = resource_exists(resource) is False
    href = getattr(context, "href", None)
    return format_html(
        '<a class="{}" href="{}"{}>{}</a>',
        f"{resource.realm} missing" if missing else resource.realm,
        get_resource_url(resource, href),
        SafeString(' rel="nofollow"') if missing else "",
        link,
    )


def resource_exists(resource):
    """Check whether a resource exists, without loading it.

    :return: `True` if the resource exists, `False` if it doesn't and
        `None` when that cannot be told.

    >>> resource_exists(Resource('dummy-realm', 'dummy-id')) is None
    True
    >>> resource_exists(Resource('dummy-realm'))
    False
    """
    manager = ResourceSystem().get_resource_manager(resource.realm)
    if manager:
        return manager.resource_exists(resource)
    return False if resource.id is None else None
