"""Build the ingest allow-list from the Nepenthe Journal catalog.

The catalog is the scope: every adapter keeps only rows whose compound is in it.
PubChem fills the InChIKey for catalog CIDs, because ChEMBL and GLASS2 key on it.

    mneme-catalog-scope --catalog path/to/substances.sqlite
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from mneme.core.paths import data_dir
from mneme.core.substances import CatalogSubstance, SubstanceResolver

PUBCHEM = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cids}/property/InChIKey/JSON"


def default_cache_path() -> str:
    return str(data_dir() / "pubchem_inchikeys.json")


def load_cache(path: str | None = None) -> dict[int, str | None]:
    path = path or default_cache_path()
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return {int(k): v for k, v in json.load(handle).items()}


def save_cache(cache: dict[int, str | None], path: str | None = None) -> None:
    path = path or default_cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({str(k): v for k, v in sorted(cache.items())}, handle, indent=0)


def _request(url: str) -> dict[int, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "MNEME/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.loads(response.read())
    found = {}
    for row in payload.get("PropertyTable", {}).get("Properties", []):
        if row.get("InChIKey"):
            found[int(row["CID"])] = row["InChIKey"]
    return found


def fetch_inchikeys(cids: list[int], retries: int = 3) -> dict[int, str]:
    """One PUG REST call per chunk; a bad CID fails the chunk, so retry it alone."""
    found: dict[int, str] = {}
    for start in range(0, len(cids), 50):
        chunk = cids[start : start + 50]
        url = PUBCHEM.format(cids=",".join(str(c) for c in chunk))
        for attempt in range(retries):
            try:
                found.update(_request(url))
                break
            except urllib.error.HTTPError as error:
                if error.code == 400 and len(chunk) > 1:
                    for cid in chunk:
                        try:
                            found.update(_request(PUBCHEM.format(cids=str(cid))))
                        except urllib.error.HTTPError:
                            continue
                    break
                print(f"  chunk {start}: {error}", file=sys.stderr)
                if attempt == retries - 1:
                    raise
                time.sleep(2 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
                print(f"  chunk {start}: {error}", file=sys.stderr)
                if attempt == retries - 1:
                    raise
                time.sleep(2 * (attempt + 1))
        print(f"\r  resolved {min(start + 50, len(cids))}/{len(cids)}", end="")
    print()
    return found


def catalog_rows(path: str) -> list[tuple[str, int | None, str]]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return list(connection.execute("SELECT id, cid, name FROM substance ORDER BY id"))
    finally:
        connection.close()


def catalog_aliases(path: str) -> list[str]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return sorted(
            {
                alias.strip()
                for (alias,) in connection.execute("SELECT alias FROM substance_alias")
                if alias and alias.strip()
            }
        )
    finally:
        connection.close()


def load_catalog(
    path: str | Path, cache: dict[int, str | None] | None = None
) -> tuple[list[CatalogSubstance], list[tuple[str, str]]]:
    """Read catalog records and aliases, attaching InChIKeys from the CID cache."""
    cache = cache or {}
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = list(connection.execute("SELECT id, name, cid FROM substance ORDER BY id"))
        aliases = list(
            connection.execute("SELECT substance_id, alias FROM substance_alias ORDER BY substance_id, alias")
        )
    finally:
        connection.close()
    substances = [
        CatalogSubstance(
            id=substance_id,
            name=name or "",
            cid=int(cid) if cid is not None else None,
            inchikey=cache.get(int(cid)) if cid is not None else None,
        )
        for substance_id, name, cid in rows
    ]
    return substances, aliases


def resolver_for(catalog: str | Path, cache_path: str | None = None) -> SubstanceResolver:
    """Build a resolver straight from the catalog SQLite snapshot."""
    cache = load_cache(cache_path or default_cache_path())
    substances, aliases = load_catalog(catalog, cache)
    return SubstanceResolver(substances, aliases)


def build(catalog: str, cache_path: str | None = None) -> dict:
    cache_path = cache_path or default_cache_path()
    rows = catalog_rows(catalog)
    aliases = catalog_aliases(catalog)
    cids = sorted({cid for _, cid, _ in rows if cid is not None})
    cache = load_cache(cache_path)
    missing = [cid for cid in cids if cache.get(cid) is None]
    if missing:
        print(f"resolving {len(missing)} CIDs on PubChem")
        fetched = fetch_inchikeys(missing)
        for cid in missing:
            cache[cid] = fetched.get(cid)
        save_cache(cache, cache_path)

    inchikeys = sorted({cache[cid] for cid in cids if cache.get(cid)})
    substances, alias_pairs = load_catalog(catalog, cache)
    resolver = SubstanceResolver(substances, alias_pairs)
    catalog_aliases_by_id: dict[str, list[str]] = {}
    for substance_id, alias in alias_pairs:
        if alias and alias.strip():
            catalog_aliases_by_id.setdefault(substance_id, []).append(alias.strip())
    scope = {
        "catalog": os.path.abspath(catalog),
        "substances": len(rows),
        "cids": cids,
        "inchikeys": inchikeys,
        "names": sorted({name for _, _, name in rows if name}),
        "aliases": aliases,
        "cid_to_inchikey": {str(cid): cache[cid] for cid in cids if cache.get(cid)},
        "unresolved_cids": [cid for cid in cids if not cache.get(cid)],
        "catalog_substances": {
            substance.id: {
                "name": substance.name,
                "cid": substance.cid,
                "inchikey": substance.inchikey,
            }
            for substance in substances
        },
        "catalog_aliases": {
            substance_id: sorted(set(values)) for substance_id, values in sorted(catalog_aliases_by_id.items())
        },
        "canonical_ids": sorted(resolver.canonical_ids),
    }
    print(
        f"  substances {len(rows)}  cids {len(cids)}  inchikeys {len(inchikeys)}  "
        f"unresolved {len(scope['unresolved_cids'])}"
    )
    return scope


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Scope MNEME ingest to the Journal catalog")
    parser.add_argument("--catalog", required=True, help="substances.sqlite from the Journal build")
    parser.add_argument("--out", default=str(data_dir() / "catalog_scope.json"))
    parser.add_argument("--cache", default=default_cache_path())
    args = parser.parse_args(argv)

    scope = build(args.catalog, args.cache)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(scope, handle, indent=0, sort_keys=True)
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
