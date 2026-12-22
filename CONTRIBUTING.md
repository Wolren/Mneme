# Contributing to MNEME

MNEME is a shared pharmacology database and toolchain. Contributions can add a public dataset, improve extraction or validation, fix a source adapter, extend analytics or tighten documentation.

## Development setup

1. Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
2. Fork the repository and create a branch from `main`.
3. Run `uv sync`.
4. Run `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .`.

Use `uv run pytest packages/mneme-core` to focus on one package. Tests must not require a live PostgreSQL server or network access.

PostgreSQL integration tests are skipped by default. To run them, set `MNEME_TEST_PG_DSN` to a disposable database whose name contains `test`. Those tests reset the `public` schema, apply every migration and exercise the real writer and paper promotion paths.

## Repository map

| Path | What belongs there |
|---|---|
| `packages/mneme-core` | Pure normalisation, unit conversion, chemistry rules, target and compound dictionaries |
| `packages/mneme-db` | Schema migrations, seed data, connection settings and SQL repositories |
| `packages/mneme-ingest` | Adapters for BindingDB, ChEMBL, GtoPdb, GLASS2, Psychedelia, Wikipedia, PDSP, Biased Signaling Atlas, DrugCentral, Papyrus, MultiTargetDB and PubChem BioAssay, plus the bulk writer |
| `packages/mneme-pipeline` | Paper acquisition, table and prose extraction, LLM labelling, resolution, validation and batch runs |
| `packages/mneme-analytics` | DuckDB views, audit queries and exports |
| `data/` | Local runtime data, ignored by git |
| `docs/` | Architecture notes and contributor reference |

Keep dependency direction intact: `mneme-core` and `mneme-db` are the shared base, and the other packages depend on them. The ingest, pipeline and analytics packages must not import each other.

## Adding a data source

1. Add an adapter module under `packages/mneme-ingest/src/mneme/ingest/adapters/`.
2. Subclass `SourceAdapter` from `mneme.ingest.base`. Set `name`, `version` and `path_hint`, then implement `records(path)` as a generator of measurement dictionaries.
3. Normalise units and relations with the helpers in `mneme.ingest.base`. Keep the original source identifier in `source_record_id`.
4. Register the adapter in `adapter_for` inside `mneme/ingest/run.py`.
5. Add a small fixture and a pytest test in `packages/mneme-ingest/tests/`. Do not download a live dataset in tests.
6. Document the source URL, version, licence and expected file layout in the pull request.

## Changing scientific rules

Affinity values carry units, inequalities, species, tissue, action type and assay context. A change to conversion, clustering or validation needs a focused test with a real example or a minimal fixture.

Keep species separate in canonical comparisons. Preserve censored values as relations such as `>` or `<`, and keep provenance fields on every promoted measurement. Explain the pharmacological reason for a rule change in the pull request.

## Evidence tiers and duplicates

The primary and pooled split is a hard rule. Wikipedia, DrugCentral, Papyrus and MultiTargetDB are pooled summaries. Pooled data must never enter canonical affinity views, conflict counts, source counts or representative selection for primary data.

The Journal catalog is the compound scope. `mneme-ingest` loads `data/catalog_scope.json` by default and refuses to run without a scope. New adapters must filter on catalog CIDs, InChIKeys or names and aliases. Use `mneme-trim-scope` to remove existing out-of-scope measurements.

Adapters for direct or curated databases stay in the primary tier. Add any tertiary summary source to `POOLED_SOURCES` in `mneme-ingest/src/mneme/ingest/base.py`, set its `evidence_tier` in the adapter and give it an explicit low-authority priority. The writer derives the tier from the source, and the database check constraint keeps Wikipedia rows pooled.

Pooled Wikipedia rows are exported only when no primary measurement exists for the same substance, target, metric and compatible species. Unspecified Wikipedia species matches any primary species. Keep the `evidence_tier = 'primary'` filters in the PostgreSQL and DuckDB views, keep Wikipedia Emax separate, and add a regression test whenever these views or the export queries change.

Wikipedia remains a useful pooled source for Nepenthe Journal and other wikis. Record its page title and revision in `source_url` and keep the raw pooled rows available even when the gap export suppresses duplicates.

## Provenance and study deduplication

Every measurement needs a non-empty `source`, `source_record_id` and `study_key`. Add a public `source_url` whenever one exists, including the Wikipedia revision URL or DOI and PubMed links.

Use `mneme.core.provenance.study_key_for` for new writers. It normalizes DOI first, then PMID, then falls back to `source:<source>:<source_record_id>`. This keeps one paper carried by several aggregators in one study group. Canonical `source_count` counts aggregators and `study_count` counts independent studies. Conflict and consistency views must continue to count distinct study keys. Add a test with two aggregators sharing one DOI whenever these rules change.

## Database migrations

Migrations live in `packages/mneme-db/src/mneme/db/migrations/`. Add the next sequential filename. Do not edit a migration that has already been applied to a shared database. Test destructive changes on a disposable database and describe the rollback plan.

## Pull requests

Keep each pull request focused on one change. Include the package you touched, the behaviour before and after, and the commands you ran to verify it. Add screenshots only when they help explain an output change.

Do not include credentials, `.env` files, downloaded papers, third-party dumps, caches or generated DuckDB files. Report security issues privately as described in [SECURITY.md](SECURITY.md).

## Licensing

MNEME does not have a project licence yet. The maintainer must choose one before the repository is published for external contributions. By submitting a pull request you confirm that you have the right to contribute the code and that it contains no copied material under incompatible terms.
