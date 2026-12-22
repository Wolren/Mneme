"""MultiTargetDB measurement-level provenance adapter."""

from __future__ import annotations

import csv
from pathlib import Path

from mneme.core.provenance import normalize_doi
from mneme.core.scope import is_neuro

from ..base import SourceAdapter, stable_record_id, to_float
from ._common import (
    extract_pmid,
    invert_relation,
    normalise_species,
    normalize_relation,
    open_text,
    p_value_to_nm,
)

METRICS = {"Ki", "Kd", "IC50", "EC50"}
UNIT_TO_NM = {"nm": 1.0, "um": 1e3, "µm": 1e3, "μm": 1e3, "mm": 1e6, "m": 1e9, "pm": 1e-3}
METHODS = {"B": "binding", "F": "functional", "A": "adme", "T": "other"}


class MultiTargetDbAdapter(SourceAdapter):
    name = "multitargetdb"
    version = "v1.0"
    path_hint = "MultiTargetDB_Measurement_Provenance.tsv"

    def __init__(self, scoped: bool = True, inchikey_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.inchikey_allow = inchikey_allow

    def _load_targets(self, base: Path) -> dict:
        path = base / "MultiTargetDB_Targets.tsv"
        targets = {}
        if not path.exists():
            return targets
        with open_text(path) as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                targets[row["uniprot_ac"].strip()] = {
                    "gene": (row.get("gene_symbol") or "").strip(),
                    "name": (row.get("protein_name") or "").strip(),
                    "organism": (row.get("organism") or "").strip(),
                }
        return targets

    def _load_molecules(self, base: Path) -> dict:
        path = base / "MultiTargetDB_Molecules.tsv"
        molecules = {}
        if not path.exists():
            return molecules
        with open_text(path) as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                molecules[row["inchikey"].strip()] = {
                    "smiles": (row.get("canonical_smiles") or "").strip() or None,
                    "name": (row.get("compound_name") or "").strip() or None,
                }
        return molecules

    def records(self, path: str):
        source_path = Path(path)
        base = source_path.parent if source_path.is_file() else source_path
        provenance = source_path if source_path.is_file() else base / "MultiTargetDB_Measurement_Provenance.tsv"
        targets = self._load_targets(base)
        molecules = self._load_molecules(base)
        with open_text(provenance) as handle:
            for row in csv.DictReader(handle, delimiter="\t"):
                record = self._record(row, targets, molecules)
                if record:
                    yield record

    def _record(self, row: dict, targets: dict, molecules: dict):
        accession = (row.get("uniprot_ac") or "").strip()
        target = targets.get(accession, {})
        target_name = target.get("name") or accession
        if self.scoped and not is_neuro(target_name):
            self.skip("out_of_scope")
            return None
        metric = (row.get("activity_type") or "").strip()
        if metric not in METRICS:
            self.skip("non_metric")
            return None
        inchikey = (row.get("inchikey") or "").strip().upper()
        if not inchikey:
            self.skip("missing_identity")
            return None
        if self.inchikey_allow is not None and inchikey not in self.inchikey_allow:
            self.skip("not_in_catalog")
            return None

        p_value = to_float(row.get("normalized_pchembl"))
        original = to_float(row.get("original_value"))
        unit = (row.get("original_unit") or "").strip().lower()
        factor = UNIT_TO_NM.get(unit)
        if original is not None and original > 0 and factor is not None:
            value_nm = original * factor
            relation = normalize_relation(row.get("relation"))
        elif p_value is not None and p_value > 0:
            value_nm = p_value_to_nm(p_value)
            relation = normalize_relation(row.get("relation"))
            relation = invert_relation(relation) if relation in {">", "<", ">=", "<="} else relation
        else:
            self.skip("no_value")
            return None
        if value_nm < 1e-4 or value_nm > 1e7:
            self.skip("bad_value")
            return None

        molecule = molecules.get(inchikey, {})
        source_db = (row.get("source_db") or "").strip().lower() or "multitargetdb"
        assay_code = (row.get("assay_type") or "").strip().upper()
        doi = normalize_doi(row.get("reference_doi")) or None
        pmid = extract_pmid(row.get("reference_pmid")) if row.get("reference_pmid") else ""
        return {
            "inchikey": inchikey,
            "smiles": molecule.get("smiles"),
            "name": molecule.get("name"),
            "uniprot": accession,
            "gene": target.get("gene") or accession,
            "target_name": target_name,
            "species": normalise_species(target.get("organism")),
            "metric_type": metric,
            "relation": relation,
            "value_nm": value_nm,
            "pki_value": p_value,
            "method_type": METHODS.get(assay_code, "other"),
            "assay_type": assay_code or None,
            "pmid": pmid,
            "doi": doi,
            "upstream_source": source_db,
            "source_url": (row.get("source_url") or "").strip() or None,
            "assay_ref": (row.get("assay_ref") or "").strip() or None,
            "source_record_id": stable_record_id(
                "multitargetdb",
                source_db,
                row.get("source_record_id"),
                accession,
                inchikey,
                metric,
            ),
        }
