# Paper and Experimental Dataset Mining Setup

**Status:** initial vertical slice implemented  
**Date:** 2026-12-22

## Goal

Mine experimental datasets from paper supplements and source-data files into verified, deterministic observations that support multiple study types.

## Decisions

- Deterministic parsers handle CSV and XLSX files first. LLMs verify outputs and never supply numeric values.
- Every observation needs a verification verdict from a harness subagent before it can be marked verified.
- Outputs live in PostgreSQL plus local CSV and Parquet snapshots.
- Nextcloud is not used for this pipeline.
- Initial study profiles are `receptor_affinity` and `pharmacokinetics`. The observation schema and profile registry are generic for later study types.

## Pipeline

1. Read a CSV, XLSX or PDF source file and compute its SHA-256 hash.
2. Read a JSON column mapping that selects a versioned study profile and maps headers to observation fields.
3. Parse each value cell with the deterministic normalizer and profile unit rules.
4. Create one observation per value cell with cell-level provenance, validation flags and a content-addressed ID.
5. Write a deterministic `verification_tasks.json` packet with each observation and its source row evidence.
6. Subagents review the packet and return strict JSON or JSONL verdicts.
7. Apply the acceptance policy: clean validation, verdict `verified`, confidence at least 0.8, no issues and no proposed corrections.
8. Export a local snapshot and optionally upsert the dataset, observations and verifications into PostgreSQL.

## Data Model

Migration `012_dataset_mining.sql` adds three tables:

| Table | Purpose |
|---|---|
| `datasets` | Dataset identity, study profile, source hash, mapping hash, citation metadata and snapshot manifest |
| `dataset_observations` | Normalized observation fields, assay context, cell provenance, validation flags and verification state |
| `dataset_verifications` | LLM verdict, confidence, issues, corrections, model and prompt version |

Observation rows use a generic long format: substance, target, metric, raw value, numeric value, unit, canonical value, canonical unit, relation, statistic, sample size, variance, dose, timepoint, species, tissue, method and assay context.

## Study Profiles

Profiles are versioned contracts with required mapping fields, metric aliases, canonical units, unit factors and plausibility bounds.

| Profile | Metrics | Canonical units |
|---|---|---|
| `receptor_affinity` | Ki, Kd, IC50, EC50, pKi, pKd, pIC50, pEC50, Emax | nM for affinity and potency, % for Emax |
| `pharmacokinetics` | Cmax, Tmax, t1/2, AUC, CL, Vd, F | ng/mL, h, ng*h/mL, mL/min/kg, L/kg, % |

Values with unsupported metrics, units, missing values or out-of-range conversions receive validation flags and cannot pass the verification gate.

## LLM Verification Contract

The verifier receives the normalized observation and the original source row evidence. It returns strict JSON with `observation_id`, `verdict`, `confidence`, `issues`, `corrected` and `reason`. Subagents work from `verification_tasks.json`; verdicts are supplied with `--verdicts` and validated against the task packet.

| Condition | Observation status |
|---|---|
| Verdict `verified`, confidence at least 0.8, no issues, no corrections, no validation flags | `verified` |
| Verdict `flagged`, low confidence, any issue or any correction | `flagged` |
| Verdict `rejected` | `rejected` |
| LLM not run | `unverified` |

Malformed responses, missing fields, unknown observation IDs or duplicate verdicts raise an error. The CLI exits without exporting a verified snapshot. Verdicts are cached by SHA-256 of model, prompt version and canonical input payload, so repeated runs reuse the same result.

## Snapshot Layout

Each dataset writes to a local directory named after its dataset ID:

```text
data/datasets/<dataset_id>/
  source/<original file>
  observations.csv
  verified_observations.csv
  observations.parquet
  verified_observations.parquet
  verifications.json
  verification_tasks.json
  skipped.json
  manifest.json
```

Rows are sorted by observation ID. CSV uses fixed column order and LF line endings. JSON uses sorted keys and compact separators. The manifest records counts, profile and parser versions, source hash, file hashes and verifier metadata. Re-running the same inputs and cached verdicts produces identical snapshot files. PDF table provenance adds page, table index and extraction method to the cell reference.

## CLI

```bash
uv run mneme-mine-dataset profiles
uv run mneme-mine-dataset mine \
  --input packages/mneme-pipeline/tests/fixtures/mining/paper_table.pdf \
  --mapping packages/mneme-pipeline/tests/fixtures/mining/paper_table.mapping.json \
  --output-dir data/datasets \
  --persist
```

This writes `verification_tasks.json` and leaves rows `unverified`. After subagents review the packet and write a verdicts file, apply it:

```bash
uv run mneme-mine-dataset mine \
  --input packages/mneme-pipeline/tests/fixtures/mining/paper_table.pdf \
  --mapping packages/mneme-pipeline/tests/fixtures/mining/paper_table.mapping.json \
  --output-dir data/datasets \
  --verdicts verdicts.jsonl \
  --persist
```

## Verification

- Unit tests cover CSV, XLSX and PDF table parsing, cell provenance, unit conversions, p-value log conversion, censored values, ranges, SEM capture, validation flags, subagent task packet determinism, verdict validation, acceptance policy and deterministic CSV, Parquet and manifest output.
- PostgreSQL integration tests run against a disposable test database when `MNEME_TEST_PG_DSN` is set.

## Next Steps

1. Add OCR handling for scanned PDFs behind the same observation and verification contract.
2. Add profiles for ADME, toxicology and clinical study designs with dedicated validation rules.
3. Add source ledger records for papers, supplements and download provenance.
4. Add batch manifests and cross-dataset snapshot exports.
5. Resolve substance and target names against the catalog and UniProt dictionaries.

## Wikipedia Study List

Wikipedia pharmacology tables carry citation markers on values and in the text immediately below the table. The study harvester resolves those markers through each article's reference list and merges them into a deduplicated list with DOI, PMID, PMCID, title, authors, year, journal and source table provenance.

```bash
mneme-mine-dataset wikipedia-studies \
  --cache-dir data/wikipedia_cache \
  --out data/studies.jsonl \
  --summary data/studies_summary.json
```

The command merges new studies into an existing list by default. Use `--replace` for a fresh build, or `--seed TITLE --depth N` to walk cached wiki links recursively from selected articles. Citation identifiers are grouped across pages, so the same study cited with a DOI on one page and a PMID on another becomes one record.

## Paper Acquisition and Table Mining

Each study in the list is acquired into its own directory with a checkpoint manifest, PDF, JATS XML, and supplementary files where available. Sources are tried in order: local Zotero attachment snapshot, local paper folders, Europe PMC metadata, full-text XML and PDFs, OpenAlex open-access locations, Semantic Scholar open-access PDFs, and study URLs ending in PDF. Missing DOI-bearing papers are backfilled with the Sci-Hub skill script under its measured rate limits, with each returned PDF checked against the DOI or title before it enters the study directory.

```bash
mneme-mine-dataset acquire --studies data/studies.jsonl --out data/studies \
  --zotero-db path/to/zotero.sqlite --workers 6 --summary data/acquisition_summary.json
```

Acquired papers are converted into deterministic table artifacts. JATS tables come from `table-wrap` elements and PDF tables from pdfplumber, each with a CSV grid and a JSON record carrying caption, footnotes, source hash and provenance.

```bash
mneme-mine-dataset tables --studies-dir data/studies \
  --index data/paper_tables_index.jsonl --summary data/paper_tables_summary.json --workers 6
mneme-mine-dataset paper-tasks --index data/paper_tables_index.jsonl \
  --out-dir data/paper_tasks --batch-size 4 --skip-done
```

Harness subagents read task packets and write mapping, meta and optional tidy long-format CSV files under `data/paper_work/<study_id>/`. Deterministic mining then applies those mappings and exports snapshots with verification tasks:

```bash
mneme-mine-dataset run-jobs --work-dir data/paper_work \
  --datasets-dir data/datasets --studies-dir data/studies
```

Verification subagents return JSONL verdicts in `data/verdicts/<dataset_id>.jsonl`. The same command applies them and persists verified observations:

```bash
mneme-mine-dataset run-jobs --work-dir data/paper_work \
  --datasets-dir data/datasets --studies-dir data/studies \
  --verdicts-dir data/verdicts --persist
```

Deterministic conversion handles p-value log metrics with relation inversion under censoring, log10 molar metrics via `10^(value + 9)`, space-separated thousands, and decimal commas such as `1,19`.
