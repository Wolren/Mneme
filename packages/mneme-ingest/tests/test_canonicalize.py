"""Checks for canonical writer ids and the backfill plan."""

from mneme.core.substances import CatalogSubstance, SubstanceResolver
from mneme.ingest.canonicalize import build_plan
from mneme.ingest.writer import _measurement_rows, _substance_rows


def _resolver():
    return SubstanceResolver(
        [
            CatalogSubstance("cid:100", "Canonical", 100, "AAAA-BBBB-CCCC"),
            CatalogSubstance("dc:kid", "Kid", None, None),
        ],
        [("dc:kid", "Kiddo")],
    )


def _record(**overrides):
    record = {
        "uniprot": "P1",
        "metric_type": "Ki",
        "value_nm": 10.0,
        "source_record_id": "r1",
        "name": "Patent Name",
        "inchikey": "AAAA-BBBB-CCCC",
    }
    record.update(overrides)
    return record


def test_writer_pins_records_to_catalog_identity():
    resolver = _resolver()
    records = [
        _record(),
        _record(name="Kiddo", inchikey=None, source_record_id="r2"),
        _record(name="Unknown", inchikey=None, source_record_id="r3"),
    ]
    substances = _substance_rows(records, resolver)
    assert substances[0][:3] == ("cid:100", "Canonical", 100)
    assert substances[0][4] == "AAAA-BBBB-CCCC"
    assert substances[1][:3] == ("dc:kid", "Kid", None)
    assert substances[2][0] == "name:unknown"
    measurements = _measurement_rows(records, "bindingdb", "test", resolver=resolver)
    assert [row[0] for row in measurements] == ["cid:100", "dc:kid", "name:unknown"]


def test_build_plan_merges_aliases_and_keeps_unresolved():
    resolver = _resolver()
    rows = [
        ("ik:AAAA-BBBB-CCCC", "AAAA-BBBB-CCCC", None, "AAAA-BBBB-CCCC", None, "ingest"),
        ("cid:100", "Patent Name", 100, "AAAA-BBBB-CCCC", "CCO", "ingest"),
        ("name:kiddo", "Kiddo", None, None, None, "ingest"),
        ("name:unknown", "Unknown", None, None, None, "ingest"),
    ]
    plan = build_plan(resolver, rows, {"ik:AAAA-BBBB-CCCC", "name:unknown"})
    assert plan.moves == [("ik:AAAA-BBBB-CCCC", "cid:100"), ("name:kiddo", "dc:kid")]
    assert plan.metadata["cid:100"]["name"] == "Canonical"
    assert plan.metadata["cid:100"]["smiles"] == "CCO"
    assert plan.metadata["dc:kid"]["name"] == "Kid"
    assert "Patent Name" in plan.aliases["cid:100"]
    assert "ik:AAAA-BBBB-CCCC" in plan.aliases["cid:100"]
    assert plan.unresolved == ["name:unknown"]
    assert plan.unresolved_with_measurements == ["name:unknown"]
