"""
MNEME - DuckDB analytics layer.
Creates a DuckDB database with materialized views over the PostgreSQL source.
This is the read-only analytics endpoint - aggregations, cross-source comparisons,
and the full affinity matrix.
"""

from pathlib import Path

import duckdb

from mneme.core.paths import data_dir
from mneme.db import connection_dsn


def analytics_db_path():
    """Return the local DuckDB file used for materialised views."""
    return data_dir() / "analytics" / "mneme_analytics.duckdb"


def exports_dir():
    """Return the default directory for Parquet exports."""
    return data_dir() / "exports"


def _attach_sql(dsn=None) -> str:
    dsn = dsn or connection_dsn()
    escaped = dsn.replace("'", "''")
    return f"ATTACH '{escaped}' AS pg_db (TYPE postgres)"


ANALYTICS_SQL = """
-- 1. Full affinity matrix: substances x targets x metric x pathway
CREATE OR REPLACE VIEW v_affinity_matrix AS
SELECT
    s.name AS substance_name,
    s.cid,
    s.smiles,
    t.name AS target_name,
    t.gene,
    t.family,
    m.metric_type,
    m.relation,
    m.value_nm,
    m.pki_value,
    m.action_type,
    m.signaling_pathway,
    m.emax,
    m.hill_slope,
    m.species,
    m.tissue,
    m.source,
    m.confidence,
    m.pmid,
    m.doi,
    m.study_key,
    m.source_url,
    a.method_type,
    a.readout_technology,
    a.assay_category,
    a.radioligand,
    a.cell_type,
    a.subcellular_fraction,
    a.incubation_time,
    a.incubation_temp
FROM pg_db.public.measurements m
JOIN pg_db.public.substances s ON m.substance_id = s.id
JOIN pg_db.public.targets t ON m.target_id = t.uniprot_id
LEFT JOIN pg_db.public.assays a ON m.assay_id = a.id
WHERE m.confidence != 'low'
  AND m.evidence_tier = 'primary';

-- 2. Pathway selectivity: compare potency across pathways for the same compound-target
CREATE OR REPLACE VIEW v_pathway_selectivity AS
SELECT
    m.substance_id,
    s.name AS substance_name,
    m.target_id,
    t.name AS target_name,
    t.gene,
    m.signaling_pathway,
    m.metric_type,
    m.value_nm,
    m.pki_value,
    m.action_type,
    m.emax,
    m.source,
    m.pmid
FROM pg_db.public.measurements m
JOIN pg_db.public.substances s ON m.substance_id = s.id
JOIN pg_db.public.targets t ON m.target_id = t.uniprot_id
WHERE m.signaling_pathway IS NOT NULL
  AND m.confidence != 'low'
  AND m.evidence_tier = 'primary'
ORDER BY m.substance_id, m.target_id, m.signaling_pathway;

-- 3. Per-substance target fingerprint: which targets bind with Ki < 1000 nM
CREATE OR REPLACE VIEW v_substance_fingerprint AS
SELECT
    m.substance_id,
    s.name AS substance_name,
    COUNT(DISTINCT m.target_id) AS target_count,
    COUNT(DISTINCT CASE WHEN m.value_nm < 1000 THEN m.target_id END) AS high_affinity_targets,
    COUNT(DISTINCT CASE WHEN m.value_nm < 100 THEN m.target_id END) AS very_high_affinity_targets,
    MIN(m.value_nm) AS best_affinity_nm,
    MAX(m.value_nm) AS worst_affinity_nm,
    LIST(DISTINCT m.signaling_pathway) FILTER (WHERE m.signaling_pathway IS NOT NULL) AS pathways_measured
FROM pg_db.public.measurements m
JOIN pg_db.public.substances s ON m.substance_id = s.id
WHERE m.confidence != 'low'
  AND m.evidence_tier = 'primary'
GROUP BY m.substance_id, s.name;

-- 4. Cross-source comparison: where multiple sources report same (substance, target, metric, pathway)
CREATE OR REPLACE VIEW v_cross_source_gaps AS
SELECT
    m.substance_id,
    s.name AS substance_name,
    m.target_id,
    t.name AS target_name,
    m.metric_type,
    m.action_type,
    m.signaling_pathway,
    COUNT(DISTINCT m.study_key) AS source_count,
    LIST(DISTINCT m.source) AS sources,
    MIN(m.value_nm) AS min_nm,
    MAX(m.value_nm) AS max_nm,
    CASE WHEN COUNT(DISTINCT m.study_key) >= 2 THEN 'multi_study' ELSE 'single_study' END AS coverage
FROM pg_db.public.measurements m
JOIN pg_db.public.substances s ON m.substance_id = s.id
JOIN pg_db.public.targets t ON m.target_id = t.uniprot_id
WHERE m.confidence != 'low'
  AND m.evidence_tier = 'primary'
GROUP BY m.substance_id, s.name, m.target_id, t.name, m.metric_type, m.action_type, m.signaling_pathway;

-- 5. Pipeline audit trail
CREATE OR REPLACE VIEW v_pipeline_health AS
SELECT
    p.extraction_status,
    COUNT(*) AS paper_count,
    COUNT(f.id) AS file_count,
    COUNT(e.id) AS extraction_count,
    COUNT(a.id) AS assay_count,
    (SELECT COUNT(*) FROM pg_db.public.measurements WHERE evidence_tier = 'primary') AS measurement_count,
    COUNT(ea.id) AS audit_count
FROM pg_db.public.papers p
LEFT JOIN pg_db.public.files f ON p.id = f.paper_id
LEFT JOIN pg_db.public.assays a ON p.id = a.paper_id
LEFT JOIN pg_db.public.extractions e ON p.id = e.paper_id
LEFT JOIN pg_db.public.extraction_audit ea ON e.id = ea.extraction_id
GROUP BY p.extraction_status;

-- 6. Export views
CREATE OR REPLACE VIEW v_export_measurements AS
SELECT * FROM v_affinity_matrix;

CREATE OR REPLACE VIEW v_export_substances AS
SELECT id, name, cid, smiles, mw, source FROM pg_db.public.substances;

CREATE OR REPLACE VIEW v_export_targets AS
SELECT uniprot_id, gene, name, family FROM pg_db.public.targets;

-- 7. Assay catalog: methodology breakdown by paper
CREATE OR REPLACE VIEW v_assay_catalog AS
SELECT
    a.id AS assay_id,
    p.doi,
    p.pmid,
    a.method_type,
    a.assay_category,
    a.readout_technology,
    a.action_type,
    a.signaling_pathway,
    a.cell_type,
    a.tissue,
    a.subcellular_fraction,
    a.organism,
    a.radioligand,
    a.incubation_time,
    a.incubation_temp,
    a.assay_description,
    a.confidence,
    COUNT(e.id) AS extraction_count
FROM pg_db.public.assays a
JOIN pg_db.public.papers p ON a.paper_id = p.id
LEFT JOIN pg_db.public.extractions e ON a.id = e.assay_id
GROUP BY a.id, p.doi, p.pmid, a.method_type, a.assay_category, a.readout_technology,
         a.action_type, a.signaling_pathway, a.cell_type, a.tissue, a.subcellular_fraction,
         a.organism, a.radioligand, a.incubation_time, a.incubation_temp,
         a.assay_description, a.confidence;

-- 8. Activity properties: Hill slopes, Emax values
CREATE OR REPLACE VIEW v_activity_properties AS
SELECT
    e.id AS extraction_id,
    e.compound_original,
    e.target_original,
    e.metric_type,
    e.value_nm,
    ap.property_type,
    ap.value AS property_value,
    ap.units AS property_units,
    ap.text_value,
    p.doi
FROM pg_db.public.activity_properties ap
JOIN pg_db.public.extractions e ON ap.extraction_id = e.id
JOIN pg_db.public.papers p ON e.paper_id = p.id;

-- 9. Wikipedia gaps, kept outside every canonical and conflict view
CREATE OR REPLACE VIEW v_wikipedia_gaps AS
SELECT * FROM pg_db.public.v_wikipedia_unmatched;
"""


def setup_analytics():
    """Create or refresh the DuckDB analytics database."""
    db_path = analytics_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))

    # Install and load postgres_scanner
    try:
        con.execute("INSTALL postgres_scanner; LOAD postgres_scanner;")
        print("  postgres_scanner loaded")
    except Exception as e:
        print(f"  Could not load postgres_scanner: {e}")
        print("  Falling back to CSV export approach")
        # Install from core
        con.execute("INSTALL postgres_scanner FROM core; LOAD postgres_scanner;")

    con.execute(_attach_sql())

    # Create analytical views
    try:
        con.execute(ANALYTICS_SQL)
        print("  All views created successfully")
    except Exception as e:
        print(f"  View creation error: {e}")
        print("  Views may be partial - run separately to debug")

    print("  Active connections to PostgreSQL established")
    print(f"  DuckDB analytics at: {db_path}")

    # Test queries
    try:
        row_count = con.execute("SELECT count(*) as cnt FROM pg_db.public.targets").fetchone()
        print(f"  PostgreSQL targets accessible: {row_count[0]}")
    except Exception as e:
        print(f"  PostgreSQL connection test failed: {e}")

    con.close()
    print("  Done.")


def export_parquet(output_dir=None):
    """Export views to Parquet files for external analysis."""
    if output_dir is None:
        output_dir = exports_dir()
    else:
        output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(analytics_db_path()))
    con.execute("INSTALL postgres_scanner; LOAD postgres_scanner;")
    con.execute(_attach_sql())

    exports = {
        "measurements.parquet": "SELECT * FROM v_export_measurements",
        "substances.parquet": "SELECT * FROM v_export_substances",
        "targets.parquet": "SELECT * FROM v_export_targets",
    }

    for fname, query in exports.items():
        path = output_dir / fname
        escaped = str(path).replace("'", "''")
        con.execute(f"COPY ({query}) TO '{escaped}' (FORMAT PARQUET)")
        print(f"  Exported: {path}")

    con.close()


if __name__ == "__main__":
    setup_analytics()
