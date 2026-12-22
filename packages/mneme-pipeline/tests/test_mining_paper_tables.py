"""Tests for paper table extraction from JATS XML and PDF."""

from __future__ import annotations

import json
from pathlib import Path

from mneme.pipeline.mining.paper_tables import (
    extract_jats_tables,
    extract_pdf_tables_for_study,
    harvest_all_tables,
    is_likely_pharmacology,
    save_study_tables,
)

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _write_study(tmp_path: Path) -> Path:
    study = tmp_path / "study_demo"
    study.mkdir()
    xml = """<article><body>
    <table-wrap id="t1"><label>Table 1</label><caption><p>Receptor binding profile</p></caption>
    <table><tr><th>Compound</th><th>Target</th><th>Ki (nM)</th></tr>
    <tr><td>Compound A</td><td>5-HT2A</td><td>12.5</td></tr>
    <tr><td>Compound B</td><td>D2</td><td>50</td></tr></table>
    <table-wrap-foot><fn>Values are means.</fn></table-wrap-foot></table-wrap>
    <table-wrap id="t2"><label>Table 2</label><caption><p>Stability results</p></caption>
    <table><tr><th>Batch</th><th>pH</th><th>Assay</th></tr>
    <tr><td>B1</td><td>7.4</td><td>Pass</td></tr></table></table-wrap>
    </body></article>"""
    (study / "fulltext.xml").write_text(xml, encoding="utf-8")
    manifest = {
        "study_id": "study_demo",
        "doi": "10.1000/demo",
        "pmid": None,
        "title": "Demo paper",
        "status": "available",
        "has_xml": True,
        "has_pdf": False,
        "pdf": None,
        "fulltext_xml": "fulltext.xml",
    }
    (study / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return study


def test_extract_jats_tables_preserves_caption_and_rows(tmp_path):
    study = _write_study(tmp_path)
    tables = extract_jats_tables(study / "fulltext.xml")
    assert len(tables) == 2
    first = tables[0]
    assert first["table_id"] == "t1"
    assert first["label"] == "Table 1"
    assert first["caption"] == "Receptor binding profile"
    assert first["headers"] == ["Compound", "Target", "Ki (nM)"]
    assert first["rows"] == [["Compound A", "5-HT2A", "12.5"], ["Compound B", "D2", "50"]]
    assert first["footnotes"] == ["Values are means."]
    assert is_likely_pharmacology(first) is True
    assert is_likely_pharmacology(tables[1]) is False


def test_save_study_tables_and_harvest(tmp_path):
    study = _write_study(tmp_path)
    manifest = json.loads((study / "manifest.json").read_text(encoding="utf-8"))
    saved = save_study_tables(study, manifest)
    assert len(saved) == 2
    assert (study / "tables" / "t1.csv").exists()
    assert (study / "tables" / "t1.json").exists()
    assert (study / "tables" / "index.json").exists()
    assert saved[0]["likely_pharmacology"] is True
    assert saved[0]["csv_sha256"]
    index_path = tmp_path / "index.jsonl"
    summary = harvest_all_tables(tmp_path, index_path)
    assert summary["studies_with_sources"] == 1
    assert summary["tables"] == 2
    assert summary["likely_pharmacology_tables"] == 1
    assert len(index_path.read_text(encoding="utf-8").splitlines()) == 2


def test_extract_pdf_tables_for_study():
    tables = extract_pdf_tables_for_study(FIXTURES / "paper_table.pdf")
    assert len(tables) == 1
    table = tables[0]
    assert table["page"] == 1
    assert table["table_index"] == 0
    assert table["headers"][0] == "compound"
    assert len(table["rows"]) == 4
    assert is_likely_pharmacology(table) is True
