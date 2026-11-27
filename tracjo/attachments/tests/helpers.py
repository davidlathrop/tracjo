"""What the tests of the attachments share."""

import io

from django.urls import resolve

from tracjo.attachments.models import Attachment
from tracjo.web.testing import MockPerm, MockRequest


def attach(parent_realm, parent_id, filename, content=b"", t=None, **attributes):
    """Add an attachment to a resource and return it."""
    attachment = Attachment.fetch(parent_realm, parent_id)
    for name, value in attributes.items():
        setattr(attachment, name, value)
    attachment.insert(filename, io.BytesIO(content), len(content), t)
    return attachment


def select(parent_realm, parent_id):
    """Return the attachments of a resource, as a list."""
    return list(Attachment.select(parent_realm, parent_id))


def make_request(path_info, **kwargs):
    """Return a request by somebody who is allowed everything, as the
    ``MockRequest`` of Trac's tests is when no user is named."""
    request = MockRequest(path_info=path_info, **kwargs)
    if "authname" not in kwargs:
        request.perm = MockPerm()
    return request


def dispatch(request):
    """Give the request to the view its path belongs to (in Trac's tests:
    ``match_request``, then ``process_request``)."""
    match = resolve(request.path_info)
    return match.func(request, *match.args, **match.kwargs)
