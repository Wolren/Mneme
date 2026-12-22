"""GLASS2 adapter: one TSV of GPCR-ligand pairs, one row per depositing database."""

from __future__ import annotations

import csv

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float

METRICS = {"Ki", "Kd", "IC50", "EC50", "Emax", "AC50", "EC(50)", "pEC50", "pIC50", "pKi"}

# GLASS2 mixes readout names that mean the four affinity metrics; p-values convert to nM.
METRIC_ALIASES = {
    "AC50": ("EC50", None),
    "EC(50)": ("EC50", None),
    "pEC50": ("EC50", "p"),
    "pIC50": ("IC50", "p"),
    "pKi": ("Ki", "p"),
}

UNIT_TO_NM = {"nm": 1.0, "um": 1e3, "µm": 1e3, "μm": 1e3, "mm": 1e6, "pm": 1e-3, "m": 1e9}

RELATIONS = {"=": None, ">": ">", "<": "<", ">=": ">=", "<=": "<=", "~": "~"}

# activity class is not measurement quality, so only a blank label lowers confidence.
CONFIDENCE = {"": "low"}


class Glass2Adapter(SourceAdapter):
    name = "glass2"
    version = "2026-01-15"
    path_hint = "glass2_full.tsv"

    def __init__(self, scoped: bool = True, inchikey_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.inchikey_allow = inchikey_allow

    def records(self, path: str):
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            for row in reader:
                record = self._record(row)
                if record:
                    yield record

    def _record(self, row):
        metric = (row.get("standard_type") or "").strip()
        if metric not in METRICS:
            self.skip("non_metric")
            return None
        converter = None
        if metric in METRIC_ALIASES:
            metric, converter = METRIC_ALIASES[metric]
        emax = None
        value = to_float(row.get("standard_value"))
        if value is None or value <= 0:
            self.skip("no_value")
            return None
        unit = (row.get("standard_units") or "").strip().lower()
        if metric == "Emax":
            if unit not in ("%", "percent"):
                self.skip("bad_unit")
                return None
            value_nm = None
            emax = value if value <= 100 else None
            if emax is None:
                self.skip("bad_unit")
                return None
        elif converter == "p":
            value_nm = 10 ** (9 - value)
        else:
            factor = UNIT_TO_NM.get(unit)
            if factor is None:
                self.skip("bad_unit")
                return None
            value_nm = value * factor
            emax = None
            if value_nm >= 1e8:
                self.skip("sentinel")
                return None

        uniprot = (row.get("target_uniprot_id") or "").strip()
        inchikey = (row.get("compound_inchikey") or "").strip()
        if not uniprot or not inchikey:
            self.skip("no_identity")
            return None
        if self.inchikey_allow is not None and inchikey not in self.inchikey_allow:
            self.skip("not_in_catalog")
            return None

        depositors = [d.strip() for d in (row.get("source_database") or "").split(",") if d.strip()]
        pmid = (row.get("pmid") or "").strip().split(",")[0]
        relation = RELATIONS.get((row.get("standard_relation") or "").strip(), None)

        return {
            "inchikey": inchikey,
            "name": inchikey,
            "uniprot": uniprot,
            "target_name": uniprot,
            "gene": uniprot,
            "species": "unspecified",
            "metric_type": metric,
            "relation": relation,
            "value_nm": value_nm,
            "pki_value": pki_from_nm(value_nm) if value_nm else None,
            "emax": emax,
            "action_type": (row.get("action_type") or "").strip() or None,
            "method_type": "functional" if emax is not None else "binding",
            "pmid": pmid,
            "doi": (row.get("doi") or "").strip() or None,
            "upstream_source": "+".join(depositors) or None,
            "confidence": CONFIDENCE.get((row.get("classification") or "").strip(), "medium"),
            "source_record_id": stable_record_id(
                "glass2",
                row.get("pair_id"),
                row.get("source_database"),
                row.get("source_compound_id"),
                pmid,
                metric,
                round(value_nm, 6) if value_nm else round(emax, 3),
            ),
        }
