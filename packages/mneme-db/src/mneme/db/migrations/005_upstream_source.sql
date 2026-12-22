-- 005: Track upstream sources carried inside derived datasets.

ALTER TABLE measurements ADD COLUMN IF NOT EXISTS upstream_source TEXT;

DROP VIEW IF EXISTS v_measurement_conflicts;
DROP VIEW IF EXISTS v_canonical_affinity;

CREATE VIEW v_canonical_affinity AS
WITH keyed AS (
    SELECT
        m.id,
        m.substance_id,
        m.target_id,
        m.metric_type,
        m.species_key,
        COALESCE(m.action_type, '')        AS action_key,
        COALESCE(m.signaling_pathway, '')  AS pathway_key,
        COALESCE(m.upstream_source, m.source) AS effective_source,
        CASE
            WHEN m.pki_value IS NOT NULL
                THEN round(m.pki_value::numeric, 1)::double precision
            ELSE round(log(m.value_nm::numeric), 1)::double precision
        END AS cluster_key,
        m.value_nm,
        m.pki_value,
        m.relation,
        m.emax,
        m.hill_slope,
        m.action_type,
        m.signaling_pathway,
        m.species,
        m.tissue,
        m.source,
        m.upstream_source,
        m.source_priority,
        m.source_record_id,
        m.confidence,
        m.doi,
        m.pmid
    FROM (
        SELECT *, lower(COALESCE(species, 'human')) AS species_key
        FROM measurements
    ) m
    WHERE m.confidence <> 'low'
      AND m.value_nm > 0
),
agg AS (
    SELECT
        substance_id,
        target_id,
        metric_type,
        species_key,
        action_key,
        pathway_key,
        cluster_key,
        count(*)                          AS row_count,
        count(DISTINCT effective_source)  AS source_count,
        min(pki_value)                    AS min_pki,
        max(pki_value)                    AS max_pki,
        avg(pki_value)                    AS mean_pki
    FROM keyed
    GROUP BY 1, 2, 3, 4, 5, 6, 7
),
ranked AS (
    SELECT
        k.*,
        a.row_count,
        a.source_count,
        a.min_pki,
        a.max_pki,
        a.mean_pki,
        row_number() OVER (
            PARTITION BY k.substance_id, k.target_id, k.metric_type, k.species_key,
                         k.action_key, k.pathway_key, k.cluster_key
            ORDER BY k.source_priority, k.id
        ) AS rn
    FROM keyed k
    JOIN agg a
      ON a.substance_id = k.substance_id
     AND a.target_id    = k.target_id
     AND a.metric_type  = k.metric_type
     AND a.species_key  = k.species_key
     AND a.action_key   = k.action_key
     AND a.pathway_key  = k.pathway_key
     AND a.cluster_key  = k.cluster_key
)
SELECT
    substance_id,
    target_id,
    metric_type,
    action_type,
    signaling_pathway,
    species,
    value_nm,
    pki_value,
    relation,
    emax,
    hill_slope,
    tissue,
    effective_source,
    source            AS representative_source,
    upstream_source   AS representative_upstream,
    source_priority   AS representative_priority,
    source_record_id  AS representative_record,
    row_count,
    source_count,
    min_pki,
    max_pki,
    mean_pki,
    (max_pki - min_pki) AS pki_spread,
    cluster_key,
    doi,
    pmid
FROM ranked
WHERE rn = 1;

CREATE VIEW v_measurement_conflicts AS
SELECT
    c.substance_id,
    s.name  AS substance_name,
    c.target_id,
    t.gene,
    c.metric_type,
    c.action_type,
    c.signaling_pathway,
    c.species,
    c.value_nm,
    c.pki_value,
    c.representative_source,
    c.source_count,
    c.row_count,
    c.min_pki,
    c.max_pki,
    c.pki_spread,
    CASE
        WHEN c.pki_spread > 1.0 THEN 'CRITICAL: >10x across sources'
        WHEN c.pki_spread > 0.5 THEN 'WARNING: >3x across sources'
        ELSE 'MINOR: 2x to 3x'
    END AS flag
FROM v_canonical_affinity c
JOIN substances s ON s.id = c.substance_id
JOIN targets    t ON t.uniprot_id = c.target_id
WHERE c.source_count >= 2
  AND c.pki_spread > 0.3
ORDER BY c.pki_spread DESC;
