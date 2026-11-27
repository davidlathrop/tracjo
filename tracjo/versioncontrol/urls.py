"""The URLs of the version control pages, with Trac's shapes:
``/browser[/<repos>/<path>]``, ``/file/...``, ``/export/<rev>/<path>``,
``/changeset[/<rev>[/<repos>/<path>]]``, ``/diff`` and
``/log[/<repos>/<path>]``. A path given as ``/`` (``/log/``) is the root,
as in Trac."""

from django.urls import path, re_path

from .web_ui import browser, changeset, log

urlpatterns = [
    re_path(
        r"^(?P<mode>export|browser|file)(?P<path>/.*)?$",
        browser.browser,
        name="browser",
    ),
    re_path(
        r"^changeset(?:/(?P<new>[^/]+)(?P<new_path>/.*)?)?$",
        changeset.changeset,
        name="changeset",
    ),
    path("diff", changeset.anydiff, name="diff"),
    re_path(r"^log(?P<path>/.*)?$", log.log, name="log"),
]
