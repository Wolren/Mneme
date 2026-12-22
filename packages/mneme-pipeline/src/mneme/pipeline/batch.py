"""
MNEME - Batch pipeline runner.
Processes multiple papers with checkpoint/resume and structured logging.

Usage:
    python pipeline/batch.py --dois doi1,doi2,doi3 [--llm-endpoint URL]
    python pipeline/batch.py --pmids 12345,67890
    python pipeline/batch.py --file papers.csv  # CSV with columns: doi,pmid,notes
    python pipeline/batch.py --resume  # resume from last checkpoint
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from mneme.core.paths import data_dir

from .orchestrator import run_pipeline


def _checkpoint_file() -> Path:
    return data_dir() / "batch_checkpoint.json"


def load_checkpoint():
    """Load batch checkpoint. Returns dict or None."""
    path = _checkpoint_file()
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def save_checkpoint(data):
    """Save batch checkpoint."""
    path = _checkpoint_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def clear_checkpoint():
    """Remove checkpoint file."""
    path = _checkpoint_file()
    if path.exists():
        path.unlink()


def run_batch(items, llm_endpoint=None, llm_model=None):
    """Run pipeline for a batch of papers.

    items: list of dicts, each with 'doi' or 'pmid' or 'file'
    """
    checkpoint = load_checkpoint()
    results = []

    if checkpoint:
        print(f"Resuming from checkpoint: {len(checkpoint.get('done', []))} papers done")
        done_ids = {p.get("doi") or p.get("pmid") for p in checkpoint.get("done", [])}
        # Filter out already-done items
        remaining = [item for item in items if (item.get("doi") or item.get("pmid")) not in done_ids]
        results = checkpoint.get("results", [])
        if not remaining:
            print("Batch already complete.")
            return checkpoint.get("results", [])
        items = remaining
        print(f"Remaining: {len(items)} papers")

    total = len(items)
    completed = 0
    failed = 0

    for i, item in enumerate(items):
        doi = item.get("doi")
        pmid = item.get("pmid")
        file_path = item.get("file")
        label = doi or pmid or file_path or f"item_{i}"

        print(f"\n{'=' * 60}")
        print(f"[{i + 1}/{total}] Processing: {label}")
        print(f"  Started: {datetime.now().isoformat()}")

        t0 = time.time()
        try:
            run_pipeline(
                doi=doi,
                pmid=pmid,
                file_path=file_path,
                dry_run=False,
                llm_endpoint=llm_endpoint,
                llm_model=llm_model,
            )
            elapsed = time.time() - t0
            status = "success"
            print(f"  Completed in {elapsed:.1f}s")
            completed += 1
        except Exception as e:
            elapsed = time.time() - t0
            status = f"failed: {str(e)[:200]}"
            print(f"  FAILED after {elapsed:.1f}s: {e}")
            failed += 1

        result = {
            **item,
            "status": status,
            "elapsed": round(elapsed, 1),
            "timestamp": datetime.now().isoformat(),
        }
        results.append(result)

        # Save checkpoint after each paper
        save_checkpoint(
            {
                "done": results,
                "results": results,
                "total": total,
                "completed": completed,
                "failed": failed,
            }
        )

    # Generate summary
    print(f"\n{'=' * 60}")
    print(f"BATCH COMPLETE: {completed} success, {failed} failed / {total} total")
    if results:
        print("\nResults summary:")
        for r in results:
            status_mark = "OK" if r["status"] == "success" else "FAIL"
            label = r.get("doi") or r.get("pmid") or r.get("file") or "?"
            print(f"  [{status_mark}] {label} ({r.get('elapsed', 0)}s)")

    clear_checkpoint()
    return results


def load_csv(path):
    """Load a CSV file with doi,pmid,notes columns."""
    import csv

    items = []
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            items.append(
                {
                    "doi": row.get("doi", "").strip() or None,
                    "pmid": row.get("pmid", "").strip() or None,
                    "file": row.get("file", "").strip() or None,
                }
            )
    # Filter out empty rows
    return [item for item in items if item["doi"] or item["pmid"] or item["file"]]


def main():
    parser = argparse.ArgumentParser(description="MNEME Batch Pipeline")
    parser.add_argument("--dois", help="Comma-separated list of DOIs")
    parser.add_argument("--pmids", help="Comma-separated list of PMIDs")
    parser.add_argument("--file", help="CSV file with doi/pmid/file columns")
    parser.add_argument("--resume", action="store_true", help="Resume from last checkpoint")
    parser.add_argument("--llm-endpoint", help="LLM API endpoint URL")
    parser.add_argument("--llm-model", help="LLM model name")
    args = parser.parse_args()

    items = []

    if args.dois:
        for doi in args.dois.split(","):
            items.append({"doi": doi.strip()})
    if args.pmids:
        for pmid in args.pmids.split(","):
            items.append({"pmid": pmid.strip()})
    if args.file:
        items.extend(load_csv(args.file))
    if args.resume:
        checkpoint = load_checkpoint()
        if checkpoint:
            items = checkpoint.get("done", [])
            print(f"Resuming with {len(items)} items from checkpoint")
        else:
            print("No checkpoint found.")
            return

    if not items:
        parser.print_help()
        return

    run_batch(items, args.llm_endpoint, args.llm_model)


if __name__ == "__main__":
    main()
