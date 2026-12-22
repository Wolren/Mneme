"""Targeted PubChem BioAssay miner for confirmatory dose-response assays."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time

import requests

from mneme.core.http import user_agent
from mneme.core.paths import data_dir
from mneme.core.provenance import normalize_pmid

from .adapters._common import normalise_species
from .base import SourceAdapter, pki_from_nm, stable_record_id, to_float

BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
METRICS = {"Ki", "Kd", "IC50", "EC50"}


def _method_type(assay_name: str) -> str:
    name = assay_name.lower()
    if any(token in name for token in ("binding", "radioligand", "displacement")):
        return "binding"
    if any(token in name for token in ("agonist", "antagonist", "functional", "signaling", "recruitment")):
        return "functional"
    return "other"


def records_from_concise(
    aid: int,
    text: str,
    uniprot: str,
    gene: str,
    species: str,
    target_name: str | None = None,
):
    """Convert PUG REST concise CSV rows into MNEME measurement records."""
    reader = csv.DictReader(io.StringIO(text))
    chosen = {}
    for row in reader:
        if (row.get("Activity Outcome") or "").strip().lower() != "active":
            continue
        metric = (row.get("Activity Name") or "").strip()
        if metric not in METRICS:
            continue
        value_um = to_float(row.get("Activity Value [uM]"))
        if value_um is None or value_um <= 0:
            continue
        sid = (row.get("SID") or "").strip()
        if not sid:
            continue
        key = (sid, metric)
        if key not in chosen or (row.get("Target Accession") or "").strip():
            chosen[key] = row

    for (sid, metric), row in chosen.items():
        value_nm = to_float(row.get("Activity Value [uM]")) * 1000.0
        if value_nm < 1e-4 or value_nm > 1e7:
            continue
        assay_name = (row.get("Assay Name") or "").strip()
        assay_type = (row.get("Assay Type") or "").strip().lower() or None
        pmid = normalize_pmid(row.get("PubMed ID"))
        yield {
            "cid": int(float(row["CID"])) if (row.get("CID") or "").strip() else None,
            "name": None,
            "uniprot": uniprot,
            "gene": gene,
            "target_name": target_name or gene,
            "species": normalise_species(species),
            "metric_type": metric,
            "relation": None,
            "value_nm": value_nm,
            "pki_value": pki_from_nm(value_nm),
            "method_type": _method_type(assay_name),
            "assay_type": assay_type,
            "pmid": pmid,
            "doi": None,
            "upstream_source": "pubchem_assay",
            "source_url": f"https://pubchem.ncbi.nlm.nih.gov/bioassay/{aid}",
            "assay_name": assay_name or None,
            "sid": sid,
            "aid": aid,
            "source_record_id": stable_record_id("pubchem_assay", aid, sid, metric),
        }


class PubChemAssayClient:
    def __init__(self, delay: float = 0.35, timeout: int = 60):
        self.delay = delay
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent()})

    def _get(self, path: str) -> requests.Response:
        for attempt in range(4):
            response = self.session.get(BASE + path, timeout=self.timeout)
            if response.status_code not in {429, 503}:
                response.raise_for_status()
                time.sleep(self.delay)
                return response
            time.sleep(max(self.delay, 1.0) * (attempt + 1))
        response.raise_for_status()
        return response

    def assay_ids_for_accession(self, accession: str) -> list[int]:
        response = self._get(f"/assay/target/accession/{accession}/aids/JSON")
        return [int(value) for value in response.json().get("IdentifierList", {}).get("AID", [])]

    def activity_ids(self, metric: str) -> set[int]:
        response = self._get(f"/assay/activity/{metric}/aids/JSON")
        return {int(value) for value in response.json().get("IdentifierList", {}).get("AID", [])}

    def concise_csv(self, aid: int) -> str:
        return self._get(f"/assay/aid/{aid}/concise/CSV").text

    def records_for_assay(self, aid: int, uniprot: str, gene: str, species: str, target_name: str | None = None):
        yield from records_from_concise(
            aid, self.concise_csv(aid), uniprot, gene, species, target_name=target_name
        )

    def mine_accession(
        self,
        accession: str,
        gene: str,
        species: str = "human",
        target_name: str | None = None,
        max_aids: int = 5,
        aids: list[int] | None = None,
    ):
        if aids:
            candidates = sorted(set(aids))
        else:
            target_ids = set(self.assay_ids_for_accession(accession))
            candidates = sorted(
                {aid for metric in METRICS for aid in target_ids & self.activity_ids(metric)}
            )
        for aid in candidates[:max_aids]:
            yield from self.records_for_assay(aid, accession, gene, species, target_name=target_name)


class PubChemAssayAdapter(SourceAdapter):
    name = "pubchem_assay"
    version = "live"
    path_hint = "pubchem_assay.jsonl"

    def __init__(self, cid_allow: set[int] | None = None):
        super().__init__()
        self.cid_allow = cid_allow

    def records(self, path: str):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    record = json.loads(line)
                    if self.cid_allow is not None and record.get("cid") not in self.cid_allow:
                        self.skip("not_in_catalog")
                        continue
                    yield record


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Mine PubChem confirmatory dose-response assays into JSONL")
    parser.add_argument("--accession", required=True, help="UniProt accession of the target")
    parser.add_argument("--gene", required=True, help="Target gene symbol")
    parser.add_argument("--species", default="human")
    parser.add_argument("--target-name")
    parser.add_argument("--max-aids", type=int, default=5)
    parser.add_argument("--aid", type=int, action="append", dest="aids", help="explicit assay id, repeatable")
    parser.add_argument("--out", required=True)
    parser.add_argument("--delay", type=float, default=0.35)
    parser.add_argument("--scope", help="catalog_scope.json; defaults to data/catalog_scope.json")
    args = parser.parse_args(argv)

    scope_path = args.scope
    if not scope_path:
        candidate = data_dir() / "catalog_scope.json"
        if candidate.exists():
            scope_path = str(candidate)
    if not scope_path or not os.path.exists(scope_path):
        print("catalog scope not found; run mneme-catalog-scope first", file=sys.stderr)
        return 2
    with open(scope_path, encoding="utf-8") as scope_handle:
        cid_allow = set(json.load(scope_handle).get("cids", []))

    client = PubChemAssayClient(delay=args.delay)
    count = 0
    with open(args.out, "w", encoding="utf-8") as handle:
        for record in client.mine_accession(
            args.accession,
            args.gene,
            species=args.species,
            target_name=args.target_name,
            max_aids=args.max_aids,
            aids=args.aids,
        ):
            if record.get("cid") not in cid_allow:
                continue
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    print(f"wrote {count} records to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
