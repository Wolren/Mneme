"""Tests for harvesting cited studies from Wikipedia pharmacology tables."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from mneme.pipeline.mining import cli
from mneme.pipeline.mining.wikipedia_studies import (
    harvest_wikipedia_studies,
    load_studies,
    write_studies,
)


def _write_page(cache_dir: Path, name: str, body: str, revid: str = "100") -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(cache_dir / f"{name}.html.gz", "wt", encoding="utf-8") as handle:
        handle.write(body)
    (cache_dir / f"{name}.revid").write_text(revid, encoding="utf-8")


def _cache(tmp_path: Path) -> Path:
    cache = tmp_path / "cache"
    alpha = """<html><head><title>Alpha - Wikipedia</title></head><body>
    <h1 class="first-heading">Alpha</h1>
    <table class="wikitable floatright"><tr><th>Target</th><th>Affinity (K<sub>i</sub>, nM)</th></tr>
    <tr><td>5-HT2A</td><td>12.5<sup class="reference"><a href="#cite_note-RefA-1">[1]</a></sup></td></tr>
    <tr><td>D2</td><td>50</td></tr></table>
    <p>Values are from studies.<sup class="reference"><a href="#cite_note-RefB-2">[2]</a></sup></p>
    <h2>References</h2><ol class="references">
    <li id="cite_note-RefA-1"><a href="https://doi.org/10.1000/ABC">doi</a>
    <a href="https://pubmed.ncbi.nlm.nih.gov/12345">PMID</a> Author A (2020). "Study One Title". Journal A. 1: 1-2.</li>
    <li id="cite_note-RefB-2">Author B (2021). "Study Two Title". Journal B. PMID: 67890.</li>
    </ol></body></html>"""
    beta = """<html><head><title>Beta - Wikipedia</title></head><body>
    <h1 class="first-heading">Beta</h1><p>See <a href="/wiki/Alpha">Alpha</a>.</p>
    <table class="wikitable"><tr><th>Target</th><th>EC50 (nM)</th></tr>
    <tr><td>5-HT2A</td><td>20<sup class="reference"><a href="#cite_note-RefA2-1">[1]</a></sup></td></tr>
    <tr><td>D2</td><td>30</td></tr></table>
    <h2>References</h2><ol class="references">
    <li id="cite_note-RefA2-1"><a href="https://pubmed.ncbi.nlm.nih.gov/12345">PMID</a> Author A (2020). "Study One Title". Journal A.</li>
    </ol></body></html>"""
    gamma = """<html><head><title>Gamma - Wikipedia</title></head><body>
    <h1 class="first-heading">Gamma</h1>
    <table class="wikitable"><tr><th>Target</th><th>Ki (nM)</th></tr>
    <tr><td>5-HT2A</td><td>99<sup class="reference"><a href="#cite_note-RefG-1">[1]</a></sup></td></tr>
    <tr><td>D2</td><td>98</td></tr></table>
    <h2>References</h2><ol class="references">
    <li id="cite_note-RefG-1">Author C (2022). "Study Three Title". Journal C. PMID: 99999.</li>
    </ol></body></html>"""
    _write_page(cache, "Alpha", alpha, "101")
    _write_page(cache, "Beta", beta, "102")
    _write_page(cache, "Gamma", gamma, "103")
    return cache


def test_harvest_merges_studies_across_pages_and_tables(tmp_path):
    cache = _cache(tmp_path)
    studies, summary = harvest_wikipedia_studies(cache)
    assert summary["pages_scanned"] == 3
    assert summary["pages_with_pharmacology_tables"] == 3
    assert summary["pharmacology_tables"] == 3
    assert summary["citations_resolved"] == 4
    assert len(studies) == 3
    study_one = next(item for item in studies if item.get("pmid") == "12345")
    assert study_one["doi"] == "10.1000/abc"
    assert study_one["title"] == "Study One Title"
    assert study_one["year"] == 2020
    assert len(study_one["wikipedia_pages"]) == 2
    assert study_one["tables"] == ["Alpha#table-0", "Beta#table-0"]
    study_two = next(item for item in studies if item.get("pmid") == "67890")
    assert study_two["title"] == "Study Two Title"
    assert study_two["year"] == 2021
    assert all(item.get("study_id", "").startswith("study_") for item in studies)


def test_seed_recursion_follows_cached_links(tmp_path):
    cache = _cache(tmp_path)
    studies, summary = harvest_wikipedia_studies(cache, seeds=["Beta"], depth=1)
    assert summary["pages_scanned"] == 2
    assert {page["title"] for item in studies for page in item["wikipedia_pages"]} == {"Alpha", "Beta"}
    assert all(item.get("pmid") != "99999" for item in studies)

    direct, _ = harvest_wikipedia_studies(cache, seeds=["Beta"], depth=0)
    assert len(direct) == 1


def test_incremental_merge_preserves_existing_and_output_is_deterministic(tmp_path):
    cache = _cache(tmp_path)
    out = tmp_path / "studies.jsonl"
    existing = [
        {
            "study_id": "study_existing",
            "doi": "10.1000/abc",
            "pmid": None,
            "pmcid": None,
            "title": "Study One Title",
            "wikipedia_pages": [{"title": "Alpha", "revid": "100"}],
            "tables": ["Alpha#table-0"],
        }
    ]
    studies, summary = harvest_wikipedia_studies(cache, existing=existing)
    assert summary["studies_added"] == 2
    merged = next(item for item in studies if item.get("doi") == "10.1000/abc")
    assert merged["study_id"] == "study_existing"
    assert merged["pmid"] == "12345"
    write_studies(out, studies)
    first = out.read_bytes()
    write_studies(out, studies)
    assert out.read_bytes() == first
    assert len(load_studies(out)) == 3


def test_cli_wikipedia_studies(tmp_path, capsys):
    cache = _cache(tmp_path)
    out = tmp_path / "studies.jsonl"
    summary_path = tmp_path / "summary.json"
    code = cli.main(
        [
            "wikipedia-studies",
            "--cache-dir",
            str(cache),
            "--out",
            str(out),
            "--replace",
            "--summary",
            str(summary_path),
        ]
    )
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["studies_total"] == 3
    assert json.loads(summary_path.read_text(encoding="utf-8"))["studies_with_doi"] == 1
    assert len(load_studies(out)) == 3
