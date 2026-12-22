"""PostgreSQL integration checks for writer provenance and pooled Wikipedia rows."""

from __future__ import annotations

import os

import psycopg2
import pytest

from mneme.db.migrate import migrate
from mneme.ingest import writer
from mneme.ingest.base import SourceAdapter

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


class PrimaryAdapter(SourceAdapter):
    name = "bindingdb"
    version = "test"

    def records(self, path: str):
        yield {
            "cid": 5761,
            "name": "LSD",
            "uniprot": "P28223",
            "gene": "HTR2A",
            "target_name": "5-HT2A",
            "species": "human",
            "metric_type": "Ki",
            "relation": None,
            "value_nm": 10.0,
            "pki_value": 8.0,
            "method_type": "binding",
            "pmid": "12345",
            "doi": "https://doi.org/10.1/ABC.",
            "confidence": "medium",
            "upstream_source": "bindingdb",
            "source_record_id": "primary-record",
        }


class WikiAdapter(SourceAdapter):
    name = "wikipedia"
    version = "live"

    def records(self, path: str):
        yield {
            "cid": 5761,
            "name": "LSD",
            "uniprot": "P28223",
            "gene": "HTR2A",
            "target_name": "5-HT2A",
            "species": "unspecified",
            "metric_type": "Ki",
            "relation": None,
            "value_nm": 10.0,
            "pki_value": 8.0,
            "method_type": "curated",
            "pmid": "",
            "doi": None,
            "confidence": "medium",
            "upstream_source": "wikipedia",
            "evidence_tier": "pooled",
            "source_record_id": "wiki-record",
            "source_url": "https://en.wikipedia.org/w/index.php?title=LSD&oldid=123",
        }


class DoiOnlyAdapter(SourceAdapter):
    name = "bsa"
    version = "test"

    def records(self, path: str):
        yield {
            "cid": 5761,
            "name": "LSD",
            "uniprot": "P28223",
            "gene": "HTR2A",
            "target_name": "5-HT2A",
            "species": "human",
            "metric_type": "EC50",
            "relation": None,
            "value_nm": 10.0,
            "pki_value": 8.0,
            "emax": None,
            "method_type": "functional",
            "assay_type": "cAMP accumulation",
            "action_type": "agonist",
            "signaling_pathway": "Gi/o",
            "pmid": "",
            "doi": "10.1002/example",
            "upstream_source": "bsa",
            "source_record_id": "doi-only-record",
        }


def test_writer_persists_provenance_and_keeps_wikipedia_pooled():
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
        conn.commit()
        migrate(conn)

        primary = writer.load(PrimaryAdapter(), "unused", conn=conn)
        wiki = writer.load(WikiAdapter(), "unused", conn=conn)
        assert primary["written"] == 1
        assert wiki["written"] == 1

        with conn.cursor() as cur:
            cur.execute(
                "SELECT source, source_record_id, study_key, source_url, evidence_tier, source_priority "
                "FROM measurements ORDER BY source"
            )
            rows = cur.fetchall()
        assert rows == [
            ("bindingdb", "primary-record", "doi:10.1/abc", "https://doi.org/10.1/abc", "primary", 2),
            (
                "wikipedia",
                "wiki-record",
                "source:wikipedia:wiki-record",
                "https://en.wikipedia.org/w/index.php?title=LSD&oldid=123",
                "pooled",
                99,
            ),
        ]
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM v_canonical_affinity WHERE representative_source = 'wikipedia'")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM v_pooled_observations")
            assert cur.fetchone()[0] == 1
    finally:
        conn.close()


def test_writer_creates_paper_and_assay_for_doi_only_record():
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
        conn.commit()
        migrate(conn)

        summary = writer.load(DoiOnlyAdapter(), "unused", conn=conn)
        assert summary["written"] == 1
        with conn.cursor() as cur:
            cur.execute("SELECT pmid, doi FROM papers")
            assert cur.fetchall() == [(None, "10.1002/example")]
            cur.execute(
                "SELECT a.method_type, a.source, a.source_id, m.evidence_tier "
                "FROM assays a JOIN measurements m ON m.assay_id = a.id"
            )
            assert cur.fetchall() == [("functional", "bsa", "cAMP accumulation", "primary")]
    finally:
        conn.close()
