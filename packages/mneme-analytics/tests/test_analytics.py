"""Analytics outputs follow MNEME_DATA_DIR and escape connection strings."""

from mneme.analytics import analytics, audit, export_journal


def test_analytics_paths_use_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("MNEME_DATA_DIR", str(tmp_path))
    assert analytics.analytics_db_path() == tmp_path / "analytics" / "mneme_analytics.duckdb"
    assert analytics.exports_dir() == tmp_path / "exports"


def test_attach_sql_escapes_quotes():
    sql = analytics._attach_sql("host=localhost password=a'b")
    assert sql == "ATTACH 'host=localhost password=a''b' AS pg_db (TYPE postgres)"


def test_audit_and_export_modules_expose_entrypoints():
    assert callable(audit.main)
    assert callable(export_journal.main)
    assert "v_canonical_affinity" in export_journal.QUERY
