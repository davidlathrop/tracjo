"""Settings used by the test suite."""

import os
import tempfile
from pathlib import Path

os.environ.setdefault("TRACJO_ENV_DIR", tempfile.mkdtemp(prefix="tracjo-test-env-"))
os.environ.setdefault("TRACJO_SECRET_KEY", "test-secret-key")
os.environ.setdefault("TRACJO_DATABASE", "sqlite::memory:")

from .settings import *  # noqa: F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
LOGGING = {"version": 1, "disable_existing_loggers": False}

# Templates used by the tests of the web app.
TEMPLATES[0]["DIRS"] = [  # noqa: F405
    *TEMPLATES[0]["DIRS"],  # noqa: F405
    Path(__file__).resolve().parent.parent / "web" / "tests" / "templates",
]
