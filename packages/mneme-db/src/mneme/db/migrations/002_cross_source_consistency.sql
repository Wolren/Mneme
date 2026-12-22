-- 002: Flag compound-target pairs whose affinities differ by over 1 pKi.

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
    -- Discrepancy metrics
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

-- Cross-source audit view: list individual measurements that deviate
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
    -- How far from the cross-source mean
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
ORDER BY ABS(m.pki_value - AVG(m2.pki_value) OVER (PARTITION BY m.substance_id, m.target_id, m.metric_type)) DESC;
