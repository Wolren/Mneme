"""Run deterministic mining over subagent-produced table mapping jobs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .export import export_snapshot
from .harness import apply_verdicts_file
from .tabular import mine_tabular
from .verifier import VerificationError


def _load_study(studies_dir: Path, study_id: str) -> dict[str, Any]:
    path = studies_dir / study_id / "manifest.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def run_paper_jobs(
    work_dir: str | Path,
    datasets_dir: str | Path,
    studies_dir: str | Path,
    *,
    verdicts_dir: str | Path | None = None,
    persist: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Mine every mapping/meta job pair and export one dataset snapshot per table."""
    work_path = Path(work_dir)
    datasets_path = Path(datasets_dir)
    studies_path = Path(studies_dir)
    verdicts_path = Path(verdicts_dir) if verdicts_dir else None
    jobs = sorted(work_path.glob("*/*.meta.json"))
    if limit is not None:
        jobs = jobs[:limit]
    errors: list[dict[str, str]] = []
    dataset_ids: list[str] = []
    counts = {"verified": 0, "flagged": 0, "rejected": 0, "unverified": 0}
    for meta_path in jobs:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            errors.append({"job": str(meta_path), "error": f"invalid meta: {error}"})
            continue
        study_id = meta.get("study_id") or meta_path.parent.name
        table_id = meta.get("table_id") or meta_path.stem.replace(".meta", "")
        mapping_path = meta_path.with_name(meta_path.name.replace(".meta.json", ".mapping.json"))
        if not mapping_path.exists():
            errors.append({"job": str(meta_path), "error": "mapping file missing"})
            continue
        input_csv = Path(meta.get("input_csv") or "")
        if not input_csv.is_absolute():
            input_csv = meta_path.parent / input_csv
        if not input_csv.exists():
            errors.append({"job": str(meta_path), "error": f"input CSV missing: {input_csv}"})
            continue
        study = _load_study(studies_path, study_id)
        try:
            result = mine_tabular(
                input_csv,
                mapping_path,
                title=f"{study.get('title') or study_id} [{table_id}]",
                doi=study.get("doi"),
                pmid=study.get("pmid"),
            )
        except Exception as error:
            errors.append({"job": str(meta_path), "error": str(error)[:200]})
            continue
        observations = result.observations
        verifications = []
        verdict_file = verdicts_path / f"{result.dataset.dataset_id}.jsonl" if verdicts_path else None
        if verdict_file and verdict_file.exists():
            try:
                observations, verifications = apply_verdicts_file(
                    observations, verdict_file, cache_dir=datasets_path / "_verification_cache"
                )
            except VerificationError as error:
                errors.append({"job": str(meta_path), "error": f"verdict error: {error}"})
                continue
        manifest = export_snapshot(
            result.dataset,
            observations,
            result.skipped,
            datasets_path,
            verifications=verifications,
        )
        if persist:
            from mneme.db import get_conn

            from .persist import persist_dataset

            conn = get_conn()
            try:
                persist_dataset(conn, result.dataset, observations, verifications, manifest)
            finally:
                conn.close()
        dataset_ids.append(result.dataset.dataset_id)
        for status in counts:
            counts[status] += manifest["counts"].get(status, 0)
    return {
        "jobs": len(jobs),
        "datasets": len(dataset_ids),
        "dataset_ids": dataset_ids,
        "counts": counts,
        "errors": errors,
    }
