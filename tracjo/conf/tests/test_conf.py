import stat

import pytest
from django.core.exceptions import ImproperlyConfigured

from tracjo.conf.database import parse_database_url
from tracjo.conf.env import (
    SUBDIRECTORIES,
    create_env_dir,
    get_env_dir,
    read_secret_key,
    secret_key_path,
)


def test_sqlite_relative_path_is_inside_the_environment(tmp_path):
    db = parse_database_url("sqlite:db/tracjo.db", tmp_path)
    assert db["ENGINE"] == "django.db.backends.sqlite3"
    assert db["NAME"] == str(tmp_path / "db" / "tracjo.db")
    assert db["OPTIONS"]["transaction_mode"] == "IMMEDIATE"


def test_sqlite_absolute_paths(tmp_path):
    assert parse_database_url("sqlite:/var/db/t.db", tmp_path)["NAME"] == "/var/db/t.db"
    assert (
        parse_database_url("sqlite:///var/db/t.db", tmp_path)["NAME"] == "/var/db/t.db"
    )


def test_sqlite_memory_and_timeout(tmp_path):
    assert parse_database_url("sqlite::memory:", tmp_path) == {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
    db = parse_database_url("sqlite:db/t.db?timeout=20000", tmp_path)
    assert db["OPTIONS"]["timeout"] == 20.0


def test_postgres(tmp_path):
    db = parse_database_url(
        "postgres://joe:p%40ss@db.example.org:5433/trac?schema=tracjo&sslmode=require",
        tmp_path,
    )
    assert db == {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "trac",
        "USER": "joe",
        "PASSWORD": "p@ss",
        "HOST": "db.example.org",
        "PORT": "5433",
        "OPTIONS": {"options": "-c search_path=tracjo", "sslmode": "require"},
    }


def test_postgres_unix_socket(tmp_path):
    db = parse_database_url("postgresql://joe@/trac?host=/var/run/postgresql", tmp_path)
    assert db["HOST"] == "/var/run/postgresql"
    assert db["USER"] == "joe"
    assert db["PORT"] == ""
    assert db["OPTIONS"] == {}


def test_mysql(tmp_path):
    db = parse_database_url("mysql://joe:secret@localhost:3306/trac", tmp_path)
    assert db["ENGINE"] == "django.db.backends.mysql"
    assert db["NAME"] == "trac"
    assert db["PORT"] == "3306"
    assert db["OPTIONS"] == {"charset": "utf8mb4"}


@pytest.mark.parametrize("url", ["nonsense", "oracle://x/y", "postgres://localhost/"])
def test_invalid_connection_strings(url, tmp_path):
    with pytest.raises(ImproperlyConfigured):
        parse_database_url(url, tmp_path)


def test_get_env_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("TRACJO_ENV_DIR", str(tmp_path / "env"))
    assert get_env_dir() == (tmp_path / "env").resolve()
    monkeypatch.delenv("TRACJO_ENV_DIR")
    monkeypatch.chdir(tmp_path)
    assert get_env_dir() == (tmp_path / "tracjo-env").resolve()


def test_create_env_dir(tmp_path):
    env_dir = tmp_path / "env"
    assert read_secret_key(env_dir) is None

    created = create_env_dir(env_dir)
    for name in SUBDIRECTORIES:
        assert (env_dir / name).is_dir()
    assert (env_dir / "VERSION").read_text().startswith("Tracjo Environment")
    assert (env_dir / "README").exists()
    assert env_dir in created

    key = read_secret_key(env_dir)
    assert len(key) >= 50
    mode = stat.S_IMODE(secret_key_path(env_dir).stat().st_mode)
    assert mode == 0o600

    # running it again changes nothing
    assert create_env_dir(env_dir) == []
    assert read_secret_key(env_dir) == key
