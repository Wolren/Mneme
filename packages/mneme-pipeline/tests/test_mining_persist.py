"""PostgreSQL persistence integration test for mined datasets."""

from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg2
import pytest

from mneme.db.migrate import migrate
from mneme.pipeline.mining.export import export_snapshot
from mneme.pipeline.mining.persist import persist_dataset
from mneme.pipeline.mining.tabular import mine_tabular
from mneme.pipeline.mining.verifier import LLMVerifier, verify_observations

DSN = os.environ.get("MNEME_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set MNEME_TEST_PG_DSN to a disposable PostgreSQL test database",
)
FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _transport(messages):
    payload = json.loads(messages[-1]["content"])
    observation = payload["observation"]
    return json.dumps(
        {
            "observation_id": observation["observation_id"],
            "verdict": "verified",
            "confidence": 0.95,
            "issues": [],
            "corrected": None,
            "reason": "checked",
        }
    )


def test_persist_dataset_is_idempotent(tmp_path):
    conn = psycopg2.connect(DSN)
    try:
        database = conn.get_dsn_parameters().get("dbname", "")
        assert "test" in database.lower()
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
        conn.commit()
        migrate(conn)
        result = mine_tabular(FIXTURES / "receptor_affinity.csv", FIXTURES / "receptor_affinity.mapping.json")
        verifier = LLMVerifier(model="test-model", cache_dir=tmp_path / "cache", transport=_transport)
        observations, verifications = verify_observations(result.observations, verifier)
        manifest = export_snapshot(
            result.dataset, observations, result.skipped, tmp_path / "out", verifications=verifications
        )
        persist_dataset(conn, result.dataset, observations, verifications, manifest)
        persist_dataset(conn, result.dataset, observations, verifications, manifest)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM datasets")
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT count(*) FROM dataset_observations WHERE verification_status = 'verified'")
            assert cur.fetchone()[0] == 7
            cur.execute("SELECT count(*) FROM dataset_verifications")
            assert cur.fetchone()[0] == 7
            cur.execute("SELECT value_canonical, canonical_unit FROM dataset_observations WHERE value_raw = '12.5'")
            assert cur.fetchone() == (12.5, "nM")
    finally:
        conn.close()
