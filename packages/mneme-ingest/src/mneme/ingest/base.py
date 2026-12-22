"""Ingest contract: adapters yield record dicts, the writer stores them without merging."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from typing import Iterator

# Lower number wins when the canonical view picks a representative source.
SOURCE_PRIORITY = {
    "gtopdb": 1,
    "bindingdb": 2,
    "chembl": 2,
    "pdsp": 2,
    "glass2": 3,
    "bsa": 3,
    "pubchem_assay": 4,
    "dicl": 3,
    "biolip3": 4,
    "curate_dti": 5,
    "psychedelia": 6,
    "drugcentral": 8,
    "papyrus": 8,
    "multitargetdb": 8,
    "wikipedia": 99,
}

# Pooled sources are tertiary summaries and never join primary canonical clusters.
POOLED_SOURCES = frozenset({"wikipedia", "drugcentral", "papyrus", "multitargetdb"})

METRIC_TYPES = {"Ki", "Kd", "IC50", "EC50", "EC50_Emax", "Emax", "pKi", "pIC50"}


def evidence_tier_for(source: str) -> str:
    """Classify a source as primary or pooled for canonical data separation."""
    return "pooled" if source in POOLED_SOURCES else "primary"


def pki_from_nm(value_nm: float) -> float:
    """pKi from a nanomolar value: 9 - log10(nM)."""
    return 9.0 - math.log10(value_nm)


def stable_record_id(*parts) -> str:
    """Deterministic id for a source record, so a re-run updates instead of inserting."""
    joined = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:24]


def parse_relation(text: str):
    """Split a leading >, <, ~ off a measured value."""
    if text is None:
        return None, text
    t = str(text).strip()
    for rel in (">=", "<=", ">", "<", "~"):
        if t.startswith(rel):
            return rel, t[len(rel) :].strip()
    return None, t


def to_float(text):
    """Parse a numeric cell, tolerating thousands separators and trailing noise."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    t = str(text).strip().replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def validate(record: dict) -> list[str]:
    """Return the reasons a record cannot be loaded; an empty list means it can."""
    problems = []
    if not record.get("uniprot"):
        problems.append("missing uniprot")
    if not (record.get("cid") or record.get("inchikey") or (record.get("name") or "").strip()):
        problems.append("missing substance identity")
    if record.get("metric_type") not in METRIC_TYPES:
        problems.append(f"unknown metric {record.get('metric_type')!r}")
    if record.get("metric_type") == "Emax":
        emax = record.get("emax")
        # Superagonists report above 100 %; 300 is the widest credible ceiling.
        if emax is None or not 0 < emax <= 300:
            problems.append("emax must be a percentage between 0 and 300")
    else:
        value = record.get("value_nm")
        if value is None or value <= 0:
            problems.append("value_nm must be positive")
        elif value < 1e-4 or value > 1e7:
            problems.append("value outside the plausible affinity window")
    if not record.get("source_record_id"):
        problems.append("missing source_record_id")
    return problems


def inchikey_skeleton(value: str | None) -> str:
    """First InChIKey block: identical across stereoisomers, so BindingDB rows without stereo still match."""
    return (value or "").strip().upper().split("-")[0]


def substance_id_for(record: dict) -> str | None:
    """Stable substance key, preferring PubChem CID, then InChIKey, then name."""
    if record.get("cid"):
        return f"cid:{record['cid']}"
    if record.get("inchikey"):
        return f"ik:{record['inchikey']}"
    name = (record.get("name") or "").strip()
    if name:
        slug = " ".join(name.lower().replace("-", " ").replace("_", " ").split())
        return f"name:{slug}"
    return None


class SourceAdapter:
    """One adapter per source: name, priority, version, and a record iterator."""

    name = "unknown"
    version = None
    path_hint = ""

    def __init__(self):
        self.stats = Counter()

    @property
    def priority(self) -> int:
        return SOURCE_PRIORITY[self.name]

    def records(self, path: str) -> Iterator[dict]:
        raise NotImplementedError

    def skip(self, reason: str):
        """Count a raw row the adapter filtered out, so the audit can show it."""
        self.stats[reason] += 1
