"""Psychedelia adapter: Zenodo snapshot, one zip holding compounds, targets and activities."""

from __future__ import annotations

import csv
import io
import zipfile

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float

ACCEPTED_METRICS = {"Ki", "Kd", "IC50", "EC50"}

# assay_type codes in the snapshot: B binding, F functional, A adme, P physicochemical.
ASSAY_METHODS = {"B": "binding", "F": "functional", "A": "adme", "P": "other", "T": "other", "U": "other"}

SPECIES = {
    "homo sapiens": "human",
    "rattus norvegicus": "rat",
    "mus musculus": "mouse",
    "cavia porcellus": "guinea pig",
    "oryctolagus cuniculus": "rabbit",
    "sus scrofa": "pig",
    "bos taurus": "cow",
    "canis familiaris": "dog",
    "canis lupus familiaris": "dog",
    "macaca mulatta": "rhesus macaque",
    "chlorocebus sabaeus": "green monkey",
    "danio rerio": "zebrafish",
    "xenopus laevis": "frog",
    "equus caballus": "horse",
    "ovis aries": "sheep",
    "felis catus": "cat",
    "gallus gallus": "chicken",
    "meriones unguiculatus": "gerbil",
    "cricetulus griseus": "hamster",
}

RELATIONS = {">": ">", "<": "<", ">=": ">=", "<=": "<=", "~": "~", "<<": "<"}


def normalise_species(text: str) -> str:
    """Collapse HUMANNESS codes and Latin names onto one label."""
    t = (text or "").strip().lower()
    if not t:
        return "unspecified"
    if t in SPECIES:
        return SPECIES[t]
    if t.startswith("homo"):
        return "human"
    if t.startswith("rattus"):
        return "rat"
    if t.startswith("mus "):
        return "mouse"
    return t[:64]


class PsychedeliaAdapter(SourceAdapter):
    name = "psychedelia"
    version = "2026-09-27"
    path_hint = "psychedelia-dataset-20260927.zip"

    def __init__(self, inchikey_allow: set[str] | None = None, cid_allow: set[int] | None = None):
        super().__init__()
        self.inchikey_allow = inchikey_allow
        self.cid_allow = cid_allow

    def _in_scope(self, compound: dict) -> bool:
        if self.inchikey_allow is None:
            return True
        if (compound.get("inchikey") or "").strip() in self.inchikey_allow:
            return True
        raw = (compound.get("pubchem_cid") or "").strip()
        return bool(raw.isdigit() and self.cid_allow and int(raw) in self.cid_allow)

    def _tables(self, archive: zipfile.ZipFile):
        def load(name):
            with archive.open("dataset/" + name) as handle:
                text = io.TextIOWrapper(handle, encoding="utf-8", errors="replace")
                return list(csv.DictReader(text))

        compounds = {row["archive_id"]: row for row in load("compounds.csv")}

        uniprot_by_protein = {
            row["target"].strip(): (row["uniprot"].strip(), row["gene"].strip())
            for row in load("target_annotations.csv")
            if row.get("uniprot")
        }
        targets = {}
        for row in load("target_synonyms.csv"):
            alias, short = row["alias"].strip(), row["target"].strip()
            if alias in uniprot_by_protein:
                targets[short] = uniprot_by_protein[alias]
            elif alias == short and short in uniprot_by_protein:
                targets[short] = uniprot_by_protein[short]

        bibliography = {row["pmid"]: row for row in load("bibliography.csv") if row.get("pmid")}
        return compounds, targets, bibliography

    def records(self, path: str):
        with zipfile.ZipFile(path) as archive:
            compounds, targets, bibliography = self._tables(archive)
            for name, tag, verdict_key in (
                ("activity_records.csv", "chembl", "verdict"),
                ("activity_records_nimh_pdsp.csv", "pdsp", None),
            ):
                with archive.open("dataset/" + name) as handle:
                    text = io.TextIOWrapper(handle, encoding="utf-8", errors="replace")
                    for row in csv.DictReader(text):
                        record = self._record(row, tag, verdict_key, compounds, targets, bibliography)
                        if record:
                            yield record

    def _upstream(self, tag: str, row) -> str:
        if tag == "pdsp":
            return "nimh_pdsp"
        return "chembl" if (row.get("source") or "").strip() == "ChEMBL" else "literature"

    def _record(self, row, tag, verdict_key, compounds, targets, bibliography):
        if verdict_key and row.get(verdict_key) != "accept":
            return None
        if row.get("target_is_molecular") != "True":
            return None
        if row.get("type") not in ACCEPTED_METRICS:
            return None
        value = to_float(row.get("value_nM"))
        if value is None or value <= 0:
            return None
        target = (row.get("target") or "").strip()
        if target not in targets:
            return None
        compound = compounds.get(row.get("archive_id"))
        if compound is None:
            return None
        if not self._in_scope(compound):
            self.skip("not_in_catalog")
            return None

        uniprot, gene = targets[target]
        pmid = (row.get("reference_pmid") or "").strip()
        paper = bibliography.get(pmid, {})
        return {
            "cid": int(compound["pubchem_cid"]) if compound.get("pubchem_cid") else None,
            "inchikey": compound.get("inchikey") or None,
            "smiles": compound.get("smiles") or None,
            "name": compound.get("name") or compound.get("record_name"),
            "uniprot": uniprot,
            "gene": gene,
            "target_name": target,
            "species": normalise_species(row.get("organism")),
            "metric_type": row["type"],
            "relation": RELATIONS.get((row.get("relation") or "").strip()),
            "value_nm": value,
            "pki_value": pki_from_nm(value),
            "assay_type": row.get("assay_type"),
            "method_type": ASSAY_METHODS.get(row.get("assay_type"), "other"),
            "pmid": pmid,
            "doi": (row.get("reference_doi") or "").strip() or None,
            "upstream_source": self._upstream(tag, row),
            "paper_title": paper.get("title"),
            "journal": paper.get("journal"),
            "year": int(paper["year"]) if str(paper.get("year", "")).isdigit() else None,
            "authors": paper.get("authors"),
            "source_record_id": stable_record_id("psychedelia", tag, row.get("activity_id"), target),
        }
