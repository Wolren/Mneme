-- 011: Keep merged source names searchable under their canonical substance.

CREATE TABLE IF NOT EXISTS substance_aliases (
    substance_id TEXT NOT NULL REFERENCES substances(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    PRIMARY KEY (substance_id, alias)
);

CREATE INDEX IF NOT EXISTS idx_substance_aliases_alias ON substance_aliases(alias);
