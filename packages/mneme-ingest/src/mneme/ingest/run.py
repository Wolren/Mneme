"""CLI: load one source dump into MNEME.

mneme-ingest --source bindingdb --path data/dumps/bindingdb/BindingDB_All.tsv
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile

from mneme.core.paths import data_dir
from mneme.core.substances import SubstanceResolver

# The writer runs under a sandbox that forbids writes inside the project tree.
DUMPS_DIR = os.environ.get("MNEME_DUMPS") or os.path.join(tempfile.gettempdir(), "mneme-dumps")


def adapter_for(source: str, scope: dict | None = None, path: str | None = None):
    keys = set(scope["inchikeys"]) if scope else None
    cids = set(scope["cids"]) if scope else None
    names = (
        {n.strip().lower() for n in (scope.get("names", []) + scope.get("aliases", [])) if n and n.strip()}
        if scope
        else None
    )
    if source == "bindingdb":
        from mneme.ingest.adapters.bindingdb import BindingDBAdapter

        return BindingDBAdapter(inchikey_allow=keys, cid_allow=cids)
    if source == "gtopdb":
        from mneme.ingest.adapters.gtopdb import GtopdbAdapter

        ligands = os.path.join(os.path.dirname(os.path.abspath(path)), "ligands.csv") if path else None
        if ligands and not os.path.exists(ligands):
            ligands = None
        return GtopdbAdapter(ligands_path=ligands, inchikey_allow=keys)
    if source == "psychedelia":
        from mneme.ingest.adapters.psychedelia import PsychedeliaAdapter

        return PsychedeliaAdapter(inchikey_allow=keys, cid_allow=cids)
    if source == "glass2":
        from mneme.ingest.adapters.glass2 import Glass2Adapter

        return Glass2Adapter(inchikey_allow=keys)
    if source == "chembl":
        from mneme.ingest.adapters.chembl import ChemblAdapter

        return ChemblAdapter(inchikey_allow=keys)
    if source == "wikipedia":
        from mneme.ingest.adapters.wikipedia import WikipediaAdapter

        return WikipediaAdapter(cid_allow=cids, name_allow=names)
    if source == "pdsp":
        from mneme.ingest.adapters.pdsp import PdspAdapter

        return PdspAdapter(name_allow=names)
    if source == "bsa":
        from mneme.ingest.adapters.bsa import BsaAdapter

        return BsaAdapter(cid_allow=cids, name_allow=names)
    if source == "drugcentral":
        from mneme.ingest.adapters.drugcentral import DrugCentralAdapter

        return DrugCentralAdapter(name_allow=names)
    if source == "papyrus":
        from mneme.ingest.adapters.papyrus import PapyrusAdapter

        return PapyrusAdapter(inchikey_allow=keys)
    if source == "multitargetdb":
        from mneme.ingest.adapters.multitargetdb import MultiTargetDbAdapter

        return MultiTargetDbAdapter(inchikey_allow=keys)
    if source == "pubchem_assay":
        from mneme.ingest.pubchem_assay import PubChemAssayAdapter

        return PubChemAssayAdapter(cid_allow=cids)
    raise SystemExit(
        f"no adapter for source {source!r}; available: bindingdb, psychedelia, glass2, chembl, "
        "gtopdb, wikipedia, pdsp, bsa, drugcentral, papyrus, multitargetdb, pubchem_assay"
    )


def download(url: str, dest_dir: str, name: str | None = None) -> str:
    """Stream a dump to disk; returns the path. Safe to re-run, skips a complete file."""
    import requests

    os.makedirs(dest_dir, exist_ok=True)
    target = os.path.join(dest_dir, name or os.path.basename(url.split("?")[0]))
    if os.path.exists(target) and os.path.getsize(target) > 0:
        print(f"  dump already present: {target}")
        return target

    partial = target + ".part"
    written = 0
    with requests.get(url, stream=True, timeout=120) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length") or 0)
        with open(partial, "wb") as handle:
            for chunk in response.iter_content(chunk_size=1 << 20):
                handle.write(chunk)
                written += len(chunk)
                if total:
                    print(f"\r  {written / total:6.1%} of {total / 2**30:.2f} GiB", end="")
    print()
    os.replace(partial, target)
    return target


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Load a pharmacology source dump into MNEME")
    parser.add_argument("--source", required=True, help="source adapter, e.g. bindingdb")
    parser.add_argument("--path", help="existing dump file")
    parser.add_argument("--url", help="download the dump first")
    parser.add_argument("--limit", type=int, help="stop after N records")
    parser.add_argument("--scope", help="catalog_scope.json; keeps only catalog compounds")
    parser.add_argument("--replace", action="store_true", help="clear this source before loading")
    parser.add_argument("--dry-run", action="store_true", help="parse only, write nothing")
    args = parser.parse_args(argv)

    scope_path = args.scope
    if not scope_path:
        candidate = data_dir() / "catalog_scope.json"
        if candidate.exists():
            scope_path = str(candidate)
    if not scope_path or not os.path.exists(scope_path):
        print("catalog scope not found; run mneme-catalog-scope --catalog path/to/substances.sqlite", file=sys.stderr)
        return 2

    scope = None
    if scope_path:
        import json

        with open(scope_path, encoding="utf-8") as handle:
            scope = json.load(handle)
        print(
            f"  scope: {len(scope['cids'])} cids, {len(scope['inchikeys'])} inchikeys, "
            f"{len(scope.get('names', [])) + len(scope.get('aliases', []))} names"
        )

    path = args.path
    if not path and args.url:
        path = download(args.url, os.path.join(DUMPS_DIR, args.source))
    if not path:
        parser.error("give --path or --url")
    if not os.path.exists(path):
        print(f"dump not found: {path}", file=sys.stderr)
        return 2

    adapter = adapter_for(args.source, scope, path)
    resolver = SubstanceResolver.from_scope(scope) if scope.get("catalog_substances") else None

    from mneme.ingest import writer

    summary = writer.load(
        adapter,
        path,
        limit=args.limit,
        dry_run=args.dry_run,
        replace=args.replace,
        resolver=resolver,
    )
    for key in ("source", "version", "read", "written", "skipped", "rejected"):
        print(f"  {key:9s} {summary[key]}")
    if summary["rejection_reasons"]:
        print(f"  reasons   {summary['rejection_reasons']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
