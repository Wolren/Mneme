<div align="center">

# MNEME

A traceable pharmacology database and extraction pipeline for substance-target affinity data.

[![CI](https://github.com/Wolren/Mneme/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Wolren/Mneme/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python)](https://github.com/Wolren/Mneme/blob/main/pyproject.toml)
[![Last commit](https://img.shields.io/github/last-commit/Wolren/Mneme)](https://github.com/Wolren/Mneme/commits/main)

</div>

MNEME collects pharmacology measurements from public databases and published papers into PostgreSQL. Every measurement keeps its source, source record, study identity and a public source link where one exists. The repository is a `uv` workspace split into five installable packages.

## How it works

```mermaid
graph LR
    Datasets[Public datasets] --> Ingest[mneme-ingest]
    Papers[Published papers] --> Pipeline[mneme-pipeline]
    Ingest --> DB[(PostgreSQL)]
    Pipeline --> DB
    DB --> Analytics[mneme-analytics]
    Analytics --> Outputs[DuckDB views and exports]
    Core[mneme-core] -.->|shared rules| Ingest
    Core -.-> Pipeline
    Core -.-> Analytics
```

## Packages

| Package | Import name | Responsibility |
|---|---|---|
| `mneme-core` | `mneme.core` | Value normalisation, chemistry gates, target and compound dictionaries, study keys |
| `mneme-db` | `mneme.db` | PostgreSQL schema, migrations, seed data and repositories |
| `mneme-ingest` | `mneme.ingest` | Dataset adapters, targeted PubChem assay miner, bulk writer, catalog scoping, Wikipedia resolver and miner |
| `mneme-pipeline` | `mneme.pipeline` | Paper download, table and prose extraction, LLM labelling, entity resolution and validation |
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

The default install covers the offline tests and the CSV, XLSX and pdfplumber extraction paths. Camelot and gmft are optional because they bring in large computer vision and deep learning dependencies:

```bash
uv pip install -e "packages/mneme-pipeline[tables]"
```

PostgreSQL is required for commands that read or write the database. Unit tests use temporary files and fixtures. PostgreSQL integration tests run when `MNEME_TEST_PG_DSN` points to a disposable database.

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

Create an empty PostgreSQL database, set the `MNEME_*` connection variables, then apply the migrations and seed data:

```bash
uv run --env-file .env mneme-db-migrate
uv run --env-file .env mneme-db-seed
```

Migrations live in `mneme-db` and run in filename order. `mneme-db-migrate` creates the schema and records applied files in `_migrations`. `mneme-db-seed` loads the target dictionary and validation rules.

## Evidence and provenance

- **Primary measurements** enter canonical, conflict, consistency and DuckDB analytics views only when `evidence_tier = 'primary'`. `study_key` normalizes DOI or PMID values so the same paper carried by BindingDB and ChEMBL counts once. Canonical output reports `source_count` for aggregators and `study_count` for independent studies.
- **Pooled measurements** from Wikipedia, DrugCentral, Papyrus and MultiTargetDB are stored with `evidence_tier = 'pooled'`. Raw rows stay available through `v_pooled_observations` for comparison and export. Wikipedia carries priority `99` and a revision `source_url`; exported records include `sourceUrl` when one exists.
- **Wikipedia gap export** reads `v_wikipedia_unmatched` and `v_wikipedia_unmatched_emax`. A pooled row is eligible only when no primary measurement covers the same substance, target, metric and compatible species. Unspecified Wikipedia species matches any primary species. Wikipedia rows are deduplicated within their own tier, and Wikipedia Emax is aggregated separately.
- **Required provenance.** Every measurement carries a non-empty `source`, `source_record_id` and `study_key`. If a Wikipedia row has no revision URL, re-ingest it with `mneme-ingest --source wikipedia --path data/wikipedia_records.jsonl --replace`.
- **Catalog scope.** `mneme-ingest` loads `data/catalog_scope.json` by default and refuses to run without a scope. Only substances in the Journal catalog enter MNEME. `mneme-trim-scope` removes existing measurements outside that scope.

## Commands

| Command | What it does |
|---|---|
| `mneme-db-migrate` | Apply pending PostgreSQL migrations |
| `mneme-db-seed` | Seed targets and validation rules |
| `mneme-ingest --source bindingdb --path dump.tsv --dry-run` | Parse a source dump without writing to PostgreSQL |
| `mneme-catalog-scope --catalog substances.sqlite` | Build the compound allow-list used by adapters |
| `mneme-trim-scope --dry-run` | Count measurements outside the current catalog scope, then remove them without `--dry-run` |
| `mneme-wikipedia-resolve --catalog substances.sqlite` | Resolve catalog substances to Wikipedia titles |
| `mneme-wikipedia-mine` | Mine cached Wikipedia pages into JSONL records |
| `mneme-extract --file paper.pdf --dry-run` | Run table and prose extraction without database writes |
| `mneme-batch --dois 10.1000/example` | Process several papers with checkpoint and resume |
| `mneme-analytics` | Refresh DuckDB views over PostgreSQL |
| `mneme-audit` | Print source counts, evidence tiers, Wikipedia gap clusters, provenance and disagreement summaries |
| `mneme-export-journal --catalog substances.sqlite --out affinity.json` | Export canonical affinities for Nepenthe Journal |

Commands that accept options print them with `--help`. The extraction pipeline expects an OpenAI-compatible endpoint for LLM table labelling unless `--dry-run` is set.

## Runtime data

Generated files live under `data/` by default and are ignored by git. Set `MNEME_DATA_DIR` to keep this state elsewhere.

| Path under `data/` | Contents |
|---|---|
| `analytics/` | DuckDB analytics database |
| `exports/` | Parquet exports |
| `papers/` | Downloaded main papers and supplemental files |
| `wikipedia_cache/` | Cached Wikipedia HTML and revision markers |
| `*.json`, `*.jsonl` | Catalog scope, CID and PubChem caches, Wikipedia records and titles |
| `batch_checkpoint.json` | Batch resume state |

Downloaded papers, publisher PDFs and third-party datasets keep their original licences. Do not commit them to this repository.

## Limitations

- Wikipedia is pooled tertiary data and can contain duplicates or errors. Gap export suppresses rows covered by primary measurements and deduplicates within the pooled tier, but Wikipedia is not independent evidence.
- Primary deduplication uses normalized DOI or PMID values. Records without either identifier fall back to the source and record identifier, so cross-aggregator duplicates can remain for those records.
- Live ingestion and extraction depend on external services. LLM table labelling needs an OpenAI-compatible endpoint.
- Camelot and gmft are optional extras with large dependencies. The default install uses pdfplumber for PDF tables and openpyxl for XLSX files.
- PostgreSQL integration tests require a disposable database. Without `MNEME_TEST_PG_DSN`, those tests are skipped.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. It covers the development loop, tests, migrations, data-source adapters and scientific data rules. Community expectations are in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and security reports go through [SECURITY.md](SECURITY.md).

## License

No license has been selected for MNEME yet. Choose and add one before distributing the project or accepting external contributions.
