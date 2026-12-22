"""Database settings and packaged migrations can be inspected without a server."""

from mneme.db.config import connection_config, connection_dsn
from mneme.db.migrate import _migration_files


def test_connection_config_reads_environment(monkeypatch):
    monkeypatch.setenv("MNEME_HOST", "db.internal")
    monkeypatch.setenv("MNEME_PORT", "6543")
    monkeypatch.setenv("MNEME_DB", "mneme_test")
    monkeypatch.setenv("MNEME_USER", "mneme")
    monkeypatch.setenv("MNEME_PASSWORD", "example-password")

    assert connection_config() == {
        "host": "db.internal",
        "port": 6543,
        "dbname": "mneme_test",
        "user": "mneme",
        "password": "example-password",
    }


def test_connection_config_omits_unset_password(monkeypatch):
    monkeypatch.delenv("MNEME_PASSWORD", raising=False)
    assert "password" not in connection_config()


def test_connection_dsn_uses_environment(monkeypatch):
    monkeypatch.setenv("MNEME_HOST", "db.internal")
    monkeypatch.setenv("MNEME_DB", "mneme_test")
    monkeypatch.setenv("MNEME_USER", "mneme")
    monkeypatch.setenv("MNEME_PASSWORD", "example-password")

    dsn = connection_dsn()
    assert "host=db.internal" in dsn
    assert "dbname=mneme_test" in dsn
    assert "user=mneme" in dsn
    assert "password=example-password" in dsn


def test_migrations_are_packaged_in_order():
    names = [entry.name for entry in _migration_files()]
    assert names[0] == "000_schema.sql"
    assert names[-1] == "010_provenance_and_study_keys.sql"
    assert names == sorted(names)
