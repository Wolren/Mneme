"""Offline checks for table extraction, checkpoints and the dry-run orchestrator."""

from pathlib import Path

from mneme.pipeline import batch, fetch
from mneme.pipeline.extract import extract_tables
from mneme.pipeline.orchestrator import _infer_method_type, run_pipeline


def test_csv_table_extraction(tmp_path):
    path = tmp_path / "affinities.csv"
    path.write_text("compound,target,Ki (nM)\nLSD,5-HT2A,3.5\n", encoding="utf-8")

    tables = extract_tables(str(path))
    assert len(tables) == 1
    assert tables[0]["method"] == "csv"
    assert tables[0]["headers"] == ["compound", "target", "Ki (nM)"]
    assert tables[0]["rows"] == [["LSD", "5-HT2A", "3.5"]]


def test_method_inference_flags_ambiguous_ic50():
    assert _infer_method_type("Ki") == ("binding", [])
    assert _infer_method_type("EC50") == ("functional", [])
    method, flags = _infer_method_type("IC50")
    assert method is None
    assert flags == ["ambiguous_IC50_could_be_binding_or_functional"]


def test_checkpoint_lives_under_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("MNEME_DATA_DIR", str(tmp_path))
    batch.save_checkpoint({"done": [{"doi": "10.1/example"}]})
    assert (tmp_path / "batch_checkpoint.json").exists()
    assert batch.load_checkpoint()["done"][0]["doi"] == "10.1/example"
    batch.clear_checkpoint()
    assert batch.load_checkpoint() is None


def test_pdf_download_target_uses_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("MNEME_DATA_DIR", str(tmp_path))
    path, digest, file_type = fetch._save_pdf(b"%PDF-test", "10.1000/example", "pdf")
    assert path == str(tmp_path / "papers" / "main" / "10.1000_example.pdf")
    assert Path(path).read_bytes() == b"%PDF-test"
    assert len(digest) == 64
    assert file_type == "pdf"


def test_dry_run_pipeline_never_connects_to_database(tmp_path, capsys):
    path = tmp_path / "affinities.csv"
    path.write_text("compound,target,Ki (nM)\nLSD,5-HT2A,3.5\n", encoding="utf-8")

    run_pipeline(file_path=str(path), dry_run=True)

    output = capsys.readouterr().out
    assert "MNEME Pipeline" in output
    assert "DRY RUN" in output
