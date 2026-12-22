"""DrugCentral drug-target interaction TSV adapter."""

from __future__ import annotations

import csv

from mneme.core.scope import is_neuro

from ..base import SourceAdapter, stable_record_id, to_float
from ._common import (
    extract_doi,
    extract_pmid,
    invert_relation,
    normalise_species,
    normalize_relation,
    open_text,
    p_value_to_nm,
)

METRICS = {"Ki", "Kd", "IC50", "EC50"}


class DrugCentralAdapter(SourceAdapter):
    name = "drugcentral"
    version = "2027-2026-09-25"
    path_hint = "drug.target.interaction.tsv.gz"

    def __init__(self, scoped: bool = True, name_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.name_allow = name_allow

    def records(self, path: str):
        with open_text(path) as handle:
            reader = csv.DictReader(handle, delimiter="\t", quotechar='"')
            for row in reader:
                record = self._record(row)
                if record:
                    yield record

    def _record(self, row: dict):
        target_name = (row.get("TARGET_NAME") or "").strip()
        if self.scoped and not is_neuro(target_name):
            self.skip("out_of_scope")
            return None
        drug_name = (row.get("DRUG_NAME") or "").strip()
        if self.name_allow is not None and drug_name.lower() not in self.name_allow:
            self.skip("not_in_catalog")
            return None
        accession = (row.get("ACCESSION") or "").strip()
        gene = (row.get("GENE") or "").strip()
        if not accession or "|" in accession or "|" in gene:
            self.skip("multi_component_target")
            return None
        metric = (row.get("ACT_TYPE") or "").strip()
        if metric not in METRICS:
            self.skip("non_metric")
            return None
        p_value = to_float(row.get("ACT_VALUE"))
        if p_value is None or p_value <= 0:
            self.skip("no_value")
            return None
        relation = normalize_relation(row.get("RELATION"))
        if relation == "-":
            self.skip("bad_relation")
            return None
        value_nm = p_value_to_nm(p_value)
        if relation in {">", "<", ">=", "<="}:
            relation = invert_relation(relation)
        if value_nm < 1e-4 or value_nm > 1e7:
            self.skip("bad_value")
            return None

        source_url = (row.get("ACT_SOURCE_URL") or "").strip() or None
        doi = extract_doi(source_url) if source_url else None
        pmid = extract_pmid(source_url) if source_url else ""
        upstream = (row.get("ACT_SOURCE") or "").strip().lower().replace(" ", "_") or None
        action = (row.get("ACTION_TYPE") or "").strip().lower() or None
        return {
            "name": drug_name or None,
            "uniprot": accession,
            "gene": gene,
            "target_name": target_name,
            "species": normalise_species(row.get("ORGANISM")),
            "metric_type": metric,
            "relation": relation,
            "value_nm": value_nm,
            "pki_value": p_value,
            "method_type": "binding" if metric in {"Ki", "Kd"} else "other",
            "action_type": action,
            "pmid": pmid,
            "doi": doi,
            "upstream_source": upstream,
            "source_url": source_url,
            "assay_description": (row.get("ACT_COMMENT") or "").strip() or None,
            "source_record_id": stable_record_id(
                "drugcentral",
                row.get("STRUCT_ID"),
                row.get("DRUG_NAME"),
                target_name,
                metric,
                row.get("ACT_VALUE"),
                row.get("ACT_SOURCE"),
                row.get("ORGANISM"),
                row.get("RELATION"),
            ),
        }
