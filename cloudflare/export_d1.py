"""Export the live catalog-scoped MNEME PostgreSQL snapshot to SQLite SQL for D1."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import psycopg2


def export(pg_dsn: str, sqlite_path: Path, sql_path: Path) -> None:
    if sqlite_path.exists():
        sqlite_path.unlink()
    sqlite = sqlite3.connect(sqlite_path)
    sqlite.executescript(
        """
        CREATE TABLE substances (id TEXT PRIMARY KEY, name TEXT, cid INTEGER, inchikey TEXT);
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
    sqlite.executemany("INSERT INTO substances VALUES (?,?,?,?)", cur.fetchall())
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
    args = parser.parse_args()
    export(args.pg, Path(args.sqlite), Path(args.sql))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
