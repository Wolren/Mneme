-- 012: Store mined datasets, normalized observations and LLM verification results.

CREATE TABLE IF NOT EXISTS datasets (
    dataset_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    study_type TEXT NOT NULL,
    profile_name TEXT NOT NULL,
    profile_version TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    mapping_sha256 TEXT NOT NULL,
    doi TEXT,
    pmid TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    manifest JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS dataset_observations (
    observation_id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE,
    study_type TEXT NOT NULL,
    substance_name TEXT,
    target_name TEXT,
    metric TEXT NOT NULL,
    value_raw TEXT NOT NULL,
    value_numeric DOUBLE PRECISION,
    unit TEXT,
    value_canonical DOUBLE PRECISION,
    canonical_unit TEXT,
    relation TEXT,
    statistic TEXT,
    n INTEGER,
    variance DOUBLE PRECISION,
    variance_type TEXT,
    dose DOUBLE PRECISION,
    dose_unit TEXT,
    timepoint DOUBLE PRECISION,
    timepoint_unit TEXT,
    species TEXT,
    tissue TEXT,
    method TEXT,
    assay_context JSONB NOT NULL DEFAULT '{}'::jsonb,
    source JSONB NOT NULL,
    validation_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    verification_status TEXT NOT NULL DEFAULT 'unverified',
    verification_id TEXT,
    verifier_model TEXT,
    verifier_prompt_version TEXT,
    verifier_confidence DOUBLE PRECISION,
    verifier_reason TEXT,
    verifier_issues JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE IF NOT EXISTS dataset_verifications (
    verification_id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL REFERENCES dataset_observations(observation_id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    verdict TEXT NOT NULL,
    confidence DOUBLE PRECISION,
    issues JSONB NOT NULL DEFAULT '[]'::jsonb,
    corrected JSONB,
    reason TEXT,
    cached BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dataset_observations_dataset ON dataset_observations(dataset_id);
CREATE INDEX IF NOT EXISTS idx_dataset_observations_status ON dataset_observations(verification_status);
CREATE INDEX IF NOT EXISTS idx_dataset_verifications_observation ON dataset_verifications(observation_id);
