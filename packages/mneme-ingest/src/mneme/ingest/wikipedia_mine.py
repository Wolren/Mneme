"""Mine Wikipedia pharmacology tables into MNEME records.

Fetch the parsed HTML of each catalog article, read every table that names a
binding metric, and write one JSONL record per target/metric/value.

    mneme-wikipedia-mine --titles data/wikipedia_titles.json --out data/wikipedia_records.jsonl
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

import requests
from lxml import html as lxml_html

from mneme.core.http import user_agent
from mneme.core.paths import data_dir
from mneme.db import get_conn

API = "https://en.wikipedia.org/w/api.php"
PAUSE = 0.12
WORKERS = 6
UNRESOLVED: Counter[str] = Counter()
NUM = r"\d[\d,]*(?:\.\d+)?"
RANGE_RE = re.compile(rf"({NUM})\s*(?:[–\-−]|to)\s*({NUM})")
SINGLE_RE = re.compile(NUM)
LABEL_RE = re.compile(r"\(\s*(Ki|Kd|IC50|EC50|Emax|pKi|pIC50|pEC50)\b", re.I)
BARE_RE = re.compile(r"\b(Ki|Kd|IC50|EC50|Emax)\s*[:=]", re.I)
METRIC_HEADERS = (
    ("EC50", "EC50"),
    ("IC50", "IC50"),
    ("EMAX", "Emax"),
    ("EFFICACY", "Emax"),
    ("KI", "Ki"),
    ("KD", "Kd"),
    ("PKI", "Ki"),
    ("PIC50", "IC50"),
    ("PEC50", "EC50"),
)
UNITS = (("µm", 1e3), ("μm", 1e3), ("um", 1e3), ("nm", 1.0), ("pm", 1e-3), ("mm", 1e6), ("m", 1e9))
SPECIES = ("rat", "mouse", "human", "pig", "dog", "monkey", "guinea pig", "rabbit")


def targets_index() -> dict[str, dict[str, str]]:
    """Normalized gene, name and alias to UniProt accession, kept apart for precedence."""
    index: dict[str, dict[str, str]] = {"gene": {}, "name": {}, "alias": {}}
    connection = get_conn()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT uniprot_id, gene, name, aliases FROM targets")
        for uniprot, gene, name, aliases in cursor:
            if gene:
                index["gene"].setdefault(normalize(gene), uniprot)
            if name:
                index["name"].setdefault(normalize(name), uniprot)
            for alias in aliases or []:
                if alias:
                    index["alias"].setdefault(normalize(alias), uniprot)
    finally:
        connection.close()
    return index


def normalize(text: str) -> str:
    text = (text or "").lower()
    for greek, latin in (
        ("α", "alpha"),
        ("β", "beta"),
        ("μ", "mu"),
        ("κ", "kappa"),
        ("δ", "delta"),
        ("σ", "sigma"),
        ("γ", "gamma"),
        ("ω", "omega"),
    ):
        text = text.replace(greek, latin)
    return re.sub(r"[^a-z0-9]", "", text)


def shorthand(label: str) -> list[str]:
    """Gene candidates for receptor shorthand such as 5-HT2A or alpha1A."""
    key = normalize(label)
    out: list[str] = []
    m = re.fullmatch(r"5ht(\d[a-f]?|6|7)", key)
    if m:
        out += ["htr" + m.group(1), "htr" + m.group(1) + "a"]
    m = re.fullmatch(r"d(\d)", key)
    if m:
        out.append("drd" + m.group(1))
    m = re.fullmatch(r"(alpha|a|α)(1|2)([abd]?)", key)
    if m:
        out.append("adra" + m.group(2) + m.group(3))
    m = re.fullmatch(r"(beta|b|β)([123])", key)
    if m:
        out.append("adrb" + m.group(2))
    m = re.fullmatch(r"m([1-5])", key)
    if m:
        out.append("chrm" + m.group(1))
    m = re.fullmatch(r"h([1-4])", key)
    if m:
        out.append("hrh" + m.group(1))
    special = {
        "sert": "slc6a4",
        "5httransporter": "slc6a4",
        "dat": "slc6a3",
        "net": "slc6a2",
        "vmat2": "slc18a2",
        "cb1": "cnr1",
        "cb2": "cnr2",
        "mu": "oprm1",
        "μ": "oprm1",
        "mor": "oprm1",
        "kappa": "oprk1",
        "κ": "oprk1",
        "kor": "oprk1",
        "delta": "oprd1",
        "δ": "oprd1",
        "dor": "oprd1",
        "nociceptin": "oprl1",
        "nop": "oprl1",
        "sigma1": "sigm1",
        "σ1": "sigm1",
        "taar1": "taar1",
        "p2x7": "p2rx7",
        "nmda": "grin1",
        "ampa": "gria1",
        "kainate": "grik1",
        "gabaa": "gabra1",
        "α7": "chrna7",
        "a7": "chrna7",
    }
    out.append(special.get(key, ""))
    return [candidate for candidate in out if candidate]


def resolve_target(label: str, index: dict[str, dict[str, str]]) -> str | None:
    key = normalize(label)
    if not key:
        return None
    candidates = [*shorthand(label), key]
    for candidate in candidates:
        for table in ("gene", "name", "alias"):
            hit = index[table].get(candidate)
            if hit:
                return hit
    return None


def clean_text(node) -> str:
    text = " ".join(node.itertext())
    text = text.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
    text = text.replace("\u00a0", " ").replace("\u2009", " ")
    text = re.sub(r"\[\s*[0-9a-z]{1,3}\s*\]", " ", text)
    text = re.sub(r"\[citation needed\]", " ", text, flags=re.I)
    # Subscript markup splits metric names: "K i", "EC 50", "E max".
    text = re.sub(r"\bK\s+i\b", "Ki", text)
    text = re.sub(r"\bK\s+d\b", "Kd", text)
    text = re.sub(r"\bEC\s*50\b", "EC50", text, flags=re.I)
    text = re.sub(r"\bIC\s*50\b", "IC50", text, flags=re.I)
    text = re.sub(r"\bE\s*max\b", "Emax", text, flags=re.I)
    text = re.sub(r"\bTooltip\b[^)]*", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def metric_of(header: str) -> str | None:
    compact = re.sub(r"\s+", "", header).upper()
    for needle, metric in METRIC_HEADERS:
        if needle in compact:
            return metric
    return None


def unit_factor(text: str) -> float:
    """Unit tokens must stand alone: 'human' contains 'um' but is not micromolar."""
    lower = text.lower()
    for unit, factor in (("µm", 1e3), ("μm", 1e3), ("um", 1e3), ("nm", 1.0), ("pm", 1e-3), ("mm", 1e6)):
        if re.search(rf"(?<![a-z]){unit}(?![a-z])", lower):
            return factor
    return 1.0


def numbers(text: str) -> list[tuple[float | None, float | None, float | None, str | None]]:
    """(value, low, high, relation) for each numeric token in the text."""
    out = []
    relation = None
    stripped = text.strip()
    if stripped.startswith((">", "≥")):
        relation = ">"
    elif stripped.startswith(("<", "≤")):
        relation = "<"
    for match in RANGE_RE.finditer(text):
        low = float(match.group(1).replace(",", ""))
        high = float(match.group(2).replace(",", ""))
        out.append((None, low, high, relation))
    if not out:
        for match in SINGLE_RE.finditer(text):
            value = float(match.group(0).replace(",", ""))
            out.append((value, None, None, relation))
    return out


def value_records(cell: str, metric: str, header: str, target: str) -> list[dict]:
    """Turn one cell into metric rows; handles column metrics and in-cell labels."""
    rows = []
    label_hits = sorted(list(LABEL_RE.finditer(cell)) + list(BARE_RE.finditer(cell)), key=lambda hit: hit.start())
    segments = []
    if label_hits:
        previous = 0
        for position, hit in enumerate(label_hits):
            end = label_hits[position + 1].start() if position + 1 < len(label_hits) else len(cell)
            segments.append((cell[previous : hit.start()], cell[hit.end() : end], hit.group(1)))
            previous = hit.end()
        if not segments:
            return rows
    else:
        segments = [(cell, cell, metric)]

    for segment, trailing, label in segments:
        kind = (label or metric or "").strip()
        if not kind:
            continue
        factor = unit_factor(header + " " + cell)
        lower = kind.lower()
        note = (
            trailing.lower()
            if any(re.search(rf"\b{name}\b", trailing.lower()) for name in SPECIES)
            else segment.lower()
        )
        species = next((name for name in SPECIES if re.search(rf"\b{name}\b", note)), None)
        for value, low, high, relation in numbers(segment):
            if kind == "Emax":
                if value is None:
                    if high is not None:
                        value = (low + high) / 2
                    else:
                        continue
                rows.append({"metric": "Emax", "value": None, "emax": value, "species": species})
                continue
            if "p" in lower and lower in ("pki", "pic50", "pec50"):
                base = value if value is not None else (low + high) / 2 if low and high else None
                if base is None:
                    continue
                rows.append(
                    {"metric": kind.lstrip("pP"), "value": 10 ** (9 - base), "relation": relation, "species": species}
                )
                continue
            values = [v for v in (value, low, high) if v is not None]
            if not values:
                continue
            if value is not None:
                rows.append({"metric": kind, "value": value * factor, "relation": relation, "species": species})
            else:
                rows.append(
                    {
                        "metric": kind,
                        "value": (low + high) / 2 * factor,
                        "low": low * factor,
                        "high": high * factor,
                        "relation": relation,
                        "species": species,
                    }
                )
    return rows


def table_rows(table, index: dict[str, dict[str, str]]) -> list[dict]:
    rows = table.xpath(".//tr")
    if len(rows) < 3:
        return []
    header_cells = rows[0].xpath("./th|./td")
    headers = [clean_text(cell) for cell in header_cells]
    columns = [metric_of(header) for header in headers]
    header_index = 0
    if not any(columns) and len(rows) > 1:
        second = [clean_text(cell) for cell in rows[1].xpath("./th|./td")]
        second_metrics = [metric_of(header) for header in second]
        if any(second_metrics):
            headers = second
            columns = second_metrics
            header_index = 1
    out = []
    for row in rows[header_index + 1 : 201]:
        cells = row.xpath("./td|./th")
        if len(cells) < 2:
            continue
        target = clean_text(cells[0])
        if not target or target.lower() in ("total", "references", "nd", "target"):
            continue
        for position, cell in enumerate(cells[1:], start=1):
            if position >= len(columns) and not columns:
                continue
            metric = columns[position] if position < len(columns) else None
            text = clean_text(cell)
            if not text:
                continue
            for record in value_records(text, metric, headers[position] if position < len(headers) else "", target):
                record["target"] = target
                out.append(record)
    return out


def parse_article(
    html_text: str, index: dict[str, dict[str, str]], title: str, revid: str, catalog_id: str
) -> list[dict]:
    document = lxml_html.fromstring(html_text)
    out = []
    seen = set()
    for table in document.xpath("//table")[:40]:
        for record in table_rows(table, index):
            uniprot = resolve_target(record["target"], index)
            if not uniprot:
                UNRESOLVED[record["target"]] += 1
                continue
            key = (uniprot, record["metric"], record.get("value"), record.get("emax"))
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "catalog_id": catalog_id,
                    "title": title,
                    "revid": revid,
                    "target_label": record["target"],
                    "uniprot": uniprot,
                    "metric_type": record["metric"],
                    "value_nm": record.get("value"),
                    "emax": record.get("emax"),
                    "relation": record.get("relation"),
                    "species": record.get("species"),
                }
            )
    return out


def fetch(title: str) -> tuple[str, int] | None:
    params = {
        "action": "parse",
        "page": title,
        "prop": "text|revid",
        "format": "json",
        "formatversion": "2",
        "redirects": "1",
        "disableeditsection": "1",
    }
    for attempt in range(3):
        try:
            response = requests.get(API, params=params, headers={"User-Agent": user_agent()}, timeout=60)
            if response.status_code == 429:
                time.sleep(4 * (attempt + 1))
                continue
            response.raise_for_status()
            data = response.json()
            if "error" in data:
                return None
            parse = data.get("parse") or {}
            return parse.get("text", ""), int(parse.get("revid") or 0)
        except (requests.RequestException, ValueError) as error:
            print(f"  {title}: {error}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return None


def fetch_rest(title: str) -> tuple[str, str] | None:
    """REST HTML is CDN-cached and faster than action=parse; the ETag pins the revision."""
    url = "https://en.wikipedia.org/api/rest_v1/page/html/" + quote(title.replace(" ", "_"), safe="")
    for attempt in range(3):
        try:
            response = requests.get(url, headers={"User-Agent": user_agent()}, timeout=60, allow_redirects=True)
            if response.status_code == 429:
                time.sleep(3 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.text, response.headers.get("etag", "")
        except (requests.RequestException, ValueError) as error:
            print(f"  rest {title}: {error}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return None


def load_page(title: str) -> tuple[str, str] | None:
    """Fetch once, cache the HTML and the revision marker under the title."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", title)[:120]
    cache = data_dir() / "wikipedia_cache"
    body_path = cache / (safe + ".html.gz")
    meta_path = cache / (safe + ".revid")
    if os.path.exists(body_path) and os.path.exists(meta_path):
        try:
            with gzip.open(body_path, "rt", encoding="utf-8") as handle:
                return handle.read(), open(meta_path).read().strip()
        except OSError:
            pass
    fetched = fetch_rest(title)
    if not fetched:
        parsed = fetch(title)
        fetched = (parsed[0], str(parsed[1])) if parsed else None
    if not fetched:
        return None
    body, marker = fetched
    with gzip.open(body_path, "wt", encoding="utf-8") as handle:
        handle.write(body)
    with open(meta_path, "w", encoding="utf-8") as handle:
        handle.write(marker)
    return body, marker


def catalog_names(path: str) -> dict[str, tuple[int | None, str]]:
    import sqlite3

    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {sid: (cid, name) for sid, cid, name in connection.execute("SELECT id, cid, name FROM substance")}
    finally:
        connection.close()


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Mine Wikipedia pharmacology tables")
    parser.add_argument("--titles", default=str(data_dir() / "wikipedia_titles.json"))
    parser.add_argument("--out", default=str(data_dir() / "wikipedia_records.jsonl"))
    parser.add_argument("--catalog", help="substances.sqlite, for cid and name identity")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args(argv)

    with open(args.titles, encoding="utf-8") as handle:
        data = json.load(handle)
    titles: dict[str, str] = data["titles"]
    identity = catalog_names(args.catalog) if args.catalog else {}
    # Name-only catalog rows share a compound with a CID row; borrow that CID.
    cid_by_name = {normalize(name): cid for cid, name in identity.values() if cid and name}
    for catalog_id, (cid, name) in list(identity.items()):
        if cid is None and name:
            twin = cid_by_name.get(normalize(name))
            if twin:
                identity[catalog_id] = (twin, name)
    by_title: dict[str, list[str]] = {}
    for catalog_id, title in titles.items():
        by_title.setdefault(title, []).append(catalog_id)

    index = targets_index()
    print(f"  targets indexed {sum(len(part) for part in index.values())}  titles {len(by_title)}")
    os.makedirs(data_dir() / "wikipedia_cache", exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    written = 0
    pages = 0
    titles_sorted = sorted(by_title.items())
    if args.limit:
        titles_sorted = titles_sorted[: args.limit]
    with open(args.out, "w", encoding="utf-8") as sink:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {pool.submit(load_page, title): title for title, _ in titles_sorted}
            for future in as_completed(futures):
                title = futures[future]
                pages += 1
                fetched = future.result()
                if not fetched:
                    continue
                body, revid = fetched
                for catalog_id in by_title[title]:
                    cid, name = identity.get(catalog_id, (None, None))
                    for record in parse_article(body, index, title, revid, catalog_id):
                        record["cid"] = cid
                        record["name"] = name
                        sink.write(json.dumps(record, sort_keys=True) + "\n")
                        written += 1
                if pages % 50 == 0:
                    print(f"  {pages}/{len(titles_sorted)} pages, {written} rows", flush=True)
    print(f"  pages {pages}  rows {written}")
    if UNRESOLVED:
        print("  unresolved target labels:")
        for label, count in UNRESOLVED.most_common(15):
            print(f"    {label:28s} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
