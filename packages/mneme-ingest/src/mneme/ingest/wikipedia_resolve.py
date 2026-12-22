"""Resolve catalog substances to English Wikipedia articles.

Three passes, cheapest first: Wikidata QID sitelinks, PubChem CID to Wikidata
sitelink, then a batched title lookup by name.

    mneme-wikipedia-resolve --catalog substances.sqlite --out data/wikipedia_titles.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time

import requests

from mneme.core.http import user_agent
from mneme.core.paths import data_dir

API = "https://en.wikipedia.org/w/api.php"
WD_API = "https://www.wikidata.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"
PAUSE = 0.12
BATCH = 50


def call(url: str, params: dict, tries: int = 3) -> dict | None:
    for attempt in range(tries):
        try:
            response = requests.get(url, params=params, headers={"User-Agent": user_agent()}, timeout=40)
            if response.status_code == 429:
                time.sleep(3 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as error:
            print(f"  {error}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return None


def chunks(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def qid_sitelinks(qids: list[str]) -> dict[str, str]:
    titles: dict[str, str] = {}
    for batch in chunks(qids, BATCH):
        data = call(
            WD_API,
            {
                "action": "wbgetentities",
                "ids": "|".join(batch),
                "props": "sitelinks",
                "sitefilter": "enwiki",
                "format": "json",
            },
        )
        for qid, entity in ((data or {}).get("entities") or {}).items():
            link = (entity.get("sitelinks") or {}).get("enwiki") or {}
            if link.get("title"):
                titles[qid] = link["title"]
        time.sleep(PAUSE)
    return titles


def cid_sitelinks(cids: list[int]) -> dict[int, str]:
    titles: dict[int, str] = {}
    query = """
    SELECT ?cid ?article WHERE {
      VALUES ?cid { %s }
      ?item wdt:P662 ?cid .
      ?article schema:about ?item ;
               schema:isPartOf <https://en.wikipedia.org/> .
    }
    """
    for batch in chunks(cids, 100):
        values = " ".join(f'"{cid}"' for cid in batch)
        data = call(SPARQL, {"query": query % values, "format": "json"})
        for binding in (data or {}).get("results", {}).get("bindings") or []:
            url = binding["article"]["value"]
            title = url.rsplit("/", 1)[-1].replace("_", " ")
            titles[int(binding["cid"]["value"])] = title
        time.sleep(0.4)
    return titles


def title_batch(names: list[str]) -> dict[str, str]:
    """Title lookup by name; returns the normalized name to existing article title."""
    found: dict[str, str] = {}
    for batch in chunks(names, BATCH):
        data = call(
            API, {"action": "query", "format": "json", "redirects": 1, "titles": "|".join(batch), "prop": "info"}
        )
        pages = (data or {}).get("query", {}).get("pages") or {}
        if isinstance(pages, dict):
            pages = list(pages.values())
        existing = {page["title"] for page in pages if "missing" not in page}
        back = {row["to"]: row["from"] for row in (data or {}).get("query", {}).get("redirects") or []}
        normalized = {row["to"]: row["from"] for row in (data or {}).get("query", {}).get("normalized") or []}
        for title in existing:
            key = back.get(title) or normalized.get(title) or title
            found[key] = title
        time.sleep(PAUSE)
    return found


def catalog_rows(path: str) -> list[tuple[str, int | None, str]]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return list(connection.execute("SELECT id, cid, name FROM substance ORDER BY id"))
    finally:
        connection.close()


def build(catalog: str) -> dict:
    rows = catalog_rows(catalog)
    qid_of = {
        sid: sid.split(":", 1)[1]
        for sid, _, _ in rows
        if sid.startswith("wd:") and re.fullmatch(r"Q\d+", sid.split(":", 1)[1] or "")
    }
    cid_of = {sid: int(cid) for sid, cid, _ in rows if cid}
    name_of = {sid: name for sid, _, name in rows if name}

    print(f"  wd QIDs {len(qid_of)}  cids {len(cid_of)}")
    by_qid = qid_sitelinks(sorted(set(qid_of.values())))
    print(f"  sitelinks from QID {len(by_qid)}")
    by_cid = cid_sitelinks(sorted(set(cid_of.values()) - set()))
    print(f"  sitelinks from CID {len(by_cid)}")

    titles: dict[str, str] = {}
    for sid, qid in qid_of.items():
        if qid in by_qid:
            titles[sid] = by_qid[qid]
    for sid, cid in cid_of.items():
        if sid not in titles and cid in by_cid:
            titles[sid] = by_cid[cid]

    unresolved = [(sid, name_of[sid]) for sid in name_of if sid not in titles]
    found = title_batch([name for _, name in unresolved])
    for sid, name in unresolved:
        title = found.get(name)
        if title and "disambiguation" not in title.lower():
            titles[sid] = title
    print(f"  titles {len(titles)} of {len(rows)}")
    return {"catalog": os.path.abspath(catalog), "titles": titles}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Resolve catalog substances to Wikipedia articles")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--out", default=str(data_dir() / "wikipedia_titles.json"))
    args = parser.parse_args(argv)

    result = build(args.catalog)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=0, sort_keys=True)
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
