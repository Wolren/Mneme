"""GtoPdb (IUPHAR/BPS Guide to Pharmacology) interactions.

The curated interaction table ships a nanomolar median for most rows, so the
value is taken directly instead of being reconstructed from the p-value.
"""

import csv

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float

PARAM_TO_METRIC = {
    "pKi": "Ki",
    "pKd": "Kd",
    "pIC50": "IC50",
    "pEC50": "EC50",
}


class GtopdbAdapter(SourceAdapter):
    name = "gtopdb"
    version = "2026.3.1"
    path_hint = "interactions.csv"

    def __init__(self, ligands_path: str | None = None, inchikey_allow: set[str] | None = None):
        super().__init__()
        self.ligands_path = ligands_path
        self.inchikey_allow = inchikey_allow
        self._ligands: dict[str, tuple[str, str, str | None]] | None = None

    def _ligand_map(self) -> dict[str, tuple[str, str, str | None]]:
        if self._ligands is not None:
            return self._ligands
        ligands: dict[str, tuple[str, str, str | None]] = {}
        if not self.ligands_path:
            self._ligands = ligands
            return ligands
        with open(self.ligands_path, encoding="utf-8", errors="replace", newline="") as handle:
            rows = [row for row in csv.reader(handle) if row and not row[0].startswith("#")]
        if not rows:
            self._ligands = ligands
            return ligands
        index = {name: i for i, name in enumerate(rows[0])}
        for row in rows[1:]:
            ligand_id = row[index["Ligand ID"]].strip()
            inchikey = row[index["InChIKey"]].strip().upper()
            if not ligand_id or not inchikey:
                continue
            ligands[ligand_id] = (inchikey, row[index["Name"]].strip(), row[index["PubChem CID"]].strip() or None)
        self._ligands = ligands
        return ligands

    def records(self, path: str):
        ligands = self._ligand_map()
        with open(path, encoding="utf-8", errors="replace", newline="") as handle:
            rows = [row for row in csv.reader(handle) if row and not row[0].startswith("#")]
        index = {name: i for i, name in enumerate(rows[0])}
        for row in rows[1:]:
            record = self._record(row, index, ligands)
            if record:
                yield record

    def _record(self, row, index: dict, ligands: dict):
        def get(field: str) -> str:
            position = index.get(field)
            return row[position].strip() if position is not None and position < len(row) else ""

        ligand_id = get("Ligand ID")
        ligand = ligands.get(ligand_id)
        if ligand is None:
            self.skip("no_ligand")
            return None
        inchikey, name, cid = ligand
        if self.inchikey_allow is not None and inchikey not in self.inchikey_allow:
            self.skip("not_in_catalog")
            return None

        uniprot = get("Target UniProt ID")
        if not uniprot:
            self.skip("no_target")
            return None
        metric = PARAM_TO_METRIC.get(get("Affinity Units"))
        if metric is None:
            self.skip("non_metric")
            return None
        value_nm = to_float(get("Original Affinity Median nm"))
        if value_nm is None:
            p_value = to_float(get("Affinity Median"))
            if p_value is None:
                self.skip("no_value")
                return None
            value_nm = 10 ** (9 - p_value)
        if value_nm <= 0 or value_nm >= 1e8:
            self.skip("sentinel")
            return None

        species = get("Target Species") or "unspecified"
        pmid = get("PubMed ID").split(",")[0].strip()
        return {
            "inchikey": inchikey,
            "cid": int(cid) if cid and cid.isdigit() else None,
            "name": name,
            "uniprot": uniprot,
            "target_name": get("Target") or uniprot,
            "gene": get("Target Gene Symbol") or uniprot,
            "species": species[:64],
            "metric_type": metric,
            "relation": None,
            "value_nm": value_nm,
            "pki_value": pki_from_nm(value_nm),
            "emax": None,
            "action_type": get("Action") or None,
            "method_type": "curated",
            "pmid": pmid,
            "upstream_source": "iuphar",
            "confidence": "high",
            "source_record_id": stable_record_id(
                "gtopdb", ligand_id, get("Target ID"), metric, round(value_nm, 6), pmid
            ),
        }
