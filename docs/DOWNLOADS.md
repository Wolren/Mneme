# Database downloads

The full MNEME database is published as a versioned GitHub release. The repository holds the code and schemas, while release assets hold the database. People can download and restore the database directly. Agents can discover the latest release and its checksums through the GitHub API.

[Open the latest database release](https://github.com/Wolren/Mneme/releases/latest)

## Snapshot 2026-12-25

| Asset | Size | Use |
|---|---:|---|
| `mneme-2026-12-25.dump` | 7.1 MB | Full PostgreSQL database in custom format. Restore with `pg_restore`. Includes schema, data, indexes, constraints and views |
| `mneme-2026-12-25.sql.gz` | 7.0 MB | Full PostgreSQL database as plain SQL without owners or privileges |
| `mneme-2026-12-25.sqlite` | 75.3 MB | All public base tables in one SQLite 3 database with query indexes |
| `mneme-2026-12-25.sqlite.gz` | 11.4 MB | Compressed SQLite snapshot |
| `manifest.json` | checksums and counts | Snapshot metadata, table row counts, migration list and SHA-256 for every asset |
| `SHA256SUMS.txt` | checksums | Plain checksum file for download scripts |

The snapshot contains 18 public tables and 168,478 rows:

| Table | Rows |
|---|---:|
| `measurements` | 88,547 |
| `dataset_observations` | 5,164 |
| `dataset_verifications` | 5,164 |
| `dataset_measurement_links` | 4,636 |
| `datasets` | 90 |
| `substances` | 2,261 |
| `targets` | 8,990 |
| `papers` | 22,133 |
| `assays` | 26,551 |
| Other tables | 4,942 |

Raw PDFs, downloaded dumps, caches and local filesystem paths stay out of the public snapshot. Local paths in database provenance rows were replaced with relative or redacted values. MNEME's own code and documentation use the MIT License. Upstream datasets keep their original terms and attribution, listed on each measurement through source, source record, study key and citation fields.

## Download for people

Download `mneme-2026-12-25.sqlite.gz` and open it in any SQLite client:

```bash
gunzip -c mneme-2026-12-25.sqlite.gz > mneme.sqlite
python -c "import sqlite3; c=sqlite3.connect('mneme.sqlite'); print(c.execute('select source, count(*) from measurements group by 1 order by 2 desc').fetchall())"
```

Restore the PostgreSQL snapshot when you need the full schema, indexes and canonical views:

```bash
createdb mneme
pg_restore -h 127.0.0.1 -U postgres --no-owner --no-privileges -d mneme mneme-2026-12-25.dump
```

Or load the plain SQL:

```bash
createdb mneme
gunzip -c mneme-2026-12-25.sql.gz | psql -h 127.0.0.1 -U postgres -d mneme
```

## Download for agents

Use the GitHub release API to find the latest database tag, asset URLs, sizes and update time:

```bash
gh api repos/Wolren/Mneme/releases/latest --jq '{tag: .tag_name, name: .name, assets: [.assets[] | {name, size, browser_download_url}]}'
```

Without `gh`, use `https://api.github.com/repos/Wolren/Mneme/releases/latest` and follow each asset's `browser_download_url`. Every database release includes `manifest.json` with a `sha256` field for each artifact and a `table_counts` map. Verify downloaded files before use:

```bash
gh release download database-2026-12-25 -R Wolren/Mneme --pattern "manifest.json" --pattern "SHA256SUMS.txt" --pattern "*.sqlite.gz" --dir mneme-snapshot
cd mneme-snapshot
sha256sum -c SHA256SUMS.txt --ignore-missing
```

Run `gh release download database-2026-12-25 -R Wolren/Mneme --dir mneme-snapshot` to fetch every asset. The GitHub API is public and needs no token for read access.

## Query the SQLite snapshot

The SQLite file opens locally and needs no server:

```python
import sqlite3

con = sqlite3.connect("mneme.sqlite")
print(con.execute(
    "select source, evidence_tier, count(*) from measurements group by 1, 2 order by 3 desc"
).fetchall())
print(con.execute(
    "select verification_status, count(*) from dataset_observations group by 1"
).fetchall())
```

`_snapshot_metadata` records the snapshot ID, PostgreSQL version, table counts and total rows. The SQLite copy keeps the 18 base tables and useful lookup indexes. Use the PostgreSQL restore when you need the full set of views such as `v_canonical_affinity`, `v_pk_measurements` and `v_wikipedia_unmatched`.

## Release process

Each snapshot gets a tag named `database-YYYY-MM-DD`. Replace the old tag only by publishing a new snapshot with a new date. The release notes state the scope, counts, checksums and any changes from the previous snapshot.
