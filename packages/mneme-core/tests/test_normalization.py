"""Unit checks for affinity value normalisation and unit conversion."""

import pytest

from mneme.core.normalizer import (
    compute_pki,
    convert_pvalue_to_nm,
    convert_to_nm,
    sanitize,
)


def test_sanitize_reads_numeric_inequalities_and_approximations():
    assert sanitize("1.2")["value"] == pytest.approx(1.2)
    assert sanitize(">10000")["value"] == pytest.approx(10000)
    assert sanitize(">10000")["relation"] == ">"
    assert sanitize("<0.1")["relation"] == "<"
    assert sanitize("ca. 1.2")["relation"] == "~"
    assert sanitize("1.2 nM")["unit"] == "nM"


@pytest.mark.parametrize("raw", ["ND", "n.d.", "nt", "-", "N/A", "", None])
def test_sanitize_marks_missing_cells(raw):
    assert sanitize(raw)["is_missing"] is True


@pytest.mark.parametrize(
    ("value", "unit", "metric", "expected_nm"),
    [
        (50, "uM", "IC50", 50_000),
        (1, "mM", "Ki", 1_000_000),
        (500, "pM", "Ki", 0.5),
        (9.0, None, "pKi", 1.0),
        (7.5, None, "pKi", 31.6228),
        (8.0, None, "pIC50", 10.0),
        (6.0, None, "pEC50", 1000.0),
        (8.5, None, "pKd", 3.1623),
        (-8, "log M", "Ki", 10.0),
        (85, "%", "Emax", 85.0),
        (7.8, None, "pChEMBL", 15.8489),
        (2.5e-8, "M", "IC50", 25.0),
    ],
)
def test_convert_to_nm(value, unit, metric, expected_nm):
    nm, ok, _, _ = convert_to_nm(value, unit, metric)
    assert ok is True
    assert nm == pytest.approx(expected_nm, rel=1e-3)


@pytest.mark.parametrize(("nm", "expected_pki"), [(1.0, 9.0), (31.62, 7.5), (1000.0, 6.0)])
def test_compute_pki(nm, expected_pki):
    assert compute_pki(nm) == pytest.approx(expected_pki)


@pytest.mark.parametrize("pki", [14, 12, 10, 9, 8, 7.5, 7, 6, 5, 4, 3, 2, 1])
def test_pki_round_trip(pki):
    nm = convert_pvalue_to_nm(pki)
    assert compute_pki(nm) == pytest.approx(pki, abs=0.01)


def test_sanitize_signed_log_values_and_variance():
    parsed = sanitize("\u22128.76 \u00b1 0.05")
    assert parsed["value"] == pytest.approx(-8.76)
    assert parsed["components"]["sem"] == pytest.approx(0.05)
    doubled = sanitize("\u2212\u22128.35 \u00b1 0.06")
    assert doubled["value"] == pytest.approx(-8.35)
    assert doubled["components"]["sem"] == pytest.approx(0.06)
    assert sanitize("\u22129.2 to \u22128.8")["value"] == pytest.approx(-9.0)


def test_sanitize_log_metric_prefix_and_censoring():
    parsed = sanitize("Log IC 50 > \u22124")
    assert parsed["value"] == pytest.approx(-4.0)
    assert parsed["relation"] == ">"
    assert sanitize("No binding to \u22124")["is_missing"] is True
    assert sanitize("No bind to 1mM")["is_missing"] is True
