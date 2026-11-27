import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracjo.conf.env import SUBDIRECTORIES
from tracjo.core.config import Option, config
from tracjo.core.management.console import TracjoAdmin
from tracjo.core.models import ConfigOption, System
from tracjo.core.signals import environment_created
from tracjo.core.sysinfo import get_system_info

pytestmark = pytest.mark.django_db


def run(*args):
    out = io.StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


# -- config (Trac's test_config_* console tests)


def test_config_get():
    config.set("project", "name", "Test project")
    config.save()
    assert run("config", "get", "project", "name") == "Test project\n"


def test_config_get_default_of_registered_option():
    assert ("project", "name") in Option.registry
    assert run("config", "get", "project", "name") == "My Project\n"


def test_config_get_missing_option():
    with pytest.raises(CommandError, match="Option 'nope' doesn't exist in section"):
        run("config", "get", "project", "nope")


def test_config_set():
    assert run("config", "set", "project", "name", "Changed") == ""
    assert config.get("project", "name") == "Changed"
    assert ConfigOption.objects.get(section="project", name="name").value == "Changed"


def test_config_set_component_stores_its_defaults():
    run("config", "set", "components", "tracjo.core.project.*", "enabled")
    values = {(o.section, o.name): o.value for o in ConfigOption.objects.all()}
    assert values["components", "tracjo.core.project.*"] == "enabled"
    assert values["project", "name"] == "My Project"


def test_config_remove_option():
    run("config", "set", "project", "name", "Changed")
    assert run("config", "remove", "project", "name") == ""
    assert not config.has_option("project", "name", defaults=False)


def test_config_remove_missing_option_raises_error():
    with pytest.raises(
        CommandError, match="Option 'bar' doesn't exist in section 'project'"
    ):
        run("config", "remove", "project", "bar")
    # Trac's case: the section doesn't exist either, and is not created.
    assert "section1" not in config
    with pytest.raises(
        CommandError, match="Option 'no_exists' doesn't exist in section 'section1'"
    ):
        run("config", "remove", "section1", "no_exists")
    assert "section1" not in config


def test_config_remove_all_options_for_section():
    """Removing the last option of a section removes the section."""
    config.set("section1", "opt1", "val1")
    config.set("section1", "opt2", "val2")
    config.save()
    assert "section1" in config
    assert run("config", "remove", "section1", "opt1") == ""
    assert run("config", "remove", "section1", "opt2") == ""
    assert "section1" not in config


def test_config_remove_section():
    run("config", "set", "section", "one", "1")
    run("config", "set", "section", "two", "2")
    run("config", "remove", "section")
    assert "section" not in config
    assert not ConfigOption.objects.filter(section="section").exists()


def test_config_remove_missing_section_raises_error():
    with pytest.raises(CommandError, match="Section 'nope' doesn't exist"):
        run("config", "remove", "nope")
    assert "nope" not in config


def complete_command(*args):
    """The completions that the console offers for `args`."""
    return TracjoAdmin(stdout=io.StringIO()).complete_command(list(args))


def test_config_set_complete_section():
    """Tab complete on a configuration section."""
    # Empty sections are included.
    output = complete_command("config", "set", "")
    assert "components" in output
    assert "project" in output
    assert "foo-section" not in output

    # Sections not defined in registry are included.
    config.set("foo-section", "bar-option", "1")
    config.save()
    output = complete_command("config", "set", "")
    assert "foo-section" in output


def test_config_set_complete_option():
    """Tab complete on a configuration option."""
    output = complete_command("config", "set", "project", "")
    assert sorted(output) == [
        "admin",
        "admin_trac_url",
        "descr",
        "footer",
        "icon",
        "name",
        "url",
    ]

    # Options not defined in registry are included.
    config.set("project", "bar-option", "1")
    config.save()
    output = complete_command("config", "set", "project", "")
    assert "bar-option" in output


# -- initenv


@pytest.fixture
def env_dir(tmp_path, settings):
    settings.TRACJO_ENV_DIR = tmp_path / "env"
    return settings.TRACJO_ENV_DIR


@pytest.fixture
def created_signals():
    received = []

    def receiver(sender, default_data, **kwargs):
        received.append(default_data)

    environment_created.connect(receiver)
    yield received
    environment_created.disconnect(receiver)


def test_initenv(env_dir, created_signals):
    output = run("initenv", "My Tracker")
    assert "Environment created" in output
    for name in SUBDIRECTORIES:
        assert (env_dir / name).is_dir()
    assert (env_dir / "conf" / "secret_key").exists()
    assert created_signals == [True]
    assert config.get("project", "name") == "My Tracker"
    assert System.objects.filter(name="environment_created").exists()


def test_initenv_is_run_only_once(env_dir, created_signals):
    run("initenv")
    output = run("initenv", "Renamed")
    assert "already initialized" in output
    assert created_signals == [True]
    assert config.get("project", "name") == "My Project"


def test_initenv_no_default_data(env_dir, created_signals):
    run("initenv", "--no-default-data")
    assert created_signals == [False]


def test_initenv_help_says_the_wiki_pages_are_installed_all_the_same():
    # As in Trac, --no-default-data leaves the default wiki pages in.
    out = io.StringIO()
    TracjoAdmin(stdout=out).onecmd("help initenv")
    assert "versions and reports; the default wiki pages are installed" in " ".join(
        out.getvalue().split()
    )


# -- system information


def test_system_info():
    info = get_system_info()
    names = [name for name, version in info]
    assert names[0] == "Tracjo"
    assert {"Python", "Django", "SQLite"} <= set(names)
    assert all(version for name, version in info)
