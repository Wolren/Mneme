# MNEME

MNEME is a pharmacology data platform. It turns public datasets and published papers into a traceable PostgreSQL database of substance-target affinities, including Ki, Kd, IC50, EC50 and Emax values, with assay context, provenance and validation.

The repository is a `uv` workspace. Each package owns one part of the system, so a contributor can add a data source, change a normalisation rule or extend an export without touching the whole pipeline.

## Packages

| Package | Import name | Responsibility |
|---|---|---|
| `mneme-core` | `mneme.core` | Value normalisation, chemistry gates, target and compound dictionaries, scope filters |
| `mneme-db` | `mneme.db` | PostgreSQL schema, migrations, seed data, connection settings and repositories |
| `mneme-ingest` | `mneme.ingest` | Dataset adapters, bulk writer, catalog scoping, Wikipedia resolver and miner |
| `mneme-pipeline` | `mneme.pipeline` | Paper download, table and prose extraction, LLM labelling, entity resolution, validation and batch runs |
| `mneme-analytics` | `mneme.analytics` | DuckDB views, audit queries and Journal export |

Dependencies point towards `mneme-core` and `mneme-db`. The ingest, pipeline and analytics packages do not import each other. See [docs/architecture.md](docs/architecture.md) for the boundaries and data flow.

## Quick start

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

The default install includes everything needed to run the offline tests and the CSV, XLSX and pdfplumber extraction paths. Camelot and gmft are optional because they pull in computer vision and deep learning dependencies:

```bash
uv pip install -e "packages/mneme-pipeline[tables]"
```

PostgreSQL is only needed for commands that read or write the database. Unit tests use temporary files and fixtures.

## Configuration

Copy [.env.example](.env.example) to `.env` and edit the values for your machine. Load it with `uv run --env-file .env <command>`, or export the variables in your shell.

| Variable | Default | Purpose |
|---|---|---|
| `MNEME_HOST` | `localhost` | PostgreSQL host |
| `MNEME_PORT` | `5432` | PostgreSQL port |
| `MNEME_DB` | `mneme` | PostgreSQL database name |
| `MNEME_USER` | `postgres` | PostgreSQL user |
| `MNEME_PASSWORD` | unset | PostgreSQL password when the server requires one |
| `MNEME_DATA_DIR` | `./data` | Papers, caches, checkpoints, DuckDB files and exports |
| `MNEME_DUMPS` | system temp directory | Downloaded source dumps for `mneme-ingest` |
| `MNEME_CONTACT` | unset | Contact text appended to the User-Agent for public APIs |
| `MNEME_LLM_ENDPOINT` | local Lunaris endpoint | OpenAI-compatible chat completions endpoint |
| `MNEME_LLM_MODEL` | `lunaris` | Model name sent to the extraction endpoint |

Credentials belong in environment variables or an ignored `.env` file. Do not commit them.

## Database setup

Create an empty PostgreSQL database, set the `MNEME_*` connection variables, then run the migrations and seed data:

```bash
uv run --env-file .env mneme-db-migrate
uv run --env-file .env mneme-db-seed
```

The migrations live inside `mneme-db` and run in filename order. `000_schema.sql` creates the base schema. Migrations `001` through `008` add variant tracking, provenance, canonical views, censored-value handling and Emax support. `009_evidence_tiers.sql` adds the primary and pooled evidence split. `010_provenance_and_study_keys.sql` adds study keys, source URLs and non-empty provenance constraints.

## Evidence tiers and duplicates

Wikipedia is pooled tertiary data and is kept apart from primary measurements. Every measurement carries `evidence_tier` set to `primary` or `pooled`. The Wikipedia adapter is always classified as `pooled`, and the writer derives the tier from the source so a Wikipedia record cannot be promoted to primary.

Primary canonical views read `evidence_tier = 'primary'` only. This applies to `v_canonical_affinity`, `v_measurement_conflicts`, `v_cross_source_consistency`, `v_cross_source_outliers`, `v_best_affinity` and the DuckDB affinity views. Wikipedia never joins a primary cluster, never counts as an independent source and never wins a representative value.

Pooled Wikipedia rows stay available through `v_pooled_observations`. Export reads them only from `v_wikipedia_unmatched` and `v_wikipedia_unmatched_emax`, and only when no primary measurement covers the same substance, target, metric and compatible species. An unspecified Wikipedia species matches any primary species. Wikipedia rows are also deduplicated within their own tier, and Wikipedia Emax values are aggregated separately from primary Emax values.

Wikipedia remains useful as a pooled layer for Nepenthe Journal and other wikis. Each new Wikipedia ingest records its page title and revision through a stable `source_url`, while the raw rows stay available even when they are suppressed from the gap export because primary data already covers them. Exported records include `sourceUrl` when one exists, including the exact Wikipedia revision link.

To attach revision URLs to Wikipedia rows ingested before migration 010, re-ingest the local JSONL with `mneme-ingest --source wikipedia --path data/wikipedia_records.jsonl --replace`.

Every measurement must carry a non-empty `source`, `source_record_id` and `study_key`. The `study_key` normalizes DOI or PMID values so the same study carried by BindingDB and ChEMBL counts once. When neither identifier exists, the key falls back to the source and source record. `v_canonical_affinity` reports both `source_count` for aggregators and `study_count` for independent studies. Conflict and consistency views count distinct study keys, so duplicate copies of one paper do not create false cross-source conflicts.

## Commands

| Command | What it does |
|---|---|
| `mneme-db-migrate` | Apply pending PostgreSQL migrations |
| `mneme-db-seed` | Seed targets and validation rules |
| `mneme-ingest --source bindingdb --path dump.tsv --dry-run` | Parse a source dump without writing to PostgreSQL |
| `mneme-catalog-scope --catalog substances.sqlite` | Build the compound allow-list used by adapters |
| `mneme-wikipedia-resolve --catalog substances.sqlite` | Resolve catalog substances to Wikipedia titles |
| `mneme-wikipedia-mine` | Mine cached Wikipedia pages into JSONL records |
| `mneme-extract --file paper.pdf --dry-run` | Run table and prose extraction without database writes |
| `mneme-batch --dois 10.1000/example` | Process several papers with checkpoint and resume |
| `mneme-analytics` | Refresh DuckDB views over PostgreSQL |
| `mneme-audit` | Print source counts, evidence tiers, Wikipedia gap clusters, provenance and disagreement summaries |
| `mneme-export-journal --catalog substances.sqlite --out affinity.json` | Export canonical affinities for Nepenthe Journal |

Commands that accept options print them with `--help`. The extraction pipeline expects an OpenAI-compatible endpoint for LLM table labelling unless `--dry-run` is set.

## Runtime data

Generated data lives under `data/` by default and is ignored by git. The layout is:

```text
data/
  analytics/mneme_analytics.duckdb
  exports/
  papers/main/
  papers/supplemental/
  wikipedia_cache/
  batch_checkpoint.json
  catalog_scope.json
  cid_cache.json
  pubchem_inchikeys.json
  wikipedia_records.jsonl
  wikipedia_titles.json
```

Set `MNEME_DATA_DIR` to keep this state elsewhere. Existing files in `data/` from before the monorepo split stay local and are not part of the initial git history.

Downloaded papers, publisher PDFs and third-party datasets keep their original licences. Do not commit them to this repository.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. It covers the development loop, tests, migrations, data-source adapters and scientific data rules. Community expectations are in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and security reports go through [SECURITY.md](SECURITY.md).

## License

No license has been selected for MNEME yet. Choose and add one before publishing the repository or accepting external contributions.
