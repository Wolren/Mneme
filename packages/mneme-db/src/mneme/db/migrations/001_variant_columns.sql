-- 001: Add target variant tracking and extraction metadata.

ALTER TABLE extractions ADD COLUMN IF NOT EXISTS target_variant TEXT;
ALTER TABLE extractions ADD COLUMN IF NOT EXISTS extraction_confidence TEXT DEFAULT 'unreviewed';
ALTER TABLE extractions ADD COLUMN IF NOT EXISTS prose_context TEXT;

COMMENT ON COLUMN extractions.target_variant IS 'Variant identifier (e.g., D2S vs D2L, 5-HT2A-Ser12, rat vs human, wild-type vs mutant)';

ALTER TABLE assays ADD COLUMN IF NOT EXISTS target_variant TEXT;
ALTER TABLE assays ADD COLUMN IF NOT EXISTS cheng_prusoff_flag INTEGER NOT NULL DEFAULT 0;

COMMENT ON COLUMN assays.cheng_prusoff_flag IS '1 if values are Cheng-Prusoff converted IC50 rather than directly measured Ki';

-- Index for variant-based lookups
CREATE INDEX IF NOT EXISTS idx_extractions_variant ON extractions(target_variant);
