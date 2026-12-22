"""Read-only Zotero snapshot index for matching studies to local PDF attachments."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz, process


def normalize_title(title: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).split())


def _resolve_attachment(path: str | None, key: str | None, base: Path, storage: Path) -> Path | None:
    if not path:
        return None
    if path.startswith("attachments:"):
        candidate = base / path[len("attachments:") :]
        return candidate if candidate.exists() else None
    if path.startswith("storage:"):
        if not key:
            return None
        candidate = storage / key / path[len("storage:") :]
        return candidate if candidate.exists() else None
    candidate = Path(path)
    return candidate if candidate.exists() else None


def build_zotero_pdf_index(
    db_path: str | Path,
    base_attachment_path: str | Path,
    storage_path: str | Path,
) -> dict[str, Any]:
    """Build DOI, PMID, PMCID and title indexes over Zotero items with local PDFs."""
    connection = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    try:
        field_ids = {name: fid for fid, name in connection.execute("SELECT fieldID, fieldName FROM fields")}
        wanted = {"title", "DOI", "PMID", "PMCID", "date"}
        data: dict[int, dict[str, str]] = {}
        for item_id, field_id, value in connection.execute(
            "SELECT d.itemID, d.fieldID, v.value FROM itemData d JOIN itemDataValues v ON v.valueID = d.valueID"
        ):
            name = next((key for key, fid in field_ids.items() if fid == field_id), None)
            if name in wanted and value:
                data.setdefault(item_id, {})[name] = str(value)
        keys = {item_id: key for item_id, key in connection.execute("SELECT itemID, key FROM items")}
        item_rows = {}
        for item_id, type_name in connection.execute(
            "SELECT i.itemID, t.typeName FROM items i JOIN itemTypes t ON t.itemTypeID = i.itemTypeID"
        ):
            if type_name == "attachment":
                continue
            item_rows[item_id] = data.get(item_id, {})
        attachments: dict[int, list[Path]] = {}
        base = Path(base_attachment_path)
        storage = Path(storage_path)
        for item_id, parent_id, path in connection.execute(
            "SELECT itemID, parentItemID, path FROM itemAttachments "
            "WHERE parentItemID IS NOT NULL AND (contentType = 'application/pdf' OR path LIKE '%.pdf')"
        ):
            resolved = _resolve_attachment(path, keys.get(item_id), base, storage)
            if resolved:
                attachments.setdefault(parent_id, []).append(resolved)
    finally:
        connection.close()

    index: dict[str, Any] = {"by_doi": {}, "by_pmid": {}, "by_pmcid": {}, "by_title": {}, "items": []}
    for item_id, fields in item_rows.items():
        pdfs = attachments.get(item_id) or []
        if not pdfs:
            continue
        record = {
            "zotero_key": keys.get(item_id),
            "title": fields.get("title"),
            "doi": (fields.get("DOI") or "").strip().lower() or None,
            "pmid": (fields.get("PMID") or "").strip() or None,
            "pmcid": (fields.get("PMCID") or "").strip().upper() or None,
            "pdfs": [str(path) for path in pdfs],
        }
        index["items"].append(record)
        if record["doi"]:
            index["by_doi"].setdefault(record["doi"], record)
        if record["pmid"]:
            index["by_pmid"].setdefault(record["pmid"], record)
        if record["pmcid"]:
            index["by_pmcid"].setdefault(record["pmcid"], record)
        title_key = normalize_title(record["title"])
        if title_key:
            index["by_title"].setdefault(title_key, record)
    index["title_choices"] = list(index["by_title"])
    return index


def match_zotero(study: dict[str, Any], index: dict[str, Any]) -> dict[str, Any] | None:
    """Match a study by strong identifiers, then exact or fuzzy normalized title."""
    doi = (study.get("doi") or "").strip().lower()
    if doi and doi in index["by_doi"]:
        return index["by_doi"][doi]
    pmid = str(study.get("pmid") or "").strip()
    if pmid and pmid in index["by_pmid"]:
        return index["by_pmid"][pmid]
    pmcid = (study.get("pmcid") or "").strip().upper()
    if pmcid and pmcid in index["by_pmcid"]:
        return index["by_pmcid"][pmcid]
    title_key = normalize_title(study.get("title"))
    if len(title_key) < 20:
        return None
    if title_key in index["by_title"]:
        return index["by_title"][title_key]
    choices = index.get("title_choices") or []
    if not choices:
        return None
    match = process.extractOne(title_key, choices, scorer=fuzz.ratio, score_cutoff=92)
    if match:
        return index["by_title"].get(match[0])
    return None
