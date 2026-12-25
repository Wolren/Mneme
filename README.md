<div align="center">

# MNEME

A traceable database of pharmacology measurements from public datasets and published papers.

[![CI](https://github.com/Wolren/Mneme/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Wolren/Mneme/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python)](https://github.com/Wolren/Mneme/blob/main/pyproject.toml)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-database-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)](https://docs.astral.sh/uv/)
[![Ruff](https://img.shields.io/badge/code%20style-Ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/Wolren/Mneme/blob/main/LICENSE)
[![Last commit](https://img.shields.io/github/last-commit/Wolren/Mneme)](https://github.com/Wolren/Mneme/commits/main)

</div>

MNEME brings receptor affinity, functional potency and pharmacokinetic measurements into one PostgreSQL database. Every value keeps its source, citation and review state, so you can see where it came from and how far it was checked.

## What you can do

- Collect measurements from public pharmacology sources such as ChEMBL, BindingDB, PDSP, IUPHAR, DrugCentral and Wikipedia.
- Mine tables and supplements from papers, then verify each observation before accepting it.
- Check agreement between sources, review flagged measurements and inspect provenance for any row.
- Export primary affinities for downstream apps such as Nepenthe Journal.
- Run SQL analytics and audits over the whole database.

## Quick start

MNEME needs Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and PostgreSQL.

Copy `.env.example` to `.env` and set your PostgreSQL connection. Then install the workspace, create the schema and load the starter dictionaries:

```bash
uv sync
uv run --env-file .env mneme-db-migrate
uv run --env-file .env mneme-db-seed
```

Check the connection and current contents:

```bash
uv run --env-file .env mneme-audit
```

## Common tasks

| Task | Command |
|---|---|
| Audit sources, tiers and conflicts | `uv run --env-file .env mneme-audit` |
| Test an ingest without writing | `uv run --env-file .env mneme-ingest --source bindingdb --path dump.tsv --dry-run` |
| Mine and review paper datasets | `uv run --env-file .env mneme-mine-dataset --help` |
| Promote verified observations | `uv run --env-file .env mneme-mine-dataset promote-datasets` |

The full command and configuration reference is in [docs/USAGE.md](docs/USAGE.md).

## Download the database

The full public database is published as a versioned release. Download the [latest database snapshot](https://github.com/Wolren/Mneme/releases/latest) as a PostgreSQL dump or a single SQLite file. Agents can read `manifest.json` from the latest release for asset URLs, row counts and SHA-256 checksums. Restore and query examples are in [docs/DOWNLOADS.md](docs/DOWNLOADS.md).

## Data quality

- **Primary and pooled data stay separate.** Primary measurements come from direct sources and curated papers. Wikipedia and other summary collections stay in a pooled tier for comparison. Pooled rows disappear from gap exports once primary coverage exists.
- **Paper data is verified before promotion.** Observations marked `verified` enter canonical measurements. `flagged` rows stay in the dataset tables for review and do not enter canonical views.
- **Duplicates are grouped without losing provenance.** Study identity uses DOI or PMID, then source record. Canonical views count independent studies, while promoted paper observations also check for matching measurements in the same study before inserting.
- **Every row keeps its origin.** Source, record identifier, study key, citation and source URL travel with the measurement.

## Documentation

| Guide | What it covers |
|---|---|
| [Database downloads](docs/DOWNLOADS.md) | Release files, checksums, restore commands and SQLite queries |
| [Usage and reference](docs/USAGE.md) | Configuration, commands, evidence tiers, runtime files and dataset promotion |
| [Architecture](docs/architecture.md) | Package boundaries, data flow and database design |
| [Paper and dataset mining](docs/plans/2026-12-22-paper-dataset-mining.md) | Deterministic extraction, verification and promotion workflow |
| [Contributing](CONTRIBUTING.md) | Development setup, tests, migrations and data-source rules |

## Limitations

- Some papers and datasets are closed, offline or behind bot walls; unavailable sources stay marked as missing.
- Censored values, ambiguous table cells and unsupported metrics stay flagged or unresolved until a curator confirms them.
- Wikipedia is pooled tertiary data and can contain duplicates or errors.
- Live ingestion needs network access. LLM table labelling needs an OpenAI-compatible endpoint.
- Optional table backends add large dependencies; the default install uses pdfplumber and openpyxl.
- PostgreSQL integration tests need a disposable database through `MNEME_TEST_PG_DSN`.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. Community expectations are in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and security reports go through [SECURITY.md](SECURITY.md).

## License

MNEME's source code, original documentation and original tooling are released under the [MIT License](LICENSE).

The public database also contains measurements from third-party sources such as ChEMBL, BindingDB, Wikipedia, IUPHAR and published papers. Those parts keep their original terms and attribution requirements. Check the source terms before redistributing the data.
