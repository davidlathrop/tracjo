"""Exception hierarchy shared by all Tracjo apps (ported from ``trac.core``)."""

from django.utils.translation import gettext_lazy as _

__all__ = ["TracBaseError", "TracError", "TracValueError"]


class TracBaseError(Exception):
    """Base class for all exceptions defined in Tracjo."""

    title = _("Trac Error")


class TracError(TracBaseError):
    """Standard exception for errors that should be shown to the user.

    `message` may be plain text or a `SafeString` holding inline markup.
    A message containing a ``p`` or ``div`` element is rendered as is;
    anything else is wrapped in a paragraph and shown in a red box.
    """

    def __init__(self, message, title=None, show_traceback=False):
        super().__init__(message)
        self.message = message
        if title:
            self.title = title
        self.show_traceback = show_traceback

    def __str__(self):
        return str(self.message)


class TracValueError(TracError, ValueError):
    """Raised when an argument has the right type but an inappropriate
    value."""
