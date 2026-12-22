"""Deterministic tabular mining tests for CSV and XLSX sources."""

from __future__ import annotations

from pathlib import Path

import pytest

from mneme.pipeline.mining.profiles import get_profile, list_profiles
from mneme.pipeline.mining.tabular import clean_value_text, mine_tabular

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _by_raw(result, raw: str):
    return next(item for item in result.observations if item.value_raw == raw)


def test_profiles_registered():
    assert list_profiles() == ["pharmacokinetics", "receptor_affinity"]
    assert get_profile("receptor_affinity").version == "1.0.0"


def test_clean_value_text_removes_commas_and_unicode():
    assert clean_value_text("> 10,000 nM") == ">10000 nM"
    assert clean_value_text("5 \u00b5M") == "5 uM"


def test_receptor_affinity_csv_is_deterministic_and_normalized():
    first = mine_tabular(
        FIXTURES / "receptor_affinity.csv",
        FIXTURES / "receptor_affinity.mapping.json",
        title="Receptor fixture",
        doi="10.1000/example",
    )
    second = mine_tabular(
        FIXTURES / "receptor_affinity.csv",
        FIXTURES / "receptor_affinity.mapping.json",
        title="Receptor fixture",
        doi="10.1000/example",
    )
    assert first.dataset.dataset_id == second.dataset.dataset_id
    assert [item.observation_id for item in first.observations] == [item.observation_id for item in second.observations]
    assert first.dataset.doi == "10.1000/example"
    assert len(first.observations) == 7
    assert first.skipped == [{"sheet": "csv", "row": 7, "reason": "missing_value"}]

    simple = _by_raw(first, "12.5")
    assert simple.substance_name == "Compound A"
    assert simple.target_name == "5-HT2A"
    assert simple.metric == "Ki"
    assert simple.value_numeric == 12.5
    assert simple.value_canonical == 12.5
    assert simple.canonical_unit == "nM"
    assert simple.n == 3
    assert simple.species == "human"
    assert simple.source["cell"] == "D2"
    assert simple.source["column"] == "D"
    assert simple.source["raw_row"]["notes"] == "primary assay"
    assert simple.assay_context == {"notes": "primary assay", "pmid": "12345"}
    assert simple.validation_flags == ()

    censored = _by_raw(first, ">10000")
    assert censored.relation == ">"
    assert censored.value_canonical == 10000.0

    log_value = _by_raw(first, "8.3")
    assert log_value.metric == "pKi"
    assert log_value.value_canonical == pytest.approx(10 ** (9 - 8.3))
    assert log_value.canonical_unit == "nM"

    emax = _by_raw(first, "85")
    assert emax.metric == "Emax"
    assert emax.value_canonical == 85.0
    assert emax.canonical_unit == "%"

    range_value = _by_raw(first, "1.2-3.4")
    assert range_value.value_numeric == 2.3
    assert range_value.value_canonical == 2.3
    assert "range" in range_value.assay_context["value_note"]

    embedded = _by_raw(first, "5 uM")
    assert embedded.unit == "µM"
    assert embedded.value_canonical == 5000.0
    assert embedded.validation_flags == ()

    sem_value = _by_raw(first, "12 ± 2")
    assert sem_value.value_numeric == 12.0
    assert sem_value.variance == 2.0
    assert sem_value.variance_type == "SEM"
    assert sem_value.value_canonical == 12.0


def test_xlsx_source_matches_csv_values(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Source Data"
    rows = [
        ["compound", "target", "metric", "value", "unit", "species", "method", "n", "notes", "pmid"],
        ["Compound A", "5-HT2A", "Ki", 12.5, "nM", "human", "radioligand binding", 3, "primary assay", "12345"],
        ["Compound B", "D2", "pKi", 8.3, "", "human", "functional", 4, "", "12346"],
    ]
    for row in rows:
        sheet.append(row)
    xlsx_path = tmp_path / "source.xlsx"
    workbook.save(xlsx_path)
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        (FIXTURES / "receptor_affinity.mapping.json")
        .read_text(encoding="utf-8")
        .replace('"header_row": 1,', '"header_row": 1, "sheet": "Source Data",'),
        encoding="utf-8",
    )
    result = mine_tabular(xlsx_path, mapping)
    assert len(result.observations) == 2
    simple = next(item for item in result.observations if item.metric == "Ki")
    assert simple.value_canonical == 12.5
    assert simple.source["sheet"] == "Source Data"
    assert simple.source["cell"] == "D2"


def test_pharmacokinetics_profile_conversions_and_flags():
    result = mine_tabular(FIXTURES / "pharmacokinetics.csv", FIXTURES / "pharmacokinetics.mapping.json")
    assert len(result.observations) == 10
    assert result.skipped == []
    cmax = next(item for item in result.observations if item.substance_name == "Compound A" and item.metric == "Cmax")
    assert cmax.value_canonical == 2000.0
    assert cmax.canonical_unit == "ng/mL"
    tmax = next(item for item in result.observations if item.substance_name == "Compound A" and item.metric == "Tmax")
    assert tmax.value_canonical == 0.5
    assert tmax.canonical_unit == "h"
    auc = next(item for item in result.observations if item.substance_name == "Compound A" and item.metric == "AUC")
    assert auc.value_canonical == 120000.0
    invalid = next(item for item in result.observations if item.substance_name == "Compound C")
    assert invalid.value_canonical is None
    assert "unsupported_unit:banana" in invalid.validation_flags


def test_unsupported_metric_is_flagged(tmp_path):
    csv_path = tmp_path / "unknown.csv"
    csv_path.write_text("compound,target,metric,value,unit\nCompound A,5-HT2A,Potency,42,nM\n", encoding="utf-8")
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        '{"profile":"receptor_affinity","columns":{"substance_name":"compound","target_name":"target",'
        '"metric":"metric","value_raw":"value","unit":"unit"}}',
        encoding="utf-8",
    )
    result = mine_tabular(csv_path, mapping)
    assert len(result.observations) == 1
    observation = result.observations[0]
    assert observation.metric == "Potency"
    assert observation.value_canonical is None
    assert "unsupported_metric:Potency" in observation.validation_flags


def test_log_molar_metrics_convert_to_nm(tmp_path):
    csv_path = tmp_path / "logs.csv"
    csv_path.write_text(
        "compound,target,metric,value,unit\n"
        "Compound A,\u03b12A,Log KD,\u22128.76 \u00b1 0.05,log(M)\n"
        "Compound A,\u03b12A,Log IC50,Log IC 50 > \u22124,log(M)\n"
        "Compound A,\u03b12A,Log KD,No binding,log(M)\n",
        encoding="utf-8",
    )
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        '{"profile":"receptor_affinity","columns":{"substance_name":"compound","target_name":"target",'
        '"metric":"metric","value_raw":"value","unit":"unit"}}',
        encoding="utf-8",
    )
    result = mine_tabular(csv_path, mapping)
    assert len(result.observations) == 2
    assert len(result.skipped) == 1
    log_kd = result.observations[0]
    assert log_kd.metric == "Log Kd"
    assert log_kd.value_canonical == pytest.approx(10**0.24)
    assert log_kd.variance == pytest.approx(0.05)
    assert log_kd.canonical_unit == "nM"
    log_ic50 = result.observations[1]
    assert log_ic50.metric == "Log IC50"
    assert log_ic50.value_canonical == pytest.approx(100_000.0)
    assert log_ic50.relation == ">"


def test_pvalue_censoring_inverts_relation_but_log_molar_does_not(tmp_path):
    csv_path = tmp_path / "censored.csv"
    csv_path.write_text(
        "compound,target,metric,value,unit\n"
        "Compound A,5-HT2A,pKi,<5,\n"
        "Compound B,5-HT2A,pKi,>5,\n"
        "Compound C,5-HT2A,Log KD,<\u22129,log(M)\n",
        encoding="utf-8",
    )
    mapping = tmp_path / "mapping.json"
    mapping.write_text(
        '{"profile":"receptor_affinity","columns":{"substance_name":"compound","target_name":"target",'
        '"metric":"metric","value_raw":"value","unit":"unit"}}',
        encoding="utf-8",
    )
    result = mine_tabular(csv_path, mapping)
    by_name = {item.substance_name: item for item in result.observations}
    assert by_name["Compound A"].relation == ">"
    assert by_name["Compound A"].value_canonical == pytest.approx(10_000.0)
    assert by_name["Compound B"].relation == "<"
    assert by_name["Compound B"].value_canonical == pytest.approx(10_000.0)
    assert by_name["Compound C"].relation == "<"
    assert by_name["Compound C"].value_canonical == pytest.approx(1.0)


def test_decimal_commas_and_thousands_separators():
    assert clean_value_text("1,19") == "1.19"
    assert clean_value_text("1,266") == "1266"
    assert clean_value_text("0,125") == "0.125"
    assert clean_value_text("10,346 \u00b1 1,099") == "10346 \u00b1 1099"
    assert clean_value_text(">10 000") == ">10000"
