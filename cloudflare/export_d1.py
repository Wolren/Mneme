"""Export the live catalog-scoped MNEME PostgreSQL snapshot to SQLite SQL for D1."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

import psycopg2


def slugify(name: str) -> str:
    return " ".join((name or "").lower().replace("-", " ").replace("_", " ").split())


def load_catalog(path: Path) -> tuple[dict[str, str], list[tuple[str, str]]]:
    catalog = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    names = {row[0]: row[1] for row in catalog.execute("SELECT id, name FROM substance")}
    aliases = list(catalog.execute("SELECT substance_id, alias FROM substance_alias"))
    catalog.close()
    return names, aliases


def export(pg_dsn: str, sqlite_path: Path, sql_path: Path, catalog_path: Path) -> None:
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
    cur.execute("SELECT id, name, cid, inchikey FROM substances")
    substance_rows = cur.fetchall()
    catalog_names, catalog_aliases = load_catalog(catalog_path)
    existing_ids = {row[0] for row in substance_rows}
    existing_by_slug = {slugify(row[1] or ""): row[0] for row in substance_rows}
    display_names: dict[str, str] = {}
    alias_rows: set[tuple[str, str]] = set()
    for catalog_id, name in catalog_names.items():
        target_id = catalog_id if catalog_id in existing_ids else existing_by_slug.get(slugify(name))
        if target_id:
            display_names[target_id] = name
            alias_rows.add((target_id, name))
    for catalog_id, alias in catalog_aliases:
        name = catalog_names.get(catalog_id)
        if not name:
            continue
        target_id = catalog_id if catalog_id in existing_ids else existing_by_slug.get(slugify(name))
        if target_id:
            alias_rows.add((target_id, alias))
    sqlite.executemany(
        "INSERT INTO substances VALUES (?,?,?,?,?)",
        [(row[0], row[1], display_names.get(row[0]), row[2], row[3]) for row in substance_rows],
    )
    sqlite.executemany("INSERT OR IGNORE INTO catalog_aliases VALUES (?,?)", sorted(alias_rows))
    cur.execute("SELECT uniprot_id, gene, name FROM targets")
    sqlite.executemany("INSERT INTO targets VALUES (?,?,?)", cur.fetchall())
    cur.execute(
        """SELECT id, substance_id, target_id, metric_type, value_nm, pki_value, relation,
                  emax, action_type, signaling_pathway, species, source, upstream_source,
                  evidence_tier, pmid, doi, source_url, confidence, study_key, updated_at::text, tissue
           FROM measurements"""
    )
    sqlite.executemany("INSERT INTO measurements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", cur.fetchall())
    cur.execute("SELECT * FROM v_canonical_affinity")
    columns = [description[0] for description in cur.description]
    placeholders = ",".join("?" for _ in columns)
    sqlite.executemany(f"INSERT INTO canonical VALUES ({placeholders})", cur.fetchall())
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
    print(f"wrote {sqlite_path} and {sql_path}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg", default="host=127.0.0.1 port=5432 dbname=mneme user=postgres")
    parser.add_argument("--sqlite", default="mneme_d1.sqlite")
    parser.add_argument("--sql", default="mneme_d1.sql")
    parser.add_argument("--catalog", default=None)
    args = parser.parse_args()
    catalog_path = args.catalog
    if not catalog_path:
        scope = json.loads(Path("data/catalog_scope.json").read_text(encoding="utf-8"))
        catalog_path = scope["catalog"]
    export(args.pg, Path(args.sqlite), Path(args.sql), Path(catalog_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
