"""Django settings for a Tracjo site.

Deployment-specific values come from environment variables, so this
module can be used as is (``DJANGO_SETTINGS_MODULE=tracjo.conf.settings``)
or imported from a site's own settings module::

    from tracjo.conf.settings import *

    TRACJO_CONFIG = {"project": {"name": "My Project"}}

========================= ===================================================
Variable                  Meaning
========================= ===================================================
``TRACJO_ENV_DIR``        Environment directory (default: ``./tracjo-env``)
``TRACJO_DATABASE``       Connection string (default: ``sqlite:db/tracjo.db``)
``TRACJO_SECRET_KEY``     Secret key (default: read from ``conf/secret_key``)
``TRACJO_DEBUG``          ``1`` to enable Django's debug mode
``TRACJO_ALLOWED_HOSTS``  Comma-separated host names the site is served on
``TRACJO_REMOTE_USER``    ``1`` to trust the web server's ``REMOTE_USER``
``TRACJO_SECURE_COOKIES`` ``1`` to send cookies over HTTPS only
``TRACJO_SERVE_STATIC``   ``0`` when the web server serves ``/chrome/``
``TRACJO_LOG_LEVEL``      Level of the ``tracjo`` logger (default: ``INFO``)
========================= ===================================================

Project options (Trac's ``trac.ini``) are not settings: see
`tracjo.core.config`.
"""

import os
from pathlib import Path

from django.conf import global_settings
from django.core.exceptions import ImproperlyConfigured

from tracjo.utils import as_bool

from .database import parse_database_url
from .env import get_env_dir, read_secret_key

# -- Environment directory

TRACJO_ENV_DIR = get_env_dir()

#: Inherited configuration values, as ``{section: {option: value}}``.
TRACJO_CONFIG = {}
#: Ini files holding inherited configuration values (Trac's ``[inherit] file``).
TRACJO_CONFIG_FILES = []
#: Directory of single-file plugins, whose components are enabled by default.
TRACJO_PLUGINS_DIR = TRACJO_ENV_DIR / "plugins"
#: Shared plugins directory (Trac's ``[inherit] plugins_dir``), or `None`.
TRACJO_SHARED_PLUGINS_DIR = None

# -- Core

DEBUG = as_bool(os.environ.get("TRACJO_DEBUG", ""))

SECRET_KEY = os.environ.get("TRACJO_SECRET_KEY") or read_secret_key(TRACJO_ENV_DIR)
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured(
            f"No secret key found. Create the environment with "
            f"'tracjo-admin initenv' (looked in {TRACJO_ENV_DIR}) or set "
            f"TRACJO_SECRET_KEY."
        )
    SECRET_KEY = "insecure-key-for-debug-mode-only"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("TRACJO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "tracjo.core",
    "tracjo.perm",
    "tracjo.accounts",
    "tracjo.web",
    "tracjo.mimeview",
    "tracjo.attachments",
    "tracjo.wiki",
    "tracjo.prefs",
    "tracjo.admin",
    "tracjo.tickets",
    "tracjo.timeline",
    "tracjo.search",
    "tracjo.versioncontrol",
    "tracjo.notification",
    "tracjo.mcp",
    "tracjo.contrib",
]

TRACJO_REMOTE_USER_AUTH = as_bool(os.environ.get("TRACJO_REMOTE_USER", ""))

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    *(
        # As in Trac, the web server need only authenticate /login: the
        # user stays logged in on the pages it does not authenticate.
        ["django.contrib.auth.middleware.PersistentRemoteUserMiddleware"]
        if TRACJO_REMOTE_USER_AUTH
        else []
    ),
    "tracjo.accounts.middleware.AccountMiddleware",
    "tracjo.perm.middleware.PermissionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Activates the user's language and time zone (in place of Django's
    # LocaleMiddleware) and prepares the request for Trac's views.
    "tracjo.web.middleware.TracRequestMiddleware",
]

ROOT_URLCONF = "tracjo.conf.urls"
# Trac URLs have no trailing slash.
APPEND_SLASH = False
WSGI_APPLICATION = "tracjo.conf.wsgi.application"
ASGI_APPLICATION = "tracjo.conf.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Site-specific templates override the ones shipped with the apps.
        "DIRS": [TRACJO_ENV_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "tracjo.web.context_processors.trac",
            ],
        },
    },
]

# -- Database

DATABASES = {
    "default": parse_database_url(
        os.environ.get("TRACJO_DATABASE", "sqlite:db/tracjo.db"), TRACJO_ENV_DIR
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# -- Authentication

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    *(
        ["tracjo.accounts.backends.RemoteUserBackend"]
        if TRACJO_REMOTE_USER_AUTH
        else []
    ),
    "tracjo.accounts.backends.ModelBackend",
    "tracjo.perm.backends.TracPermissionBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]

# Django's hashers, then those of the htpasswd hashes imported from a Trac
# environment (import_trac --htpasswd): Django replaces such a hash with one
# of its own at the user's first login.
PASSWORD_HASHERS = [
    *global_settings.PASSWORD_HASHERS,
    "tracjo.accounts.hashers.HtpasswdMD5PasswordHasher",
    "tracjo.accounts.hashers.HtpasswdSHA1PasswordHasher",
    "tracjo.accounts.hashers.HtpasswdCryptPasswordHasher",
    "tracjo.accounts.hashers.HtpasswdBCryptPasswordHasher",
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

# Sessions also carry the preferences of anonymous visitors, which Trac
# keeps for 90 days.
SESSION_COOKIE_AGE = 90 * 24 * 60 * 60
SESSION_COOKIE_HTTPONLY = True
# Trac's [trac] secure_cookies: restrict cookies to HTTPS connections.
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = as_bool(
    os.environ.get("TRACJO_SECURE_COOKIES", "")
)

# -- Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Tracjo's message catalogs, converted from Trac's by
# scripts/import_trac_catalogs.py. Django finds the locale directories of
# the apps by itself, but tracjo/ is not an app.
LOCALE_PATHS = [Path(__file__).resolve().parent.parent / "locale"]

# As Trac lists the locales it has catalogs for, Tracjo offers the
# languages of its compiled catalogs, under Django's names, and English,
# the language of the messages. Directory names are Django locale names
# (pt_BR, zh_Hans), whose language codes are pt-br, zh-hans.
_TRACJO_CATALOGS = {
    path.parent.parent.name.lower().replace("_", "-")
    for path in LOCALE_PATHS[0].glob("*/LC_MESSAGES/django.mo")
}
LANGUAGES = [
    (code, name)
    for code, name in global_settings.LANGUAGES
    if code == "en" or code in _TRACJO_CATALOGS
]

# -- Static files and uploads

# Trac serves its static resources under /chrome/<prefix>/: "common" for
# its own, "site" for the environment's htdocs directory and one prefix
# per plugin. Apps follow the same layout below their static/ directory.
STATIC_URL = "chrome/"
STATICFILES_DIRS = (
    [("site", TRACJO_ENV_DIR / "htdocs")]
    if (TRACJO_ENV_DIR / "htdocs").is_dir()
    else []
)
STATIC_ROOT = TRACJO_ENV_DIR / "static"
#: Let Tracjo serve the static files itself, as Trac does. Set to False
#: once the web server serves STATIC_ROOT (see ``collectstatic``).
TRACJO_SERVE_STATIC = as_bool(os.environ.get("TRACJO_SERVE_STATIC", "1"))

# Attachments live below files/attachments and are only served through
# permission-checked views, never directly.
MEDIA_ROOT = TRACJO_ENV_DIR / "files"

# -- E-mail

# Django's mailers; the default one delivers through an SMTP server on
# localhost. Trac's [notification] smtp_server, smtp_port, smtp_user,
# smtp_password, use_tls and use_ssl options, when set, override its
# OPTIONS for notifications (see tracjo.notification.mail.SmtpEmailSender).
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {"host": "localhost"},
    }
}

# -- Logging

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "tracjo": {
            "format": "%(asctime)s Tracjo[%(module)s] %(levelname)s: %(message)s"
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "tracjo"},
    },
    "loggers": {
        "tracjo": {
            "handlers": ["console"],
            "level": os.environ.get("TRACJO_LOG_LEVEL", "INFO").upper(),
        },
    },
}
