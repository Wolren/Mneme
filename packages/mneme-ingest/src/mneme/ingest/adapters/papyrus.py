"""Papyrus harmonized bioactivity adapter."""

from __future__ import annotations

import csv
import re

from ..base import SourceAdapter, stable_record_id, to_float
from ._common import invert_relation, load_resource_json, normalize_relation, open_text, p_value_to_nm

METRIC_COLUMNS = {
    "type_Ki": "Ki",
    "type_Kd": "Kd",
    "type_IC50": "IC50",
    "type_EC50": "EC50",
}


def _first_token(value: str | None) -> str:
    return (value or "").split(";", 1)[0].strip()


class PapyrusAdapter(SourceAdapter):
    name = "papyrus"
    version = "2024.2"
    path_hint = "05.7++_combined_set_without_stereochemistry.tsv.xz"

    def __init__(
        self,
        scoped: bool = True,
        accession_allow: set[str] | None = None,
        inchikey_allow: set[str] | None = None,
    ):
        super().__init__()
        self.scoped = scoped
        self.inchikey_allow = inchikey_allow
        self.accession_allow = {value.strip().upper() for value in (accession_allow or set()) if value}
        if self.accession_allow:
            self.neuro_accessions = self.accession_allow
        else:
            pdsp = load_resource_json("pdsp_targets.json")
            bsa = load_resource_json("bsa_receptors.json")
            self.neuro_accessions = {entry["uniprot"].upper() for entry in pdsp["genes"].values()}
            self.neuro_accessions.update(entry["uniprot"].upper() for entry in bsa["receptors"].values())

    def records(self, path: str):
        with open_text(path) as handle:
            reader = csv.DictReader(handle, delimiter="\t", quotechar='"')
            for row in reader:
                yield from self._records_for_row(row)

    def _records_for_row(self, row: dict):
        accession = _first_token(row.get("accession")).upper()
        if not accession:
            self.skip("no_target")
            return
        if self.scoped and accession not in self.neuro_accessions:
            self.skip("out_of_scope")
            return
        inchikey = _first_token(row.get("InChIKey")).upper() or None
        if not inchikey:
            self.skip("missing_identity")
            return
        if self.inchikey_allow is not None and inchikey not in self.inchikey_allow:
            self.skip("not_in_catalog")
            return
        p_value = to_float(row.get("pchembl_value_Mean"))
        if p_value is None:
            for token in (row.get("pchembl_value") or "").split(";"):
                p_value = to_float(token)
                if p_value is not None:
                    break
        if p_value is None or p_value <= 0:
            self.skip("no_value")
            return
        value_nm = p_value_to_nm(p_value)
        if value_nm < 1e-4 or value_nm > 1e7:
            self.skip("bad_value")
            return

        activity_id = (row.get("Activity_ID") or "").strip()
        doc_id, all_docs = row.get("doc_id") or "", row.get("all_doc_ids") or ""
        pmid, doi = self._study_ids(doc_id, all_docs)
        relation = normalize_relation(_first_token(row.get("relation")))
        relation = invert_relation(relation) if relation in {">", "<", ">=", "<="} else relation
        source = _first_token(row.get("source")).lower() or "papyrus"
        target_id = _first_token(row.get("target_id")) or accession
        gene_match = re.search(r"HGNC:([A-Za-z0-9-]+)", row.get("TID") or "")
        gene = gene_match.group(1) if gene_match else accession
        common = {
            "inchikey": inchikey,
            "smiles": row.get("SMILES") or None,
            "uniprot": accession,
            "gene": gene,
            "target_name": target_id,
            "species": "unspecified",
            "relation": relation,
            "pki_value": p_value,
            "pmid": pmid,
            "doi": doi,
            "upstream_source": source,
            "source_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else None),
            "quality": (row.get("Quality") or "").strip() or None,
            "activity_id": activity_id or None,
            "assay_id": _first_token(row.get("AID")) or None,
        }
        for column, metric in METRIC_COLUMNS.items():
            if (row.get(column) or "").strip() != "1":
                continue
            yield {
                **common,
                "metric_type": metric,
                "value_nm": value_nm,
                "method_type": "binding" if metric in {"Ki", "Kd"} else "other",
                "source_record_id": stable_record_id("papyrus", activity_id, metric),
            }

    @staticmethod
    def _study_ids(doc_id: str, all_docs: str) -> tuple[str, str | None]:
        text = f"{doc_id};{all_docs}"
        pmid_match = re.search(r"PMID:(\d+)", text)
        doi_match = re.search(r"DOI:(10\.[^\s;]+)", text)
        pmid = pmid_match.group(1) if pmid_match else ""
        doi = doi_match.group(1).rstrip(".,;") if doi_match else None
        return pmid, doi
