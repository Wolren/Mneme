"""Unit tests for multi-source acquisition helpers."""

from __future__ import annotations

from pathlib import Path

from mneme.pipeline.mining import acquisition

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def test_derive_identifiers_from_url():
    assert acquisition._derive_identifiers({"url": "https://doi.org/10.1000/ABC", "pmid": None, "pmcid": None}) == (
        "10.1000/ABC",
        None,
        None,
    )
    assert acquisition._derive_identifiers({"url": "https://pubmed.ncbi.nlm.nih.gov/12345/"}) == (None, "12345", None)
    assert acquisition._derive_identifiers({"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/"}) == (
        None,
        None,
        "PMC123456",
    )


def test_verify_pdf_rejects_non_pdf():
    ok, reason = acquisition.verify_pdf(b"not a pdf", "10.1000/x", "Title")
    assert ok is False
    assert reason == "not_pdf"


def test_acquire_study_uses_local_pdf_and_checkpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(
        acquisition, "_europepmc_lookup", lambda study: (None, {"source": "europepmc", "status": "not_found"})
    )
    monkeypatch.setattr(
        acquisition, "_openalex_lookup", lambda study: (None, {"source": "openalex", "status": "not_found"})
    )
    monkeypatch.setattr(
        acquisition,
        "_semantic_scholar_lookup",
        lambda study: (None, {"source": "semantic_scholar", "status": "not_found"}),
    )
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    (local_dir / "10.1000_demo.pdf").write_bytes((FIXTURES / "paper_table.pdf").read_bytes())
    study = {"study_id": "study_demo", "doi": "10.1000/demo", "title": "Receptor affinity"}
    out = tmp_path / "studies"
    manifest = acquisition.acquire_study(study, out, local_dirs=[local_dir])
    assert manifest["status"] == "available"
    assert manifest["has_pdf"] is True
    assert (out / "study_demo" / "paper.pdf").exists()
    assert any(entry["source"] == "local_papers" and entry["status"] == "downloaded" for entry in manifest["sources"])
    second = acquisition.acquire_study(study, out, local_dirs=[local_dir])
    assert second == manifest
    summary = acquisition.summarize_directory(out)
    assert summary["available"] == 1
    assert summary["with_pdf"] == 1
