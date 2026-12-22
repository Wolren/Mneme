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
3. `mneme-analytics` exposes canonical views through DuckDB, prints audit summaries and exports payloads for downstream applications.
4. `mneme-core` provides the unit conversion, normalisation, chemistry checks and dictionary lookups used by both paths.

Every measurement keeps its source, source record identifier and upstream provenance where available. Canonical views cluster comparable measurements while keeping species, action type and signalling pathway separate.

## Runtime paths

Installed packages do not write into their own source directories. Runtime files are resolved through `mneme.core.paths.data_dir()`:

1. `MNEME_DATA_DIR` when set.
2. `./data` relative to the current working directory otherwise.

The default supports running commands from the repository root. Set `MNEME_DATA_DIR` for service deployments or when running commands from another directory.

## Database changes

`mneme-db` ships SQL migrations as package data. `mneme-db-migrate` applies pending files in filename order and records a SHA-256 checksum in `_migrations`. Add new migrations with the next sequential number.

The schema starts with `000_schema.sql`. Migrations `001` through `008` preserve the existing upgrade path for databases created before the workspace split.

## Optional extraction backends

The paper pipeline imports Camelot, gmft and openpyxl defensively. pdfplumber, CSV and openpyxl work with the default install. Camelot and gmft are in the `tables` extra of `mneme-pipeline` because they bring large vision and machine learning dependencies.

## Adding code

Put shared rules in `mneme-core`. Put new SQL and database helpers in `mneme-db`. Add new data sources to `mneme-ingest`. Put paper-specific logic in `mneme-pipeline`. Put read-only outputs in `mneme-analytics`.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the contributor workflow.
