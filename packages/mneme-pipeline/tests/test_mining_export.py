"""Snapshot export tests: deterministic CSV, Parquet and manifest hashes."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from mneme.pipeline.mining.export import export_snapshot
from mneme.pipeline.mining.tabular import mine_tabular
from mneme.pipeline.mining.verifier import LLMVerifier, verify_observations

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


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_snapshot_files_and_manifest_are_deterministic(tmp_path):
    result = mine_tabular(FIXTURES / "receptor_affinity.csv", FIXTURES / "receptor_affinity.mapping.json")
    verifier = LLMVerifier(model="test-model", cache_dir=tmp_path / "cache", transport=_transport)
    observations, verifications = verify_observations(result.observations, verifier)
    first_dir = tmp_path / "out1"
    second_dir = tmp_path / "out2"
    first = export_snapshot(result.dataset, observations, result.skipped, first_dir, verifications=verifications)
    second = export_snapshot(result.dataset, observations, result.skipped, second_dir, verifications=verifications)
    root1 = first_dir / result.dataset.dataset_id
    root2 = second_dir / result.dataset.dataset_id
    assert first == second
    assert first["counts"] == {
        "total": 7,
        "skipped": 1,
        "verified": 7,
        "flagged": 0,
        "rejected": 0,
        "unverified": 0,
    }
    assert first["dataset"]["source_sha256"] == result.dataset.source_sha256
    assert first["verification"] == {"model": "test-model", "prompt_version": "verify-observation-v1"}
    for relative, info in first["files"].items():
        path1 = root1 / relative
        path2 = root2 / relative
        assert path1.exists() and path2.exists()
        assert _sha(path1) == info["sha256"]
        assert path1.stat().st_size == info["bytes"]
        assert _sha(path1) == _sha(path2), relative

    with open(root1 / "observations.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 7
    assert list(rows[0])[0] == "observation_id"
    with open(root1 / "verified_observations.csv", encoding="utf-8", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 7
    manifest = json.loads((root1 / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1"
    assert manifest["files"]["observations.parquet"]["bytes"] > 0


def test_unverified_snapshot_has_empty_verified_table(tmp_path):
    result = mine_tabular(FIXTURES / "receptor_affinity.csv", FIXTURES / "receptor_affinity.mapping.json")
    manifest = export_snapshot(result.dataset, result.observations, result.skipped, tmp_path)
    root = tmp_path / result.dataset.dataset_id
    assert manifest["counts"]["unverified"] == 7
    assert manifest["counts"]["verified"] == 0
    with open(root / "verified_observations.csv", encoding="utf-8", newline="") as handle:
        assert list(csv.DictReader(handle)) == []
    assert manifest["verification"] is None
