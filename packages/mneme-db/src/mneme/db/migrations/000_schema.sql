-- MNEME schema v2 for PostgreSQL, inspired by ChEMBL's assay model.

CREATE TABLE IF NOT EXISTS targets (
    uniprot_id  TEXT PRIMARY KEY,
    gene        TEXT NOT NULL,
    name        TEXT NOT NULL,
    family      TEXT,
    species     TEXT NOT NULL DEFAULT 'human',
    aliases     JSONB,
    gpcrdb_id   TEXT,
    chembl_id   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_targets_gene   ON targets(gene);
CREATE INDEX IF NOT EXISTS idx_targets_family ON targets(family);

-- 2. SUBSTANCES
CREATE TABLE IF NOT EXISTS substances (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    cid         INTEGER,
    smiles      TEXT,
    inchikey    TEXT,
    formula     TEXT,
    mw          DOUBLE PRECISION,
    source      TEXT NOT NULL DEFAULT 'curated',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_substances_cid ON substances(cid);

-- 3. PAPERS (documents)
CREATE TABLE IF NOT EXISTS papers (
    id               SERIAL PRIMARY KEY,
    pmid             TEXT UNIQUE,
    doi              TEXT UNIQUE,
    title            TEXT,
    journal          TEXT,
    year             INTEGER,
    authors          TEXT,
    pdf_hash         TEXT UNIQUE,
    extraction_status TEXT NOT NULL DEFAULT 'pending',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_papers_status ON papers(extraction_status);
CREATE INDEX IF NOT EXISTS idx_papers_year   ON papers(year);

-- 4. FILES (PDFs, supplementals)
CREATE TABLE IF NOT EXISTS files (
    id           SERIAL PRIMARY KEY,
    paper_id     INTEGER NOT NULL REFERENCES papers(id),
    file_type    TEXT NOT NULL,
    file_role    TEXT NOT NULL,          -- 'main', 'supplemental'
    original_url TEXT,
    local_path   TEXT NOT NULL,
    sha256       TEXT UNIQUE,
    processed    INTEGER NOT NULL DEFAULT 0,
    page_count   INTEGER,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_files_paper ON files(paper_id);
CREATE INDEX IF NOT EXISTS idx_files_type  ON files(file_type);

-- 5. ASSAYS: one experimental setup from one paper.
CREATE TABLE IF NOT EXISTS assays (
    id                      SERIAL PRIMARY KEY,
    paper_id                INTEGER NOT NULL REFERENCES papers(id),
    source                  TEXT NOT NULL,          -- DOI, PMID, 'PDSP', 'IUPHAR'
    source_id               TEXT,                   -- ID in source database

    -- Core methodology
    method_type             TEXT NOT NULL,          -- 'binding', 'functional', 'adme', 'toxicity', 'other'
    assay_category          TEXT,                   -- 'dose-response', 'screening', 'displacement', 'saturation', 'panel', 'selectivity', 'functional'
    readout_technology      TEXT,                   -- 'radioligand', 'HTRF', 'BRET', 'NanoBRET', 'FLIPR', 'label-free', 'cAMP', 'IP1', 'GTPγS', 'Tango', 'Alphascreen', 'FRET', 'biosensor', 'reporter gene', 'yeast', 'other'
    action_type             TEXT,                   -- 'agonist', 'antagonist', 'inverse agonist', 'partial agonist', 'allosteric modulator', 'positive allosteric modulator', 'negative allosteric modulator', 'neutral antagonist', 'binder', 'partial inverse agonist', 'biased agonist', 'superagonist'
    signaling_pathway       TEXT,                   -- 'Gs', 'Gi/o', 'Gq/11', 'G12/13', 'β-arrestin1', 'β-arrestin2', 'β-arrestin (non-specific)', 'non-canonical', NULL for binding

    -- Biological context
    cell_type               TEXT,                   -- 'HEK293T', 'CHO-K1', 'SH-SY5Y', 'COS-7', 'SF9', null for native tissue
    tissue                  TEXT,                   -- 'frontal cortex', 'striatum', 'hippocampus', null for recombinant
    subcellular_fraction    TEXT,                   -- 'membrane', 'whole cell', 'cytosol', 'nuclear', 'mitochondrial', 'synaptosomal'
    organism                TEXT NOT NULL DEFAULT 'human',

    -- Binding-specific: radioligand used
    radioligand                 TEXT,               -- '[³H]ketanserin', '[¹²⁵I]DOI', '[³H]NMS', '[³H]DAMGO'
    radioligand_concentration   TEXT,               -- '0.2 nM', '1 nM'

    -- Assay conditions
    incubation_time         INTEGER,                -- minutes
    incubation_temp         DOUBLE PRECISION,       -- Celsius
    assay_description       TEXT,                   -- free-text from paper

    -- Quality
    confidence              TEXT NOT NULL DEFAULT 'medium',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_assays_paper   ON assays(paper_id);
CREATE INDEX IF NOT EXISTS idx_assays_method  ON assays(method_type);
CREATE INDEX IF NOT EXISTS idx_assays_pathway ON assays(signaling_pathway);

-- Prevent duplicate assay definitions, treating NULL pathway and action as empty.
CREATE UNIQUE INDEX IF NOT EXISTS idx_assays_unique
    ON assays(paper_id, method_type, COALESCE(signaling_pathway, ''), COALESCE(action_type, ''));
CREATE UNIQUE INDEX IF NOT EXISTS idx_assays_source
    ON assays(paper_id, source, source_id) WHERE source_id IS NOT NULL;

-- 6. COMPOUND DICTIONARY (per-paper compound identifiers)
CREATE TABLE IF NOT EXISTS compound_dictionary (
    id                SERIAL PRIMARY KEY,
    paper_id          INTEGER NOT NULL REFERENCES papers(id),
    compound_number   TEXT NOT NULL,
    compound_name     TEXT,
    smiles            TEXT,
    resolved_cid      INTEGER,
    resolution_status TEXT NOT NULL DEFAULT 'pending',
    notes             TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(paper_id, compound_number)
);
CREATE INDEX IF NOT EXISTS idx_cd_paper ON compound_dictionary(paper_id);
CREATE INDEX IF NOT EXISTS idx_cd_cid   ON compound_dictionary(resolved_cid);

-- 7. EXTRACTIONS: raw affinity or potency values from papers.
CREATE TABLE IF NOT EXISTS extractions (
    id                  SERIAL PRIMARY KEY,
    paper_id            INTEGER NOT NULL REFERENCES papers(id),
    file_id             INTEGER REFERENCES files(id),
    assay_id            INTEGER REFERENCES assays(id),

    -- Original text from table
    compound_original   TEXT NOT NULL,
    target_original     TEXT NOT NULL,
    metric_type         TEXT NOT NULL,          -- Ki, IC50, EC50, Kd, Emax, %inhibition, etc.
    relation            TEXT,                   -- >, <, =, ~, NULL
    value_original      DOUBLE PRECISION,
    unit_original       TEXT,
    action_type_original    TEXT,               -- as reported in table header/footnote
    pathway_original        TEXT,               -- as reported in table header: 'Gi/o', 'Gs', 'βarr'
    species_original    TEXT,
    tissue_original     TEXT,
    footnote            TEXT,                   -- table footnotes

    -- Standardised values
    value_nm            DOUBLE PRECISION,
    pki_value           DOUBLE PRECISION,

    -- Provenance
    extraction_method   TEXT NOT NULL DEFAULT 'table',  -- 'table', 'figure', 'llm', 'manual'
    source_location     TEXT,                           -- 'Table 1', 'Figure 2', 'SI Table S3'
    llm_model           TEXT,
    llm_prompt_hash     TEXT,
    raw_llm_response    TEXT,

    -- Entity resolution
    resolved_substance_id   TEXT REFERENCES substances(id),
    resolved_target_id      TEXT REFERENCES targets(uniprot_id),

    -- Quality
    confidence          TEXT NOT NULL DEFAULT 'unreviewed',  -- 'unreviewed', 'auto', 'manual', 'conflict'
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_extractions_paper     ON extractions(paper_id);
CREATE INDEX IF NOT EXISTS idx_extractions_assay     ON extractions(assay_id);
CREATE INDEX IF NOT EXISTS idx_extractions_confidence ON extractions(confidence);
CREATE INDEX IF NOT EXISTS idx_extractions_substance ON extractions(resolved_substance_id);
CREATE INDEX IF NOT EXISTS idx_extractions_target    ON extractions(resolved_target_id);

-- 8. ACTIVITY PROPERTIES: Emax, Hill slope and other fitted parameters.
CREATE TABLE IF NOT EXISTS activity_properties (
    id              SERIAL PRIMARY KEY,
    extraction_id   INTEGER NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    property_type   TEXT NOT NULL,          -- 'Emax', 'Hill slope', 'n', 'Ki low', 'Ki high', 'IC50 low', 'IC50 high', 'logP', 'R²', 'SEM', 'SD', 'CI95_low', 'CI95_high'
    relation        TEXT,                   -- >, <, =, ~
    value           DOUBLE PRECISION,
    units           TEXT,                   -- '%', 'nM', dimensionless
    text_value      TEXT,                   -- non-numeric: 'N/A', '>10%', etc.
    standard_value  DOUBLE PRECISION,       -- normalised value
    standard_units  TEXT,                   -- normalised units
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(extraction_id, property_type)
);
CREATE INDEX IF NOT EXISTS idx_ap_extraction ON activity_properties(extraction_id);

-- 9. MEASUREMENTS: validated, source-linked affinity values.
CREATE TABLE IF NOT EXISTS measurements (
    id              SERIAL PRIMARY KEY,
    substance_id    TEXT NOT NULL REFERENCES substances(id),
    target_id       TEXT NOT NULL REFERENCES targets(uniprot_id),
    assay_id        INTEGER REFERENCES assays(id),

    metric_type     TEXT NOT NULL,          -- Ki, IC50, EC50, Kd
    relation        TEXT,                   -- >, <, =, ~
    value_nm        DOUBLE PRECISION NOT NULL,
    pki_value       DOUBLE PRECISION,

    -- Pharmacology context (promoted from assay)
    action_type         TEXT,
    signaling_pathway   TEXT,

    -- Additional parameters (promoted from best extraction)
    emax            DOUBLE PRECISION,       -- % max response
    hill_slope      DOUBLE PRECISION,
    n_value         INTEGER,                -- sample size

    -- Biological context
    species         TEXT NOT NULL DEFAULT 'human',
    tissue          TEXT,

    -- Source (NOT NULL — every measurement anchored to a publication)
    source          TEXT NOT NULL,          -- DOI, PMID, 'PDSP', 'IUPHAR', 'BindingDB', 'ChEMBL'
    source_priority INTEGER NOT NULL DEFAULT 5,  -- lower = more authoritative
    pmid            TEXT NOT NULL DEFAULT '',     -- PubMed ID (empty if not applicable)
    doi             TEXT,                   -- Digital Object Identifier

    -- Quality
    confidence      TEXT NOT NULL DEFAULT 'medium',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()

);
-- One canonical value per (compound, target, metric, source, action, pathway)
CREATE UNIQUE INDEX IF NOT EXISTS idx_meas_unique
    ON measurements(substance_id, target_id, metric_type, source, COALESCE(action_type, ''), COALESCE(signaling_pathway, ''));
CREATE INDEX IF NOT EXISTS idx_meas_substance  ON measurements(substance_id);
CREATE INDEX IF NOT EXISTS idx_meas_target     ON measurements(target_id);
CREATE INDEX IF NOT EXISTS idx_meas_metric     ON measurements(metric_type);
CREATE INDEX IF NOT EXISTS idx_meas_value      ON measurements(value_nm);
CREATE INDEX IF NOT EXISTS idx_meas_pathway    ON measurements(signaling_pathway);

-- 10. EXTRACTION AUDIT
CREATE TABLE IF NOT EXISTS extraction_audit (
    id              SERIAL PRIMARY KEY,
    extraction_id   INTEGER NOT NULL REFERENCES extractions(id),
    measurement_id  INTEGER REFERENCES measurements(id),
    status          TEXT NOT NULL DEFAULT 'pending',    -- 'pending', 'accepted', 'flagged', 'rejected'
    flagged_reason  TEXT,
    reviewer_notes  TEXT,
    reviewed_at     TIMESTAMPTZ,
    reviewed_by     TEXT DEFAULT 'pipeline',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_extraction ON extraction_audit(extraction_id);
CREATE INDEX IF NOT EXISTS idx_audit_status     ON extraction_audit(status);

-- 11. VALIDATION RULES (per-target, per-metric, per-pathway)
CREATE TABLE IF NOT EXISTS validation_rules (
    id            SERIAL PRIMARY KEY,
    target_id     TEXT NOT NULL REFERENCES targets(uniprot_id),
    metric_type   TEXT NOT NULL DEFAULT 'Ki',
    pathway       TEXT,                       -- NULL = applies to all pathways
    min_nm        DOUBLE PRECISION,
    max_nm        DOUBLE PRECISION,
    typical_range TEXT,
    source        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_vr_unique
    ON validation_rules(target_id, metric_type, COALESCE(pathway, ''));
CREATE INDEX IF NOT EXISTS idx_vr_target ON validation_rules(target_id);

-- Unresolved extractions
CREATE OR REPLACE VIEW v_unresolved AS
SELECT e.id, e.paper_id, e.compound_original, e.target_original,
       e.metric_type, e.relation, e.value_original, e.unit_original,
       e.action_type_original, e.pathway_original,
       e.confidence, p.doi, p.title AS paper_title
FROM extractions e
JOIN papers p ON e.paper_id = p.id
WHERE e.resolved_substance_id IS NULL
   OR e.resolved_target_id IS NULL
ORDER BY e.created_at DESC;

-- Flagged extractions
CREATE OR REPLACE VIEW v_flagged AS
SELECT e.id, e.compound_original, e.target_original,
       e.metric_type, e.relation, e.value_original, e.unit_original, e.value_nm,
       e.action_type_original, e.pathway_original,
       ea.flagged_reason, p.doi, p.title AS paper_title
FROM extractions e
JOIN extraction_audit ea ON e.id = ea.extraction_id
JOIN papers p ON e.paper_id = p.id
WHERE ea.status = 'flagged'
ORDER BY ea.created_at DESC;

-- Best affinity per compound-target-metric-pathway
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
ORDER BY m.value_nm ASC;

-- Pipeline health summary
CREATE OR REPLACE VIEW v_pipeline_health AS
SELECT
    p.extraction_status,
    COUNT(*) AS paper_count,
    COUNT(f.id) AS file_count,
    COUNT(e.id) AS extraction_count,
    COUNT(a.id) AS assay_count,
    (SELECT COUNT(*) FROM measurements) AS measurement_count,
    COUNT(ea.id) AS audit_count
FROM papers p
LEFT JOIN files f ON p.id = f.paper_id
LEFT JOIN assays a ON p.id = a.paper_id
LEFT JOIN extractions e ON p.id = e.paper_id
LEFT JOIN extraction_audit ea ON e.id = ea.extraction_id
GROUP BY p.extraction_status;
