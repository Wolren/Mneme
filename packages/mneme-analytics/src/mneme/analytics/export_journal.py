"""Export MNEME canonical affinities into the Journal's payload shapes.

One JSON keyed by catalog substance id, with the six buckets the app decodes:
bindingdbData, chemblData, pdspData, iupharData, wikipediaData, mnemeData.

    mneme-export-journal --catalog substances.sqlite --out mneme_affinity.json
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
from datetime import datetime, timezone

from mneme.db import get_conn

QUERY = """
    SELECT m.substance_id, s.cid, s.name, s.inchikey,
           m.target_id, t.name, t.gene, t.species,
           m.metric_type, m.action_type, m.value_nm, m.relation, m.emax,
           m.representative_source, m.representative_upstream, m.effective_source,
           m.pmid, m.doi, m.study_count, m.representative_source_url
    FROM v_canonical_affinity m
    JOIN substances s ON s.id = m.substance_id
    LEFT JOIN targets t ON t.uniprot_id = m.target_id
    WHERE m.representative_source <> 'paper_mining'
      AND COALESCE(m.representative_upstream, '') <> 'paper_mining'
"""

PAPER_QUERY = """
    SELECT m.substance_id, s.cid, s.name, s.inchikey,
           m.target_id, t.name, t.gene, m.species,
           m.metric_type, m.action_type, m.value_nm, m.relation, m.emax,
           m.source, m.upstream_source, m.source,
           m.pmid, m.doi, 1, m.source_url
    FROM measurements m
    JOIN substances s ON s.id = m.substance_id
    LEFT JOIN targets t ON t.uniprot_id = m.target_id
    WHERE m.source = 'paper_mining'
      AND m.evidence_tier = 'primary'
      AND m.confidence <> 'low'
      AND (m.value_nm > 0 OR m.emax IS NOT NULL)
    ORDER BY m.id
"""

EMAX_QUERY = """
    SELECT m.substance_id, s.cid, s.name, s.inchikey,
           m.target_id, t.name, m.emax, m.source, m.upstream_source
    FROM measurements m
    JOIN substances s ON s.id = m.substance_id
    LEFT JOIN targets t ON t.uniprot_id = m.target_id
    WHERE m.metric_type = 'Emax' AND m.emax IS NOT NULL AND m.confidence <> 'low'
      AND m.evidence_tier = 'primary'
"""

WIKIPEDIA_QUERY = """
    SELECT m.substance_id, s.cid, s.name, s.inchikey,
           m.target_id, t.name, t.gene, m.species,
           m.metric_type, m.action_type, m.value_nm, m.relation, m.emax,
           m.representative_source, m.representative_upstream, m.effective_source,
           m.pmid, m.doi, 1, m.source_url
    FROM v_wikipedia_unmatched m
    JOIN substances s ON s.id = m.substance_id
    LEFT JOIN targets t ON t.uniprot_id = m.target_id
    WHERE m.metric_type IN ('Ki', 'IC50', 'EC50')
"""

WIKIPEDIA_EMAX_QUERY = """
    SELECT m.substance_id, s.cid, s.name, s.inchikey,
           m.target_id, t.name, m.emax
    FROM v_wikipedia_unmatched_emax m
    JOIN substances s ON s.id = m.substance_id
    LEFT JOIN targets t ON t.uniprot_id = m.target_id
"""

ARRAYS = {
    "bindingdbData": "records",
    "chemblData": "bioactivities",
    "pdspData": "records",
    "iupharData": "interactions",
    "wikipediaData": "records",
    "mnemeData": "records",
}

BUCKET = {
    "bindingdb": "bindingdbData",
    "chembl": "chemblData",
    "pdsp": "pdspData",
    "nimh_pdsp": "pdspData",
    "iuphar": "iupharData",
    "wikipedia": "wikipediaData",
    "paper_mining": "mnemeData",
}

FALLBACK = {"bindingdb": "bindingdbData", "chembl": "chemblData", "gtopdb": "iupharData", "wikipedia": "wikipediaData"}


def normalize(name: str) -> str:
    return " ".join((name or "").lower().replace("-", " ").replace("_", " ").split())


def catalog_targets(
    cid: int | None,
    inchikey: str | None,
    substance_name: str | None,
    by_cid: dict[int, list[str]],
    by_inchikey: dict[str, list[str]],
    by_name: dict[str, list[str]],
) -> list[str]:
    """Resolve one MNEME substance to Journal catalog ids by CID, InChIKey, then name."""
    return (
        (by_cid.get(int(cid), []) if cid else [])
        or by_inchikey.get(inchikey or "", [])
        or by_name.get(normalize(substance_name), [])
    )


def catalog_index(catalog: str) -> tuple[dict[int, list[str]], dict[str, list[str]], int]:
    connection = sqlite3.connect(f"file:{catalog}?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT id, cid, name FROM substance").fetchall()
    finally:
        connection.close()
    by_cid: dict[int, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    for substance_id, cid, name in rows:
        if cid:
            by_cid.setdefault(int(cid), []).append(substance_id)
        if name:
            by_name.setdefault(normalize(name), []).append(substance_id)
    return by_cid, by_name, len(rows)


def records_for(row) -> list[tuple[str, dict]]:
    """One record per source family that backs this cluster; composites split on '+'."""
    (
        _,
        _,
        _,
        _,
        target_id,
        target_name,
        gene,
        species,
        metric,
        action,
        value,
        relation,
        emax,
        source,
        upstream,
        effective,
        pmid,
        doi,
        source_count,
    ) = row[:19]
    source_url = row[19] if len(row) > 19 else None
    name = target_name or target_id or "Unknown"
    keys = [k for k in (upstream or "").split("+") if k] or [source]
    out: list[tuple[str, dict]] = []
    for key in keys:
        bucket = BUCKET.get(key) or FALLBACK.get(key)
        if bucket is None:
            continue
        record = None
        if bucket == "bindingdbData" and value is not None:
            record = {
                "targetName": name,
                "uniprotId": target_id,
                "geneSymbol": gene,
                "species": species,
                "affinityType": metric,
                "affinityNM": value,
                "pmid": pmid or "",
            }
        elif bucket == "mnemeData":
            if metric == "Emax":
                if emax is None:
                    record = None
                else:
                    record = {
                        "targetName": name,
                        "targetId": target_id,
                        "gene": gene,
                        "species": species,
                        "type": "Emax",
                        "value": emax,
                        "units": "%",
                        "relation": relation,
                        "action": action,
                        "pmid": pmid or "",
                        "doi": doi or "",
                        "source": "MNEME",
                    }
            elif value is not None:
                record = {
                    "targetName": name,
                    "targetId": target_id,
                    "gene": gene,
                    "species": species,
                    "type": metric,
                    "value": value,
                    "units": "nM",
                    "relation": relation,
                    "action": action,
                    "pmid": pmid or "",
                    "doi": doi or "",
                    "source": "MNEME",
                }
        elif bucket == "chemblData":
            if metric == "Emax" and emax is not None:
                record = {
                    "type": "Emax",
                    "value": emax,
                    "units": "%",
                    "relation": relation,
                    "targetId": target_id,
                    "targetName": name,
                    "assay": None,
                    "action": action,
                }
            elif value is not None:
                record = {
                    "type": metric,
                    "value": value,
                    "units": "nM",
                    "relation": relation,
                    "targetId": target_id,
                    "targetName": name,
                    "assay": None,
                    "action": action,
                }
        elif bucket == "pdspData" and value is not None and metric == "Ki":
            record = {
                "targetName": name,
                "gene": gene,
                "species": species,
                "kiNanoMolar": value,
                "reference": pmid or "",
                "source": "NIMH PDSP",
            }
        elif bucket == "iupharData" and value is not None:
            record = {
                "targetName": name,
                "targetSpecies": species,
                "type": metric,
                "action": action,
                "affinity": f"{value:g}",
                "affinityParameter": metric,
            }
        elif bucket == "wikipediaData":
            record = {"targetName": name, "species": species}
            if metric == "Emax":
                if emax is None:
                    record = None
                else:
                    record["emaxPercent"] = emax
            else:
                record["kiNM"] = value if metric == "Ki" else None
                record["ec50NM"] = value if metric == "EC50" else None
                record["ic50NM"] = value if metric == "IC50" else None
        if record is not None:
            if source_url:
                record["sourceUrl"] = source_url
            out.append((bucket, record))
    return out


def build(catalog: str, scope_path: str | None = None) -> dict:
    by_cid, by_name, catalog_size = catalog_index(catalog)
    by_inchikey: dict[str, list[str]] = {}
    if scope_path:
        with open(scope_path, encoding="utf-8") as handle:
            scope = json.load(handle)
        for cid_text, inchikey in (scope.get("cid_to_inchikey") or {}).items():
            if inchikey:
                by_inchikey[inchikey] = by_cid.get(int(cid_text), [])
    connection = get_conn()
    payloads: dict[str, dict[str, dict]] = {}
    counts: dict[str, int] = {}
    skipped: dict[str, int] = {}
    unmatched: set[str] = set()
    try:
        cursor = connection.cursor()
        cursor.execute(QUERY)
        for row in cursor:
            mneme_id, cid, substance_name, inchikey = row[0], row[1], row[2], row[3]
            targets = catalog_targets(cid, inchikey, substance_name, by_cid, by_inchikey, by_name)
            if not targets:
                unmatched.add(mneme_id)
                continue
            parsed = records_for(row)
            if not parsed:
                key = row[14] or row[13] or "unknown"
                skipped[key] = skipped.get(key, 0) + 1
                continue
            for catalog_id in targets:
                payload = payloads.setdefault(catalog_id, {})
                for bucket, record in parsed:
                    payload.setdefault(bucket, {ARRAYS[bucket]: []})[ARRAYS[bucket]].append(record)
                    counts[bucket] = counts.get(bucket, 0) + 1

        cursor.execute(PAPER_QUERY)
        for row in cursor:
            mneme_id, cid, substance_name, inchikey = row[0], row[1], row[2], row[3]
            targets = catalog_targets(cid, inchikey, substance_name, by_cid, by_inchikey, by_name)
            if not targets:
                unmatched.add(mneme_id)
                continue
            parsed = records_for(row)
            if not parsed:
                skipped["paper_mining"] = skipped.get("paper_mining", 0) + 1
                continue
            for catalog_id in targets:
                payload = payloads.setdefault(catalog_id, {})
                for bucket, record in parsed:
                    payload.setdefault(bucket, {ARRAYS[bucket]: []})[ARRAYS[bucket]].append(record)
                    counts[bucket] = counts.get(bucket, 0) + 1

        cursor.execute(WIKIPEDIA_QUERY)
        for row in cursor:
            mneme_id, cid, substance_name, inchikey = row[0], row[1], row[2], row[3]
            targets = catalog_targets(cid, inchikey, substance_name, by_cid, by_inchikey, by_name)
            if not targets:
                unmatched.add(mneme_id)
                continue
            for catalog_id in targets:
                payload = payloads.setdefault(catalog_id, {})
                for bucket, record in records_for(row):
                    payload.setdefault(bucket, {ARRAYS[bucket]: []})[ARRAYS[bucket]].append(record)
                    counts[bucket] = counts.get(bucket, 0) + 1

        # The canonical view drops Emax because it filters value_nm > 0, so take Emax raw.
        cursor.execute(EMAX_QUERY)
        groups: dict[tuple[str, str, str], list[float]] = {}
        labels: dict[tuple[str, str, str], tuple[str, str]] = {}
        for mneme_id, cid, substance_name, inchikey, target_id, target_name, emax, source, upstream in cursor:
            family = (upstream or source or "").lower()
            if family != "chembl":
                continue
            targets = catalog_targets(cid, inchikey, substance_name, by_cid, by_inchikey, by_name)
            if not targets:
                continue
            bucket = "chemblData"
            for catalog_id in targets:
                key = (catalog_id, bucket, target_id or target_name or "Unknown")
                groups.setdefault(key, []).append(float(emax))
                labels[key] = (target_name or target_id or "Unknown", target_id or "")
        for (catalog_id, bucket, _), values in sorted(groups.items()):
            name, uniprot = labels[(catalog_id, bucket, _)]
            median = statistics.median(sorted(values))
            payload = payloads.setdefault(catalog_id, {})
            rows = payload.setdefault(bucket, {ARRAYS[bucket]: []})[ARRAYS[bucket]]
            rows.append(
                {
                    "type": "Emax",
                    "value": median,
                    "units": "%",
                    "relation": None,
                    "targetId": uniprot or None,
                    "targetName": name,
                    "assay": None,
                    "action": None,
                }
            )
            counts[f"Emax {bucket}"] = counts.get(f"Emax {bucket}", 0) + 1

        cursor.execute(WIKIPEDIA_EMAX_QUERY)
        wiki_groups: dict[tuple[str, str], list[float]] = {}
        wiki_labels: dict[tuple[str, str], str] = {}
        for mneme_id, cid, substance_name, inchikey, target_id, target_name, emax in cursor:
            targets = catalog_targets(cid, inchikey, substance_name, by_cid, by_inchikey, by_name)
            if not targets:
                continue
            target_key = target_id or target_name or "Unknown"
            for catalog_id in targets:
                key = (catalog_id, target_key)
                wiki_groups.setdefault(key, []).append(float(emax))
                wiki_labels[key] = target_name or target_id or "Unknown"
        for (catalog_id, _), values in sorted(wiki_groups.items()):
            name = wiki_labels[(catalog_id, _)]
            median = statistics.median(sorted(values))
            payload = payloads.setdefault(catalog_id, {})
            rows = payload.setdefault("wikipediaData", {ARRAYS["wikipediaData"]: []})[ARRAYS["wikipediaData"]]
            rows.append({"targetName": name, "species": None, "emaxPercent": median})
            counts["Emax wikipediaData"] = counts.get("Emax wikipediaData", 0) + 1
    finally:
        connection.close()

    covered = len(payloads)
    print(
        f"  catalog substances {catalog_size}  cids {len(by_cid)}  covered {covered}  "
        f"unmatched MNEME substances {len(unmatched)}"
    )
    for bucket in sorted(counts):
        print(f"  {bucket:14s} {counts[bucket]:>7d} rows")
    for key, count in sorted(skipped.items()):
        print(f"  skipped {key}: {count} clusters")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "catalog": os.path.abspath(catalog),
        "covered": covered,
        "counts": counts,
        "skipped": skipped,
        "payloads": payloads,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Export MNEME affinities for the Journal catalog")
    parser.add_argument("--catalog", required=True, help="Journal substances.sqlite")
    parser.add_argument("--out", required=True, help="destination JSON")
    parser.add_argument("--scope", help="catalog_scope.json; maps InChIKey-only substances")
    args = parser.parse_args(argv)

    result = build(args.catalog, args.scope)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, separators=(",", ":"), sort_keys=True)
    print(f"  wrote {args.out} ({os.path.getsize(args.out) / 2**20:.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
