"""Remove measurements whose substance is outside the Journal catalog scope."""

from __future__ import annotations

import argparse
import json
import os
import sys

from mneme.core.paths import data_dir
from mneme.core.substances import SubstanceResolver
from mneme.db import get_conn


def slugify_name(name: str) -> str:
    return " ".join((name or "").lower().replace("-", " ").replace("_", " ").split())


def allowed_substance_ids(scope: dict) -> set[str]:
    ids = {f"cid:{cid}" for cid in scope.get("cids", [])}
    ids.update(f"ik:{inchikey}" for inchikey in scope.get("inchikeys", []))
    ids.update(scope.get("canonical_ids", []))
    if scope.get("catalog_substances"):
        ids.update(SubstanceResolver.from_scope(scope).canonical_ids)
    for name in scope.get("names", []) + scope.get("aliases", []):
        if name and name.strip():
            ids.add(f"name:{slugify_name(name)}")
    return ids


def allowed_name_slugs(scope: dict) -> set[str]:
    return {slugify_name(name) for name in scope.get("names", []) + scope.get("aliases", []) if name and name.strip()}


def trim(conn, scope: dict, dry_run: bool = False) -> tuple[int, int, int]:
    ids = sorted(allowed_substance_ids(scope))
    names = sorted(allowed_name_slugs(scope))
    cur = conn.cursor()
    cur.execute("CREATE TEMP TABLE _scope_substance (id TEXT PRIMARY KEY) ON COMMIT DROP")
    cur.executemany("INSERT INTO _scope_substance (id) VALUES (%s) ON CONFLICT DO NOTHING", [(value,) for value in ids])
    cur.execute("CREATE TEMP TABLE _scope_name (slug TEXT PRIMARY KEY) ON COMMIT DROP")
    cur.executemany("INSERT INTO _scope_name (slug) VALUES (%s) ON CONFLICT DO NOTHING", [(value,) for value in names])
    outside_sql = (
        "NOT EXISTS (SELECT 1 FROM _scope_substance s WHERE s.id = m.substance_id) "
        "AND NOT EXISTS ("
        "SELECT 1 FROM substances sub JOIN _scope_name n "
        "ON n.slug = btrim(regexp_replace(lower(replace(replace(coalesce(sub.name, ''), '-', ' '), '_', ' ')), '\\s+', ' ', 'g')) "
        "WHERE sub.id = m.substance_id)"
    )
    cur.execute("SELECT count(*) FROM measurements")
    before = cur.fetchone()[0]
    cur.execute(f"SELECT count(*) FROM measurements m WHERE {outside_sql}")
    outside = cur.fetchone()[0]
    if dry_run:
        conn.rollback()
        return before, outside, before
    cur.execute(f"DELETE FROM measurements m WHERE {outside_sql}")
    deleted = cur.rowcount
    conn.commit()
    cur.execute("SELECT count(*) FROM measurements")
    after = cur.fetchone()[0]
    cur.close()
    return before, deleted, after


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Trim measurements outside the Journal catalog scope")
    parser.add_argument("--scope", help="catalog_scope.json; defaults to data/catalog_scope.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    scope_path = args.scope
    if not scope_path:
        candidate = data_dir() / "catalog_scope.json"
        if candidate.exists():
            scope_path = str(candidate)
    if not scope_path or not os.path.exists(scope_path):
        print("catalog scope not found; run mneme-catalog-scope first", file=sys.stderr)
        return 2
    with open(scope_path, encoding="utf-8") as handle:
        scope = json.load(handle)
    conn = get_conn()
    try:
        before, deleted, after = trim(conn, scope, dry_run=args.dry_run)
    finally:
        conn.close()
    label = "would delete" if args.dry_run else "deleted"
    print(f"measurements before {before}, {label} {deleted}, after {after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
