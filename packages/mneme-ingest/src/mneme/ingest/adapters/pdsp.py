"""PDSP Ki Database adapter for the public CSV snapshot."""

from __future__ import annotations

import csv
import re

from mneme.core.scope import is_neuro

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float
from ._common import extract_pmid, load_resource_json, normalise_species, normalize_relation, open_text


def _target_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


class PdspAdapter(SourceAdapter):
    name = "pdsp"
    version = "2026-12-22"
    path_hint = "KiDatabase.csv"

    def __init__(self, scoped: bool = True, name_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.name_allow = {name.strip().lower() for name in (name_allow or set()) if name}
        data = load_resource_json("pdsp_targets.json")
        self.genes = {key.upper(): value for key, value in data["genes"].items()}
        self.aliases = {_target_key(key): value for key, value in data["aliases"].items()}

    def _target(self, name: str, unigene: str) -> dict | None:
        raw_gene = (unigene or "").strip()
        if raw_gene:
            entry = self.genes.get(raw_gene.upper())
            if entry:
                return entry
        gene = self.aliases.get(_target_key(name))
        return self.genes.get(gene.upper()) if gene else None

    def records(self, path: str):
        with open_text(path) as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                record = self._record(row)
                if record:
                    yield record

    def _record(self, row: dict):
        target_name = (row.get("Name") or "").strip()
        unigene = (row.get("Unigene") or "").strip()
        target = self._target(target_name, unigene)
        if not target:
            self.skip("unmapped_target")
            return None
        scope_text = f"{target_name} {unigene} {target.get('name', '')} {target.get('gene', '')}"
        if self.scoped and not is_neuro(scope_text):
            self.skip("out_of_scope")
            return None

        ligand_name = (row.get(" Ligand Name") or row.get("Ligand Name") or "").strip()
        if self.name_allow and ligand_name.lower() not in self.name_allow:
            self.skip("not_in_catalog")
            return None
        value = to_float(row.get("ki Val"))
        if value is None or value <= 0 or value < 1e-4 or value > 1e7:
            self.skip("bad_value")
            return None

        number = (row.get("Number") or "").strip()
        functional = (row.get("Hotligand") or "").strip().lower() == "functional"
        link = (row.get("Link") or "").strip()
        pmid = extract_pmid(link) if link else ""
        return {
            "smiles": (row.get("SMILES") or "").strip() or None,
            "name": ligand_name or None,
            "uniprot": target["uniprot"],
            "gene": target.get("gene") or "",
            "target_name": target.get("name") or target_name,
            "species": normalise_species(row.get("species")),
            "metric_type": "Ki",
            "relation": normalize_relation(row.get("ki Note")),
            "value_nm": value,
            "pki_value": pki_from_nm(value),
            "method_type": "functional" if functional else "binding",
            "assay_type": "F" if functional else "B",
            "tissue": (row.get("source") or "").strip() or None,
            "pmid": pmid,
            "doi": None,
            "upstream_source": "pdsp",
            "source_record_id": stable_record_id("pdsp", number),
            "source_url": link if link.startswith("http") else None,
            "target_raw": target_name,
            "ligand_id": (row.get("Ligand ID") or "").strip() or None,
            "hot_ligand": (row.get("Hotligand") or "").strip() or None,
            "reference": (row.get("Reference") or "").strip() or None,
        }
