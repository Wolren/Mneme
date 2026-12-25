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


def test_valid_supplement_bytes_rejects_html_challenge_and_checks_magic():
    challenge = (
        b"<!doctype html><html><head><base href='https://www.google.com/recaptcha/challengepage/'></head></html>"
    )
    assert acquisition.valid_supplement_bytes(challenge, ".pdf") == (False, "html_challenge_or_page")
    assert acquisition.valid_supplement_bytes(challenge, ".xlsx") == (False, "html_challenge_or_page")
    assert acquisition.valid_supplement_bytes(b"%PDF-1.7\n" + b"0" * 120, ".pdf") == (True, "pdf")
    assert acquisition.valid_supplement_bytes(b"PK\x03\x04" + b"0" * 120, ".docx") == (True, "zip")
    assert acquisition.valid_supplement_bytes(b"not a pdf" * 20, ".pdf") == (False, "not_pdf")


def test_fetch_supplements_uses_plos_fallback_and_rejects_challenge(tmp_path, monkeypatch):
    import types

    xml = tmp_path / "fulltext.xml"
    xml.write_text(
        '<article xmlns:xlink="http://www.w3.org/1999/xlink"><supplementary-material xlink:href="pone.0059334.s001.pdf"/></article>',
        encoding="utf-8",
    )
    pdf_bytes = b"%PDF-1.7\n" + b"0" * 200

    def fake_get_ok(url, **kwargs):
        if "journals.plos.org" in url:
            return types.SimpleNamespace(status_code=200, content=pdf_bytes)
        return types.SimpleNamespace(status_code=404, content=b"")

    monkeypatch.setattr(acquisition, "_get", fake_get_ok)
    files, attempts = acquisition._fetch_supplements(
        "PMC3602154", xml, tmp_path / "supplements", doi="10.1371/journal.pone.0059334"
    )
    assert len(files) == 1
    assert files[0]["file"] == "supplements/pone.0059334.s001.pdf"
    assert "journals.plos.org" in files[0]["url"]
    assert any(item["status"] == "downloaded" for item in attempts)

    challenge = (
        b"<!doctype html><html><head><base href='https://www.google.com/recaptcha/challengepage/'></head></html>"
    )
    monkeypatch.setattr(
        acquisition,
        "_get",
        lambda url, **kwargs: types.SimpleNamespace(status_code=200, content=challenge),
    )
    files2, attempts2 = acquisition._fetch_supplements(
        "PMC3602154", xml, tmp_path / "supplements2", doi="10.1371/journal.pone.0059334"
    )
    assert files2 == []
    assert any(item["status"] == "rejected" and item["reason"] == "html_challenge_or_page" for item in attempts2)
