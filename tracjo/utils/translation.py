"""Translation helpers (ported from ``trac.util.translation``).

Tracjo uses Django's translation machinery. This module offers it under
the names and with the calling conventions of Trac, which make ported code
read like the original::

    from tracjo.utils.translation import _, ngettext, tag_

    _("%(name)s is not a valid action.", name=action)
    ngettext("%(num)d ticket", "%(num)d tickets", len(tickets))
    tag_("Please refer to the %(doc)s.", doc=tag.a(_("documentation"), href=url))

Message identifiers are Trac's own, so that its translations carry over.
"""

import re
from inspect import cleandoc

from django.utils import translation
from django.utils.translation import gettext_lazy, gettext_noop

from .html import tag

__all__ = [
    "N_",
    "_",
    "cleandoc_",
    "gettext",
    "gettext_lazy",
    "ngettext",
    "safefmt",
    "tag_",
    "tagn_",
    "tgettext",
    "tngettext",
]

#: Marks a string for translation without translating it.
N_ = gettext_noop

cleandoc_ = cleandoc


def safefmt(string, kwargs):
    """Interpolate `kwargs` into `string`, leaving the string as is if it
    doesn't match the arguments."""
    if kwargs:
        try:
            return string % kwargs
        except KeyError:
            pass
    return string


def gettext(string, **kwargs):
    """Translate `string` and interpolate the keyword arguments into its
    ``%(name)s`` placeholders."""
    return safefmt(translation.gettext(string), kwargs)


_ = gettext


def ngettext(singular, plural, num, **kwargs):
    """Translate the singular or plural form matching `num`, which is
    available to the message as ``%(num)d``."""
    kwargs.setdefault("num", num)
    return safefmt(translation.ngettext(singular, plural, num), kwargs)


_param_re = re.compile(r"%\((\w+)\)(?:s|[\d]*d|\d*.?\d*[fg])")


def _tag_kwargs(trans, kwargs):
    trans_elts = _param_re.split(trans)
    for i in range(1, len(trans_elts), 2):
        trans_elts[i] = kwargs.get(trans_elts[i], "???")
    return tag(*trans_elts)


def tgettext(string, **kwargs):
    """Translate `string` into a markup fragment: the text is escaped and
    the keyword arguments, which may be markup, replace its placeholders."""
    trans = translation.gettext(string)
    return _tag_kwargs(trans, kwargs) if kwargs else trans


tag_ = tgettext


def tngettext(singular, plural, num, **kwargs):
    """Plural form of `tgettext`."""
    trans = translation.ngettext(singular, plural, num)
    kwargs.setdefault("num", num)
    return _tag_kwargs(trans, kwargs)


tagn_ = tngettext
