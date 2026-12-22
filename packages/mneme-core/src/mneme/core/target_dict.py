"""
MNEME - Target dictionary lookup and fuzzy matching.
"""

import re
import unicodedata

from rapidfuzz import fuzz, process

# Loaded at import time
_targets = {}  # uniprot_id -> {gene, name, family, aliases}


def load_targets(cur):
    """Load all targets into memory for fast matching."""
    cur.execute("SELECT uniprot_id, gene, name, aliases, family FROM targets")
    for row in cur:
        uniprot_id, gene, name, aliases_json, family = row
        aliases = []
        if aliases_json:
            if isinstance(aliases_json, list):
                aliases = aliases_json
            elif isinstance(aliases_json, dict):
                # Dict aliases carry string values such as canonical pathway names.
                aliases = [str(v) for v in aliases_json.values() if v and isinstance(v, str)]
            else:
                import json

                aliases = json.loads(aliases_json)
        _targets[uniprot_id] = {
            "gene": gene,
            "name": name,
            "family": family,
            "aliases": aliases,
        }
    # Build search index: all names -> uniprot_id
    _build_index()


_index = {}  # normalized string -> list of uniprot_ids


def _normalize(s):
    """Normalize a target name for fuzzy matching."""
    s = s.lower().strip()
    s = unicodedata.normalize("NFKD", s)
    # Remove common noise
    s = re.sub(r"[^\w\s]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


def _build_index():
    """Index all target names and aliases."""
    for uid, info in _targets.items():
        names = [info["gene"], info["name"]] + info.get("aliases", [])
        for n in names:
            norm = _normalize(n)
            if norm not in _index:
                _index[norm] = []
            _index[norm].append(uid)


def resolve_target(text, threshold=75):
    """Resolve a target name from paper text to a uniprot_id.
    Returns (uniprot_id, score, matched_name) or (None, 0, None).
    """
    if not _index:
        return None, 0, None

    norm = _normalize(text)

    # 1. Exact match
    if norm in _index:
        uids = _index[norm]
        return uids[0], 100, text

    # 2. Fuzzy match against all indexed names
    names = list(_index.keys())
    result = process.extractOne(norm, names, scorer=fuzz.WRatio, score_cutoff=threshold)
    if result:
        matched_norm, score = result[0], result[1]
        uids = _index[matched_norm]
        return uids[0], score, matched_norm

    return None, 0, None


def match_target_by_regex(text):
    """Regex-based fast match for common target naming patterns.
    Returns uniprot_id or None.
    """
    text_lower = text.lower().strip()

    # Direct gene name match (case-insensitive)
    for uid, info in _targets.items():
        gene = info["gene"].lower()
        if text_lower == gene or text_lower.startswith(gene + " ") or text_lower.endswith(" " + gene):
            return uid

    return None


def get_all_targets():
    """Return the full loaded targets dict."""
    return {uid: dict(info) for uid, info in _targets.items()}
