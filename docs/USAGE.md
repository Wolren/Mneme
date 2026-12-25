# MNEME usage and reference

This guide covers configuration, common commands and the detailed rules behind the database. For the project overview, start with the [README](../README.md).

## Configuration

Copy `.env.example` to `.env` and edit the values for your machine. Load it with `uv run --env-file .env <command>`, or export the variables in your shell.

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
- **Catalog scope.** `mneme-ingest` loads `data/catalog_scope.json` by default and refuses to run without a scope. Public-source adapters map to substances in the Journal catalog. `mneme-trim-scope` reports existing measurements outside that scope and removes them when run without `--dry-run`. Curated paper promotion may add PubChem-matched or paper-local substances outside the catalog scope.

## Commands

| Command | What it does |
|---|---|
| `mneme-db-migrate` | Apply pending PostgreSQL migrations |
| `mneme-db-seed` | Seed targets and validation rules |
| `mneme-ingest --source bindingdb --path dump.tsv --dry-run` | Parse a source dump without writing to PostgreSQL |
| `mneme-catalog-scope --catalog substances.sqlite` | Build the compound allow-list used by adapters |
| `mneme-trim-scope --dry-run` | Count measurements outside the current catalog scope |
| `mneme-wikipedia-resolve --catalog substances.sqlite` | Resolve catalog substances to Wikipedia titles |
| `mneme-wikipedia-mine` | Mine cached Wikipedia pages into JSONL records |
| `mneme-extract --file paper.pdf --dry-run` | Run table and prose extraction without database writes |
| `mneme-batch --dois 10.1000/example` | Process several papers with checkpoint and resume |
| `mneme-mine-dataset <subcommand>` | Acquire papers, extract tables, mine datasets and promote verified rows |
| `mneme-analytics` | Refresh DuckDB views over PostgreSQL |
| `mneme-audit` | Print source counts, evidence tiers, Wikipedia gap clusters, provenance and disagreement summaries |
| `mneme-export-journal --catalog substances.sqlite --out affinity.json` | Export primary affinities and MNEME paper records for Nepenthe Journal |

Commands that accept options print them with `--help`. The extraction pipeline expects an OpenAI-compatible endpoint for LLM table labelling unless `--dry-run` is set.

## Paper and dataset mining

`mneme-mine-dataset` separates deterministic parsing from verification and promotion:

| Subcommand | Purpose |
|---|---|
| `acquire` | Download available papers, full text, XML and supplements into `data/studies` with checkpoints in each manifest |
| `tables` | Extract tables from acquired PDF and XML files into `data/paper_tables_index.jsonl` |
| `supplement-tables` | Extract tables from validated XLSX, DOCX, PDF and ZIP supplements into `data/supplement_tables_index.jsonl` |
| `paper-tasks` | Build packets from likely pharmacology tables for mapping agents |
| `run-jobs` | Run deterministic mappings, apply verification verdicts and persist dataset snapshots |
| `promote-datasets` | Promote verified observations into canonical `measurements` with deduplication |

Mappings and tidy CSV files live under `data/paper_work/<study_id>/`. Each generated dataset has an immutable observation list, source CSV hashes, a verification task packet and a JSONL verdict file. `observations.csv` holds the normalized fields; the equivalent tables are `datasets`, `dataset_observations` and `dataset_verifications` in PostgreSQL.

### Verification outcomes

- `verified`: the verdict passed the gate, confidence is at least 0.8, issues are empty and validation flags are empty.
- `flagged`: any issue, proposed correction, low confidence or validation flag. Flagged rows are excluded from promotion and stay available for review.
- `rejected`: the verifier rejected the observation.
- `unverified`: no verdict was applied yet.

### Promotion into `measurements`

`mneme-mine-dataset promote-datasets` reads verified dataset observations that have a canonical value.

1. It resolves target names to UniProt target IDs and handles indicated missing targets. Affinity and functional rows require a target. PK and ADME rows use `target_id = NULL` and keep their canonical unit.
2. It resolves substance names against existing substances, the Journal catalog, PubChem name matches with a local cache, and finally a paper-local ID for unresolved novel labels. It records new substances and aliases in `substances` and `substance_aliases`.
3. It folds reported metrics into canonical families: `Ki`, `Kd`, `IC50`, `EC50`, `Emax`, `Kb` and `Ke`. PK metrics stay as reported: `Cmax`, `Tmax`, `t1/2`, `AUC`, `CL`, `Vd`, `F`, `Protein binding` and `Cp`.
4. It inserts one primary row with source `paper_mining`, priority `2`, the study DOI or PMID as `study_key`, canonical units, variance, dose, timepoint, method and the original assay context.
5. Before inserting, it checks for a matching measurement in the same study: same metric family, substance, target, relation, value, species, action and signaling pathway, plus dose and timepoint where present. Existing primary matches and duplicates within the same promotion batch are linked instead of inserted again.
6. It writes a row in `dataset_measurement_links` for every verified observation with status `inserted`, `deduplicated`, `unresolved_target`, `unresolved_substance` or `unsupported_metric`. The `deduplicated` link points at the existing measurement.
7. PK and ADME rows are readable through `v_pk_measurements`. Affinity views only include rows with an affinity value, so PK rows do not enter `v_canonical_affinity`, conflict views or the Journal affinity export.

Promotion is idempotent. Running it again updates the linked paper-mining measurement and keeps the same total counts. Flagged observations are never promoted. The link table keeps unresolved observations traceable in `dataset_observations` without polluting canonical measurements.

A typical local run:

```bash
uv run --env-file .env mneme-mine-dataset acquire
uv run --env-file .env mneme-mine-dataset tables
uv run --env-file .env mneme-mine-dataset supplement-tables
uv run --env-file .env mneme-mine-dataset run-jobs --work-dir data/paper_work --datasets-dir data/datasets --studies-dir data/studies --verdicts-dir data/verdicts --persist
uv run --env-file .env mneme-mine-dataset promote-datasets
```

See [paper and dataset mining](plans/2026-12-22-paper-dataset-mining.md) for the parser, mapping and verification contract.

## Runtime data

Generated files live under `data/` by default and are ignored by git. Set `MNEME_DATA_DIR` to keep this state elsewhere.

| Path under `data/` | Contents |
|---|---|
| `analytics/` | DuckDB analytics database |
| `exports/` | Parquet exports |
| `papers/` | Downloaded papers and supplemental files from the extraction pipeline |
| `studies/` | Per-study manifests, full text, PDFs and supplements from dataset mining |
| `datasets/` | Immutable dataset snapshots with observations, manifests and verification tasks |
| `paper_work/` | Mapping jobs, tidy CSVs and metadata written by mapping agents |
| `paper_tasks/` | Task packets for subagent verification and mapping |
| `verdicts/` | JSONL verification verdicts keyed by dataset ID |
| `wikipedia_cache/` | Cached Wikipedia HTML and revision markers |
| `*.json`, `*.jsonl` | Catalog scope, CID and PubChem caches, Wikipedia records and table indexes |
| `batch_checkpoint.json` | Batch resume state |

Downloaded papers, publisher PDFs and third-party datasets keep their original licences. Do not commit them to this repository.

## Optional extraction backends

The default install covers CSV, XLSX and pdfplumber extraction. Camelot and gmft are optional because they bring large computer vision and machine learning dependencies:

```bash
uv pip install -e "packages/mneme-pipeline[tables]"
```

## Development

Read [CONTRIBUTING.md](../CONTRIBUTING.md) for the development loop, tests, migrations, data-source adapters and scientific data rules. Package boundaries and database design are covered in [architecture.md](architecture.md).
