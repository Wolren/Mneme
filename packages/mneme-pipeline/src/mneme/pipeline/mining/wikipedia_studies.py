"""Harvest cited studies from Wikipedia pharmacology tables and their references."""

from __future__ import annotations

import gzip
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from lxml import html as lxml_html

from .tabular import sha256_bytes

METRIC_HEADER_RE = re.compile(r"(?i)\b(EC50|IC50|Emax|Efficacy|Ki|Kd|pKi|pIC50|pEC50)\b")
INTERNAL_LINK_RE = re.compile(r"^/wiki/([^:#]+)$")


def _clean_node_text(node) -> str:
    return " ".join(" ".join(node.itertext()).split())


def _clean_cell_text(node) -> str:
    text = _clean_node_text(node)
    text = text.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
    text = re.sub(r"\bK\s+i\b", "Ki", text)
    text = re.sub(r"\bK\s+d\b", "Kd", text)
    text = re.sub(r"\bEC\s*50\b", "EC50", text, flags=re.I)
    text = re.sub(r"\bIC\s*50\b", "IC50", text, flags=re.I)
    text = re.sub(r"\bE\s*max\b", "Emax", text, flags=re.I)
    return text


def _normalize_title(title: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).split())


def _normalize_doi(text: str | None) -> str | None:
    if not text:
        return None
    value = unquote(text).strip().rstrip(".,;")
    value = re.sub(r"^https?://(dx\.)?doi\.org/", "", value, flags=re.I)
    value = re.sub(r"^doi:\s*", "", value, flags=re.I)
    return value.lower() if value.startswith("10.") else None


@dataclass
class _Occurrence:
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    title: str | None = None
    authors: str | None = None
    year: int | None = None
    journal: str | None = None
    url: str | None = None
    citation: str = ""
    page_title: str = ""
    page_revid: str | None = None
    table_ref: str = ""


def _parse_reference(node) -> dict[str, Any]:
    text = re.sub(r"^\^\s*", "", _clean_node_text(node))
    hrefs = [a.get("href") or "" for a in node.xpath(".//a[@href]")]
    doi = None
    pmid = None
    pmcid = None
    url = None
    for href in hrefs:
        decoded = unquote(href)
        match = re.search(r"doi\.org/(10\.[^?\s#]+)", decoded, re.I)
        if match and not doi:
            doi = _normalize_doi(match.group(1))
        match = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", decoded, re.I)
        if match and not pmid:
            pmid = match.group(1)
        match = re.search(r"pmc/articles/(PMC\d+)", decoded, re.I)
        if match and not pmcid:
            pmcid = match.group(1).upper()
        if href.startswith("http") and not url:
            lowered = decoded.lower()
            if not any(
                token in lowered
                for token in (
                    "doi.org/",
                    "pubmed.ncbi.nlm.nih.gov/",
                    "ncbi.nlm.nih.gov/pmc/",
                    "semanticscholar.org/",
                    "wikidata.org/",
                )
            ):
                url = decoded
    if not doi:
        match = re.search(r"(?:doi\s*:\s*)?(10\.\d{4,9}/[^\s<]+)", text, re.I)
        if match:
            doi = _normalize_doi(match.group(1))
    if not pmid:
        match = re.search(r"\bPMID\s*:?\s*(\d+)", text, re.I)
        if match:
            pmid = match.group(1)
    if not pmcid:
        match = re.search(r"\bPMC\s*(\d+)", text, re.I)
        if match:
            pmcid = f"PMC{match.group(1)}"
    title_match = re.search(r'["\u201c]([^"\u201d]{5,})["\u201d]', text)
    title = title_match.group(1).strip() if title_match else None
    prefix = text[: title_match.start()] if title_match else text
    years = re.findall(r"\b(19\d{2}|20\d{2})\b", prefix)
    year = int(years[-1]) if years else None
    authors = re.sub(r"\s*\([^)]*\)\s*$", "", prefix).strip(" .;") if prefix else None
    if authors and len(authors) > 300:
        authors = authors[:300]
    journal = None
    if title_match:
        after = text[title_match.end() :].lstrip(" .")
        journal_match = re.match(r"([^.;]{2,120})", after)
        if journal_match:
            journal = journal_match.group(1).strip()
    return {
        "doi": doi,
        "pmid": pmid,
        "pmcid": pmcid,
        "title": title,
        "authors": authors,
        "year": year,
        "journal": journal,
        "url": url,
        "citation": text[:2000],
    }


def _pharmacology_table(table) -> bool:
    classes = (table.get("class") or "").split()
    if "wikitable" not in classes:
        return False
    if any(name in classes for name in ("navbox", "infobox", "vertical-navbox")):
        return False
    rows = table.xpath("./tr|./tbody/tr")
    if len(rows) < 3:
        return False
    for index in (0, 1):
        if index >= len(rows):
            break
        cells = rows[index].xpath("./th|./td")
        if any(METRIC_HEADER_RE.search(_clean_cell_text(cell)) for cell in cells):
            return True
    return False


def _table_citation_ids(table) -> list[str]:
    nodes = [table]
    sibling = table.getnext()
    steps = 0
    while sibling is not None and steps < 5:
        tag = sibling.tag if isinstance(sibling.tag, str) else ""
        classes = sibling.get("class") or ""
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "table") or "mw-heading" in classes:
            break
        nodes.append(sibling)
        sibling = sibling.getnext()
        steps += 1
    ids: list[str] = []
    seen = set()
    for node in nodes:
        for link in node.xpath('.//sup[contains(@class,"reference")]//a[@href]'):
            href = link.get("href") or ""
            if "cite_note" not in href:
                continue
            ref_id = unquote(href.split("#", 1)[1])
            if ref_id not in seen:
                seen.add(ref_id)
                ids.append(ref_id)
    return ids


def _page_title(doc, fallback: str) -> str:
    title = doc.xpath("string(//title)").strip()
    if title:
        return re.sub(r"\s*-\s*Wikipedia\s*$", "", title)
    heading = doc.xpath("string(//h1[contains(@class,'first-heading')])").strip()
    return heading or fallback.replace("_", " ")


def _parse_page(path: Path) -> tuple[str, str | None, list[_Occurrence], int, int]:
    body = gzip.open(path, "rt", encoding="utf-8").read()
    doc = lxml_html.fromstring(body)
    for bad in doc.xpath("//style|//script"):
        bad.drop_tree()
    fallback = path.name.replace(".html.gz", "")
    title = _page_title(doc, fallback)
    revid_path = path.parent / (path.name[: -len(".html.gz")] + ".revid")
    revid = revid_path.read_text(encoding="utf-8").strip() if revid_path.exists() else None
    ref_lookup = {li.get("id"): li for li in doc.xpath('//li[starts-with(@id,"cite_note-")]') if li.get("id")}
    occurrences: list[_Occurrence] = []
    table_count = 0
    citation_count = 0
    for table_index, table in enumerate(doc.xpath("//table")):
        if not _pharmacology_table(table):
            continue
        table_count += 1
        citation_ids = _table_citation_ids(table)
        citation_count += len(citation_ids)
        table_ref = f"{title}#table-{table_index}"
        for ref_id in citation_ids:
            ref_node = ref_lookup.get(ref_id)
            if ref_node is None:
                continue
            parsed = _parse_reference(ref_node)
            if not any(parsed[key] for key in ("doi", "pmid", "pmcid", "title", "url")):
                continue
            occurrences.append(
                _Occurrence(
                    **parsed,
                    page_title=title,
                    page_revid=revid,
                    table_ref=table_ref,
                )
            )
    return title, revid, occurrences, table_count, citation_count


def _internal_links(path: Path) -> list[str]:
    doc = lxml_html.fromstring(gzip.open(path, "rt", encoding="utf-8").read())
    links = []
    seen = set()
    for anchor in doc.xpath("//a[@href]"):
        href = anchor.get("href") or ""
        match = INTERNAL_LINK_RE.match(href)
        if not match:
            continue
        target = unquote(match.group(1)).replace("_", " ").strip()
        if target and target not in seen:
            seen.add(target)
            links.append(target)
    return links


def _cache_key(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", title)[:120]


def _cache_index(cache_dir: Path) -> dict[str, Path]:
    index = {}
    for path in sorted(cache_dir.glob("*.html.gz")):
        index[path.name[: -len(".html.gz")]] = path
    return index


def _select_pages(
    cache_dir: Path,
    seeds: list[str] | None,
    depth: int,
    max_pages: int | None,
) -> list[Path]:
    index = _cache_index(cache_dir)
    if not seeds:
        paths = [index[key] for key in sorted(index)]
        return paths[:max_pages] if max_pages else paths
    queue: list[tuple[str, int]] = []
    for seed in seeds:
        key = _cache_key(seed)
        if key in index:
            queue.append((key, 0))
    visited: list[Path] = []
    seen = set()
    while queue:
        key, level = queue.pop(0)
        if key in seen or key not in index:
            continue
        seen.add(key)
        path = index[key]
        visited.append(path)
        if max_pages and len(visited) >= max_pages:
            break
        if level < depth:
            for target in _internal_links(path):
                target_key = _cache_key(target)
                if target_key in index and target_key not in seen:
                    queue.append((target_key, level + 1))
    return visited


def _record_keys(record: dict[str, Any]) -> list[str]:
    keys = []
    if record.get("doi"):
        keys.append(f"doi:{record['doi'].lower()}")
    if record.get("pmid"):
        keys.append(f"pmid:{record['pmid']}")
    if record.get("pmcid"):
        keys.append(f"pmcid:{record['pmcid'].upper()}")
    title = _normalize_title(record.get("title"))
    if len(title) >= 12:
        keys.append(f"title:{title}")
    if not keys and record.get("url"):
        keys.append(f"url:{record['url'].lower()}")
    return keys


def _study_id(record: dict[str, Any]) -> str:
    keys = _record_keys(record)
    seed = keys[0] if keys else f"citation:{_normalize_title(record.get('citation'))[:120]}"
    return "study_" + sha256_bytes(seed.encode())[:16]


def _merge_occurrences(existing: list[dict[str, Any]], occurrences: list[_Occurrence]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for record in existing:
        item = dict(record)
        item.setdefault("wikipedia_pages", [])
        item.setdefault("tables", [])
        records.append(item)
    for occurrence in occurrences:
        records.append(
            {
                "doi": occurrence.doi,
                "pmid": occurrence.pmid,
                "pmcid": occurrence.pmcid,
                "title": occurrence.title,
                "authors": occurrence.authors,
                "year": occurrence.year,
                "journal": occurrence.journal,
                "url": occurrence.url,
                "citation": occurrence.citation,
                "wikipedia_pages": [{"title": occurrence.page_title, "revid": occurrence.page_revid}],
                "tables": [occurrence.table_ref],
            }
        )
    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    key_owner: dict[str, int] = {}
    for index, record in enumerate(records):
        for key in _record_keys(record):
            if key in key_owner:
                union(key_owner[key], index)
            else:
                key_owner[key] = index

    groups: dict[int, list[int]] = defaultdict(list)
    for index in range(len(records)):
        groups[find(index)].append(index)

    merged: list[dict[str, Any]] = []
    for indices in groups.values():
        ordered = sorted(indices)
        base = dict(records[ordered[0]])
        for index in ordered[1:]:
            other = records[index]
            for field in ("doi", "pmid", "pmcid", "title", "authors", "year", "journal", "url", "citation"):
                if not base.get(field) and other.get(field):
                    base[field] = other[field]
        pages: dict[tuple[str, str | None], dict[str, Any]] = {}
        tables = set(base.get("tables") or [])
        for index in ordered:
            for page in records[index].get("wikipedia_pages") or []:
                pages[(page.get("title", ""), page.get("revid"))] = page
            tables.update(records[index].get("tables") or [])
        base["wikipedia_pages"] = [pages[key] for key in sorted(pages, key=lambda item: (item[0], item[1] or ""))]
        base["tables"] = sorted(tables)
        if not base.get("study_id"):
            base["study_id"] = _study_id(base)
        merged.append(base)
    merged.sort(
        key=lambda item: (item.get("doi") or "", item.get("pmid") or "", item.get("title") or "", item["study_id"])
    )
    return merged


def load_studies(path: str | Path) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.exists():
        return []
    records = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def write_studies(path: str | Path, studies: list[dict[str, Any]]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "w", encoding="utf-8", newline="\n") as handle:
        for study in studies:
            handle.write(json.dumps(study, sort_keys=True, ensure_ascii=False) + "\n")


def harvest_wikipedia_studies(
    cache_dir: str | Path,
    *,
    seeds: list[str] | None = None,
    depth: int = 0,
    max_pages: int | None = None,
    existing: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Collect studies cited by pharmacology tables and merge them into a list."""
    cache_path = Path(cache_dir)
    if not cache_path.exists():
        raise FileNotFoundError(f"Wikipedia cache directory not found: {cache_path}")
    pages = _select_pages(cache_path, seeds, depth, max_pages)
    existing_records = list(existing or [])
    all_occurrences: list[_Occurrence] = []
    pages_with_tables = 0
    table_count = 0
    citation_count = 0
    for path in pages:
        _title, _revid, occurrences, tables, citations = _parse_page(path)
        if tables:
            pages_with_tables += 1
        table_count += tables
        citation_count += citations
        all_occurrences.extend(occurrences)
    merged = _merge_occurrences(existing_records, all_occurrences)
    before_ids = {record.get("study_id") for record in existing_records}
    summary = {
        "pages_scanned": len(pages),
        "pages_with_pharmacology_tables": pages_with_tables,
        "pharmacology_tables": table_count,
        "citation_links": citation_count,
        "citations_resolved": len(all_occurrences),
        "studies_total": len(merged),
        "studies_added": sum(1 for record in merged if record.get("study_id") not in before_ids),
        "studies_with_doi": sum(1 for record in merged if record.get("doi")),
        "studies_with_pmid": sum(1 for record in merged if record.get("pmid")),
        "studies_with_title": sum(1 for record in merged if record.get("title")),
    }
    return merged, summary
