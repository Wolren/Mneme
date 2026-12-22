"""
MNEME - Compound name/number resolution to PubChem CID.
Uses both cached ChEMBL/PubChem lookups and the existing Nepenthe Journal seed data.
"""

import json
import re
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from .http import user_agent
from .paths import data_dir

PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound"


def _cache_path():
    return data_dir() / "cid_cache.json"


# Cache PubChem answers across runs to keep the public API load low.
_cid_cache = {}
if _cache_path().exists():
    with open(_cache_path(), encoding="utf-8") as f:
        _cid_cache = json.load(f)


def _save_cache():
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_cid_cache, f, indent=2)


def resolve_name_to_cid(name, max_retries=2):
    """Resolve a compound name to PubChem CID via name lookup.
    Returns int or None. Caches results.
    """
    if not name or not name.strip():
        return None
    name = name.strip()

    # Check cache
    if name in _cid_cache:
        return _cid_cache[name]

    for attempt in range(max_retries):
        try:
            url = f"{PUBCHEM_BASE}/name/{quote(name)}/cids/JSON"
            req = Request(url, headers={"User-Agent": user_agent()})
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                cids = data.get("IdentifierList", {}).get("CID", [])
                if cids:
                    cid = int(cids[0])
                    _cid_cache[name] = cid
                    _save_cache()
                    return cid
        except Exception:
            if attempt < max_retries - 1:
                time.sleep(1)
    _cid_cache[name] = None
    _save_cache()
    return None


def resolve_smiles_to_cid(smiles, max_retries=2):
    """Resolve SMILES to PubChem CID via identity search."""
    if not smiles:
        return None
    key = f"smiles:{smiles}"
    if key in _cid_cache:
        return _cid_cache[key]

    for attempt in range(max_retries):
        try:
            url = f"{PUBCHEM_BASE}/smiles/{quote(smiles)}/cids/JSON"
            req = Request(url, headers={"User-Agent": user_agent()})
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                cids = data.get("IdentifierList", {}).get("CID", [])
                if cids:
                    cid = int(cids[0])
                    _cid_cache[key] = cid
                    _save_cache()
                    return cid
        except Exception:
            if attempt < max_retries - 1:
                time.sleep(1)
    _cid_cache[key] = None
    _save_cache()
    return None


def parse_compound_number(text):
    """Extract compound number from text like '1', 'Compound 1', '1a', 'CPD-1'."""
    text = text.strip()
    # Direct number
    if text.isdigit():
        return text
    # Pattern: "Compound 1", "1a", "CPD-1"
    m = re.match(r"(?:compound|cpd|comp|cmpd)[.\s-]*(\d+[a-z]?)", text, re.I)
    if m:
        return m.group(1)
    m = re.match(r"(\d+[a-z]?)$", text)
    if m:
        return m.group(1)
    return text


_cache_stats = {"hits": 0, "misses": 0, "api_calls": 0}


def get_cache_stats():
    _cache_stats["hits"] = sum(1 for v in _cid_cache.values() if v is not None)
    _cache_stats["misses"] = sum(1 for v in _cid_cache.values() if v is None)
    return _cache_stats
