"""Command line entry point for deterministic dataset mining."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mneme.core.paths import data_dir
from mneme.db import get_conn

from .acquisition import acquire_studies, summarize_directory
from .acquisition import load_studies as load_study_list
from .export import export_snapshot
from .harness import DEFAULT_HARNESS_MODEL, apply_verdicts_file
from .paper_tables import harvest_all_tables
from .paper_tasks import build_paper_tasks
from .paper_work import run_paper_jobs
from .pdf_tables import mine_pdf_tables
from .persist import persist_dataset
from .profiles import list_profiles
from .promote import PubChemNameLookup, promote_verified_datasets
from .supplement_tables import harvest_supplement_tables
from .tabular import mine_tabular
from .verifier import VerificationError
from .wikipedia_studies import harvest_wikipedia_studies, load_studies, write_studies
from .zotero_index import build_zotero_pdf_index


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mneme-mine-dataset", description="Mine and verify experimental datasets")
    subparsers = parser.add_subparsers(dest="command", required=True)
    mine = subparsers.add_parser("mine", help="Extract observations from a CSV, XLSX or PDF source file")
    mine.add_argument("--input", required=True, help="CSV, XLSX or PDF source file")
    mine.add_argument("--mapping", required=True, help="JSON column mapping and study profile")
    mine.add_argument("--output-dir", default=str(data_dir() / "datasets"))
    mine.add_argument("--title")
    mine.add_argument("--doi")
    mine.add_argument("--pmid")
    mine.add_argument("--verdicts", help="JSONL or JSON verdicts file returned by verification subagents")
    mine.add_argument("--verifier-model", default=DEFAULT_HARNESS_MODEL)
    mine.add_argument("--cache-dir", default=str(data_dir() / "verification_cache"))
    mine.add_argument("--persist", action="store_true", help="Upsert results into PostgreSQL")
    mine.add_argument("--no-parquet", action="store_true")
    subparsers.add_parser("profiles", help="List installed study profiles")
    wiki = subparsers.add_parser(
        "wikipedia-studies", help="Add studies cited by Wikipedia pharmacology tables to a study list"
    )
    wiki.add_argument("--cache-dir", default=str(data_dir() / "wikipedia_cache"))
    wiki.add_argument("--out", default=str(data_dir() / "studies.jsonl"))
    wiki.add_argument("--seed", action="append", help="Starting Wikipedia page title; repeatable")
    wiki.add_argument("--depth", type=int, default=0, help="Recursively follow cached wiki links")
    wiki.add_argument("--max-pages", type=int)
    wiki.add_argument("--replace", action="store_true", help="Rebuild the list instead of merging")
    wiki.add_argument("--summary", help="Optional path for a JSON summary")
    acquire = subparsers.add_parser("acquire", help="Download papers, full text and supplements for studies")
    acquire.add_argument("--studies", default=str(data_dir() / "studies.jsonl"))
    acquire.add_argument("--out", default=str(data_dir() / "studies"))
    acquire.add_argument("--zotero-db", help="Read-only Zotero SQLite snapshot for local PDF matching")
    acquire.add_argument("--zotero-base", default=str(Path.home() / "Zotero Library"))
    acquire.add_argument("--zotero-storage", default=str(Path.home() / "Zotero System" / "storage"))
    acquire.add_argument("--local-dir", action="append", default=None)
    acquire.add_argument("--workers", type=int, default=6)
    acquire.add_argument("--limit", type=int)
    acquire.add_argument("--offset", type=int, default=0)
    acquire.add_argument("--retry", action="store_true")
    acquire.add_argument("--summary", help="Optional path for a JSON summary")
    tables = subparsers.add_parser("tables", help="Extract paper tables from acquired XML and PDF files")
    tables.add_argument("--studies-dir", default=str(data_dir() / "studies"))
    tables.add_argument("--index", default=str(data_dir() / "paper_tables_index.jsonl"))
    tables.add_argument("--summary")
    tables.add_argument("--workers", type=int, default=6)
    supplement_tables = subparsers.add_parser(
        "supplement-tables", help="Extract tables from validated supplementary files"
    )
    supplement_tables.add_argument("--studies-dir", default=str(data_dir() / "studies"))
    supplement_tables.add_argument("--index", default=str(data_dir() / "supplement_tables_index.jsonl"))
    supplement_tables.add_argument("--summary")
    promote = subparsers.add_parser("promote-datasets", help="Promote verified mining observations into measurements")
    promote.add_argument("--scope", default=str(data_dir() / "catalog_scope.json"))
    promote.add_argument("--pubchem-cache", default=str(data_dir() / "pubchem_name_cache.json"))
    promote.add_argument("--no-pubchem", action="store_true")
    tasks = subparsers.add_parser("paper-tasks", help="Build subagent work packets from extracted paper tables")
    tasks.add_argument("--index", default=str(data_dir() / "paper_tables_index.jsonl"))
    tasks.add_argument("--out-dir", default=str(data_dir() / "paper_tasks"))
    tasks.add_argument("--batch-size", type=int, default=4)
    tasks.add_argument("--max-tables-per-study", type=int, default=20)
    tasks.add_argument("--max-studies", type=int)
    tasks.add_argument("--skip-done", action="store_true", help="Skip studies that already have mapping jobs")
    tasks.add_argument("--summary")
    run_jobs = subparsers.add_parser("run-jobs", help="Mine paper-table mapping jobs into dataset snapshots")
    run_jobs.add_argument("--work-dir", default=str(data_dir() / "paper_work"))
    run_jobs.add_argument("--datasets-dir", default=str(data_dir() / "datasets"))
    run_jobs.add_argument("--studies-dir", default=str(data_dir() / "studies"))
    run_jobs.add_argument("--verdicts-dir")
    run_jobs.add_argument("--persist", action="store_true")
    run_jobs.add_argument("--limit", type=int)
    return parser


def run_mine(args: argparse.Namespace) -> int:
    mine = mine_pdf_tables if Path(args.input).suffix.lower() == ".pdf" else mine_tabular
    result = mine(
        args.input,
        args.mapping,
        title=args.title,
        doi=args.doi,
        pmid=args.pmid,
    )
    observations = result.observations
    verifications = []
    if args.verdicts:
        try:
            observations, verifications = apply_verdicts_file(
                observations,
                args.verdicts,
                model=args.verifier_model,
                cache_dir=args.cache_dir,
            )
        except VerificationError as error:
            print(f"verdict validation failed: {error}", file=sys.stderr)
            return 2
    manifest = export_snapshot(
        result.dataset,
        observations,
        result.skipped,
        args.output_dir,
        verifications=verifications,
        parquet=not args.no_parquet,
        verifier_model=args.verifier_model,
    )
    if args.persist:
        from mneme.db import get_conn

        conn = get_conn()
        try:
            persist_dataset(conn, result.dataset, observations, verifications, manifest)
        finally:
            conn.close()
    summary = {
        "dataset_id": result.dataset.dataset_id,
        "output": str(Path(args.output_dir) / result.dataset.dataset_id),
        "counts": manifest["counts"],
        "verification": "applied" if args.verdicts else "pending",
        "tasks": str(Path(args.output_dir) / result.dataset.dataset_id / "verification_tasks.json"),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "profiles":
        for name in list_profiles():
            print(name)
        return 0
    if args.command == "wikipedia-studies":
        existing = [] if args.replace else load_studies(args.out)
        studies, summary = harvest_wikipedia_studies(
            args.cache_dir,
            seeds=args.seed,
            depth=args.depth,
            max_pages=args.max_pages,
            existing=existing,
        )
        write_studies(args.out, studies)
        if args.summary:
            Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "acquire":
        studies = load_study_list(args.studies)
        zotero_index = None
        if args.zotero_db:
            zotero_index = build_zotero_pdf_index(args.zotero_db, args.zotero_base, args.zotero_storage)
        local_dirs = [Path(path) for path in (args.local_dir or [str(data_dir() / "papers" / "main")])]

        def progress(done: int, total: int, manifest: dict) -> None:
            print(
                f"  {done}/{total} {manifest.get('study_id')} {manifest.get('status')} "
                f"pdf={manifest.get('has_pdf')} xml={manifest.get('has_xml')}",
                file=sys.stderr,
            )

        acquire_studies(
            studies,
            args.out,
            zotero_index=zotero_index,
            local_dirs=local_dirs,
            workers=args.workers,
            retry=args.retry,
            limit=args.limit,
            offset=args.offset,
            progress=progress,
        )
        summary = summarize_directory(args.out)
        if args.summary:
            Path(args.summary).parent.mkdir(parents=True, exist_ok=True)
            Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "tables":
        summary = harvest_all_tables(args.studies_dir, args.index, workers=args.workers)
        if args.summary:
            Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "supplement-tables":
        summary = harvest_supplement_tables(args.studies_dir, args.index)
        if args.summary:
            Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "promote-datasets":
        conn = get_conn()
        try:
            lookup = None if args.no_pubchem else PubChemNameLookup(args.pubchem_cache)
            summary = promote_verified_datasets(conn, args.scope, pubchem=lookup.lookup if lookup else None)
        finally:
            conn.close()
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "paper-tasks":
        summary = build_paper_tasks(
            args.index,
            args.out_dir,
            batch_size=args.batch_size,
            max_tables_per_study=args.max_tables_per_study,
            max_studies=args.max_studies,
            skip_existing_work=args.skip_done,
        )
        if args.summary:
            Path(args.summary).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "run-jobs":
        summary = run_paper_jobs(
            args.work_dir,
            args.datasets_dir,
            args.studies_dir,
            verdicts_dir=args.verdicts_dir,
            persist=args.persist,
            limit=args.limit,
        )
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    if args.command == "mine":
        return run_mine(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
