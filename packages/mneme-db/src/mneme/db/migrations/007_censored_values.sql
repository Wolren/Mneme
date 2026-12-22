-- 007: Treat censored values as inactivity flags rather than affinities.

DROP VIEW IF EXISTS v_measurement_conflicts;

CREATE VIEW v_measurement_conflicts AS
WITH pair AS (
    SELECT
        m.substance_id,
        m.target_id,
        m.metric_type,
        lower(COALESCE(m.species, 'human')) AS species_key,
        COALESCE(m.action_type, '')          AS action_key,
        COALESCE(m.signaling_pathway, '')    AS pathway_key,
        count(*)                             AS row_count,
        count(DISTINCT COALESCE(m.upstream_source, m.source)) AS source_count,
        min(m.pki_value)                     AS min_pki,
        max(m.pki_value)                     AS max_pki,
        avg(m.pki_value)                     AS mean_pki,
        (min(m.value_nm) FILTER (WHERE m.value_nm > 0)) AS min_nm,
        (max(m.value_nm) FILTER (WHERE m.value_nm > 0)) AS max_nm
    FROM measurements m
    WHERE m.confidence <> 'low'
      AND m.pki_value IS NOT NULL
      AND m.relation IS NULL
    GROUP BY 1, 2, 3, 4, 5, 6
    HAVING count(DISTINCT COALESCE(m.upstream_source, m.source)) >= 2
)
SELECT
    p.substance_id,
    s.name AS substance_name,
    p.target_id,
    t.gene,
    p.metric_type,
    p.action_key   AS action_type,
    p.pathway_key  AS signaling_pathway,
    p.species_key  AS species,
    p.row_count,
    p.source_count,
    p.min_nm,
    p.max_nm,
    p.min_pki,
    p.max_pki,
    p.mean_pki,
    (p.max_pki - p.min_pki) AS pki_spread,
    CASE
        WHEN p.max_pki - p.min_pki > 1.0 THEN 'CRITICAL: >10x across sources'
        WHEN p.max_pki - p.min_pki > 0.5 THEN 'WARNING: >3x across sources'
        WHEN p.max_pki - p.min_pki > 0.3 THEN 'MINOR: 2x to 3x across sources'
        ELSE 'consistent'
    END AS flag
FROM pair p
JOIN substances s ON s.id = p.substance_id
JOIN targets    t ON t.uniprot_id = p.target_id
WHERE p.max_pki - p.min_pki > 0.3
ORDER BY p.max_pki - p.min_pki DESC;
