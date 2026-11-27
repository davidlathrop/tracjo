import logging
import logging.handlers
import os
import sys

import pytest
from django.core.signals import request_started

from tracjo.core import log as log_module
from tracjo.core.config import ConfigurationError, config
from tracjo.core.log import (
    LOG_LEVEL_ALIASES,
    LOG_LEVELS,
    LOG_TYPE_ALIASES,
    LOG_TYPES,
    LOGGER_NAME,
    LoggingSystem,
    handler_factory,
    logger_handler_factory,
    reset_log,
    setup_log,
    shutdown,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clean_logging():
    """Leave the ``tracjo`` logger as it was found."""
    reset_log()
    logger = logging.getLogger(LOGGER_NAME)
    level, handlers = logger.level, logger.handlers[:]
    yield
    reset_log()
    assert (logger.level, logger.handlers) == (level, handlers)


@pytest.fixture
def env_dir(settings, tmp_path):
    settings.TRACJO_ENV_DIR = tmp_path
    (tmp_path / "log").mkdir()
    return tmp_path


@pytest.fixture
def django_handler():
    """A handler standing for those of Django's ``LOGGING`` setting."""
    logger = logging.getLogger(LOGGER_NAME)
    handler = logging.NullHandler()
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)
    yield handler
    reset_log()
    logger.removeHandler(handler)
    logger.setLevel(level)


def set_config(**options):
    for name, value in options.items():
        config.set("logging", name, value)
    config.save()


def tracjo_logger():
    return logging.getLogger(LOGGER_NAME)


# -- logger_handler_factory


def test_logger_handler_factory_file(tmp_path):
    logfile = tmp_path / "test.log"
    logger, handler = logger_handler_factory(
        "file", str(logfile), "DEBUG", "tracjo.tests.factory"
    )
    try:
        assert logger is logging.getLogger("tracjo.tests.factory")
        assert logger.level == logging.DEBUG
        assert isinstance(handler, logging.FileHandler)
        assert handler not in logger.handlers
        assert handler.formatter._fmt == (
            "%(asctime)s Tracjo[%(module)s] %(levelname)s: %(message)s"
        )
        logger.addHandler(handler)
        logger.propagate = False
        logger.info("Hello %s", "wörld")
    finally:
        shutdown(logger)
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
    assert logger.handlers == []
    line = logfile.read_text(encoding="utf-8")
    assert line.endswith("Tracjo[test_log] INFO: Hello wörld\n")


def test_logger_handler_factory_types():
    logid = "tracjo.tests.factory"
    logger = logging.getLogger(logid)
    try:
        _logger, handler = logger_handler_factory("stderr", None, "WARN", logid)
        assert type(handler) is logging.StreamHandler
        assert handler.stream is sys.stderr
        assert handler.formatter.datefmt == "%X"
        assert logger.level == logging.WARNING

        _logger, handler = logger_handler_factory("none", None, "all", logid)
        assert isinstance(handler, logging.NullHandler)
        assert handler.formatter._fmt == "Tracjo[%(module)s] %(levelname)s: %(message)s"
        assert logger.level == logging.DEBUG

        _logger, handler = logger_handler_factory(
            "STDERR", None, "ERROR", logid, format="%(message)s"
        )
        assert type(handler) is logging.StreamHandler
        assert handler.formatter._fmt == "%(message)s"
    finally:
        logger.setLevel(logging.NOTSET)


def test_logger_handler_factory_invalid_level(tmp_path):
    logfile = tmp_path / "test.log"
    with pytest.raises(AssertionError, match="Unrecognized log level 'LOUD'"):
        logger_handler_factory("file", str(logfile), "loud", "tracjo.tests.factory")
    # the destination was not opened
    assert not logfile.exists()


def test_handler_factory_leaves_the_logger_alone(tmp_path):
    logger = tracjo_logger()
    level, handlers = logger.level, logger.handlers[:]
    handler = handler_factory("file", str(tmp_path / "test.log"))
    handler.close()
    assert (logger.level, logger.handlers) == (level, handlers)
    with pytest.raises(OSError):
        handler_factory("file", str(tmp_path / "missing" / "test.log"))


@pytest.mark.skipif(os.name != "posix", reason="syslog is for POSIX systems")
def test_handler_factory_syslog(monkeypatch):
    addresses = []
    monkeypatch.setattr(
        logging.handlers.SysLogHandler,
        "__init__",
        lambda self, address: (
            addresses.append(address) or logging.Handler.__init__(self)
        ),
    )
    for logtype in ("syslog", "unix"):
        handler = handler_factory(logtype)
        assert isinstance(handler, logging.handlers.SysLogHandler)
        assert handler.formatter._fmt == "Tracjo[%(module)s] %(levelname)s: %(message)s"
    assert addresses == ["/dev/log", "/dev/log"]


# -- the [logging] options


def test_options_defaults(env_dir):
    system = LoggingSystem()
    assert system.log_type == "none"
    assert system.log_file == "trac.log"
    assert system.log_level == "INFO"
    assert system.log_format == ""
    assert config.get("logging", "log_type") == "none"
    assert system.log_dir == os.path.realpath(env_dir / "log")
    assert system.log_file_path == os.path.join(system.log_dir, "trac.log")
    assert type(system).required


def test_options_choices():
    assert LOG_TYPES[0] == "none"
    assert set(LOG_TYPES) == {"none", "file", "stderr", "syslog", "eventlog"}
    assert LOG_TYPE_ALIASES == ("winlog", "nteventlog", "unix")
    assert set(LOG_LEVELS) == {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
    assert LOG_LEVEL_ALIASES == ("ALL", "WARN")
    option = type(LoggingSystem()).log_type
    assert "Logging facility to use." in option.doc

    config.set("logging", "log_type", "File")
    config.set("logging", "log_level", "warn")
    assert LoggingSystem().log_type == "file"
    assert LoggingSystem().log_level == "WARN"
    config.set("logging", "log_type", "bogus")
    with pytest.raises(ConfigurationError):
        _ = LoggingSystem().log_type


def test_log_file_path(env_dir, tmp_path):
    system = LoggingSystem()
    config.set("logging", "log_file", "sub/site.log")
    assert system.log_file_path == os.path.join(system.log_dir, "sub/site.log")
    absolute = str(tmp_path / "elsewhere.log")
    config.set("logging", "log_file", absolute)
    assert system.log_file_path == absolute
    assert system.get_log_file_path("x.log") == os.path.join(system.log_dir, "x.log")


def test_expand_log_format(env_dir):
    config.set("project", "name", "100% Project")
    system = LoggingSystem()
    assert system.expand_log_format("") == ""
    assert system.expand_log_format(None) is None
    assert system.expand_log_format(
        "($(thread)d) Tracjo[$(basename)s:$(module)s] $(levelname)s: $(message)s"
    ) == (f"(%(thread)d) Tracjo[{env_dir.name}:%(module)s] %(levelname)s: %(message)s")
    assert system.expand_log_format("$(path)s|$(project)s|%(message)s") == (
        f"{env_dir}|100%% Project|%(message)s"
    )


def test_create_logger_uses_the_format(env_dir):
    system = LoggingSystem()
    logger = tracjo_logger()
    level = logger.level
    try:
        got, handler = system.create_logger(
            "file", system.log_file_path, "ERROR", "$(project)s: $(message)s"
        )
        handler.close()
        assert got is logger
        assert logger.level == logging.ERROR
        assert handler.formatter._fmt == "My Project: %(message)s"
        assert handler not in logger.handlers
    finally:
        logger.setLevel(level)


# -- setup_log


def test_setup_log_none_leaves_logging_alone(django_handler):
    logger = tracjo_logger()
    state = (logger.level, logger.handlers[:], logger.propagate)
    assert setup_log() is False
    assert (logger.level, logger.handlers, logger.propagate) == state
    # the other options don't matter
    set_config(log_level="DEBUG", log_file="other.log")
    assert setup_log() is False
    assert (logger.level, logger.handlers, logger.propagate) == state


def test_setup_log_file(env_dir, django_handler):
    logger = tracjo_logger()
    set_config(log_type="file", log_level="DEBUG")
    assert setup_log() is True

    (handler,) = logger.handlers
    assert isinstance(handler, logging.FileHandler)
    assert handler.baseFilename == os.path.join(
        os.path.realpath(env_dir / "log"), "trac.log"
    )
    assert logger.level == logging.DEBUG
    logging.getLogger("tracjo.core.tests.something").debug("Recorded")
    handler.flush()
    lines = (env_dir / "log" / "trac.log").read_text().splitlines()
    assert "environment startup [Tracjo " in lines[0]
    assert lines[-1].endswith("Tracjo[test_log] DEBUG: Recorded")

    # Back to Django's configuration
    set_config(log_type="none")
    assert setup_log() is True
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING
    assert handler.stream is None  # closed


def test_setup_log_absolute_path_and_format(env_dir, tmp_path):
    logfile = tmp_path / "absolute.log"
    set_config(
        log_type="file",
        log_file=str(logfile),
        log_level="WARNING",
        log_format="[$(project)s] $(levelname)s $(message)s",
    )
    assert setup_log() is True
    logger = tracjo_logger()
    logger.info("Not recorded")
    logger.warning("Recorded")
    logger.handlers[0].flush()
    assert logfile.read_text() == "[My Project] WARNING Recorded\n"
    assert not (env_dir / "log" / "trac.log").exists()


def test_setup_log_applies_changes_only(env_dir, monkeypatch):
    calls = []
    apply = log_module._apply
    monkeypatch.setattr(log_module, "_apply", lambda: calls.append(1) or apply())
    logger = tracjo_logger()

    set_config(log_type="file")
    assert setup_log() is True
    assert len(calls) == 1
    (handler,) = logger.handlers

    # Nothing changed: the configuration is not even looked at.
    assert setup_log() is False
    assert setup_log() is False
    assert len(calls) == 1

    # Another option changed: the log file is not opened again.
    config.set("project", "name", "Renamed")
    config.save()
    assert setup_log() is False
    assert len(calls) == 2
    assert logger.handlers == [handler]

    # The logging options changed.
    set_config(log_level="ERROR", log_file="second.log")
    assert setup_log() is True
    assert len(calls) == 3
    (second,) = logger.handlers
    assert second is not handler
    assert handler.stream is None
    assert second.baseFilename.endswith("second.log")
    assert logger.level == logging.ERROR

    assert setup_log(force=True) is False
    assert len(calls) == 4


def test_setup_log_does_not_see_unsaved_changes(env_dir):
    logger = tracjo_logger()
    handlers = logger.handlers[:]
    setup_log()
    config.set("logging", "log_type", "file")
    assert setup_log() is False
    assert logger.handlers == handlers


def test_setup_log_stderr(django_handler):
    set_config(log_type="stderr", log_level="CRITICAL")
    assert setup_log() is True
    logger = tracjo_logger()
    (handler,) = logger.handlers
    assert type(handler) is logging.StreamHandler
    assert logger.level == logging.CRITICAL
    reset_log()
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING


def test_setup_log_invalid_file_keeps_django_logging(env_dir, django_handler, caplog):
    logger = tracjo_logger()
    set_config(log_type="file", log_file="missing/dir/trac.log", log_level="DEBUG")
    assert setup_log() is False
    assert "Logger configuration error" in caplog.text
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING
    caplog.clear()

    # The error is reported once, not at every request.
    assert setup_log() is False
    assert caplog.text == ""

    # A valid configuration is applied as soon as it is saved.
    set_config(log_file="trac.log")
    assert setup_log() is True
    assert isinstance(logger.handlers[0], logging.FileHandler)
    assert logger.level == logging.DEBUG


def test_setup_log_invalid_option_keeps_django_logging(django_handler, caplog):
    logger = tracjo_logger()
    set_config(log_type="bogus")
    assert setup_log() is False
    assert "Unable to set up logging" in caplog.text
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING


def test_invalid_log_level_raises_exception(django_handler, caplog):
    """An invalid ``log_level`` is a configuration error. Where Trac then
    refuses to open the environment, `setup_log` reports the error and
    keeps Django's logging, as for an invalid ``log_type``."""
    set_config(log_type="stderr", log_level="invalid")
    assert config.get("logging", "log_level") == "invalid"
    with pytest.raises(ConfigurationError):
        _ = LoggingSystem().log_level

    logger = tracjo_logger()
    assert setup_log() is False
    assert "Unable to set up logging" in caplog.text
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING


def test_setup_log_never_raises(monkeypatch, caplog):
    def fail():
        raise RuntimeError("no database")

    monkeypatch.setattr(config, "token", fail)
    assert setup_log() is False
    assert "Unable to set up logging" in caplog.text
    assert "no database" in caplog.text


def test_setup_log_on_request_started(env_dir, django_handler):
    """The options are applied when a request starts, and Django's
    logging is back once they say so."""
    logger = tracjo_logger()
    request_started.send(sender=None, environ={})
    assert logger.handlers == [django_handler]

    set_config(log_type="file")
    request_started.send(sender=None, environ={})
    (handler,) = logger.handlers
    assert isinstance(handler, logging.FileHandler)

    set_config(log_type="none")
    request_started.send(sender=None, environ={})
    assert logger.handlers == [django_handler]


def test_reset_log(env_dir, django_handler):
    logger = tracjo_logger()
    set_config(log_type="file")
    setup_log()
    reset_log()
    assert logger.handlers == [django_handler]
    assert logger.level == logging.WARNING
    # applied again by the next call
    assert setup_log() is True
    assert isinstance(logger.handlers[0], logging.FileHandler)
