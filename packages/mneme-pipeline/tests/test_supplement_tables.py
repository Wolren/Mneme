import json
from pathlib import Path

from openpyxl import Workbook

from mneme.pipeline.mining.supplement_tables import harvest_supplement_tables


def test_harvest_supplement_xlsx_tables(tmp_path):
    study_dir = tmp_path / "study_supp"
    supp_dir = study_dir / "supplements"
    supp_dir.mkdir(parents=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Table S1"
    sheet.append(["CMPD", "5-HT1A", "NMDA"])
    sheet.append([21104, 10000, 404])
    sheet.append([22592, 10000, 20])
    workbook.save(supp_dir / "s001.xlsx")
    manifest = {
        "study_id": "study_supp",
        "title": "Supplement test",
        "doi": "10.1371/journal.pone.0000001",
        "pmid": "",
        "status": "available",
        "supplements": [{"file": "supplements/s001.xlsx", "url": "test", "sha256": "x", "bytes": 1}],
    }
    (study_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    index_path = tmp_path / "supplement_index.jsonl"
    summary = harvest_supplement_tables(tmp_path, index_path)
    assert summary == {"studies_with_supplements": 1, "supplement_tables": 1, "likely_pharmacology": 1}
    record = json.loads(index_path.read_text(encoding="utf-8").strip())
    assert record["row_count"] == 2
    assert record["headers"] == ["CMPD", "5-HT1A", "NMDA"]
    assert record["likely_pharmacology"] is True
    assert Path(record["study_dir"]).joinpath(record["csv_file"]).exists()
    assert (study_dir / "tables" / "supplement_index.json").exists()
