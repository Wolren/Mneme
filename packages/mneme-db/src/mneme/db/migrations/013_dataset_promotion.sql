-- 013: Integrate verified mining observations into measurements and track dedup links.

ALTER TABLE measurements
    ADD COLUMN IF NOT EXISTS value_canonical DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS canonical_unit TEXT,
    ADD COLUMN IF NOT EXISTS reported_metric TEXT,
    ADD COLUMN IF NOT EXISTS assay_context JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS variance DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS variance_type TEXT,
    ADD COLUMN IF NOT EXISTS dose DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS dose_unit TEXT,
    ADD COLUMN IF NOT EXISTS timepoint DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS timepoint_unit TEXT,
    ADD COLUMN IF NOT EXISTS method TEXT,
    ADD COLUMN IF NOT EXISTS dataset_id TEXT,
    ADD COLUMN IF NOT EXISTS observation_id TEXT,
    ADD COLUMN IF NOT EXISTS verifier_confidence DOUBLE PRECISION;

ALTER TABLE measurements
    ALTER COLUMN target_id DROP NOT NULL;

ALTER TABLE measurements
    DROP CONSTRAINT IF EXISTS measurements_value_or_emax;
ALTER TABLE measurements
    ADD CONSTRAINT measurements_value_or_emax
    CHECK (value_nm IS NOT NULL OR emax IS NOT NULL OR value_canonical IS NOT NULL);

CREATE UNIQUE INDEX IF NOT EXISTS idx_meas_observation
    ON measurements (observation_id)
    WHERE observation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_meas_dataset
    ON measurements (dataset_id)
    WHERE dataset_id IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'measurements_dataset_id_fkey') THEN
        ALTER TABLE measurements
            ADD CONSTRAINT measurements_dataset_id_fkey
            FOREIGN KEY (dataset_id) REFERENCES datasets(dataset_id) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'measurements_observation_id_fkey') THEN
        ALTER TABLE measurements
            ADD CONSTRAINT measurements_observation_id_fkey
            FOREIGN KEY (observation_id) REFERENCES dataset_observations(observation_id) ON DELETE SET NULL;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS dataset_measurement_links (
    observation_id TEXT PRIMARY KEY REFERENCES dataset_observations(observation_id) ON DELETE CASCADE,
    dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE,
    measurement_id INTEGER REFERENCES measurements(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('inserted', 'deduplicated', 'unresolved_substance', 'unresolved_target', 'unsupported_metric')),
    dedup_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dataset_measurement_links_status ON dataset_measurement_links (status);
CREATE INDEX IF NOT EXISTS idx_dataset_measurement_links_measurement ON dataset_measurement_links (measurement_id);

CREATE OR REPLACE VIEW v_pk_measurements AS
SELECT id, substance_id, metric_type, reported_metric, relation, value_canonical, canonical_unit,
       species, tissue, n_value, variance, variance_type, dose, dose_unit, timepoint, timepoint_unit,
       method, source, source_priority, pmid, doi, confidence, source_record_id, study_key, source_url,
       dataset_id, observation_id, assay_context
FROM measurements
WHERE value_canonical IS NOT NULL
  AND value_nm IS NULL
  AND emax IS NULL;

INSERT INTO targets (uniprot_id, gene, name, family, species, aliases) VALUES
    ('P35367', 'HRH1', 'Histamine H1 receptor', 'Histamine receptor', 'human', '{"aliases":["H1","histamine H1"]}'::jsonb),
    ('Q9Y5N1', 'HRH3', 'Histamine H3 receptor', 'Histamine receptor', 'human', '{"aliases":["H3","histamine H3"]}'::jsonb),
    ('P30536', 'TSPO', 'Translocator protein', 'Transporter', 'human', '{"aliases":["PBR","peripheral benzodiazepine receptor"]}'::jsonb),
    ('P08684', 'CYP3A4', 'Cytochrome P450 3A4', 'Enzyme', 'human', '{"aliases":["CYP3A4"]}'::jsonb),
    ('Q5BJF2', 'TMEM97', 'Sigma intracellular receptor 2', 'Sigma receptor', 'human', '{"aliases":["Sigma-2","sigma-2 receptor"]}'::jsonb),
    ('Q05586', 'GRIN1', 'Glutamate receptor ionotropic, NMDA 1', 'Glutamate receptor', 'human', '{"aliases":["NMDA","NMDAR1"]}'::jsonb)
ON CONFLICT (uniprot_id) DO NOTHING;
