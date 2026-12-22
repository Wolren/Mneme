"""Deterministic local CSV, Parquet and manifest snapshots for mined datasets."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any

from .harness import DEFAULT_HARNESS_MODEL, write_verification_tasks
from .models import OBSERVATION_COLUMNS, DatasetRecord, Observation, VerificationResult
from .tabular import canonical_json, sha256_file

SCHEMA_VERSION = "1"


def _serialize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, tuple, dict)):
        return canonical_json(value)
    return str(value)


def write_observations_csv(path: Path, observations: list[Observation]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(OBSERVATION_COLUMNS)
        for observation in sorted(observations, key=lambda item: item.observation_id):
            row = observation.to_row()
            writer.writerow([_serialize(row.get(column)) for column in OBSERVATION_COLUMNS])


def write_parquet_from_csv(csv_path: Path, parquet_path: Path) -> None:
    import duckdb

    connection = duckdb.connect()
    try:
        source = str(csv_path).replace("'", "''")
        target = str(parquet_path).replace("'", "''")
        connection.execute(
            f"COPY (SELECT * FROM read_csv('{source}', header=true, auto_detect=true)) TO '{target}' (FORMAT PARQUET)"
        )
    finally:
        connection.close()


def _file_info(path: Path) -> dict[str, Any]:
    return {"sha256": sha256_file(path), "bytes": path.stat().st_size}


def export_snapshot(
    dataset: DatasetRecord,
    observations: list[Observation],
    skipped: list[dict[str, Any]],
    output_dir: str | Path,
    *,
    verifications: list[VerificationResult] = (),
    parquet: bool = True,
    verifier_model: str = DEFAULT_HARNESS_MODEL,
) -> dict[str, Any]:
    """Write a self-contained local snapshot and return its manifest."""
    root = Path(output_dir) / dataset.dataset_id
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)

    source_path = Path(dataset.source_path)
    if not source_path.exists():
        raise FileNotFoundError(f"source file missing: {source_path}")
    if sha256_file(source_path) != dataset.source_sha256:
        raise ValueError("source file hash changed since extraction")
    source_dir = root / "source"
    source_dir.mkdir()
    shutil.copy2(source_path, source_dir / dataset.source_filename)

    ordered = sorted(observations, key=lambda item: item.observation_id)
    write_observations_csv(root / "observations.csv", ordered)
    verified = [item for item in ordered if item.verification_status == "verified"]
    write_observations_csv(root / "verified_observations.csv", verified)

    skipped_sorted = sorted(
        skipped, key=lambda item: (item.get("sheet", ""), item.get("row", 0), item.get("reason", ""))
    )
    (root / "skipped.json").write_text(canonical_json(skipped_sorted) + "\n", encoding="utf-8")
    verification_rows = []
    for result in sorted(verifications, key=lambda item: item.verification_id):
        data = result.to_dict()
        data.pop("cached", None)
        verification_rows.append(data)
    (root / "verifications.json").write_text(
        json.dumps(verification_rows, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    write_verification_tasks(root / "verification_tasks.json", ordered, model=verifier_model)

    if parquet:
        write_parquet_from_csv(root / "observations.csv", root / "observations.parquet")
        write_parquet_from_csv(root / "verified_observations.csv", root / "verified_observations.parquet")

    counts = {"total": len(ordered), "skipped": len(skipped_sorted)}
    for status in ("verified", "flagged", "rejected", "unverified"):
        counts[status] = sum(1 for item in ordered if item.verification_status == status)
    dataset_data = dataset.to_dict()
    dataset_data.pop("source_path", None)
    verification_meta = None
    if verifications:
        first = verifications[0]
        verification_meta = {"model": first.model, "prompt_version": first.prompt_version}
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            files[relative] = _file_info(path)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "dataset": dataset_data,
        "counts": counts,
        "verification": verification_meta,
        "files": files,
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest
