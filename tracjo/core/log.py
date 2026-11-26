"""Logging (ported from ``trac.log`` and the ``[logging]`` options that
``trac.env.Environment`` declares in Trac).

Django sets logging up from the ``LOGGING`` setting, and that
configuration stays in charge as long as ``[logging] log_type`` is
``none``, which is the default in Tracjo. Any other log type, selected in
the *Logging* panel of the web administration or with the ``config``
command, makes the ``[logging]`` options govern the ``tracjo`` logger: its
handlers are replaced by the one the options describe and its level is set
from ``log_level``. Setting the type back to ``none`` restores what Django
had configured.

`setup_log` applies the options. It is connected to Django's
``request_started`` signal, so that a change of configuration is picked up
by every process on its next request; nothing is read from the database
when Django starts.
"""

import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

from django.conf import settings

import tracjo
from tracjo.utils.text import exception_to_unicode

from .components import Component
from .config import ChoiceOption, Option, config
from .project import project

__all__ = [
    "LOGGER_NAME",
    "LOG_LEVELS",
    "LOG_LEVEL_ALIASES",
    "LOG_LEVEL_ALIASES_MAP",
    "LOG_LEVEL_MAP",
    "LOG_TYPES",
    "LOG_TYPE_ALIASES",
    "LoggingSystem",
    "handler_factory",
    "logger_handler_factory",
    "reset_log",
    "setup_log",
    "shutdown",
]

#: The logger all Tracjo modules log to, through their own child loggers.
LOGGER_NAME = "tracjo"

# "none" comes first, which makes it the default of the `log_type` option:
# unless told otherwise, Tracjo leaves logging to Django's configuration.
LOG_TYPES = ("none", "file", "stderr", "syslog", "eventlog")
LOG_TYPE_ALIASES = ("winlog", "nteventlog", "unix")
LOG_LEVELS = ("INFO", "CRITICAL", "ERROR", "WARNING", "DEBUG")
LOG_LEVEL_ALIASES_MAP = {"WARN": "WARNING", "ALL": "DEBUG"}
LOG_LEVEL_ALIASES = tuple(sorted(LOG_LEVEL_ALIASES_MAP))


LOG_LEVEL_MAP = {
    "DEBUG": logging.DEBUG,
    "ALL": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

log = logging.getLogger(__name__)


def handler_factory(logtype="syslog", logfile=None, logid=LOGGER_NAME, format=None):
    """Return the log handler for a log type, with its formatter set."""
    logtype = logtype.lower()
    if logtype == "file":
        hdlr = logging.FileHandler(logfile, encoding="utf-8")
    elif logtype in ("eventlog", "winlog", "nteventlog"):
        # Requires win32 extensions
        hdlr = logging.handlers.NTEventLogHandler(logid, logtype="Application")
    elif logtype in ("syslog", "unix"):
        hdlr = logging.handlers.SysLogHandler("/dev/log")
    elif logtype == "stderr":
        hdlr = logging.StreamHandler(sys.stderr)
    else:
        hdlr = logging.NullHandler()

    if not format:
        format = "Tracjo[%(module)s] %(levelname)s: %(message)s"
        if logtype in ("file", "stderr"):
            format = "%(asctime)s " + format
    datefmt = "%X" if logtype == "stderr" else ""
    formatter = logging.Formatter(format, datefmt)
    hdlr.setFormatter(formatter)
    return hdlr


def logger_handler_factory(
    logtype="syslog", logfile=None, level="WARNING", logid=LOGGER_NAME, format=None
):
    """Return the logger named `logid`, with its level set to `level`, and
    the handler for the given log type. Adding the handler to the logger
    is left to the caller."""
    level = level.upper()
    level_as_int = LOG_LEVEL_MAP.get(level)
    if level_as_int is None:
        # Should never be reached because level is restricted through
        # ChoiceOption, therefore message is intentionally left untranslated
        raise AssertionError(f"Unrecognized log level '{level}'")

    logger = logging.getLogger(logid)
    hdlr = handler_factory(logtype, logfile, logid, format)
    logger.setLevel(level_as_int)
    return logger, hdlr


def shutdown(logger):
    """Flush, close and remove all the handlers of `logger`."""
    for handler in logger.handlers[:]:
        handler.flush()
        handler.close()
        logger.removeHandler(handler)


class LoggingSystem(Component):
    """Gives access to the ``[logging]`` options and creates the log
    handlers they describe."""

    required = True

    log_type = ChoiceOption(
        "logging",
        "log_type",
        LOG_TYPES + LOG_TYPE_ALIASES,
        """Logging facility to use.

        Should be one of (`none`, `file`, `stderr`, `syslog`, `winlog`).""",
        case_sensitive=False,
    )

    log_file = Option(
        "logging",
        "log_file",
        "trac.log",
        """If `log_type` is `file`, this should be a path to the
        log-file.  Relative paths are resolved relative to the `log`
        directory of the environment.""",
    )

    log_level = ChoiceOption(
        "logging",
        "log_level",
        LOG_LEVELS + LOG_LEVEL_ALIASES,
        """Level of verbosity in log.

        Should be one of (`CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`).
        """,
        case_sensitive=False,
    )

    log_format = Option(
        "logging",
        "log_format",
        None,
        """Custom logging format.

        If nothing is set, the following will be used:

        `Tracjo[$(module)s] $(levelname)s: $(message)s`

        In addition to regular key names supported by the
        [http://docs.python.org/library/logging.html Python logger library]
        one could use:

        - `$(path)s`     the path for the current environment
        - `$(basename)s` the last path component of the current environment
        - `$(project)s`  the project name

        Note the usage of `$(...)s` instead of `%(...)s` as the latter form
        would be interpreted by the !ConfigParser itself.

        Example:
        `($(thread)d) Tracjo[$(basename)s:$(module)s] $(levelname)s: $(message)s`
        """,
    )

    @property
    def log_dir(self):
        """Absolute path to the log directory."""
        path = Path(settings.TRACJO_ENV_DIR) / "log"
        return os.path.normcase(os.path.realpath(path))

    def get_log_file_path(self, log_file):
        """Return the absolute path of a log file: relative paths are
        resolved against the log directory."""
        if not os.path.isabs(log_file):
            return os.path.join(self.log_dir, log_file)
        return log_file

    @property
    def log_file_path(self):
        """Path to the log file."""
        return self.get_log_file_path(self.log_file)

    def expand_log_format(self, log_format):
        """Return a ``[logging] log_format`` value as a format string for
        the `logging` module."""
        if not log_format:
            return log_format
        env_dir = Path(settings.TRACJO_ENV_DIR)
        log_format = log_format.replace("$(", "%(")
        for key, value in (
            ("%(path)s", str(env_dir)),
            ("%(basename)s", env_dir.name),
            ("%(project)s", project.name),
        ):
            # the value becomes part of a format string
            log_format = log_format.replace(key, value.replace("%", "%%"))
        return log_format

    def create_handler(self, log_type, log_file, log_format):
        """Return the log handler writing to the given destination,
        without changing anything to the logger.

        This is also how a logging configuration is checked before it is
        saved: opening the destination fails if it cannot be used.
        """
        return handler_factory(
            log_type, log_file, LOGGER_NAME, self.expand_log_format(log_format)
        )

    def create_logger(self, log_type, log_file, log_level, log_format):
        """Return the ``tracjo`` logger, with its level set to
        `log_level`, and the log handler writing to the given
        destination."""
        return logger_handler_factory(
            log_type,
            log_file,
            log_level,
            LOGGER_NAME,
            format=self.expand_log_format(log_format),
        )


# -- applying the options


class _State:
    """What `setup_log` did to the ``tracjo`` logger."""

    def __init__(self):
        self.lock = threading.Lock()
        #: the configuration token seen by the last check
        self.token = None
        #: the settings in force: `(type, file path, level, format)`
        self.params = None
        #: the handler installed for them, if any
        self.handler = None
        #: the level and handlers Django had given the logger
        self.saved = None


_state = _State()


def setup_log(force=False):
    """Apply the ``[logging]`` options to the ``tracjo`` logger.

    The function is meant to be called at the start of every request: it
    returns at once if the configuration has not changed since the last
    call (unless `force` is true), and it never raises. An invalid
    logging configuration is reported through the logging that is in
    place.

    Return whether the handlers or the level of the logger were changed.
    """
    try:
        token = config.token()
        previous = _state.token
        if (
            not force
            and previous is not None
            and token[0] is previous[0]
            and token[1] == previous[1]
        ):
            return False
        with _state.lock:
            _state.token = token
            return _apply()
    except Exception as e:
        log.error(
            "Unable to set up logging: %s", exception_to_unicode(e, traceback=True)
        )
        return False


def reset_log():
    """Give the ``tracjo`` logger back to Django's configuration and
    forget which configuration was applied, so that the next call to
    `setup_log` applies it again."""
    with _state.lock:
        _restore(logging.getLogger(LOGGER_NAME))
        _state.token = None
        _state.params = None


def _apply():
    system = LoggingSystem()
    logger = logging.getLogger(LOGGER_NAME)

    log_type = system.log_type
    if log_type == "none":
        params = (log_type,)
    else:
        log_file = system.log_file_path if log_type == "file" else None
        params = (log_type, log_file, system.log_level, system.log_format)
    if params == _state.params:
        return False

    changed = _restore(logger)
    _state.params = params
    if log_type == "none":
        return changed

    saved = (logger.level, logger.handlers[:])
    try:
        _logger, handler = system.create_logger(*params)
    except Exception as e:
        # Django's configuration stays in place.
        logger.setLevel(saved[0])
        log.error(
            "Logger configuration error: %s",
            exception_to_unicode(e, traceback=True),
        )
        return changed
    for django_handler in saved[1]:
        logger.removeHandler(django_handler)
    logger.addHandler(handler)
    _state.handler = handler
    _state.saved = saved
    logger.info(
        "-" * 32 + " environment startup [Tracjo %s] " + "-" * 32,
        tracjo.__version__,
    )
    return True


def _restore(logger):
    """Remove the handler installed by `_apply` and put back the level
    and the handlers that the logger had before."""
    handler = _state.handler
    if handler is None:
        return False
    logger.removeHandler(handler)
    handler.flush()
    handler.close()
    level, handlers = _state.saved
    logger.setLevel(level)
    for django_handler in handlers:
        if django_handler not in logger.handlers:
            logger.addHandler(django_handler)
    _state.handler = None
    _state.saved = None
    return True
