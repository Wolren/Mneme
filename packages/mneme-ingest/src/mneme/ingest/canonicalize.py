"""Pin existing substance rows and measurements to canonical catalog records."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass

from mneme.core.paths import data_dir
from mneme.core.substances import CatalogSubstance, SubstanceResolver, name_tokens
from mneme.db import get_conn


@dataclass
class CanonicalizationPlan:
    mapping: dict[str, str]
    targets: dict[str, CatalogSubstance]
    metadata: dict[str, dict]
    aliases: dict[str, set[str]]
    moves: list[tuple[str, str]]
    unresolved: list[str]
    unresolved_with_measurements: list[str]


def _alias_values(name: str | None) -> set[str]:
    values = set()
    if name and name.strip():
        values.add(name.strip())
        values.update(name_tokens(name))
    return {value for value in values if value}


def build_plan(resolver: SubstanceResolver, rows: list[tuple], measured_ids: set[str]) -> CanonicalizationPlan:
    """Plan the merge from raw ``substances`` rows onto catalog identities."""
    mapping: dict[str, str] = {}
    targets: dict[str, CatalogSubstance] = {}
    raw_rows: dict[str, list[tuple]] = {}
    aliases: dict[str, set[str]] = {}
    unresolved: list[str] = []
    for row in rows:
        substance_id, name, cid, inchikey, _smiles, _source = row
        canonical = resolver.canonical(raw_id=substance_id, name=name, cid=cid, inchikey=inchikey)
        if canonical is None:
            unresolved.append(substance_id)
            continue
        mapping[substance_id] = canonical.id
        targets[canonical.id] = canonical
        raw_rows.setdefault(canonical.id, []).append(row)
        aliases.setdefault(canonical.id, set()).update(_alias_values(name))
        if substance_id != canonical.id:
            aliases[canonical.id].add(substance_id)

    metadata: dict[str, dict] = {}
    for canonical_id, canonical in targets.items():
        group = raw_rows.get(canonical_id, [])
        cid = canonical.cid if canonical.cid is not None else next((r[2] for r in group if r[2] is not None), None)
        inchikey = canonical.inchikey or next((r[3] for r in group if r[3]), None)
        smiles = next((r[4] for r in group if r[4]), None)
        existing_source = next((r[5] for r in group if r[0] == canonical_id and r[5]), None)
        metadata[canonical_id] = {
            "id": canonical_id,
            "name": canonical.name,
            "cid": cid,
            "smiles": smiles,
            "inchikey": inchikey,
            "source": existing_source or "catalog",
        }
    moves = [(raw_id, canonical_id) for raw_id, canonical_id in mapping.items() if raw_id != canonical_id]
    unresolved_measured = sorted(set(unresolved) & measured_ids)
    return CanonicalizationPlan(
        mapping=mapping,
        targets=targets,
        metadata=metadata,
        aliases=aliases,
        moves=moves,
        unresolved=unresolved,
        unresolved_with_measurements=unresolved_measured,
    )


def canonicalize(conn, resolver: SubstanceResolver, dry_run: bool = False) -> dict:
    cur = conn.cursor()
    cur.execute("SELECT id, name, cid, inchikey, smiles, source FROM substances ORDER BY id")
    rows = cur.fetchall()
    cur.execute("SELECT DISTINCT substance_id FROM measurements")
    measured_ids = {row[0] for row in cur.fetchall()}
    plan = build_plan(resolver, rows, measured_ids)

    cur.execute("SELECT count(*) FROM measurements WHERE substance_id = ANY(%s)", ([m[0] for m in plan.moves] or [""],))
    moved_measurements = cur.fetchone()[0]
    cur.execute(
        "SELECT count(*) FROM extractions WHERE resolved_substance_id = ANY(%s)",
        ([m[0] for m in plan.moves] or [""],),
    )
    moved_extractions = cur.fetchone()[0]

    summary = {
        "substances_before": len(rows),
        "substances_after": len(plan.targets) + len(plan.unresolved),
        "canonical_substances": len(plan.targets),
        "merged_rows": len(plan.moves),
        "moved_measurements": moved_measurements,
        "moved_extractions": moved_extractions,
        "aliases": sum(len(values) for values in plan.aliases.values()),
        "unresolved": len(plan.unresolved),
        "unresolved_with_measurements": plan.unresolved_with_measurements,
    }
    if dry_run:
        conn.rollback()
        cur.close()
        return summary

    for meta in plan.metadata.values():
        cur.execute(
            """INSERT INTO substances (id, name, cid, smiles, inchikey, source)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (id) DO UPDATE SET
                   name = EXCLUDED.name,
                   cid = COALESCE(EXCLUDED.cid, substances.cid),
                   smiles = COALESCE(substances.smiles, EXCLUDED.smiles),
                   inchikey = COALESCE(EXCLUDED.inchikey, substances.inchikey)""",
            (meta["id"], meta["name"], meta["cid"], meta["smiles"], meta["inchikey"], meta["source"]),
        )
    alias_rows = sorted((substance_id, alias) for substance_id, values in plan.aliases.items() for alias in values)
    if alias_rows:
        from psycopg2.extras import execute_values

        execute_values(
            cur,
            "INSERT INTO substance_aliases (substance_id, alias) VALUES %s ON CONFLICT DO NOTHING",
            alias_rows,
            page_size=1000,
        )
    for raw_id, canonical_id in plan.moves:
        cur.execute(
            "UPDATE extractions SET resolved_substance_id = %s WHERE resolved_substance_id = %s",
            (canonical_id, raw_id),
        )
        cur.execute("UPDATE measurements SET substance_id = %s WHERE substance_id = %s", (canonical_id, raw_id))
    for raw_id, _ in plan.moves:
        cur.execute("DELETE FROM substances WHERE id = %s", (raw_id,))
    conn.commit()
    cur.close()
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Pin substance rows and measurements to canonical catalog records")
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
    if not scope.get("catalog_substances"):
        print("scope has no catalog identity maps; rebuild it with mneme-catalog-scope", file=sys.stderr)
        return 2
    resolver = SubstanceResolver.from_scope(scope)
    conn = get_conn()
    try:
        summary = canonicalize(conn, resolver, dry_run=args.dry_run)
    finally:
        conn.close()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
