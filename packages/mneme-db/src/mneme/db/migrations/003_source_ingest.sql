-- 003: per-source provenance; one row per source record, no cross-source merge

ALTER TABLE measurements ADD COLUMN IF NOT EXISTS source_record_id TEXT;
ALTER TABLE measurements ADD COLUMN IF NOT EXISTS source_version   TEXT;

-- Replaces idx_meas_unique: two records of one source may legitimately share a key.
DROP INDEX IF EXISTS idx_meas_unique;

CREATE UNIQUE INDEX IF NOT EXISTS idx_meas_source_record
    ON measurements (source, source_record_id)
    WHERE source_record_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS ingest_runs (
    id               BIGSERIAL PRIMARY KEY,
    source           TEXT NOT NULL,
    source_version   TEXT,
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    records_read     BIGINT NOT NULL DEFAULT 0,
    records_written  BIGINT NOT NULL DEFAULT 0,
    records_skipped  BIGINT NOT NULL DEFAULT 0,
    records_rejected BIGINT NOT NULL DEFAULT 0,
    notes            TEXT
);

CREATE INDEX IF NOT EXISTS idx_ingest_runs_source ON ingest_runs(source);

-- Rows within 0.1 log units (1.26x) collapse to one row per agreed value.
CREATE OR REPLACE VIEW v_canonical_affinity AS
WITH keyed AS (
    SELECT
        m.id,
        m.substance_id,
        m.target_id,
        m.metric_type,
        COALESCE(m.action_type, '')        AS action_key,
        COALESCE(m.signaling_pathway, '')  AS pathway_key,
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
        m.source_priority,
        m.source_record_id,
        m.confidence,
        m.doi,
        m.pmid
    FROM measurements m
    WHERE m.confidence <> 'low'
      AND m.value_nm > 0
),
agg AS (
    SELECT
        substance_id,
        target_id,
        metric_type,
        action_key,
        pathway_key,
        cluster_key,
        count(*)              AS row_count,
        count(DISTINCT source) AS source_count,
        min(pki_value)        AS min_pki,
        max(pki_value)        AS max_pki,
        avg(pki_value)        AS mean_pki
    FROM keyed
    GROUP BY 1, 2, 3, 4, 5, 6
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
            PARTITION BY k.substance_id, k.target_id, k.metric_type,
                         k.action_key, k.pathway_key, k.cluster_key
            ORDER BY k.source_priority, k.id
        ) AS rn
    FROM keyed k
    JOIN agg a
      ON a.substance_id = k.substance_id
     AND a.target_id    = k.target_id
     AND a.metric_type  = k.metric_type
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
    value_nm,
    pki_value,
    relation,
    emax,
    hill_slope,
    species,
    tissue,
    source            AS representative_source,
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

-- Clusters where independent sources disagree by more than 2x (0.3 log units).
CREATE OR REPLACE VIEW v_measurement_conflicts AS
SELECT
    c.substance_id,
    s.name  AS substance_name,
    c.target_id,
    t.gene,
    c.metric_type,
    c.action_type,
    c.signaling_pathway,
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
