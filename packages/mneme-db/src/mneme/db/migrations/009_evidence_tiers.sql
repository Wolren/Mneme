-- 009: Separate primary measurements from pooled tertiary summaries such as Wikipedia.

ALTER TABLE measurements
    ADD COLUMN IF NOT EXISTS evidence_tier TEXT NOT NULL DEFAULT 'primary';

UPDATE measurements
SET evidence_tier = 'pooled'
WHERE source = 'wikipedia'
   OR upstream_source = 'wikipedia';

ALTER TABLE measurements
    DROP CONSTRAINT IF EXISTS measurements_evidence_tier_check;
ALTER TABLE measurements
    ADD CONSTRAINT measurements_evidence_tier_check
    CHECK (evidence_tier IN ('primary', 'pooled'));

ALTER TABLE measurements
    DROP CONSTRAINT IF EXISTS measurements_wikipedia_pooled_check;
ALTER TABLE measurements
    ADD CONSTRAINT measurements_wikipedia_pooled_check
    CHECK (source <> 'wikipedia' OR evidence_tier = 'pooled');

CREATE INDEX IF NOT EXISTS idx_meas_tier_source ON measurements(evidence_tier, source);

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
      AND m.evidence_tier = 'primary'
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
      AND m.evidence_tier = 'primary'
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

CREATE OR REPLACE VIEW v_cross_source_consistency AS
WITH stats AS (
    SELECT
        m.substance_id,
        s.name AS substance_name,
        m.target_id,
        t.name AS target_name,
        t.gene,
        m.metric_type,
        COUNT(DISTINCT m.source) AS source_count,
        COUNT(*) AS measurement_count,
        MIN(m.value_nm) AS min_nm,
        MAX(m.value_nm) AS max_nm,
        AVG(m.value_nm) AS mean_nm,
        STDDEV(m.value_nm) AS std_nm,
        AVG(m.pki_value) AS mean_pki,
        STDDEV(m.pki_value) AS std_pki
    FROM measurements m
    JOIN substances s ON m.substance_id = s.id
    JOIN targets t ON m.target_id = t.uniprot_id
    WHERE m.confidence != 'low'
      AND m.evidence_tier = 'primary'
    GROUP BY m.substance_id, s.name, m.target_id, t.name, t.gene, m.metric_type
    HAVING COUNT(DISTINCT m.source) >= 2
)
SELECT
    substance_name,
    target_name,
    gene,
    metric_type,
    source_count,
    measurement_count,
    min_nm,
    max_nm,
    mean_nm,
    std_nm,
    mean_pki,
    std_pki,
    CASE
        WHEN min_nm > 0 THEN (max_nm / min_nm)
        ELSE NULL
    END AS fold_range,
    CASE
        WHEN std_pki IS NOT NULL AND std_pki > 0.5 THEN 'high_variance'
        WHEN std_pki IS NOT NULL AND std_pki > 0.3 THEN 'moderate_variance'
        ELSE 'consistent'
    END AS consistency_rating,
    CASE
        WHEN std_pki IS NOT NULL AND std_pki > 1.0 THEN 'CRITICAL: >10x discrepancy across sources'
        WHEN std_pki IS NOT NULL AND std_pki > 0.5 THEN 'WARNING: >3x discrepancy'
        ELSE 'OK'
    END AS flag
FROM stats
ORDER BY std_pki DESC NULLS LAST;

CREATE OR REPLACE VIEW v_cross_source_outliers AS
SELECT
    m.id AS measurement_id,
    s.name AS substance_name,
    t.name AS target_name,
    t.gene,
    m.metric_type,
    m.value_nm,
    m.pki_value,
    m.source,
    m.pmid,
    m.doi,
    m.confidence,
    AVG(m2.pki_value) OVER (PARTITION BY m.substance_id, m.target_id, m.metric_type) AS mean_pki,
    STDDEV(m2.pki_value) OVER (PARTITION BY m.substance_id, m.target_id, m.metric_type) AS std_pki,
    m.pki_value - AVG(m2.pki_value) OVER (PARTITION BY m.substance_id, m.target_id, m.metric_type) AS pki_deviation
FROM measurements m
JOIN substances s ON m.substance_id = s.id
JOIN targets t ON m.target_id = t.uniprot_id
JOIN measurements m2 ON m.substance_id = m2.substance_id
    AND m.target_id = m2.target_id
    AND m.metric_type = m2.metric_type
    AND m.id != m2.id
WHERE m.confidence != 'low'
  AND m2.confidence != 'low'
  AND m.evidence_tier = 'primary'
  AND m2.evidence_tier = 'primary'
ORDER BY ABS(m.pki_value - AVG(m2.pki_value) OVER (PARTITION BY m.substance_id, m.target_id, m.metric_type)) DESC;

CREATE OR REPLACE VIEW v_best_affinity AS
SELECT m.substance_id, s.name AS substance_name, s.cid,
       m.target_id, t.name AS target_name, t.gene, t.family,
       m.metric_type, m.relation, m.value_nm, m.pki_value,
       m.action_type, m.signaling_pathway,
       m.emax, m.hill_slope,
       m.species, m.tissue,
       m.source, m.confidence, m.pmid, m.doi,
       a.method_type, a.readout_technology, a.assay_category,
       a.radioligand, a.cell_type, a.assay_description
FROM measurements m
JOIN substances s ON m.substance_id = s.id
JOIN targets t ON m.target_id = t.uniprot_id
LEFT JOIN assays a ON m.assay_id = a.id
WHERE m.confidence != 'low'
  AND m.evidence_tier = 'primary'
ORDER BY m.value_nm ASC;

CREATE OR REPLACE VIEW v_pooled_observations AS
SELECT *
FROM measurements
WHERE evidence_tier = 'pooled';

CREATE OR REPLACE VIEW v_wikipedia_unmatched AS
WITH pooled AS (
    SELECT
        m.*,
        lower(COALESCE(m.species, 'unspecified')) AS species_key,
        COALESCE(m.action_type, '') AS action_key,
        COALESCE(m.signaling_pathway, '') AS pathway_key,
        CASE
            WHEN m.pki_value IS NOT NULL
                THEN round(m.pki_value::numeric, 1)::double precision
            ELSE round(log(m.value_nm::numeric), 1)::double precision
        END AS cluster_key
    FROM measurements m
    WHERE m.evidence_tier = 'pooled'
      AND m.source = 'wikipedia'
      AND m.confidence <> 'low'
      AND m.value_nm > 0
      AND NOT EXISTS (
          SELECT 1
          FROM measurements p
          WHERE p.evidence_tier = 'primary'
            AND p.confidence <> 'low'
            AND p.substance_id = m.substance_id
            AND p.target_id = m.target_id
            AND p.metric_type = m.metric_type
            AND (
                lower(COALESCE(m.species, '')) IN ('', 'unspecified', 'unknown')
                OR lower(COALESCE(p.species, 'human')) = lower(COALESCE(m.species, 'unspecified'))
            )
      )
)
SELECT DISTINCT ON (
    substance_id, target_id, metric_type, species_key, action_key, pathway_key, cluster_key
)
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
    source AS representative_source,
    upstream_source AS representative_upstream,
    source AS effective_source,
    source_record_id AS representative_record,
    doi,
    pmid,
    cluster_key
FROM pooled
ORDER BY substance_id, target_id, metric_type, species_key, action_key, pathway_key, cluster_key, source_priority, id;

CREATE OR REPLACE VIEW v_wikipedia_unmatched_emax AS
SELECT m.id, m.substance_id, m.target_id, m.metric_type, m.species, m.emax,
       m.source, m.upstream_source, m.pmid, m.doi
FROM measurements m
WHERE m.evidence_tier = 'pooled'
  AND m.source = 'wikipedia'
  AND m.metric_type = 'Emax'
  AND m.emax IS NOT NULL
  AND m.confidence <> 'low'
  AND NOT EXISTS (
      SELECT 1
      FROM measurements p
      WHERE p.evidence_tier = 'primary'
        AND p.confidence <> 'low'
        AND p.substance_id = m.substance_id
        AND p.target_id = m.target_id
        AND p.metric_type = m.metric_type
        AND (
            lower(COALESCE(m.species, '')) IN ('', 'unspecified', 'unknown')
            OR lower(COALESCE(p.species, 'human')) = lower(COALESCE(m.species, 'unspecified'))
        )
  );
