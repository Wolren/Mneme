"""Behavioural checks for primary versus pooled evidence in migration 009 views."""

import math
import re
from importlib import resources

import duckdb
import pytest

from mneme.analytics import export_journal

VIEW_NAMES = (
    "v_canonical_affinity",
    "v_measurement_conflicts",
    "v_cross_source_consistency",
    "v_cross_source_outliers",
    "v_best_affinity",
    "v_pooled_observations",
    "v_wikipedia_unmatched",
    "v_wikipedia_unmatched_emax",
)


def _migration_sql() -> str:
    return resources.files("mneme.db").joinpath("migrations", "009_evidence_tiers.sql").read_text(encoding="utf-8")


def _view_sql(name: str) -> str:
    match = re.search(
        rf"CREATE (?:OR REPLACE )?VIEW {name} AS\b.*?;",
        _migration_sql(),
        re.DOTALL,
    )
    assert match is not None, f"missing view {name}"
    return match.group(0)


def _add(
    conn,
    row_id: int,
    *,
    target: str = "P28223",
    metric: str = "Ki",
    value: float | None = 10.0,
    emax: float | None = None,
    source: str = "bindingdb",
    tier: str = "primary",
    species: str | None = "human",
    confidence: str = "medium",
) -> None:
    pki = None if value is None else 9.0 - math.log10(value)
    priority = 99 if tier == "pooled" else {"bindingdb": 2, "chembl": 2}.get(source, 5)
    conn.execute(
        """
        INSERT INTO measurements VALUES (
            ?, 'cid:1', ?, NULL, ?, NULL, ?, ?, NULL, NULL, ?, NULL, NULL,
            ?, NULL, ?, ?, '', NULL, ?, ?, ?, ?
        )
        """,
        [
            row_id,
            target,
            metric,
            value,
            pki,
            emax,
            species,
            source,
            priority,
            confidence,
            source,
            f"record-{row_id}",
            tier,
        ],
    )


@pytest.fixture
def evidence_db():
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE substances (id VARCHAR, name VARCHAR, cid INTEGER, smiles VARCHAR, "
        "inchikey VARCHAR, mw DOUBLE, source VARCHAR)"
    )
    conn.execute(
        "CREATE TABLE targets (uniprot_id VARCHAR, gene VARCHAR, name VARCHAR, family VARCHAR, species VARCHAR)"
    )
    conn.execute(
        "CREATE TABLE assays (id INTEGER, method_type VARCHAR, readout_technology VARCHAR, "
        "assay_category VARCHAR, radioligand VARCHAR, cell_type VARCHAR, assay_description VARCHAR)"
    )
    conn.execute(
        """
        CREATE TABLE measurements (
            id INTEGER, substance_id VARCHAR, target_id VARCHAR, assay_id INTEGER,
            metric_type VARCHAR, relation VARCHAR, value_nm DOUBLE, pki_value DOUBLE,
            action_type VARCHAR, signaling_pathway VARCHAR, emax DOUBLE, hill_slope DOUBLE,
            n_value INTEGER, species VARCHAR, tissue VARCHAR, source VARCHAR,
            source_priority INTEGER, pmid VARCHAR, doi VARCHAR, confidence VARCHAR,
            upstream_source VARCHAR, source_record_id VARCHAR, evidence_tier VARCHAR
        )
        """
    )
    for name in VIEW_NAMES:
        conn.execute(_view_sql(name))
    conn.execute("INSERT INTO substances VALUES ('cid:1', 'LSD', 1, NULL, NULL, 323.4, 'test')")
    conn.execute(
        "INSERT INTO targets VALUES "
        "('P28223', 'HTR2A', '5-HT2A', '5-HT receptor', 'human'), "
        "('P14416', 'DRD2', 'D2', 'Dopamine receptor', 'human')"
    )
    _add(conn, 1, value=10.0, source="bindingdb", tier="primary", species="human")
    _add(conn, 2, value=10.0, source="chembl", tier="primary", species="human")
    _add(conn, 3, value=10.0, source="wikipedia", tier="pooled", species="human")
    _add(conn, 4, value=12.0, source="wikipedia", tier="pooled", species=None)
    _add(conn, 5, value=50.0, source="wikipedia", tier="pooled", species="rat")
    _add(conn, 6, target="P14416", value=100.0, source="wikipedia", tier="pooled", species="human")
    _add(conn, 7, target="P14416", value=105.0, source="wikipedia", tier="pooled", species="human")
    _add(conn, 8, metric="Emax", value=None, emax=80.0, source="chembl", tier="primary", species="human")
    _add(conn, 9, metric="Emax", value=None, emax=90.0, source="wikipedia", tier="pooled", species=None)
    _add(
        conn,
        10,
        target="P14416",
        metric="Emax",
        value=None,
        emax=70.0,
        source="wikipedia",
        tier="pooled",
        species="human",
    )
    yield conn
    conn.close()


def test_canonical_view_contains_primary_rows_only(evidence_db):
    rows = evidence_db.execute(
        "SELECT representative_source, row_count, source_count FROM v_canonical_affinity"
    ).fetchall()
    assert rows == [("bindingdb", 2, 2)]
    sources = {row[0] for row in evidence_db.execute("SELECT DISTINCT source FROM v_best_affinity").fetchall()}
    assert sources == {"bindingdb", "chembl"}


def test_conflict_and_consistency_views_ignore_pooled_wikipedia(evidence_db):
    assert evidence_db.execute("SELECT count(*) FROM v_measurement_conflicts").fetchone()[0] == 0
    assert evidence_db.execute(
        "SELECT source_count, measurement_count FROM v_cross_source_consistency WHERE metric_type = 'Ki'"
    ).fetchone() == (2, 2)
    assert {
        row[0] for row in evidence_db.execute("SELECT DISTINCT source FROM v_cross_source_outliers").fetchall()
    } == {"bindingdb", "chembl"}

    _add(evidence_db, 99, value=10000.0, source="wikipedia", tier="pooled", species="human")
    assert evidence_db.execute("SELECT count(*) FROM v_measurement_conflicts").fetchone()[0] == 0

    _add(evidence_db, 98, value=1000.0, source="chembl", tier="primary", species="human")
    row = evidence_db.execute("SELECT source_count, row_count, pki_spread FROM v_measurement_conflicts").fetchone()
    assert row[0] == 2
    assert row[1] == 3
    assert row[2] == pytest.approx(2.0)


def test_pooled_observations_stay_out_of_canonical_view(evidence_db):
    count = evidence_db.execute("SELECT count(*) FROM v_pooled_observations").fetchone()[0]
    assert count == 7
    assert (
        evidence_db.execute("SELECT count(*) FROM v_pooled_observations WHERE evidence_tier <> 'pooled'").fetchone()[0]
        == 0
    )


def test_wikipedia_unmatched_keeps_only_gaps_and_dedupes_clusters(evidence_db):
    rows = evidence_db.execute(
        """
        SELECT target_id, species, metric_type, value_nm, representative_source
        FROM v_wikipedia_unmatched
        ORDER BY target_id, species
        """
    ).fetchall()
    assert rows == [
        ("P14416", "human", "Ki", 100.0, "wikipedia"),
        ("P28223", "rat", "Ki", 50.0, "wikipedia"),
    ]

    _add(evidence_db, 97, value=60.0, source="bindingdb", tier="primary", species="rat")
    rows = evidence_db.execute("SELECT target_id, species, value_nm FROM v_wikipedia_unmatched").fetchall()
    assert rows == [("P14416", "human", 100.0)]


def test_wikipedia_emax_gaps_respect_primary_coverage(evidence_db):
    rows = evidence_db.execute(
        "SELECT target_id, species, emax FROM v_wikipedia_unmatched_emax ORDER BY target_id"
    ).fetchall()
    assert rows == [("P14416", "human", 70.0)]


def test_export_queries_read_primary_and_wikipedia_views_separately(evidence_db):
    canonical = evidence_db.execute(export_journal.QUERY).fetchall()
    assert len(canonical) == 1
    assert canonical[0][13] == "bindingdb"

    primary_emax = evidence_db.execute(export_journal.EMAX_QUERY).fetchall()
    assert len(primary_emax) == 1
    assert primary_emax[0][6] == 80.0
    assert primary_emax[0][7] == "chembl"

    wikipedia = evidence_db.execute(export_journal.WIKIPEDIA_QUERY).fetchall()
    assert {row[4] for row in wikipedia} == {"P14416", "P28223"}
    assert {row[13] for row in wikipedia} == {"wikipedia"}

    wikipedia_emax = evidence_db.execute(export_journal.WIKIPEDIA_EMAX_QUERY).fetchall()
    assert len(wikipedia_emax) == 1
    assert wikipedia_emax[0][4] == "P14416"
    assert wikipedia_emax[0][6] == 70.0
