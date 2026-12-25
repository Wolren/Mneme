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
    assert "m.evidence_tier = 'primary'" in export_journal.EMAX_QUERY
    assert "v_wikipedia_unmatched" in export_journal.WIKIPEDIA_QUERY
    assert "v_wikipedia_unmatched_emax" in export_journal.WIKIPEDIA_EMAX_QUERY
    assert "paper_mining" in export_journal.PAPER_QUERY


def test_analytics_views_keep_primary_and_wikipedia_gaps_separate():
    assert analytics.ANALYTICS_SQL.count("m.evidence_tier = 'primary'") == 4
    assert "COUNT(DISTINCT m.study_key)" in analytics.ANALYTICS_SQL
    assert "v_wikipedia_gaps" in analytics.ANALYTICS_SQL


def test_export_bucket_for_primary_measurement_excludes_wikipedia():
    row = (
        "cid:1",
        1,
        "LSD",
        None,
        "P28223",
        "5-HT2A",
        "HTR2A",
        "human",
        "Ki",
        "agonist",
        10.0,
        None,
        None,
        "bindingdb",
        "bindingdb",
        "bindingdb",
        "123",
        "10.1/x",
        1,
    )
    buckets = [bucket for bucket, _ in export_journal.records_for(row)]
    assert buckets == ["bindingdbData"]


def test_export_bucket_for_pooled_wikipedia_measurement():
    row = (
        "cid:1",
        1,
        "LSD",
        None,
        "P14416",
        "D2",
        "DRD2",
        "human",
        "Ki",
        None,
        100.0,
        None,
        None,
        "wikipedia",
        "wikipedia",
        "wikipedia",
        "",
        None,
        1,
    )
    records = export_journal.records_for(row)
    assert records == [
        (
            "wikipediaData",
            {
                "targetName": "D2",
                "species": "human",
                "kiNM": 100.0,
                "ec50NM": None,
                "ic50NM": None,
            },
        )
    ]


def test_export_records_carry_source_url_when_available():
    row = (
        "cid:1",
        1,
        "LSD",
        None,
        "P14416",
        "D2",
        "DRD2",
        "human",
        "Ki",
        None,
        100.0,
        None,
        None,
        "wikipedia",
        "wikipedia",
        "wikipedia",
        "",
        None,
        1,
        "https://en.wikipedia.org/w/index.php?title=LSD&oldid=123",
    )
    record = export_journal.records_for(row)[0][1]
    assert record["sourceUrl"] == "https://en.wikipedia.org/w/index.php?title=LSD&oldid=123"


def test_export_bucket_for_verified_paper_mining_measurement():
    row = (
        "cid:5761",
        5761,
        "LSD",
        None,
        "P28223",
        "5-HT2A",
        "HTR2A",
        "human",
        "Ki",
        "agonist",
        10.0,
        None,
        None,
        "paper_mining",
        "paper_mining",
        "paper_mining",
        "123",
        "10.1/example",
        1,
        "https://doi.org/10.1/example",
    )
    records = export_journal.records_for(row)
    assert records == [
        (
            "mnemeData",
            {
                "targetName": "5-HT2A",
                "targetId": "P28223",
                "gene": "HTR2A",
                "species": "human",
                "type": "Ki",
                "value": 10.0,
                "units": "nM",
                "relation": None,
                "action": "agonist",
                "pmid": "123",
                "doi": "10.1/example",
                "source": "MNEME",
                "sourceUrl": "https://doi.org/10.1/example",
            },
        )
    ]
