"""Wikipedia adapter: reads the mined JSONL of pharmacology table rows."""

from __future__ import annotations

import json
from urllib.parse import quote

from mneme.db import get_conn

from ..base import SourceAdapter, pki_from_nm, stable_record_id, to_float


class WikipediaAdapter(SourceAdapter):
    name = "wikipedia"
    version = "live"
    path_hint = "wikipedia_records.jsonl"

    def __init__(self, cid_allow: set[int] | None = None, name_allow: set[str] | None = None):
        super().__init__()
        self.cid_allow = cid_allow
        self.name_allow = name_allow
        self._targets: dict[str, tuple[str, str]] | None = None

    def _target_map(self) -> dict[str, tuple[str, str]]:
        if self._targets is None:
            connection = get_conn()
            try:
                cursor = connection.cursor()
                cursor.execute("SELECT uniprot_id, gene, name FROM targets")
                self._targets = {uniprot: (gene or uniprot, name or uniprot) for uniprot, gene, name in cursor}
            finally:
                connection.close()
        return self._targets

    def _in_scope(self, record: dict) -> bool:
        if self.cid_allow is None:
            return True
        cid = record.get("cid")
        if cid and int(cid) in self.cid_allow:
            return True
        name = (record.get("name") or "").strip().lower()
        return bool(name and self.name_allow and name in self.name_allow)

    def records(self, path: str):
        targets = self._target_map()
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if not self._in_scope(row):
                    self.skip("not_in_catalog")
                    continue
                uniprot = row.get("uniprot")
                if not uniprot or uniprot not in targets:
                    self.skip("no_target")
                    continue
                metric = row.get("metric_type")
                value = to_float(row.get("value_nm"))
                emax = to_float(row.get("emax"))
                if metric == "Emax":
                    if emax is None:
                        self.skip("bad_value")
                        continue
                elif value is None or value <= 0:
                    self.skip("bad_value")
                    continue
                gene, target_name = targets[uniprot]
                title = row.get("title") or ""
                revid = str(row.get("revid") or "")
                source_url = (
                    f"https://en.wikipedia.org/w/index.php?title={quote(title.replace(' ', '_'))}&oldid={revid}"
                    if title and revid
                    else None
                )
                yield {
                    "cid": int(row["cid"]) if row.get("cid") else None,
                    "inchikey": None,
                    "name": row.get("name"),
                    "uniprot": uniprot,
                    "gene": gene,
                    "target_name": target_name,
                    "species": row.get("species") or "unspecified",
                    "metric_type": metric,
                    "relation": row.get("relation"),
                    "value_nm": None if metric == "Emax" else value,
                    "pki_value": None if metric == "Emax" else pki_from_nm(value),
                    "emax": emax,
                    "method_type": "curated",
                    "pmid": "",
                    "doi": None,
                    "upstream_source": "wikipedia",
                    "confidence": "medium",
                    "evidence_tier": "pooled",
                    "source_url": source_url,
                    "source_record_id": stable_record_id(
                        "wikipedia",
                        row.get("title"),
                        row.get("revid"),
                        uniprot,
                        metric,
                        value if metric != "Emax" else emax,
                        row.get("target_label"),
                    ),
                }
