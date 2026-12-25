"""Extract tables from validated supplementary files."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from lxml import etree

from .paper_tables import PHARMACOLOGY_RE, clean_table_text, extract_pdf_tables_for_study
from .tabular import canonical_json, sha256_file

WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _cell_text(value: Any) -> str:
    return clean_table_text("" if value is None else value)


def _trim_rows(rows: list[list[str]]) -> list[list[str]]:
    cleaned = [[_cell_text(cell) for cell in row] for row in rows]
    while cleaned and not any(cleaned[-1]):
        cleaned.pop()
    if not cleaned:
        return []
    last_col = max((max((i + 1 for i, cell in enumerate(row) if cell), default=0) for row in cleaned), default=0)
    return [row + [""] * (last_col - len(row)) for row in cleaned]


def _xlsx_tables(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    tables: list[dict[str, Any]] = []
    try:
        for sheet in workbook.worksheets:
            rows = _trim_rows([list(row) for row in sheet.iter_rows(values_only=True)])
            if len(rows) < 2:
                continue
            tables.append({"label": sheet.title, "caption": sheet.title, "rows": rows, "page": None})
    finally:
        workbook.close()
    return tables


def _docx_tables(path: Path) -> list[dict[str, Any]]:
    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    tables: list[dict[str, Any]] = []
    for element in root.xpath("//w:tbl", namespaces=WORD_NS):
        rows: list[list[str]] = []
        for tr in element.xpath("./w:tr", namespaces=WORD_NS):
            cells = [
                " ".join(td.xpath(".//w:t/text()", namespaces=WORD_NS)) for td in tr.xpath("./w:tc", namespaces=WORD_NS)
            ]
            rows.append(cells)
        trimmed = _trim_rows(rows)
        if len(trimmed) >= 2:
            tables.append({"label": f"table {len(tables) + 1}", "caption": "", "rows": trimmed, "page": None})
    return tables


def _pdf_tables(path: Path, max_pages: int | None = 25) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for table in extract_pdf_tables_for_study(path, max_pages=max_pages):
        rows = [[_cell_text(cell) for cell in row] for row in table.get("rows") or []]
        tables.append(
            {
                "label": table.get("table_id") or "",
                "caption": table.get("caption") or "",
                "rows": rows,
                "page": table.get("page"),
                "table_index": table.get("table_index"),
            }
        )
    return tables


def _zip_tables(path: Path, extracted_dir: Path) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    extracted_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as archive:
        for member in archive.infolist():
            suffix = Path(member.filename).suffix.lower()
            if suffix not in (".pdf", ".xlsx", ".docx", ".csv", ".tsv", ".txt"):
                continue
            if member.file_size > 50_000_000:
                continue
            relative = Path(member.filename)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            target = extracted_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))
            tables.extend(_extract_path(target, max_pages=25))
    return tables


def _extract_path(path: Path, max_pages: int | None = 25) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return _xlsx_tables(path)
    if suffix == ".docx":
        return _docx_tables(path)
    if suffix == ".pdf":
        return _pdf_tables(path, max_pages=max_pages)
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        rows = _trim_rows(
            [row for row in csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")), delimiter=delimiter)]
        )
        if len(rows) >= 2:
            return [{"label": path.stem, "caption": path.stem, "rows": rows, "page": None}]
    return []


def _safe_id(text: str) -> str:
    return "".join(char if char.isalnum() or char in "-_" else "_" for char in text).strip("_") or "table"


def _record(
    study_dir: Path, manifest: dict[str, Any], source_file: Path, table: dict[str, Any], index: int
) -> dict[str, Any] | None:
    rows = table["rows"]
    min_rows = 3 if source_file.suffix.lower() == ".pdf" else 2
    if len(rows) < min_rows:
        return None
    rel = source_file.relative_to(study_dir).as_posix()
    table_id = (
        "supp_" + _safe_id(Path(rel).with_suffix("").as_posix()) + "_" + _safe_id(str(table.get("label") or index))
    )
    csv_rel = f"tables/{table_id}.csv"
    csv_path = study_dir / csv_rel
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)
    text = " ".join([table.get("caption") or "", " ".join(rows[0]), " ".join(" ".join(row) for row in rows[1:21])])
    return {
        "study_id": manifest["study_id"],
        "title": manifest.get("title") or "",
        "doi": manifest.get("doi") or "",
        "pmid": manifest.get("pmid") or "",
        "table_id": table_id,
        "label": table.get("label") or "",
        "caption": table.get("caption") or "",
        "page": table.get("page"),
        "table_index": index,
        "headers": rows[0],
        "rows": rows[1:],
        "row_count": len(rows) - 1,
        "footnotes": [],
        "source_kind": f"supplement_{source_file.suffix.lower().lstrip('.')}",
        "source_file": rel,
        "source_sha256": sha256_file(source_file),
        "csv_file": csv_rel,
        "csv_sha256": sha256_file(csv_path),
        "study_dir": str(study_dir),
        "likely_pharmacology": bool(PHARMACOLOGY_RE.search(text)),
    }


def extract_study_supplement_tables(study_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in manifest.get("supplements") or []:
        source_file = study_dir / item["file"]
        if not source_file.exists():
            continue
        if source_file.suffix.lower() == ".zip":
            extracted = study_dir / "supplements_extracted" / _safe_id(source_file.stem)
            for table in _zip_tables(source_file, extracted):
                record = _record(study_dir, manifest, source_file, table, len(records))
                if record:
                    records.append(record)
        else:
            for table in _extract_path(source_file):
                record = _record(study_dir, manifest, source_file, table, len(records))
                if record:
                    records.append(record)
    (study_dir / "tables" / "supplement_index.json").write_text(
        json.dumps(records, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return records


def harvest_supplement_tables(studies_dir: str | Path, index_path: str | Path) -> dict[str, Any]:
    studies_root = Path(studies_dir)
    records: list[dict[str, Any]] = []
    studies_with_supplements = 0
    for manifest_path in sorted(studies_root.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not manifest.get("supplements"):
            continue
        studies_with_supplements += 1
        records.extend(extract_study_supplement_tables(manifest_path.parent, manifest))
    Path(index_path).write_text("".join(canonical_json(record) + "\n" for record in records), encoding="utf-8")
    return {
        "studies_with_supplements": studies_with_supplements,
        "supplement_tables": len(records),
        "likely_pharmacology": sum(1 for record in records if record["likely_pharmacology"]),
    }
