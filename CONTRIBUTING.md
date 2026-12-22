# Contributing to MNEME

MNEME is a shared pharmacology database and toolchain. Contributions can add a public dataset, improve extraction or validation, fix a source adapter, extend analytics or tighten documentation.

## Development setup

1. Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
2. Fork the repository and create a branch from `main`.
3. Run `uv sync`.
4. Run `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .`.

Use `uv run pytest packages/mneme-core` to focus on one package. Tests must not require a live PostgreSQL server or network access.

## Repository map

| Path | What belongs there |
|---|---|
| `packages/mneme-core` | Pure normalisation, unit conversion, chemistry rules, target and compound dictionaries |
| `packages/mneme-db` | Schema migrations, seed data, connection settings and SQL repositories |
| `packages/mneme-ingest` | Adapters for BindingDB, ChEMBL, GtoPdb, GLASS2, Psychedelia and Wikipedia, plus the bulk writer |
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

## Database migrations

Migrations live in `packages/mneme-db/src/mneme/db/migrations/`. Add the next sequential filename. Do not edit a migration that has already been applied to a shared database. Test destructive changes on a disposable database and describe the rollback plan.

## Pull requests

Keep each pull request focused on one change. Include the package you touched, the behaviour before and after, and the commands you ran to verify it. Add screenshots only when they help explain an output change.

Do not include credentials, `.env` files, downloaded papers, third-party dumps, caches or generated DuckDB files. Report security issues privately as described in [SECURITY.md](SECURITY.md).

## Licensing

MNEME does not have a project licence yet. The maintainer must choose one before the repository is published for external contributions. By submitting a pull request you confirm that you have the right to contribute the code and that it contains no copied material under incompatible terms.
