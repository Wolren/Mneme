"""Tests for paper table task packets and mapping-job execution."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from mneme.pipeline.mining.paper_tasks import build_paper_tasks
from mneme.pipeline.mining.paper_work import run_paper_jobs

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _setup(tmp_path: Path):
    studies_dir = tmp_path / "studies"
    study_dir = studies_dir / "study_demo"
    tables_dir = study_dir / "tables"
    tables_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "receptor_affinity.csv", tables_dir / "t1.csv")
    (study_dir / "manifest.json").write_text(
        json.dumps(
            {
                "study_id": "study_demo",
                "title": "Demo paper",
                "doi": "10.1000/demo",
                "pmid": "12345",
                "status": "available",
            }
        ),
        encoding="utf-8",
    )
    table_index = tmp_path / "tables_index.jsonl"
    table_index.write_text(
        json.dumps(
            {
                "study_id": "study_demo",
                "table_id": "t1",
                "label": "Table 1",
                "caption": "Receptor binding",
                "headers": ["compound", "target", "metric", "value"],
                "rows": [["Compound A", "5-HT2A", "Ki", "12.5"]],
                "row_count": 1,
                "likely_pharmacology": True,
                "study_dir": str(study_dir),
                "csv_file": "tables/t1.csv",
                "title": "Demo paper",
                "doi": "10.1000/demo",
                "pmid": "12345",
                "source_kind": "jats_xml",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return studies_dir, study_dir, table_index


def test_build_paper_tasks_packet(tmp_path):
    _studies_dir, _study_dir, table_index = _setup(tmp_path)
    summary = build_paper_tasks(table_index, tmp_path / "paper_tasks", batch_size=1)
    assert summary["tasks"] == 1
    assert summary["studies"] == 1
    assert summary["tables"] == 1
    task = json.loads((tmp_path / "paper_tasks" / "paper_task_0001.json").read_text(encoding="utf-8"))
    study = task["studies"][0]
    assert study["study_id"] == "study_demo"
    assert study["tables"][0]["table_id"] == "t1"
    assert study["tables"][0]["rows_preview"][0][2] == "Ki"


def test_run_paper_jobs_exports_dataset(tmp_path):
    studies_dir, study_dir, _table_index = _setup(tmp_path)
    work_dir = tmp_path / "paper_work"
    job_dir = work_dir / "study_demo"
    job_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "receptor_affinity.mapping.json", job_dir / "t1.mapping.json")
    (job_dir / "t1.meta.json").write_text(
        json.dumps(
            {
                "study_id": "study_demo",
                "table_id": "t1",
                "profile": "receptor_affinity",
                "input_csv": str(study_dir / "tables" / "t1.csv"),
            }
        ),
        encoding="utf-8",
    )
    summary = run_paper_jobs(work_dir, tmp_path / "datasets", studies_dir)
    assert summary["jobs"] == 1
    assert summary["datasets"] == 1
    assert summary["errors"] == []
    assert summary["counts"]["unverified"] == 7
    dataset_id = summary["dataset_ids"][0]
    root = tmp_path / "datasets" / dataset_id
    assert (root / "observations.csv").exists()
    assert (root / "verification_tasks.json").exists()
    assert (root / "manifest.json").exists()
