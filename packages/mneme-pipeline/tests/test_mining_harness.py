"""Harness subagent verification packet and verdict ingestion tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mneme.pipeline.mining import cli
from mneme.pipeline.mining.harness import (
    apply_verdicts,
    apply_verdicts_file,
    load_verdicts,
    write_verification_tasks,
)
from mneme.pipeline.mining.tabular import mine_tabular
from mneme.pipeline.mining.verifier import VerificationError

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _observations():
    return mine_tabular(FIXTURES / "receptor_affinity.csv", FIXTURES / "receptor_affinity.mapping.json").observations


def _verdict(observation_id: str, verification_id: str, **overrides):
    item = {
        "observation_id": observation_id,
        "verification_id": verification_id,
        "verdict": "verified",
        "confidence": 0.95,
        "issues": [],
        "corrected": None,
        "reason": "matches source row",
    }
    item.update(overrides)
    return item


def test_task_packet_is_deterministic_and_contains_evidence(tmp_path):
    observations = _observations()
    first = tmp_path / "tasks1.json"
    second = tmp_path / "tasks2.json"
    tasks = write_verification_tasks(first, observations)
    write_verification_tasks(second, observations)
    assert first.read_bytes() == second.read_bytes()
    assert len(tasks) == len(observations)
    packet = json.loads(first.read_text(encoding="utf-8"))
    assert packet["schema_version"] == "1"
    assert packet["response_schema"]["required"] == [
        "observation_id",
        "verdict",
        "confidence",
        "issues",
        "corrected",
        "reason",
    ]
    task = next(item for item in tasks if item["observation"]["value_raw"] == "12.5")
    assert task["observation_id"] == task["observation"]["observation_id"]
    assert task["source_evidence"]["cell"] == "D2"
    assert task["source_evidence"]["raw_row"]["compound"] == "Compound A"


def test_apply_verdicts_verifies_subset_and_leaves_missing_unverified(tmp_path):
    observations = _observations()
    tasks = write_verification_tasks(tmp_path / "tasks.json", observations)
    selected = [tasks[0], tasks[1]]
    verdicts = [_verdict(task["observation_id"], task["verification_id"]) for task in selected]
    verdict_path = tmp_path / "verdicts.jsonl"
    verdict_path.write_text("\n".join(json.dumps(item) for item in verdicts) + "\n", encoding="utf-8")
    assert len(load_verdicts(verdict_path)) == 2
    updated, results = apply_verdicts_file(observations, verdict_path, cache_dir=tmp_path / "cache")
    assert len(results) == 2
    assert all(result.cached is False for result in results)
    assert sum(1 for item in updated if item.verification_status == "verified") == 2
    assert sum(1 for item in updated if item.verification_status == "unverified") == len(observations) - 2
    assert len(list((tmp_path / "cache").glob("*.json"))) == 2


def test_apply_verdicts_policy_and_validation(tmp_path):
    observations = _observations()
    tasks = write_verification_tasks(tmp_path / "tasks.json", observations)
    task = tasks[0]
    flagged = _verdict(task["observation_id"], task["verification_id"], confidence=0.4)
    updated, _ = apply_verdicts(observations, [flagged])
    assert (
        next(item for item in updated if item.observation_id == task["observation_id"]).verification_status == "flagged"
    )

    rejected = _verdict(task["observation_id"], task["verification_id"], verdict="rejected")
    updated, _ = apply_verdicts(observations, [rejected])
    assert (
        next(item for item in updated if item.observation_id == task["observation_id"]).verification_status
        == "rejected"
    )

    with pytest.raises(VerificationError, match="unknown observations"):
        apply_verdicts(observations, [_verdict("obs_missing", "ver_missing")])
    with pytest.raises(VerificationError, match="duplicate verdict"):
        apply_verdicts(observations, [flagged, flagged])
    with pytest.raises(VerificationError, match="verification_id mismatch"):
        apply_verdicts(observations, [_verdict(task["observation_id"], "ver_wrong")])
    with pytest.raises(VerificationError):
        apply_verdicts(observations, [_verdict(task["observation_id"], task["verification_id"], verdict="maybe")])


def test_cli_harness_roundtrip(tmp_path, capsys):
    output_dir = tmp_path / "datasets"
    cache_dir = tmp_path / "cache"
    args = [
        "mine",
        "--input",
        str(FIXTURES / "receptor_affinity.csv"),
        "--mapping",
        str(FIXTURES / "receptor_affinity.mapping.json"),
        "--output-dir",
        str(output_dir),
        "--cache-dir",
        str(cache_dir),
    ]
    assert cli.main(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["verification"] == "pending"
    tasks_path = Path(summary["tasks"])
    packet = json.loads(tasks_path.read_text(encoding="utf-8"))
    assert len(packet["tasks"]) == 7
    verdicts_path = tmp_path / "verdicts.json"
    verdicts = [
        _verdict(task["observation_id"], task["verification_id"], model=task["model"]) for task in packet["tasks"]
    ]
    verdicts_path.write_text(json.dumps({"verdicts": verdicts}), encoding="utf-8")
    assert cli.main(args + ["--verdicts", str(verdicts_path)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["verification"] == "applied"
    assert summary["counts"]["verified"] == 7
    assert summary["counts"]["unverified"] == 0
    manifest = json.loads((Path(summary["output"]) / "manifest.json").read_text(encoding="utf-8"))
    assert "verification_tasks.json" in manifest["files"]
    assert "verified_observations.parquet" in manifest["files"]
