"""Biased Signaling Atlas workbook adapter."""

from __future__ import annotations

import warnings

from openpyxl import load_workbook

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float
from ._common import (
    extract_doi,
    extract_pmid,
    invert_relation,
    load_resource_json,
    normalise_species,
    normalize_relation,
    p_value_to_nm,
)

COMMIT = "ce6ed567be69b16d9eeb3139b4f987ccb68024c3"

UNIT_TO_NM = {"nm": 1.0, "um": 1e3, "µm": 1e3, "μm": 1e3, "mm": 1e6, "m": 1e9, "pm": 1e-3}


def _cell(row, index: int):
    return row[index] if index < len(row) else None


def _text(row, index: int) -> str:
    value = _cell(row, index)
    return "" if value is None else str(value).strip()


class BsaAdapter(SourceAdapter):
    name = "bsa"
    version = COMMIT
    path_hint = "Biased_ligand_single_pathway_data.xlsx"

    def __init__(self, scoped: bool = True, cid_allow: set[int] | None = None, name_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.cid_allow = cid_allow
        self.name_allow = {name.strip().lower() for name in (name_allow or set()) if name}
        self.has_catalog = cid_allow is not None or name_allow is not None
        data = load_resource_json("bsa_receptors.json")
        self.receptors = {key.upper(): value for key, value in data["receptors"].items()}

    def records(self, path: str):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = workbook["Data"]
                for row_index, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
                    if not any(value is not None for value in row):
                        continue
                    yield from self._records_for_row(row, row_index)
            finally:
                workbook.close()

    def _records_for_row(self, row, row_index: int):
        receptor_code = _text(row, 11).upper()
        receptor = self.receptors.get(receptor_code)
        if not receptor:
            self.skip("unmapped_target")
            return
        ligand_name = _text(row, 4)
        if not ligand_name:
            self.skip("missing_identity")
            return

        ligand_type = _text(row, 5).lower()
        ligand_value = _cell(row, 6)
        cid = None
        smiles = None
        if "pubchem cid" in ligand_type and ligand_value is not None:
            try:
                cid = int(float(str(ligand_value).strip()))
            except ValueError:
                cid = None
        elif "smiles" in ligand_type and ligand_value is not None:
            smiles = str(ligand_value).strip() or None
        if self.has_catalog:
            in_catalog = (cid is not None and self.cid_allow is not None and cid in self.cid_allow) or (
                ligand_name.strip().lower() in self.name_allow
            )
            if not in_catalog:
                self.skip("not_in_catalog")
                return

        reference = _text(row, 1)
        doi = extract_doi(reference)
        pmid = extract_pmid(reference) if not doi else ""
        method = "functional"
        action = _text(row, 24).lower() or None
        pathway = _text(row, 16) or None
        assay_type = _text(row, 21) or None
        species = normalise_species(receptor.get("species"))
        common = {
            "cid": cid,
            "smiles": smiles,
            "name": ligand_name,
            "uniprot": receptor["uniprot"],
            "gene": receptor.get("gene") or "",
            "target_name": receptor.get("name") or receptor_code,
            "species": species,
            "method_type": method,
            "assay_type": assay_type,
            "action_type": action,
            "signaling_pathway": pathway,
            "tissue": _text(row, 14) or None,
            "pmid": pmid,
            "doi": doi,
            "upstream_source": "bsa",
            "source_url": f"https://doi.org/{doi}" if doi else None,
            "reference_ligand": _text(row, 8) or None,
            "effector_subtype": _text(row, 15) or None,
            "measured_process": _text(row, 19) or None,
            "pathway_level": _text(row, 20) or None,
            "signal_detection": _text(row, 22) or None,
            "figure_table": _text(row, 2) or None,
            "figure_number": _text(row, 3) or None,
        }

        potency = self._potency(row, common, row_index)
        if potency:
            yield potency
        efficacy = self._efficacy(row, common, row_index)
        if efficacy:
            yield efficacy

    def _potency(self, row, common: dict, row_index: int):
        measure_type = _text(row, 25)
        value = to_float(_cell(row, 27))
        if not measure_type or value is None or value <= 0:
            return None
        relation = normalize_relation(_text(row, 26))
        if measure_type in {"pEC50", "pIC50"}:
            metric = "EC50" if measure_type == "pEC50" else "IC50"
            value_nm = p_value_to_nm(value)
            pki_value = value
            relation = invert_relation(relation)
        elif measure_type in {"EC50", "IC50"}:
            metric = measure_type
            factor = UNIT_TO_NM.get(_text(row, 28).lower())
            if factor is None:
                self.skip("bad_unit")
                return None
            value_nm = value * factor
            pki_value = pki_from_nm(value_nm)
        else:
            self.skip("non_metric")
            return None
        if value_nm < 1e-4 or value_nm > 1e7:
            self.skip("bad_value")
            return None
        return {
            **common,
            "metric_type": metric,
            "relation": relation,
            "value_nm": value_nm,
            "pki_value": pki_value,
            "emax": None,
            "source_record_id": stable_record_id("bsa", COMMIT, "Data", row_index, "potency"),
        }

    def _efficacy(self, row, common: dict, row_index: int):
        measure_type = _text(row, 30)
        value = to_float(_cell(row, 32))
        unit = _text(row, 33).lower()
        if measure_type != "Emax" or value is None or unit not in {"%", "percent"}:
            if measure_type and measure_type != "Emax":
                self.skip("non_emax_efficacy")
            return None
        if not 0 < value <= 300:
            self.skip("bad_emax")
            return None
        return {
            **common,
            "metric_type": "Emax",
            "relation": normalize_relation(_text(row, 31)),
            "value_nm": None,
            "pki_value": None,
            "emax": value,
            "source_record_id": stable_record_id("bsa", COMMIT, "Data", row_index, "emax"),
        }
