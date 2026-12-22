"""Create subagent work packets for mining acquired paper tables."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .tabular import canonical_json


def load_table_index(path: str | Path) -> list[dict[str, Any]]:
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def build_paper_tasks(
    index_path: str | Path,
    out_dir: str | Path,
    *,
    batch_size: int = 4,
    max_tables_per_study: int = 20,
    preview_rows: int = 30,
    max_studies: int | None = None,
    skip_existing_work: bool = False,
) -> dict[str, Any]:
    """Group likely pharmacology tables into deterministic subagent task packets."""
    records = [record for record in load_table_index(index_path) if record.get("likely_pharmacology")]
    by_study: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_study.setdefault(record.get("study_id") or "unknown", []).append(record)
    study_ids = sorted(by_study)
    if max_studies is not None:
        study_ids = study_ids[:max_studies]
    task_dir = Path(out_dir)
    task_dir.mkdir(parents=True, exist_ok=True)
    work_dir = task_dir.parent / "paper_work"
    if skip_existing_work:
        study_ids = [
            study_id
            for study_id in study_ids
            if not (work_dir / study_id).exists() or not any((work_dir / study_id).glob("*.meta.json"))
        ]
    tasks = []
    for start in range(0, len(study_ids), batch_size):
        chunk = study_ids[start : start + batch_size]
        task_id = f"paper_task_{start // batch_size + 1:04d}"
        studies_payload = []
        table_count = 0
        for study_id in chunk:
            tables = sorted(by_study[study_id], key=lambda item: item.get("table_id") or "")
            tables = tables[:max_tables_per_study]
            table_payload = []
            for table in tables:
                study_dir = Path(table.get("study_dir") or "")
                csv_path = study_dir / (table.get("csv_file") or "")
                table_payload.append(
                    {
                        "table_id": table.get("table_id"),
                        "label": table.get("label"),
                        "caption": table.get("caption"),
                        "footnotes": table.get("footnotes") or [],
                        "headers": table.get("headers") or [],
                        "rows_preview": (table.get("rows") or [])[:preview_rows],
                        "row_count": table.get("row_count"),
                        "csv_path": str(csv_path.resolve()),
                        "source_kind": table.get("source_kind"),
                    }
                )
                table_count += 1
            first = tables[0] if tables else {}
            studies_payload.append(
                {
                    "study_id": study_id,
                    "title": first.get("title"),
                    "doi": first.get("doi"),
                    "pmid": first.get("pmid"),
                    "study_dir": str(Path(first.get("study_dir") or "").resolve()),
                    "tables": table_payload,
                }
            )
        task = {
            "task_id": task_id,
            "work_dir": str(work_dir.resolve()),
            "profiles": ["receptor_affinity", "pharmacokinetics"],
            "instructions": (
                "For each table with quantitative pharmacology measurements, write a mapping JSON "
                "and a meta JSON under work_dir/<study_id>/<table_id>.{mapping,meta}.json. "
                "Use input_csv from the table when it already has columns for the mapping. "
                "For wide or transposed tables, write a tidy long CSV under work_dir/<study_id>/ "
                "and set input_csv in the meta JSON to that CSV path. "
                "Skip tables with no extractable quantitative measurements."
            ),
            "mapping_schema": {
                "profile": "receptor_affinity | pharmacokinetics",
                "profile_version": "1.0.0",
                "header_row": 1,
                "columns": {
                    "substance_name": "source header",
                    "target_name": "source header (required for receptor_affinity)",
                    "metric": "source header",
                    "value_raw": "source header",
                    "unit": "source header",
                },
                "defaults": {"species": "human", "method": "assay"},
                "context_columns": ["notes"],
            },
            "meta_schema": {
                "study_id": "study id",
                "table_id": "table id",
                "profile": "receptor_affinity | pharmacokinetics",
                "input_csv": "path to the CSV used by the mapping",
                "source_table_csv": "original extracted table CSV path",
                "notes": "optional notes",
            },
            "studies": studies_payload,
        }
        task_path = task_dir / f"{task_id}.json"
        task_path.write_text(json.dumps(task, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        tasks.append(
            {
                "task_id": task_id,
                "path": str(task_path.resolve()),
                "study_ids": chunk,
                "tables": table_count,
            }
        )
    index_path = task_dir / "index.jsonl"
    with open(index_path, "w", encoding="utf-8", newline="\n") as handle:
        for task in tasks:
            handle.write(canonical_json(task) + "\n")
    summary = {
        "tasks": len(tasks),
        "studies": len(study_ids),
        "tables": sum(item["tables"] for item in tasks),
        "batch_size": batch_size,
        "work_dir": str(work_dir.resolve()),
    }
    return summary
