"""PostgreSQL integration checks for the full migration chain and 010 backfill."""

from __future__ import annotations

import hashlib
import math
import os

import psycopg2
import pytest

from mneme.db.migrate import _migration_files, get_version, migrate

DSN = os.environ.get("MNEME_TEST_PG_DSN")

pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set MNEME_TEST_PG_DSN to a disposable PostgreSQL test database",
)


def _connect():
    conn = psycopg2.connect(DSN)
    database = conn.get_dsn_parameters().get("dbname", "")
    assert "test" in database.lower(), "refusing to reset a non-test database"
    return conn


def _reset(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE")
        cur.execute("CREATE SCHEMA public")
    conn.commit()


def _apply_files(conn, files) -> None:
    with conn.cursor() as cur:
        for path in files:
            sql = path.read_text(encoding="utf-8")
            cur.execute(sql)
            cur.execute(
                "INSERT INTO _migrations (filename, checksum) VALUES (%s, %s)",
                (path.name, hashlib.sha256(sql.encode("utf-8")).hexdigest()),
            )
            conn.commit()


def _insert_measurement(
    cur,
    *,
    target: str,
    metric: str = "Ki",
    value: float | None = 10.0,
    emax: float | None = None,
    source: str,
    record_id: str | None,
    tier: str,
    doi: str | None = None,
    species: str = "human",
) -> None:
    pki = None if value is None else 9.0 - math.log10(value)
    cur.execute(
        """
        INSERT INTO measurements
            (substance_id, target_id, metric_type, value_nm, pki_value, emax, species,
             source, source_priority, pmid, doi, confidence, upstream_source,
             source_record_id, evidence_tier)
        VALUES ('cid:1', %s, %s, %s, %s, %s, %s, %s, %s, '', %s, 'medium', %s, %s, %s)
        """,
        (
            target,
            metric,
            value,
            pki,
            emax,
            species,
            source,
            99 if tier == "pooled" else 2,
            doi,
            source,
            record_id,
            tier,
        ),
    )


def test_migrations_apply_from_scratch():
    conn = _connect()
    try:
        _reset(conn)
        migrate(conn)
        applied = get_version(conn)
        expected = [path.name for path in _migration_files()]
        assert applied == set(expected)
        with conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.views WHERE table_schema = 'public'")
            views = {row[0] for row in cur.fetchall()}
        assert {
            "v_canonical_affinity",
            "v_measurement_conflicts",
            "v_wikipedia_unmatched",
            "v_wikipedia_unmatched_emax",
            "v_pooled_observations",
        } <= views
    finally:
        conn.close()


def test_upgrade_010_backfills_provenance_and_dedups_views():
    conn = _connect()
    try:
        _reset(conn)
        get_version(conn)
        files = _migration_files()
        _apply_files(conn, [path for path in files if path.name < "010"])
        with conn.cursor() as cur:
            cur.execute("INSERT INTO substances (id, name, cid) VALUES ('cid:1', 'LSD', 1)")
            cur.execute(
                "INSERT INTO targets (uniprot_id, gene, name) VALUES "
                "('P28223', 'HTR2A', '5-HT2A'), ('P14416', 'DRD2', 'D2')"
            )
            _insert_measurement(
                cur,
                target="P28223",
                source="bindingdb",
                record_id="b1",
                tier="primary",
                doi="https://doi.org/10.1/ABC.",
            )
            _insert_measurement(
                cur,
                target="P28223",
                source="chembl",
                record_id="c1",
                tier="primary",
                doi="10.1/abc",
            )
            _insert_measurement(
                cur,
                target="P28223",
                value=1000.0,
                source="bindingdb",
                record_id="b2",
                tier="primary",
                doi="10.1/other",
            )
            _insert_measurement(
                cur,
                target="P28223",
                source="wikipedia",
                record_id="w1",
                tier="pooled",
            )
            _insert_measurement(
                cur,
                target="P28223",
                value=12.0,
                source="wikipedia",
                record_id=None,
                tier="pooled",
            )
            _insert_measurement(
                cur,
                target="P14416",
                value=100.0,
                source="wikipedia",
                record_id="w2",
                tier="pooled",
            )
            _insert_measurement(
                cur,
                target="P28223",
                metric="Emax",
                value=None,
                emax=80.0,
                source="chembl",
                record_id="e1",
                tier="primary",
                doi="10.1/shared",
            )
            _insert_measurement(
                cur,
                target="P28223",
                metric="Emax",
                value=None,
                emax=90.0,
                source="wikipedia",
                record_id="e2",
                tier="pooled",
            )
            _insert_measurement(
                cur,
                target="P14416",
                metric="Emax",
                value=None,
                emax=70.0,
                source="wikipedia",
                record_id="e3",
                tier="pooled",
            )
        conn.commit()

        migrate(conn)
        assert "010_provenance_and_study_keys.sql" in get_version(conn)

        with conn.cursor() as cur:
            cur.execute("SELECT source, source_record_id, study_key, source_url FROM measurements ORDER BY id")
            rows = cur.fetchall()
        assert rows[0] == ("bindingdb", "b1", "doi:10.1/abc", "https://doi.org/10.1/abc")
        assert rows[1] == ("chembl", "c1", "doi:10.1/abc", "https://doi.org/10.1/abc")
        assert rows[2] == ("bindingdb", "b2", "doi:10.1/other", "https://doi.org/10.1/other")
        assert rows[3] == ("wikipedia", "w1", "source:wikipedia:w1", None)
        assert rows[4][0:3] == ("wikipedia", "legacy:5", "source:wikipedia:legacy:5")
        assert rows[6] == ("chembl", "e1", "doi:10.1/shared", "https://doi.org/10.1/shared")

        with conn.cursor() as cur:
            cur.execute(
                "SELECT value_nm, representative_source, row_count, source_count, study_count, "
                "representative_source_url FROM v_canonical_affinity "
                "WHERE target_id = 'P28223' AND metric_type = 'Ki' ORDER BY value_nm"
            )
            canonical = cur.fetchall()
            assert canonical == [
                (10.0, "bindingdb", 2, 2, 1, "https://doi.org/10.1/abc"),
                (1000.0, "bindingdb", 1, 1, 1, "https://doi.org/10.1/other"),
            ]

            cur.execute(
                "SELECT source_count, row_count, pki_spread FROM v_measurement_conflicts "
                "WHERE target_id = 'P28223' AND metric_type = 'Ki'"
            )
            assert cur.fetchone() == (2, 3, 2.0)

            cur.execute(
                "SELECT source_count, measurement_count FROM v_cross_source_consistency "
                "WHERE gene = 'HTR2A' AND metric_type = 'Ki'"
            )
            assert cur.fetchone() == (2, 3)

            cur.execute("SELECT target_id, value_nm FROM v_wikipedia_unmatched")
            assert cur.fetchall() == [("P14416", 100.0)]
            cur.execute("SELECT target_id, emax FROM v_wikipedia_unmatched_emax")
            assert cur.fetchall() == [("P14416", 70.0)]

        with conn.cursor() as cur:
            with pytest.raises(psycopg2.errors.CheckViolation):
                cur.execute(
                    "INSERT INTO measurements "
                    "(substance_id, target_id, metric_type, value_nm, source, source_record_id, study_key) "
                    "VALUES ('cid:1', 'P28223', 'Ki', 5, '   ', 'bad', 'source:bad')"
                )
        conn.rollback()
    finally:
        conn.close()
