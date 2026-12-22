# Architecture

MNEME is split into five installable packages inside one `uv` workspace. The split follows the data lifecycle and keeps optional heavy dependencies away from the core rules.

## Package boundaries

```text
mneme-core   normalisation, chemistry, dictionaries, scope filters
mneme-db     PostgreSQL schema, migrations, seed, repositories

mneme-ingest     -> mneme-core, mneme-db
mneme-pipeline   -> mneme-core, mneme-db
mneme-analytics  -> mneme-core, mneme-db
```

`mneme-core` has no database dependency. `mneme-db` owns all PostgreSQL configuration and SQL writes. The ingest, pipeline and analytics packages are siblings and must not import each other.

## Data flow

1. `mneme-ingest` reads public dumps through adapters and writes one measurement per source record.
2. `mneme-pipeline` extracts values from papers, resolves compounds and targets, validates them and promotes accepted rows into canonical measurements.
3. `mneme-analytics` exposes primary canonical views through DuckDB, prints audit summaries and exports primary and pooled payloads separately.
4. `mneme-core` provides the unit conversion, normalisation, chemistry checks and dictionary lookups used by both paths.

Every measurement keeps its source, source record identifier, study key, source URL where available and upstream provenance. Canonical views cluster comparable measurements while keeping species, action type and signalling pathway separate.

## Evidence tiers

`measurements.evidence_tier` separates primary measurements from pooled summaries. Wikipedia, DrugCentral, Papyrus and MultiTargetDB are `pooled`; direct and curated sources are `primary`.

Primary views (`v_canonical_affinity`, `v_measurement_conflicts`, `v_cross_source_consistency`, `v_cross_source_outliers`, `v_best_affinity`) filter to `evidence_tier = 'primary'`. DuckDB analytics applies the same filter to every view over measurements. Pooled rows remain visible through `v_pooled_observations` for auditing.

`v_wikipedia_unmatched` and `v_wikipedia_unmatched_emax` expose pooled Wikipedia rows only for gaps with no compatible primary coverage. Export reads primary rows from `v_canonical_affinity` and pooled rows from those two Wikipedia views. This prevents Wikipedia from duplicating a primary measurement or inflating cross-source counts.

## Provenance and study identity

`source`, `source_record_id` and `study_key` are required and checked as non-empty. `study_key` is a normalized DOI when available, then a PMID, then a source record fallback. `source_url` links to the DOI, PubMed record or the exact Wikipedia revision.

Canonical `source_count` counts aggregator sources while `study_count` counts independent studies. Conflict, consistency and outlier views use distinct study keys so one paper carried by BindingDB and ChEMBL does not count as two independent sources.

## Runtime paths

Installed packages do not write into their own source directories. Runtime files are resolved through `mneme.core.paths.data_dir()`:

1. `MNEME_DATA_DIR` when set.
2. `./data` relative to the current working directory otherwise.

The default supports running commands from the repository root. Set `MNEME_DATA_DIR` for service deployments or when running commands from another directory.

## Database changes

`mneme-db` ships SQL migrations as package data. `mneme-db-migrate` applies pending files in filename order and records a SHA-256 checksum in `_migrations`. Add new migrations with the next sequential number.

The schema starts with `000_schema.sql`. Migrations `001` through `008` preserve the existing upgrade path for databases created before the workspace split. Migration `009_evidence_tiers.sql` adds the tier column, backfills Wikipedia rows, enforces the tier constraint and replaces the affected views. Migration `010_provenance_and_study_keys.sql` backfills record identifiers, study keys and DOI or PubMed links, adds non-empty constraints and updates the deduplicating views.

## Optional extraction backends

The paper pipeline imports Camelot, gmft and openpyxl defensively. pdfplumber, CSV and openpyxl work with the default install. Camelot and gmft are in the `tables` extra of `mneme-pipeline` because they bring large vision and machine learning dependencies.

## Adding code

Put shared rules in `mneme-core`. Put new SQL and database helpers in `mneme-db`. Add new data sources to `mneme-ingest`. Put paper-specific logic in `mneme-pipeline`. Put read-only outputs in `mneme-analytics`.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the contributor workflow.
