"""PostgreSQL writer: one measurements row per source record, keyed by source_record_id."""

from __future__ import annotations

import csv
import io

import psycopg2.extras as extras

from mneme.core.provenance import normalize_doi, source_url_for, study_key_for
from mneme.core.substances import SubstanceResolver
from mneme.db import get_conn

from .base import SOURCE_PRIORITY, evidence_tier_for, substance_id_for, validate

_MEASUREMENT_COLUMNS = (
    "substance_id",
    "target_id",
    "assay_id",
    "metric_type",
    "relation",
    "value_nm",
    "pki_value",
    "action_type",
    "signaling_pathway",
    "emax",
    "hill_slope",
    "n_value",
    "species",
    "tissue",
    "source",
    "source_priority",
    "source_record_id",
    "source_version",
    "pmid",
    "doi",
    "confidence",
    "upstream_source",
    "evidence_tier",
    "study_key",
    "source_url",
)

_MEASUREMENT_SQL = f"""
INSERT INTO measurements ({", ".join(_MEASUREMENT_COLUMNS)})
VALUES %s
ON CONFLICT (source, source_record_id) WHERE source_record_id IS NOT NULL DO UPDATE SET
    value_nm         = EXCLUDED.value_nm,
    pki_value        = EXCLUDED.pki_value,
    relation         = EXCLUDED.relation,
    confidence       = EXCLUDED.confidence,
    upstream_source  = COALESCE(EXCLUDED.upstream_source, measurements.upstream_source),
    evidence_tier    = EXCLUDED.evidence_tier,
    study_key        = EXCLUDED.study_key,
    source_url       = COALESCE(EXCLUDED.source_url, measurements.source_url),
    updated_at       = now()
"""

_SUBSTANCE_SQL = """
INSERT INTO substances (id, name, cid, smiles, inchikey, source)
VALUES %s
ON CONFLICT (id) DO UPDATE SET
    name     = COALESCE(NULLIF(substances.name, ''), EXCLUDED.name),
    smiles   = COALESCE(substances.smiles, EXCLUDED.smiles),
    cid      = COALESCE(substances.cid, EXCLUDED.cid),
    inchikey = COALESCE(substances.inchikey, EXCLUDED.inchikey)
"""

_TARGET_SQL = """
INSERT INTO targets (uniprot_id, gene, name, family, species)
VALUES %s
ON CONFLICT (uniprot_id) DO UPDATE SET
    gene   = COALESCE(NULLIF(targets.gene, ''), EXCLUDED.gene),
    name   = COALESCE(NULLIF(targets.name, ''), EXCLUDED.name),
    family = COALESCE(targets.family, EXCLUDED.family)
"""

_PAPER_SQL = """
INSERT INTO papers (pmid, doi, title, journal, year, authors)
VALUES %s
ON CONFLICT DO NOTHING
"""

_ASSAY_SQL = """
INSERT INTO assays (paper_id, method_type, source, source_id, organism, assay_category)
VALUES %s
ON CONFLICT DO NOTHING
"""

# Bulk path: COPY into temp tables, then one set-based upsert per table.
_STAGE_DDL = """
CREATE TEMP TABLE IF NOT EXISTS _stg_sub (
    id TEXT, name TEXT, cid INTEGER, smiles TEXT, inchikey TEXT, source TEXT
) ON COMMIT PRESERVE ROWS;
CREATE TEMP TABLE IF NOT EXISTS _stg_tgt (
    uniprot_id TEXT, gene TEXT, name TEXT, family TEXT, species TEXT
) ON COMMIT PRESERVE ROWS;
CREATE TEMP TABLE IF NOT EXISTS _stg_meas (
    substance_id TEXT, target_id TEXT, assay_id INTEGER, metric_type TEXT, relation TEXT,
    value_nm DOUBLE PRECISION, pki_value DOUBLE PRECISION, action_type TEXT,
    signaling_pathway TEXT, emax DOUBLE PRECISION, hill_slope DOUBLE PRECISION,
    n_value INTEGER, species TEXT, tissue TEXT, source TEXT, source_priority INTEGER,
    source_record_id TEXT, source_version TEXT, pmid TEXT, doi TEXT, confidence TEXT,
    upstream_source TEXT, evidence_tier TEXT, study_key TEXT, source_url TEXT
) ON COMMIT PRESERVE ROWS;
"""

_SUB_UPSERT = """
INSERT INTO substances (id, name, cid, smiles, inchikey, source)
SELECT DISTINCT ON (id) id, name, cid, smiles, inchikey, source
FROM _stg_sub ORDER BY id
ON CONFLICT (id) DO UPDATE SET
    name     = COALESCE(NULLIF(substances.name, ''), EXCLUDED.name),
    smiles   = COALESCE(substances.smiles, EXCLUDED.smiles),
    cid      = COALESCE(substances.cid, EXCLUDED.cid),
    inchikey = COALESCE(substances.inchikey, EXCLUDED.inchikey)
WHERE substances.name = ''
   OR substances.smiles IS NULL
   OR substances.cid IS NULL
   OR substances.inchikey IS NULL
"""

_TGT_UPSERT = """
INSERT INTO targets (uniprot_id, gene, name, family, species)
SELECT DISTINCT ON (uniprot_id) uniprot_id, gene, name, family, species
FROM _stg_tgt ORDER BY uniprot_id
ON CONFLICT (uniprot_id) DO UPDATE SET
    gene   = COALESCE(NULLIF(targets.gene, ''), EXCLUDED.gene),
    name   = COALESCE(NULLIF(targets.name, ''), EXCLUDED.name),
    family = COALESCE(targets.family, EXCLUDED.family)
WHERE targets.name = ''
   OR targets.gene = targets.uniprot_id
   OR targets.family IS NULL
"""

_MEAS_UPSERT = f"""
INSERT INTO measurements ({", ".join(_MEASUREMENT_COLUMNS)})
SELECT DISTINCT ON (source, source_record_id)
       {", ".join(_MEASUREMENT_COLUMNS)}
FROM _stg_meas
WHERE source_record_id IS NOT NULL
ORDER BY source, source_record_id
ON CONFLICT (source, source_record_id) WHERE source_record_id IS NOT NULL DO UPDATE SET
    value_nm         = EXCLUDED.value_nm,
    pki_value        = EXCLUDED.pki_value,
    relation         = EXCLUDED.relation,
    confidence       = EXCLUDED.confidence,
    upstream_source  = COALESCE(EXCLUDED.upstream_source, measurements.upstream_source),
    evidence_tier    = EXCLUDED.evidence_tier,
    study_key        = EXCLUDED.study_key,
    source_url       = COALESCE(EXCLUDED.source_url, measurements.source_url),
    updated_at       = now()
"""

# Replace mode deletes this source first, so no conflict probe is needed per row.
_MEAS_PLAIN = f"""
INSERT INTO measurements ({", ".join(_MEASUREMENT_COLUMNS)})
SELECT DISTINCT ON (source, source_record_id)
       {", ".join(_MEASUREMENT_COLUMNS)}
FROM _stg_meas
WHERE source_record_id IS NOT NULL
ORDER BY source, source_record_id
"""


class IngestRun:
    """Counts one source load and records it in ingest_runs."""

    def __init__(self, conn, source: str, version: str | None, notes: str | None = None):
        self.conn = conn
        self.source = source
        self.version = version
        self.notes = notes
        self.adapter = None
        self.run_id = None
        self.read = 0
        self.written = 0
        self.skipped = 0
        self.rejected = 0
        self.rejection_reasons: dict[str, int] = {}

    def start(self):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO ingest_runs (source, source_version, notes) VALUES (%s, %s, %s) RETURNING id",
            (self.source, self.version, self.notes),
        )
        self.run_id = cur.fetchone()[0]
        self.conn.commit()
        cur.close()
        return self.run_id

    def reject(self, reasons: list[str]):
        self.rejected += 1
        for reason in reasons:
            key = reason.split(" ")[0]
            self.rejection_reasons[key] = self.rejection_reasons.get(key, 0) + 1

    def finish(self):
        cur = self.conn.cursor()
        cur.execute(
            """UPDATE ingest_runs SET finished_at = now(), records_read = %s,
                   records_written = %s, records_skipped = %s, records_rejected = %s
               WHERE id = %s""",
            (self.read, self.written, self.skipped, self.rejected, self.run_id),
        )
        self.conn.commit()
        cur.close()

    def summary(self) -> dict:
        return {
            "source": self.source,
            "version": self.version,
            "read": self.read,
            "written": self.written,
            "skipped": self.skipped,
            "rejected": self.rejected,
            "rejection_reasons": dict(self.rejection_reasons),
            "adapter_skips": dict(getattr(self.adapter, "stats", {})),
        }


def _identity(rec: dict, resolver: SubstanceResolver | None):
    sid = substance_id_for(rec)
    if resolver is None:
        return sid, None
    canonical = resolver.canonical(
        raw_id=sid,
        name=rec.get("name"),
        cid=rec.get("cid"),
        inchikey=rec.get("inchikey"),
    )
    return (canonical.id if canonical else sid), canonical


def _substance_rows(records, resolver=None):
    rows = []
    for rec in records:
        sid, canonical = _identity(rec, resolver)
        if canonical is not None:
            name = (canonical.name or rec.get("name") or canonical.inchikey or sid or "")[:200]
            cid = canonical.cid if canonical.cid is not None else rec.get("cid")
            inchikey = canonical.inchikey or rec.get("inchikey")
        else:
            name = (rec.get("name") or rec.get("inchikey") or sid or "")[:200]
            cid = rec.get("cid")
            inchikey = rec.get("inchikey")
        rows.append((sid, name, cid, rec.get("smiles"), inchikey, rec.get("source", "ingest")))
    return rows


def _target_rows(records):
    rows = []
    for rec in records:
        uniprot = rec["uniprot"]
        rows.append(
            (
                uniprot,
                (rec.get("gene") or uniprot)[:64],
                (rec.get("target_name") or uniprot)[:200],
                rec.get("family"),
                (rec.get("species") or "human")[:64],
            )
        )
    return rows


def _measurement_rows(records, source: str, version: str | None, assay_ids: dict | None = None, resolver=None):
    priority = SOURCE_PRIORITY.get(source, 5)
    tier = evidence_tier_for(source)
    rows = []
    for rec in records:
        key = (_paper_key(rec), rec.get("method_type"))
        assay_id = (assay_ids or {}).get(key)
        record_id = rec["source_record_id"]
        study_key = study_key_for(source, record_id, rec.get("doi"), rec.get("pmid"))
        source_url = source_url_for(
            source,
            record_id,
            rec.get("doi"),
            rec.get("pmid"),
            rec.get("source_url"),
        )
        rows.append(
            (
                _identity(rec, resolver)[0],
                rec["uniprot"],
                assay_id,
                rec["metric_type"],
                rec.get("relation"),
                rec["value_nm"],
                rec.get("pki_value"),
                rec.get("action_type"),
                rec.get("signaling_pathway"),
                rec.get("emax"),
                rec.get("hill_slope"),
                rec.get("n_value"),
                (rec.get("species") or "human")[:64],
                rec.get("tissue"),
                source,
                priority,
                record_id,
                version,
                rec.get("pmid") or "",
                rec.get("doi"),
                rec.get("confidence", "medium"),
                rec.get("upstream_source"),
                tier,
                study_key,
                source_url,
            )
        )
    return rows


def load(
    adapter,
    path: str,
    conn=None,
    limit: int | None = None,
    batch_size: int = 20000,
    dry_run: bool = False,
    replace: bool = False,
    resolver: SubstanceResolver | None = None,
) -> dict:
    """Load one source file; returns the run summary. dry_run parses and writes nothing.

    replace=True clears the source first and inserts without a conflict probe.
    """
    own_conn = conn is None and not dry_run
    if not dry_run:
        conn = conn or get_conn()
    run = IngestRun(conn, adapter.name, adapter.version, notes=f"path={path}")
    run.adapter = adapter

    try:
        if not dry_run:
            run.start()
            setup = conn.cursor()
            setup.execute(_STAGE_DDL)
            if replace:
                setup.execute("DELETE FROM measurements WHERE source = %s", (adapter.name,))
            conn.commit()
            setup.close()

        pending: list[dict] = []
        for rec in adapter.records(path):
            run.read += 1
            problems = validate(rec)
            if problems:
                run.reject(problems)
            else:
                pending.append(rec)
            if limit is not None and run.read >= limit:
                break
            if len(pending) >= batch_size:
                run.written += _flush(conn, pending, adapter, run, dry_run, replace, resolver)
                pending.clear()

        if pending:
            run.written += _flush(conn, pending, adapter, run, dry_run, replace, resolver)

        if not dry_run:
            run.finish()
        return run.summary()
    finally:
        if own_conn and conn is not None:
            conn.close()


def _paper_key(rec: dict) -> str | None:
    pmid = str(rec.get("pmid") or "").strip()
    if pmid:
        return f"pmid:{pmid}"
    doi = normalize_doi(rec.get("doi"))
    if doi:
        return f"doi:{doi}"
    return None


def _assays_for(conn, records: list[dict], adapter) -> dict:
    """Create the paper and one assay per (paper, method_type); returns their ids."""
    papers = {}
    for rec in records:
        key = _paper_key(rec)
        method = rec.get("method_type")
        if not key or not method:
            continue
        pmid = str(rec.get("pmid") or "").strip() or None
        doi = (rec.get("doi") or "").strip() or None
        papers[key] = (
            pmid,
            doi,
            rec.get("paper_title"),
            rec.get("journal"),
            rec.get("year"),
            rec.get("authors"),
        )
    if not papers:
        return {}

    cur = conn.cursor()
    extras.execute_values(cur, _PAPER_SQL, list(papers.values()), page_size=1000)
    pmids = sorted({row[0] for row in papers.values() if row[0]})
    dois = sorted({row[1] for row in papers.values() if row[1]})
    cur.execute(
        "SELECT id, pmid, doi FROM papers WHERE pmid = ANY(%s) OR doi = ANY(%s)",
        (pmids, dois),
    )
    by_pmid = {}
    by_doi = {}
    for paper_id, pmid, doi in cur.fetchall():
        if pmid:
            by_pmid[str(pmid)] = paper_id
        if doi:
            by_doi[normalize_doi(doi)] = paper_id

    paper_id_by_key = {}
    for key, row in papers.items():
        pmid, doi = row[0], row[1]
        paper_id = by_pmid.get(str(pmid)) if pmid else None
        if paper_id is None and doi:
            paper_id = by_doi.get(normalize_doi(doi))
        if paper_id is not None:
            paper_id_by_key[key] = paper_id
    if not paper_id_by_key:
        cur.close()
        return {}

    keys_by_paper_id = {}
    for key, paper_id in paper_id_by_key.items():
        keys_by_paper_id.setdefault(paper_id, []).append(key)

    assay_rows = {}
    for rec in records:
        key = _paper_key(rec)
        paper_id = paper_id_by_key.get(key)
        method = rec.get("method_type")
        if paper_id is None or not method:
            continue
        assay_rows[(key, method)] = (
            paper_id,
            method,
            adapter.name,
            rec.get("assay_type"),
            (rec.get("species") or "human")[:64],
            None,
        )
    if not assay_rows:
        cur.close()
        return {}

    extras.execute_values(cur, _ASSAY_SQL, list(assay_rows.values()), page_size=1000)
    cur.execute(
        "SELECT paper_id, method_type, id FROM assays WHERE paper_id = ANY(%s)",
        (sorted(keys_by_paper_id),),
    )
    ids = {}
    for paper_id, method, assay_id in cur.fetchall():
        for key in keys_by_paper_id.get(paper_id, ()):
            ids[(key, method)] = assay_id
    cur.close()
    return ids


def _copy_rows(cur, table: str, rows) -> None:
    """COPY tab-separated rows into a staging table; a null travels as the \\N token."""
    if not rows:
        return
    buffer = io.StringIO()
    csv_writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    for row in rows:
        csv_writer.writerow([r"\N" if value is None else value for value in row])
    buffer.seek(0)
    cur.copy_expert(f"COPY {table} FROM STDIN WITH (FORMAT csv, DELIMITER E'\\t', NULL '\\N')", buffer)


def _flush(
    conn,
    records: list[dict],
    adapter,
    run: IngestRun,
    dry_run: bool,
    replace: bool = False,
    resolver: SubstanceResolver | None = None,
) -> int:
    if dry_run:
        return len(records)
    assay_ids = _assays_for(conn, records, adapter)
    cur = conn.cursor()
    cur.execute("TRUNCATE _stg_sub, _stg_tgt, _stg_meas")
    _copy_rows(cur, "_stg_sub", _substance_rows(records, resolver))
    _copy_rows(cur, "_stg_tgt", _target_rows(records))
    _copy_rows(cur, "_stg_meas", _measurement_rows(records, adapter.name, adapter.version, assay_ids, resolver))
    cur.execute(_SUB_UPSERT)
    cur.execute(_TGT_UPSERT)
    cur.execute(_MEAS_PLAIN if replace else _MEAS_UPSERT)
    conn.commit()
    cur.close()
    return len(records)
