"""The environment directory.

Like a Trac environment, a Tracjo site keeps its local files in one
directory::

    conf/        secret key
    db/          SQLite database (when SQLite is used)
    files/       attachments
    htdocs/      site-specific static files, served under /chrome/site/
    log/         log files
    plugins/     single-file plugins
    templates/   site-specific templates

This module must stay importable without Django being configured: it is
used by the settings module and by ``tracjo-admin initenv`` before the
settings are loaded.
"""

import os
import secrets
from pathlib import Path

ENV_DIR_VARIABLE = "TRACJO_ENV_DIR"
DEFAULT_ENV_DIR = "tracjo-env"
SUBDIRECTORIES = ("conf", "db", "files", "htdocs", "log", "plugins", "templates")
VERSION_FILE = "VERSION"
VERSION_TEXT = "Tracjo Environment Version 1\n"
README_TEXT = (
    "This directory contains a Tracjo environment.\n"
    "Visit https://trac.edgewall.org/ for information about Trac,\n"
    "the project Tracjo is derived from.\n"
)


def get_env_dir():
    """Return the environment directory: ``$TRACJO_ENV_DIR`` or
    ``./tracjo-env``."""
    return Path(os.environ.get(ENV_DIR_VARIABLE) or DEFAULT_ENV_DIR).resolve()


def secret_key_path(env_dir):
    return Path(env_dir) / "conf" / "secret_key"


def read_secret_key(env_dir):
    """Return the secret key stored in the environment directory, or
    `None`."""
    try:
        return secret_key_path(env_dir).read_text(encoding="ascii").strip() or None
    except OSError:
        return None


def create_env_dir(env_dir):
    """Create the environment directory layout and a secret key.

    Existing files are left alone, so this is safe to run on an existing
    environment. Returns the list of paths that were created.
    """
    env_dir = Path(env_dir)
    created = []
    if not env_dir.is_dir():
        env_dir.mkdir(parents=True)
        created.append(env_dir)
    for name in SUBDIRECTORIES:
        path = env_dir / name
        if not path.is_dir():
            path.mkdir()
            created.append(path)
    for name, text in ((VERSION_FILE, VERSION_TEXT), ("README", README_TEXT)):
        path = env_dir / name
        if not path.exists():
            path.write_text(text, encoding="utf-8")
            created.append(path)
    key_path = secret_key_path(env_dir)
    if not key_path.exists():
        # Create the file with owner-only permissions from the start.
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fileobj:
            fileobj.write(secrets.token_urlsafe(50) + "\n")
        created.append(key_path)
    return created
