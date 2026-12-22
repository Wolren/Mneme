"""ChEMBL adapter: reads the SQLite dump and yields one measurement per activity."""

from __future__ import annotations

import sqlite3

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float

METRICS = {"Ki", "Kd", "IC50", "EC50", "Emax", "AC50", "EC(50)", "pEC50", "pIC50", "pKi"}

METRIC_ALIASES = {
    "AC50": ("EC50", None),
    "EC(50)": ("EC50", None),
    "pEC50": ("EC50", "p"),
    "pIC50": ("IC50", "p"),
    "pKi": ("Ki", "p"),
}

UNIT_TO_NM = {"nm": 1.0, "um": 1e3, "µm": 1e3, "μm": 1e3, "mm": 1e6, "pm": 1e-3, "m": 1e9}

RELATIONS = {"=": None, ">": ">", "<": "<", ">=": ">=", "<=": "<=", "~": "~"}

ASSAY_METHODS = {"B": "binding", "F": "functional", "A": "adme", "T": "other", "P": "other", "U": "other"}


class ChemblAdapter(SourceAdapter):
    name = "chembl"
    version = "37"
    path_hint = "chembl_37.db"

    def __init__(self, scoped: bool = True, inchikey_allow: set[str] | None = None):
        super().__init__()
        self.scoped = scoped
        self.inchikey_allow = inchikey_allow

    def _targets(self, conn) -> dict:
        """tid -> (uniprot accession, pref_name, organism), first protein component."""
        query = """
            SELECT tc.tid, cs.accession, td.pref_name, td.organism
            FROM target_components tc
            JOIN component_sequences cs ON cs.component_id = tc.component_id
            JOIN target_dictionary td ON td.tid = tc.tid
            WHERE cs.accession IS NOT NULL
            ORDER BY tc.tid, tc.component_id
        """
        from mneme.core.scope import is_neuro

        targets = {}
        for tid, accession, name, organism in conn.execute(query):
            if self.scoped and not is_neuro(name):
                continue
            targets.setdefault(tid, (accession, name, organism))
        return targets

    def records(self, path: str):
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            assays_columns = {row[1] for row in conn.execute("PRAGMA table_info(assays)")}
            tid_column = "tid" if "tid" in assays_columns else "target_id"
            targets = self._targets(conn)

            conn.execute("CREATE TEMP TABLE IF NOT EXISTS _scope (tid INTEGER PRIMARY KEY)")
            conn.execute("DELETE FROM _scope")
            conn.executemany("INSERT OR IGNORE INTO _scope VALUES (?)", [(t,) for t in targets])
            conn.commit()

            query = f"""
                SELECT a.activity_id, a.standard_type, a.standard_relation,
                       a.standard_value, a.standard_units, a.pchembl_value,
                       s.assay_type, s.assay_organism, s.{tid_column},
                       cs.standard_inchi_key, cs.canonical_smiles, md.pref_name,
                       d.pubmed_id, d.doi, d.title, d.journal, d.year, d.authors
                FROM activities a
                JOIN assays s ON s.assay_id = a.assay_id
                JOIN _scope sc ON sc.tid = s.{tid_column}
                LEFT JOIN molecule_dictionary md ON md.molregno = a.molregno
                LEFT JOIN compound_structures cs ON cs.molregno = a.molregno
                LEFT JOIN docs d ON d.doc_id = a.doc_id
                WHERE a.standard_type IN ('Ki','Kd','IC50','EC50','Emax','AC50','EC(50)','pEC50','pIC50','pKi')
                  AND a.standard_value IS NOT NULL
            """
            cursor = conn.execute(query)
            while True:
                rows = cursor.fetchmany(5000)
                if not rows:
                    break
                for row in rows:
                    record = self._record(row, targets)
                    if record:
                        yield record
        finally:
            conn.close()

    def _record(self, row, targets):
        (
            activity_id,
            standard_type,
            relation,
            value,
            units,
            pchembl,
            assay_type,
            assay_organism,
            tid,
            inchikey,
            smiles,
            pref_name,
            pmid,
            doi,
            title,
            journal,
            year,
            authors,
        ) = row

        metric = (standard_type or "").strip()
        if metric not in METRICS:
            self.skip("non_metric")
            return None
        converter = None
        if metric in METRIC_ALIASES:
            metric, converter = METRIC_ALIASES[metric]
        emax = None
        number = to_float(value)
        if number is None or number <= 0:
            self.skip("no_value")
            return None
        unit = (units or "").strip().lower()
        if metric == "Emax":
            if unit not in ("%", "percent") or number > 100:
                self.skip("bad_unit")
                return None
            value_nm = None
            emax = number
        elif converter == "p":
            value_nm = 10 ** (9 - number)
            emax = None
        else:
            factor = UNIT_TO_NM.get(unit)
            if factor is None:
                self.skip("bad_unit")
                return None
            value_nm = number * factor
            emax = None
        if not inchikey:
            self.skip("no_identity")
            return None
        if self.inchikey_allow is not None and inchikey not in self.inchikey_allow:
            self.skip("not_in_catalog")
            return None
        target = targets.get(tid)
        if not target:
            self.skip("no_target")
            return None

        accession, target_name, target_organism = target
        return {
            "inchikey": inchikey,
            "smiles": smiles,
            "name": pref_name,
            "uniprot": accession,
            "target_name": target_name or accession,
            "gene": accession,
            "species": (assay_organism or target_organism or "unspecified")[:64],
            "metric_type": metric,
            "relation": RELATIONS.get((relation or "").strip()),
            "value_nm": value_nm,
            "pki_value": None if emax is not None else (float(pchembl) if pchembl else pki_from_nm(value_nm)),
            "emax": emax,
            "method_type": "functional" if emax is not None else ASSAY_METHODS.get((assay_type or "").strip(), "other"),
            "assay_type": (assay_type or "").strip() or None,
            "pmid": str(pmid) if pmid else "",
            "doi": doi or None,
            "paper_title": title,
            "journal": journal,
            "year": int(year) if year else None,
            "authors": authors,
            "upstream_source": "chembl",
            "source_record_id": stable_record_id("chembl", activity_id),
        }
