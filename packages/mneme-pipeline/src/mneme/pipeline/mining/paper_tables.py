"""Extract paper tables from JATS XML and PDF into deterministic CSV artifacts."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .tabular import canonical_json, sha256_file

PHARMACOLOGY_RE = re.compile(
    r"(?i)(?:\b(?:ki|kd|ic50|ec50|emax|efficacy|pki|pkd|pic50|pec50|affinity|binding|receptor|agonist|antagonist"
    r"|nmda|dat|sert|net|dopamine|serotonin|opioid|muscarinic|adrenergic|histamine|mao|transporter|cmax|tmax|auc|clint|clearance)\b"
    r"|5-ht|\bsigma\b)"
)


def clean_table_text(value: Any) -> str:
    text = " ".join(str(value or "").split())
    text = re.sub(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]", " ", text)
    return " ".join(text.split())


def _node_text(element) -> str:
    if isinstance(element, str):
        return clean_table_text(element)
    return clean_table_text(" ".join(element.itertext()))


def extract_jats_tables(xml_path: str | Path) -> list[dict[str, Any]]:
    """Parse JATS table-wrap elements into normalized table grids."""
    from lxml import etree

    path = Path(xml_path)
    root = etree.fromstring(path.read_bytes())
    tables = []
    for index, wrapper in enumerate(root.xpath("//*[local-name()='table-wrap']")):
        rows = []
        for tr in wrapper.xpath(".//*[local-name()='tr']"):
            cells = [_node_text(cell) for cell in tr.xpath("./*[local-name()='th' or local-name()='td']")]
            if any(cells):
                rows.append(cells)
        if len(rows) < 2:
            continue
        label = _node_text(wrapper.xpath("string(./*[local-name()='label'])"))
        caption_parts = [_node_text(node) for node in wrapper.xpath("./*[local-name()='caption']")]
        caption = " ".join(part for part in caption_parts if part)
        footnotes = []
        for foot in wrapper.xpath("./*[local-name()='table-wrap-foot']//*[local-name()='p' or local-name()='fn']"):
            text = _node_text(foot)
            if text:
                footnotes.append(text)
        table_id = wrapper.get("id") or f"table-{index + 1}"
        tables.append(
            {
                "table_id": table_id,
                "label": label,
                "caption": caption,
                "footnotes": footnotes,
                "headers": rows[0],
                "rows": rows[1:],
                "source_kind": "jats_xml",
            }
        )
    return tables


def extract_pdf_tables_for_study(pdf_path: str | Path, max_pages: int | None = None) -> list[dict[str, Any]]:
    """Extract table grids from a PDF using pdfplumber with one-based pages."""
    import pdfplumber

    path = Path(pdf_path)
    tables = []
    with pdfplumber.open(path) as pdf:
        for page_number, page in enumerate(pdf.pages[:max_pages], start=1):
            for table_index, table in enumerate(page.extract_tables() or []):
                if not table or len(table) < 2:
                    continue
                rows = [[clean_table_text(cell) for cell in row] for row in table]
                rows = [row for row in rows if any(row)]
                if len(rows) < 2:
                    continue
                tables.append(
                    {
                        "table_id": f"page-{page_number}-table-{table_index}",
                        "page": page_number,
                        "table_index": table_index,
                        "label": "",
                        "caption": "",
                        "footnotes": [],
                        "headers": rows[0],
                        "rows": rows[1:],
                        "source_kind": "pdf",
                    }
                )
    return tables


def is_likely_pharmacology(table: dict[str, Any]) -> bool:
    text = " ".join(
        [
            " ".join(table.get("headers") or []),
            table.get("caption") or "",
            " ".join(table.get("footnotes") or []),
            " ".join(" ".join(row) for row in (table.get("rows") or [])[:20]),
        ]
    )
    return bool(PHARMACOLOGY_RE.search(text))


def _safe_table_id(table_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", table_id).strip("_")[:80] or "table"


def save_study_tables(study_dir: str | Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract and save all tables for one study directory."""
    directory = Path(study_dir)
    xml_path = directory / manifest["fulltext_xml"] if manifest.get("fulltext_xml") else None
    pdf_path = directory / manifest["pdf"] if manifest.get("pdf") else None
    if xml_path and xml_path.exists():
        tables = extract_jats_tables(xml_path)
        source_file = xml_path
    elif pdf_path and pdf_path.exists():
        tables = extract_pdf_tables_for_study(pdf_path)
        source_file = pdf_path
    else:
        return []
    source_sha = sha256_file(source_file)
    table_dir = directory / "tables"
    table_dir.mkdir(parents=True, exist_ok=True)
    index_path = table_dir / "index.json"
    marker_path = table_dir / ".source.json"
    if marker_path.exists():
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            marker = {}
        if marker.get("source_sha256") == source_sha and marker.get("source_file") == source_file.name:
            if index_path.exists():
                try:
                    return json.loads(index_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
            return []
    if index_path.exists():
        try:
            existing = json.loads(index_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = []
        if existing and all(
            item.get("source_sha256") == source_sha
            and item.get("source_file") == source_file.name
            and (table_dir / Path(item.get("csv_file") or "").name).exists()
            for item in existing
        ):
            return existing
    saved = []
    for table in tables:
        safe_id = _safe_table_id(table["table_id"])
        csv_path = table_dir / f"{safe_id}.csv"
        with open(csv_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(table["headers"])
            writer.writerows(table["rows"])
        record = {
            **table,
            "study_id": manifest.get("study_id"),
            "doi": manifest.get("doi"),
            "pmid": manifest.get("pmid"),
            "title": manifest.get("title"),
            "source_file": source_file.name,
            "source_sha256": source_sha,
            "csv_file": f"tables/{safe_id}.csv",
            "csv_sha256": sha256_file(csv_path),
            "likely_pharmacology": is_likely_pharmacology(table),
            "row_count": len(table["rows"]),
        }
        json_path = table_dir / f"{safe_id}.json"
        json_path.write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        saved.append(record)
    index_path.write_text(json.dumps(saved, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    marker_path.write_text(
        json.dumps({"source_sha256": source_sha, "source_file": source_file.name}, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return saved


def _extract_manifest_tables(manifest_path: str) -> dict[str, Any]:
    path = Path(manifest_path)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"available": False, "tables": []}
    if manifest.get("status") != "available":
        return {"available": False, "tables": []}
    try:
        tables = save_study_tables(path.parent, manifest)
    except Exception as error:
        return {"available": True, "tables": [], "error": str(error)[:200], "study_id": manifest.get("study_id")}
    for table in tables:
        table["study_dir"] = str(path.parent)
    return {"available": True, "tables": tables}


def harvest_all_tables(
    studies_dir: str | Path,
    index_path: str | Path | None = None,
    *,
    workers: int = 1,
) -> dict[str, Any]:
    """Extract tables for every acquired study and write a flat index."""
    root = Path(studies_dir)
    manifest_paths = [str(path) for path in sorted(root.glob("*/manifest.json"))]
    if workers > 1 and manifest_paths:
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(_extract_manifest_tables, manifest_paths))
    else:
        results = [_extract_manifest_tables(path) for path in manifest_paths]
    study_count = sum(1 for result in results if result.get("available"))
    records: list[dict[str, Any]] = []
    for result in results:
        records.extend(result.get("tables") or [])
    records.sort(key=lambda item: (item.get("study_id") or "", item.get("table_id") or ""))
    if index_path:
        Path(index_path).parent.mkdir(parents=True, exist_ok=True)
        with open(index_path, "w", encoding="utf-8", newline="\n") as handle:
            for record in records:
                handle.write(canonical_json(record) + "\n")
    summary = {
        "studies_with_sources": study_count,
        "tables": len(records),
        "likely_pharmacology_tables": sum(1 for item in records if item.get("likely_pharmacology")),
        "studies_with_tables": len({item.get("study_id") for item in records}),
        "studies_with_likely_pharmacology_tables": len(
            {item.get("study_id") for item in records if item.get("likely_pharmacology")}
        ),
        "xml_tables": sum(1 for item in records if item.get("source_kind") == "jats_xml"),
        "pdf_tables": sum(1 for item in records if item.get("source_kind") == "pdf"),
    }
    return summary
