"""Helpers for tests that need a request (Trac's ``MockRequest``)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory
from django.urls import set_script_prefix

from tracjo.accounts.prefs import RequestPreferences
from tracjo.core.testing import reset_static_storage
from tracjo.perm.api import PermissionCache

from .main import RequestDispatcher
from .middleware import TracRequestMiddleware

__all__ = ["MockPerm", "MockRequest"]


class MockPerm:
    """Fake permission cache granting everything (Trac's ``MockPerm``):
    ``request.perm = MockPerm()``."""

    username = ""

    #: Django templates call callable variables; this object is one, but
    #: must be used as is.
    do_not_call_in_templates = True

    def has_permission(self, action, realm_or_resource=None, id=False, version=False):
        return True

    __contains__ = has_permission

    def __call__(self, realm_or_resource, id=False, version=False):
        return self

    def require(
        self, action, realm_or_resource=None, id=False, version=False, message=None
    ):
        pass

    assert_permission = require


def MockRequest(
    authname="anonymous",
    args=None,
    arg_list=None,
    path_info="/",
    method="GET",
    language=None,
    lc_time=None,
    tz=None,
    remote_addr="127.0.0.1",
    headers=None,
    script_name="",
):
    """Return a request prepared as the middleware prepares real ones,
    with ``authname``, ``perm``, ``prefs``, ``href``, ``args``, ``chrome``,
    ``locale``, ``lc_time`` and ``tz``.

    :param authname: the user making the request; the account is created
        if needed (which requires database access)
    :param args: the request parameters, as a dict (values may be lists)
    :param arg_list: the request parameters, as a list of pairs
    :param language, lc_time, tz: user preferences to set beforehand
    """
    data = []
    for name, value in (args or {}).items():
        values = value if isinstance(value, (list, tuple)) else [value]
        data.extend((name, v) for v in values)
    data.extend(arg_list or [])
    params = {}
    for name, value in data:
        params.setdefault(name, []).append(value)

    factory = RequestFactory(REMOTE_ADDR=remote_addr, headers=headers)
    if script_name:
        factory.defaults["SCRIPT_NAME"] = script_name
    # What Django's handlers do for a real request. The test suite resets
    # the prefix after each test (see `tracjo.core.testing`).
    set_script_prefix(script_name.rstrip("/") + "/")
    reset_static_storage()
    make = getattr(factory, method.lower())
    request = make(path_info, params)

    request.session = SessionStore()
    request._messages = FallbackStorage(request)
    if authname and authname != "anonymous":
        request.user, _created = get_user_model().objects.get_or_create(
            username=authname
        )
    else:
        request.user = AnonymousUser()
    request.authname = authname or "anonymous"
    request.perm = PermissionCache(request.authname)
    request.prefs = RequestPreferences(request)
    for key, value in (("language", language), ("lc_time", lc_time), ("tz", tz)):
        if value:
            request.prefs[key] = value

    TracRequestMiddleware.prepare(request, RequestDispatcher())
    return request
