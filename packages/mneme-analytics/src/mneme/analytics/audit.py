"""Ingest audit: row counts per source, duplicate check, cross-source agreement."""

from __future__ import annotations

import sys

from mneme.db import get_conn

PER_SOURCE = """
SELECT source,
       count(*)                                             AS rows,
       count(DISTINCT substance_id)                          AS substances,
       count(DISTINCT target_id)                             AS targets,
       count(DISTINCT COALESCE(upstream_source, source))      AS upstreams
FROM measurements
GROUP BY source
ORDER BY rows DESC
"""

DUPLICATES = """
SELECT count(*) AS dup_keys
FROM (
    SELECT source, source_record_id
    FROM measurements
    WHERE source_record_id IS NOT NULL
    GROUP BY 1, 2
    HAVING count(*) > 1
) d
"""

PROVENANCE = """
SELECT count(*) FILTER (WHERE source_record_id IS NULL) AS without_record_id,
       count(*) FILTER (WHERE study_key IS NULL)        AS without_study_key,
       count(*) FILTER (WHERE source_priority IS NULL)  AS without_priority,
       count(*) FILTER (WHERE source_url IS NULL)       AS without_url,
       count(*) FILTER (WHERE value_nm <= 0)            AS non_positive
FROM measurements
"""

TIER_COUNTS = """
SELECT evidence_tier, count(*) AS rows
FROM measurements
GROUP BY evidence_tier
ORDER BY evidence_tier
"""

WIKIPEDIA_GAPS = "SELECT count(*) FROM v_wikipedia_unmatched"

CROSS_SOURCE = """
SELECT count(*) AS clusters,
       count(*) FILTER (WHERE study_count >= 2) AS multi_study
FROM v_canonical_affinity
"""

AGREEMENT = """
SELECT s.name, t.gene, c.metric_type, c.species,
       round(c.min_nm::numeric, 4) AS min_nm,
       round(c.max_nm::numeric, 2) AS max_nm,
       round(c.pki_spread::numeric, 2) AS spread,
       c.source_count
FROM v_measurement_conflicts c
JOIN substances s ON s.id = c.substance_id
JOIN targets t ON t.uniprot_id = c.target_id
ORDER BY c.pki_spread DESC
LIMIT %s
"""


def main(limit: int = 12) -> None:
    conn = get_conn()
    cur = conn.cursor()

    print("== rows per source ==")
    cur.execute(PER_SOURCE)
    print(f"{'source':14s} {'rows':>10s} {'substances':>11s} {'targets':>8s} {'upstreams':>9s}")
    for row in cur.fetchall():
        print(f"{row[0]:14s} {row[1]:>10d} {row[2]:>11d} {row[3]:>8d} {row[4]:>9d}")

    print("\n== evidence tiers ==")
    cur.execute(TIER_COUNTS)
    for tier, rows in cur.fetchall():
        print(f"{tier:14s} {rows:>10d}")
    cur.execute(WIKIPEDIA_GAPS)
    print("wikipedia gap clusters:", cur.fetchone()[0])

    print("\n== provenance ==")
    cur.execute(DUPLICATES)
    print("duplicate (source, source_record_id) keys:", cur.fetchone()[0])
    cur.execute(PROVENANCE)
    print("rows without record id / study key / priority / url / positive value:", cur.fetchone())

    print("\n== canonical layer ==")
    cur.execute(CROSS_SOURCE)
    clusters, multi = cur.fetchone()
    print(f"clusters {clusters}, of which multi-study {multi} ({100.0 * multi / max(clusters, 1):.1f}%)")

    print(f"\n== top {limit} cross-source disagreements ==")
    cur.execute(AGREEMENT, (limit,))
    for name, gene, metric, species, min_nm, max_nm, spread, studies in cur.fetchall():
        print(
            f"{name:24s} {gene:8s} {metric:5s} {species:10s} "
            f"{min_nm:>10} to {max_nm:>10} nM  spread {spread}  studies {studies}"
        )

    cur.close()
    conn.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 12)
