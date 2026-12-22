"""Export the live catalog-scoped MNEME PostgreSQL snapshot to SQLite SQL for D1."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

import psycopg2

from mneme.core.substances import SubstanceResolver, name_tokens
from mneme.ingest.catalog_scope import default_cache_path, load_cache, load_catalog


def alias_values(name: str | None) -> set[str]:
    values = set()
    if name and name.strip():
        values.add(name.strip())
        values.update(name_tokens(name))
    return values


def load_resolver(catalog_path: Path | None, scope_path: Path) -> SubstanceResolver:
    if catalog_path is not None:
        substances, aliases = load_catalog(catalog_path, load_cache(default_cache_path()))
        return SubstanceResolver(substances, aliases)
    if not scope_path.exists():
        raise SystemExit(f"scope file not found: {scope_path}; pass --catalog or --scope")
    scope = json.loads(scope_path.read_text(encoding="utf-8"))
    if scope.get("catalog_substances"):
        return SubstanceResolver.from_scope(scope)
    catalog = Path(scope["catalog"])
    substances, aliases = load_catalog(catalog, load_cache(default_cache_path()))
    return SubstanceResolver(substances, aliases)


def export(
    pg_dsn: str,
    sqlite_path: Path,
    sql_path: Path,
    resolver: SubstanceResolver,
) -> dict[str, int]:
    if sqlite_path.exists():
        sqlite_path.unlink()
    sqlite = sqlite3.connect(sqlite_path)
    sqlite.executescript(
        """
        CREATE TABLE substances (id TEXT PRIMARY KEY, name TEXT, display_name TEXT, cid INTEGER, inchikey TEXT);
        CREATE TABLE catalog_aliases (substance_id TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY (substance_id, alias));
        CREATE TABLE targets (uniprot_id TEXT PRIMARY KEY, gene TEXT, name TEXT);
        CREATE TABLE measurements (
            id INTEGER PRIMARY KEY, substance_id TEXT, target_id TEXT, metric_type TEXT,
            value_nm REAL, pki_value REAL, relation TEXT, emax REAL, action_type TEXT,
            signaling_pathway TEXT, species TEXT, source TEXT, upstream_source TEXT,
            evidence_tier TEXT, pmid TEXT, doi TEXT, source_url TEXT, confidence TEXT,
            study_key TEXT, updated_at TEXT, tissue TEXT
        );
        CREATE TABLE canonical (
            substance_id TEXT, target_id TEXT, metric_type TEXT, action_type TEXT,
            signaling_pathway TEXT, species TEXT, value_nm REAL, pki_value REAL,
            relation TEXT, emax REAL, hill_slope REAL, tissue TEXT, effective_source TEXT,
            representative_source TEXT, representative_upstream TEXT, representative_priority INTEGER,
            representative_record TEXT, row_count INTEGER, source_count INTEGER, study_count INTEGER,
            min_pki REAL, max_pki REAL, mean_pki REAL, pki_spread REAL, cluster_key REAL,
            doi TEXT, pmid TEXT, representative_source_url TEXT
        );
        """
    )
    pg = psycopg2.connect(pg_dsn)
    cur = pg.cursor()
    cur.execute("SELECT id, name, cid, inchikey FROM substances ORDER BY id")
    raw_substances = cur.fetchall()
    canonical_of: dict[str, str] = {}
    aliases: dict[str, set[str]] = defaultdict(set)
    meta: dict[str, dict] = {}
    for canonical_id in sorted(resolver.canonical_ids):
        record = resolver.get(canonical_id)
        if record is None:
            continue
        meta[canonical_id] = {"name": record.name, "cid": record.cid, "inchikey": record.inchikey}
        aliases[canonical_id].update(resolver.aliases_for(canonical_id))
    for substance_id, name, cid, inchikey in raw_substances:
        canonical = resolver.canonical(raw_id=substance_id, name=name, cid=cid, inchikey=inchikey)
        target_id = canonical.id if canonical is not None else substance_id
        canonical_of[substance_id] = target_id
        aliases[target_id].update(alias_values(name))
        if substance_id != target_id:
            aliases[target_id].add(substance_id)
        entry = meta.setdefault(
            target_id,
            {
                "name": canonical.name if canonical is not None else name,
                "cid": canonical.cid if canonical is not None else cid,
                "inchikey": canonical.inchikey if canonical is not None else inchikey,
            },
        )
        if entry["cid"] is None and cid is not None:
            entry["cid"] = cid
        if not entry["inchikey"] and inchikey:
            entry["inchikey"] = inchikey
        if canonical is not None:
            aliases[target_id].update(resolver.aliases_for(canonical.id))

    cur.execute("SELECT to_regclass('public.substance_aliases')")
    if cur.fetchone()[0]:
        cur.execute("SELECT substance_id, alias FROM substance_aliases")
        for substance_id, alias in cur.fetchall():
            if alias and alias.strip():
                aliases[substance_id].add(alias.strip())

    cur.execute(
        """SELECT id, substance_id, target_id, metric_type, value_nm, pki_value, relation,
                  emax, action_type, signaling_pathway, species, source, upstream_source,
                  evidence_tier, pmid, doi, source_url, confidence, study_key, updated_at::text, tissue
           FROM measurements ORDER BY id"""
    )
    measurement_rows = cur.fetchall()
    measured_ids = {row[1] for row in measurement_rows}
    stale = sorted(sid for sid in measured_ids if canonical_of.get(sid, sid) != sid)
    if stale:
        pg.close()
        sqlite.close()
        raise RuntimeError(
            f"{len(stale)} measured substance ids are not canonical; run mneme-canonicalize before export"
        )
    display_ids = sorted(resolver.canonical_ids | measured_ids)

    sqlite.executemany(
        "INSERT INTO substances VALUES (?,?,?,?,?)",
        [
            (
                substance_id,
                meta.get(substance_id, {}).get("name") or substance_id,
                meta.get(substance_id, {}).get("name") or substance_id,
                meta.get(substance_id, {}).get("cid"),
                meta.get(substance_id, {}).get("inchikey"),
            )
            for substance_id in display_ids
        ],
    )
    alias_rows = sorted(
        (substance_id, alias) for substance_id in display_ids for alias in aliases.get(substance_id, set())
    )
    sqlite.executemany("INSERT OR IGNORE INTO catalog_aliases VALUES (?,?)", alias_rows)
    cur.execute("SELECT uniprot_id, gene, name FROM targets")
    sqlite.executemany("INSERT INTO targets VALUES (?,?,?)", cur.fetchall())
    sqlite.executemany(
        "INSERT INTO measurements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        measurement_rows,
    )
    cur.execute("SELECT * FROM v_canonical_affinity")
    columns = [description[0] for description in cur.description]
    placeholders = ",".join("?" for _ in columns)
    canonical_rows = cur.fetchall()
    sqlite.executemany(f"INSERT INTO canonical VALUES ({placeholders})", canonical_rows)
    sqlite.executescript(
        """
        CREATE INDEX idx_measurements_substance ON measurements(substance_id);
        CREATE INDEX idx_measurements_tier ON measurements(evidence_tier);
        CREATE INDEX idx_canonical_substance ON canonical(substance_id);
        CREATE INDEX idx_substances_name ON substances(name);
        CREATE INDEX idx_substances_display_name ON substances(display_name);
        CREATE INDEX idx_catalog_aliases_alias ON catalog_aliases(alias);
        """
    )
    sqlite.commit()
    pg.close()
    with open(sql_path, "w", encoding="utf-8") as handle:
        for line in sqlite.iterdump():
            handle.write(line + "\n")
    sqlite.close()
    summary = {
        "substances": len(display_ids),
        "catalog_substances": len(resolver.canonical_ids),
        "measured_substances": len(measured_ids),
        "aliases": len(alias_rows),
        "measurements": len(measurement_rows),
        "canonical": len(canonical_rows),
    }
    print(f"wrote {sqlite_path} and {sql_path}: {summary}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg", default="host=127.0.0.1 port=5432 dbname=mneme user=postgres")
    parser.add_argument("--sqlite", default="mneme_d1.sqlite")
    parser.add_argument("--sql", default="mneme_d1.sql")
    parser.add_argument("--catalog", default=None)
    parser.add_argument("--scope", default="data/catalog_scope.json")
    args = parser.parse_args()
    resolver = load_resolver(Path(args.catalog) if args.catalog else None, Path(args.scope))
    export(args.pg, Path(args.sqlite), Path(args.sql), resolver)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
