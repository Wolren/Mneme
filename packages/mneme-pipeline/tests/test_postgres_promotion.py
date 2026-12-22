"""PostgreSQL integration check for promoting a paper extraction with provenance."""

from __future__ import annotations

import os
from urllib.parse import urlparse

import psycopg2
import pytest

from mneme.db.migrate import migrate
from mneme.pipeline.validate import process_extractions

DSN = os.environ.get("MNEME_TEST_PG_DSN")

pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set MNEME_TEST_PG_DSN to a disposable PostgreSQL test database",
)


def test_paper_promotion_records_source_and_updates_idempotently(monkeypatch):
    parts = urlparse(DSN)
    monkeypatch.setenv("MNEME_HOST", parts.hostname or "localhost")
    monkeypatch.setenv("MNEME_PORT", str(parts.port or 5432))
    monkeypatch.setenv("MNEME_DB", parts.path.lstrip("/"))
    monkeypatch.setenv("MNEME_USER", parts.username or "postgres")
    if parts.password:
        monkeypatch.setenv("MNEME_PASSWORD", parts.password)
    else:
        monkeypatch.delenv("MNEME_PASSWORD", raising=False)

    conn = psycopg2.connect(DSN)
    database = conn.get_dsn_parameters().get("dbname", "")
    assert "test" in database.lower(), "refusing to reset a non-test database"
    try:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
        conn.commit()
        migrate(conn)
        with conn.cursor() as cur:
            cur.execute("INSERT INTO substances (id, name, cid) VALUES ('cid:5761', 'LSD', 5761)")
            cur.execute("INSERT INTO targets (uniprot_id, gene, name) VALUES ('P28223', 'HTR2A', '5-HT2A')")
            cur.execute(
                "INSERT INTO papers (doi, pmid, title) VALUES ('10.1/pipeline', '999', 'Test paper') RETURNING id"
            )
            paper_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO extractions (paper_id, compound_original, target_original, metric_type) "
                "VALUES (%s, 'LSD', '5-HT2A', 'Ki') RETURNING id",
                (paper_id,),
            )
            db_id = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    extraction = {
        "db_id": db_id,
        "compound_original": "LSD",
        "target_original": "5-HT2A",
        "metric_type": "Ki",
        "value_original": 10.0,
        "unit_original": "nM",
        "resolved_target_id": "P28223",
        "resolved_substance_id": "cid:5761",
        "species_original": "human",
    }
    assert process_extractions(paper_id, [extraction]) == (1, 0, 0)
    assert process_extractions(paper_id, [extraction]) == (1, 0, 0)

    check = psycopg2.connect(DSN)
    try:
        with check.cursor() as cur:
            cur.execute(
                "SELECT source, source_record_id, study_key, source_url, evidence_tier "
                "FROM measurements WHERE source = '10.1/pipeline'"
            )
            rows = cur.fetchall()
        assert rows == [
            ("10.1/pipeline", f"extraction:{db_id}", "doi:10.1/pipeline", "https://doi.org/10.1/pipeline", "primary")
        ]
    finally:
        check.close()
