"""Subagent-friendly verification task packets and verdict ingestion."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .models import Observation, VerificationResult
from .tabular import canonical_json, sha256_bytes
from .verifier import (
    PROMPT_VERSION,
    VerificationError,
    apply_verification,
    parse_verification_response,
    verification_identity,
    verification_payload,
)

DEFAULT_HARNESS_MODEL = "harness-subagent"

RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["observation_id", "verdict", "confidence", "issues", "corrected", "reason"],
    "properties": {
        "observation_id": {"type": "string"},
        "verdict": {"enum": ["verified", "flagged", "rejected"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "issues": {"type": "array", "items": {"type": "string"}},
        "corrected": {"type": ["object", "null"]},
        "reason": {"type": "string"},
    },
}


def verification_task(
    observation: Observation, model: str = DEFAULT_HARNESS_MODEL, prompt_version: str = PROMPT_VERSION
) -> dict[str, Any]:
    """Build one self-contained task for a harness subagent."""
    payload = verification_payload(observation)
    input_hash = sha256_bytes(canonical_json(payload).encode())
    verification_id, _cache_key = verification_identity(model, prompt_version, input_hash)
    return {
        "observation_id": observation.observation_id,
        "verification_id": verification_id,
        "input_hash": input_hash,
        "model": model,
        "prompt_version": prompt_version,
        "observation": payload["observation"],
        "source_evidence": payload["source_evidence"],
    }


def write_verification_tasks(
    path: str | Path,
    observations: list[Observation],
    *,
    model: str = DEFAULT_HARNESS_MODEL,
    prompt_version: str = PROMPT_VERSION,
) -> list[dict[str, Any]]:
    """Write deterministic verification tasks for subagent review."""
    tasks = [
        verification_task(observation, model=model, prompt_version=prompt_version)
        for observation in sorted(observations, key=lambda item: item.observation_id)
    ]
    packet = {
        "schema_version": "1",
        "prompt_version": prompt_version,
        "model": model,
        "response_schema": RESPONSE_SCHEMA,
        "tasks": tasks,
    }
    Path(path).write_text(
        json.dumps(packet, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return tasks


def load_verdicts(path: str | Path) -> list[dict[str, Any]]:
    """Load verdicts from JSONL or a JSON list or {verdicts: [...]} object."""
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        verdicts = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as error:
                raise VerificationError(f"invalid JSON on verdict line {line_number}: {error}") from error
            if not isinstance(item, dict):
                raise VerificationError(f"verdict line {line_number} must be an object")
            verdicts.append(item)
        return verdicts
    if isinstance(parsed, list):
        if any(not isinstance(item, dict) for item in parsed):
            raise VerificationError("every verdict must be an object")
        return parsed
    if isinstance(parsed, dict) and isinstance(parsed.get("verdicts"), list):
        if any(not isinstance(item, dict) for item in parsed["verdicts"]):
            raise VerificationError("every verdict must be an object")
        return parsed["verdicts"]
    raise VerificationError("verdicts file must be JSONL, a JSON list or an object with verdicts")


def _write_cache(cache_dir: Path, cache_key: str, result: VerificationResult) -> None:
    cache_path = cache_dir / f"{cache_key}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    stored = result.to_dict()
    stored.pop("cached", None)
    temp_path = cache_path.with_suffix(".tmp")
    temp_path.write_text(canonical_json(stored) + "\n", encoding="utf-8")
    os.replace(temp_path, cache_path)


def apply_verdicts(
    observations: list[Observation],
    verdicts: list[dict[str, Any]],
    *,
    model: str = DEFAULT_HARNESS_MODEL,
    prompt_version: str = PROMPT_VERSION,
    cache_dir: str | Path | None = None,
) -> tuple[list[Observation], list[VerificationResult]]:
    """Validate subagent verdicts and apply the acceptance policy."""
    by_id: dict[str, dict[str, Any]] = {}
    for verdict in verdicts:
        observation_id = verdict.get("observation_id")
        if not isinstance(observation_id, str) or not observation_id:
            raise VerificationError("verdict lacks observation_id")
        if observation_id in by_id:
            raise VerificationError(f"duplicate verdict for {observation_id}")
        by_id[observation_id] = verdict
    known_ids = {observation.observation_id for observation in observations}
    unknown = sorted(set(by_id) - known_ids)
    if unknown:
        raise VerificationError(f"verdicts reference unknown observations: {', '.join(unknown[:5])}")

    cache_path = Path(cache_dir) if cache_dir else None
    updated: list[Observation] = []
    results: list[VerificationResult] = []
    for observation in sorted(observations, key=lambda item: item.observation_id):
        verdict = by_id.get(observation.observation_id)
        if verdict is None:
            updated.append(observation)
            continue
        payload = canonical_json(verification_payload(observation))
        input_hash = sha256_bytes(payload.encode())
        verdict_model = str(verdict.get("model") or model)
        verification_id, cache_key = verification_identity(verdict_model, prompt_version, input_hash)
        if verdict.get("verification_id") and verdict["verification_id"] != verification_id:
            raise VerificationError(f"verification_id mismatch for {observation.observation_id}")
        result = parse_verification_response(
            json.dumps(verdict, ensure_ascii=False),
            observation_id=observation.observation_id,
            model=verdict_model,
            prompt_version=prompt_version,
            input_hash=input_hash,
            verification_id=verification_id,
        )
        if cache_path:
            _write_cache(cache_path, cache_key, result)
        results.append(result)
        updated.append(apply_verification(observation, result))
    return updated, results


def apply_verdicts_file(
    observations: list[Observation],
    path: str | Path,
    *,
    model: str = DEFAULT_HARNESS_MODEL,
    prompt_version: str = PROMPT_VERSION,
    cache_dir: str | Path | None = None,
) -> tuple[list[Observation], list[VerificationResult]]:
    return apply_verdicts(
        observations,
        load_verdicts(path),
        model=model,
        prompt_version=prompt_version,
        cache_dir=cache_dir,
    )
