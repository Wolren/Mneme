"""BindingDB TSV adapter: maps one affinity cell into one measurement record."""

from __future__ import annotations

import csv
import re

from mneme.core.scope import is_neuro

from ..base import SourceAdapter, inchikey_skeleton, parse_relation, pki_from_nm, stable_record_id, to_float

# Header cells drift between BindingDB releases, so map by name and not by position.
_ALIASES = {
    "cid": ["pubchem cid"],
    "inchikey": ["ligand inchi key"],
    "smiles": ["ligand smiles"],
    "name": ["bindingdb ligand name", "ligand name in bindingdb", "ligand het id in pdb"],
    "uniprot": ["uniprot swissprot primary id of target chain", "uniprot trembl primary id of target chain", "uniprot"],
    "target_name": ["target name"],
    "gene": ["target gene name", "gene"],
    "species": ["target source organism according to curator or datasource", "target source organism"],
    "monomer_id": ["bindingdb monomerid", "bindingdb monomer id"],
    "reactant_id": ["bindingdb reactant set id"],
    "doi": ["article doi"],
    "pmid": ["pmid"],
}

_METRIC_COLUMNS = {
    "ki nm": "Ki",
    "ic50 nm": "IC50",
    "kd nm": "Kd",
    "ec50 nm": "EC50",
}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def build_column_map(header: list[str]) -> dict:
    """Resolve each logical field to a header index, using exact then substring match."""
    normalised = {_norm(h): i for i, h in enumerate(header)}
    mapping: dict[str, int] = {}

    for field, aliases in _ALIASES.items():
        for alias in aliases:
            if alias in normalised:
                mapping[field] = normalised[alias]
                break
        else:
            for alias in aliases:
                hit = next((idx for name, idx in normalised.items() if alias in name), None)
                if hit is not None:
                    mapping[field] = hit
                    break

    for header_text, metric in _METRIC_COLUMNS.items():
        if header_text in normalised:
            mapping[f"metric:{metric}"] = normalised[header_text]
    return mapping


class BindingDBAdapter(SourceAdapter):
    name = "bindingdb"
    version = None
    path_hint = "BindingDB_All.tsv"

    def __init__(self, scoped: bool = True, inchikey_allow: set[str] | None = None, cid_allow: set[int] | None = None):
        super().__init__()
        self.scoped = scoped
        self.inchikey_allow = inchikey_allow
        self.inchikey_skeletons = {inchikey_skeleton(k) for k in inchikey_allow} if inchikey_allow else None
        self.cid_allow = cid_allow

    def _get(self, row: list[str], mapping: dict, field: str):
        idx = mapping.get(field)
        if idx is None or idx >= len(row):
            return None
        value = row[idx].strip()
        return value or None

    def records(self, path: str):
        """Stream the TSV, from the zip when the dump still holds one."""
        import io
        import zipfile

        if path.lower().endswith(".zip"):
            archive = zipfile.ZipFile(path)
            member = archive.namelist()[0]
            handle = io.TextIOWrapper(archive.open(member), encoding="utf-8", errors="replace", newline="")
        else:
            archive = None
            handle = open(path, "r", encoding="utf-8", errors="replace", newline="")

        try:
            reader = csv.reader(handle, delimiter="\t")
            header = next(reader, None)
            if not header:
                return
            mapping = build_column_map(header)
            self.version = self.version or f"header:{len(header)}cols"

            for row in reader:
                yield from self._row_records(row, mapping)
        finally:
            handle.close()
            if archive:
                archive.close()

    def _row_records(self, row: list[str], mapping: dict):
        uniprot = self._get(row, mapping, "uniprot")
        if not uniprot:
            self.skip("no_uniprot")
            return
        cid = to_float(self._get(row, mapping, "cid"))
        cid = int(cid) if cid else None
        inchikey = self._get(row, mapping, "inchikey")
        if not (cid or inchikey):
            self.skip("no_identity")
            return

        common = {
            "cid": cid,
            "inchikey": inchikey,
            "smiles": self._get(row, mapping, "smiles"),
            "name": self._get(row, mapping, "name"),
            "uniprot": uniprot.split("(")[0].strip(),
            "target_name": self._get(row, mapping, "target_name"),
            "gene": self._get(row, mapping, "gene"),
            "species": self._get(row, mapping, "species"),
            "doi": self._get(row, mapping, "doi"),
            "pmid": self._get(row, mapping, "pmid"),
        }
        if self.scoped and not is_neuro(common["target_name"]):
            self.skip("out_of_scope")
            return
        if self.inchikey_allow is not None:
            cid_value = int(cid) if cid and str(cid).isdigit() else None
            matched = (
                inchikey in self.inchikey_allow
                or inchikey_skeleton(inchikey) in self.inchikey_skeletons
                or (cid_value is not None and self.cid_allow is not None and cid_value in self.cid_allow)
            )
            if not matched:
                self.skip("not_in_catalog")
                return
        monomer = self._get(row, mapping, "monomer_id")
        reactant = self._get(row, mapping, "reactant_id")

        for key, metric in _METRIC_COLUMNS.items():
            raw = self._get(row, mapping, f"metric:{metric}")
            if raw is None:
                continue
            relation, cleaned = parse_relation(raw)
            value = to_float(cleaned)
            if value is None or value <= 0:
                self.skip("bad_value")
                continue
            yield {
                **common,
                "metric_type": metric,
                "relation": relation,
                "value_nm": value,
                "pki_value": pki_from_nm(value),
                "source_record_id": stable_record_id(
                    "bindingdb",
                    reactant
                    if reactant
                    else (monomer, common["uniprot"], metric, common["doi"], common["pmid"], value),
                    metric,
                ),
            }
