"""Deterministic PDF table mining tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from mneme.pipeline.mining.pdf_tables import mine_pdf_tables

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def test_pdf_table_mining_produces_provenance_and_normalized_values():
    first = mine_pdf_tables(FIXTURES / "paper_table.pdf", FIXTURES / "paper_table.mapping.json")
    second = mine_pdf_tables(FIXTURES / "paper_table.pdf", FIXTURES / "paper_table.mapping.json")
    assert first.dataset.dataset_id == second.dataset.dataset_id
    assert first.dataset.parser_version == "pdf-1.0.0"
    assert [item.observation_id for item in first.observations] == [item.observation_id for item in second.observations]
    assert len(first.observations) == 4
    assert first.skipped == []

    simple = next(item for item in first.observations if item.value_raw == "12.5")
    assert simple.value_canonical == 12.5
    assert simple.canonical_unit == "nM"
    assert simple.species == "human"
    assert simple.n == 3
    assert simple.source["sheet"] == "page-1-table-0"
    assert simple.source["cell"] == "D2"
    assert simple.source["extra"] == {"page": 1, "table_index": 0, "method": "pdfplumber"}
    assert simple.source["raw_row"]["compound"] == "Compound A"

    censored = next(item for item in first.observations if item.value_raw == ">10000")
    assert censored.relation == ">"
    assert censored.value_canonical == 10000.0

    log_value = next(item for item in first.observations if item.metric == "pKi")
    assert log_value.value_canonical == pytest.approx(10 ** (9 - 8.3))
    assert log_value.validation_flags == ()

    emax = next(item for item in first.observations if item.metric == "Emax")
    assert emax.value_canonical == 85.0
    assert emax.canonical_unit == "%"


def test_pdf_table_without_matching_headers_fails_closed(tmp_path):
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        '{"profile":"receptor_affinity","columns":{"substance_name":"missing",'
        '"target_name":"target","metric":"metric","value_raw":"value"}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no tables"):
        mine_pdf_tables(FIXTURES / "paper_table.pdf", mapping)
