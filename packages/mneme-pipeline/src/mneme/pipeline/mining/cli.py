"""Command line entry point for deterministic dataset mining."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mneme.core.paths import data_dir

from .export import export_snapshot
from .pdf_tables import mine_pdf_tables
from .persist import persist_dataset
from .profiles import list_profiles
from .tabular import mine_tabular
from .verifier import LLMVerifier, VerificationError, verify_observations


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
    mine.add_argument("--verify-llm", action=argparse.BooleanOptionalAction, default=True)
    mine.add_argument("--endpoint")
    mine.add_argument("--model")
    mine.add_argument("--cache-dir", default=str(data_dir() / "verification_cache"))
    mine.add_argument("--persist", action="store_true", help="Upsert results into PostgreSQL")
    mine.add_argument("--no-parquet", action="store_true")
    subparsers.add_parser("profiles", help="List installed study profiles")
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
    if args.verify_llm:
        verifier = LLMVerifier(
            endpoint=args.endpoint,
            model=args.model,
            cache_dir=args.cache_dir,
        )
        try:
            observations, verifications = verify_observations(observations, verifier)
        except VerificationError as error:
            print(f"LLM verification failed: {error}", file=sys.stderr)
            return 2
    manifest = export_snapshot(
        result.dataset,
        observations,
        result.skipped,
        args.output_dir,
        verifications=verifications,
        parquet=not args.no_parquet,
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
        "verified_llm": bool(args.verify_llm),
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
    if args.command == "mine":
        return run_mine(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
