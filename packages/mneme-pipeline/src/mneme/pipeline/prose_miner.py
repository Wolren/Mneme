"""
MNEME - Prose mining stage.
Extracts numeric affinity/potency values from paper body text using
targeted regex patterns. Catches data not in tables.
"""

import re

# Examples: Ki = 0.5 nM, pKi = 8.0, pIC50 = 7.5.
_AFFINITY_PATTERN = re.compile(
    r"(?P<metric>p?Ki|p?IC50|p?EC50|p?Kd|pA2|log\s*Ki|log\s*IC50|log\s*EC50|Potency)"
    r"\s*[=:]?\s*"
    r"(?P<value>(?:[<>~]\s*)?[\d]+(?:[.,][\d]+)?(?:[\s]*±[\s]*[\d.]+)?)"
    r"(?:\s*(?P<unit>nM|µM|uM|mM|pM|fM|%|log\s*M))?",
    re.IGNORECASE,
)

# Examples: sub-nanomolar affinity for 5-HT2A, high affinity for D2.
_TARGET_CONTEXT = re.compile(
    r"(?:for|at|against)\s+"
    r"(?P<target>(?:5-HT|5HT|5ht|serotonin|dopamine|adrenergic|muscarinic|opioid|cannabinoid|sigma|GABA|NMDA|AMPA|kainate)"
    r"[\w\s\-]*?(?:receptor|site|transporter)?)"
    r"[\s,;:.(]+"
    r"(?=(?:\w+\s+)?(?:p?Ki|p?IC50|p?EC50|p?Kd|affinity|binding|potency|selectivity))",
    re.IGNORECASE,
)

# Example: compound 12 exhibited sub-nanomolar affinity for 5-HT2A.
_COMPOUND_CONTEXT = re.compile(
    r"(?:compound|analog|derivative|ligand)\s+"
    r"(?P<compound>[\w\-]+(?:\([^)]+\))?)",
    re.IGNORECASE,
)

# Selectivity ratios: ">100-fold selective for 5-HT2A over D2"
_SELECTIVITY_PATTERN = re.compile(
    r"(?P<fold>[\d.]+)\s*-?\s*fold\s+(?:selective|selectivity|preference)"
    r"\s+(?:for|at)\s+(?P<target1>[\w\s\-]+)"
    r"\s+over\s+(?P<target2>[\w\s\-]+)",
    re.IGNORECASE,
)

# Cheng-Prusoff mention: "IC50 values were converted to Ki using the Cheng-Prusoff equation"
_CHENG_PRUSOFF = re.compile(
    r"Cheng[-\s]?Prusoff|converted\s+to\s+Ki|Ki\s+values\s+were\s+calculated|"
    r"IC50\s+values\s+were\s+converted|"
    r"using\s+the\s+Cheng[-\s]?Prusoff\s+equation",
    re.IGNORECASE,
)

# Inactive boundary: "inactive at 5-HT2A (Ki >10000 nM)" or "no activity at D2 up to 10 µM"
_INACTIVE_PATTERN = re.compile(
    r"(?:inactive|no\s+(?:binding|activity|affinity)|not\s+active|"
    r"Ki\s*[>≥]\s*[\d.]+\s*(?:nM|µM|uM|mM)"
    r"|IC50\s*[>≥]\s*[\d.]+\s*(?:nM|µM|uM|mM))",
    re.IGNORECASE,
)


_CHENG_PRUSOFF_CACHE = set()

# ── Extraction ──────────────────────────────────────────────────


def extract_from_text(full_text):
    """Extract affinity values from paper body text.

    Returns list of extraction dicts (same format as table LLM output).
    """
    extractions = []
    seen = set()  # dedup tracking
    cheng_prusoff_mentioned = bool(_CHENG_PRUSOFF.search(full_text))

    lines = full_text.split("\n")
    text_block = " ".join(lines)

    # Keep results text between Results and Discussion or References.
    body = _extract_body_text(text_block)

    # Scan for affinity patterns
    for m in _AFFINITY_PATTERN.finditer(body):
        metric = m.group("metric")
        value_str = m.group("value")
        unit = m.group("unit") or ""

        # Extract numeric value (handle ±)
        val_match = re.match(r"([\d.]+)", value_str)
        if not val_match:
            continue
        value = float(val_match.group(1))

        # Try to find nearby target context
        target = _find_target_around(body, m.start())

        # Try to find nearby compound context
        compound = _find_compound_around(body, m.start())

        # Dedup: same compound, target, value
        dedup_key = (compound, target, metric, round(value, 1))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        entry = {
            "compound_original": compound,
            "target_original": target or "unknown",
            "metric_type": metric,
            "value_original": value,
            "unit_original": unit,
            "action_type_original": None,
            "pathway_original": None,
            "species_original": "human",
            "footnote": "extracted from prose",
            "activity_properties": {},
            "raw_llm_response": None,
            "llm_model": None,
            "extraction_method": "prose_mining",
        }

        if cheng_prusoff_mentioned and metric.upper() == "KI":
            entry["footnote"] += "; Cheng-Prusoff converted IC50"

        extractions.append(entry)

    # Scan for inactive boundary statements
    for m in _INACTIVE_PATTERN.finditer(body):
        target = _find_target_around(body, m.start())
        compound = _find_compound_around(body, m.start())

        dedup_key = (compound, target, "INACTIVE")
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        extractions.append(
            {
                "compound_original": compound,
                "target_original": target or "unknown",
                "metric_type": "Ki",
                "value_original": None,
                "unit_original": "",
                "action_type_original": None,
                "pathway_original": None,
                "species_original": "human",
                "footnote": "inactive boundary — exact value not reported",
                "activity_properties": {},
                "raw_llm_response": None,
                "llm_model": None,
                "extraction_method": "prose_mining_inactive",
            }
        )

    return extractions


def _extract_body_text(full_text):
    """Heuristic: find the results/results and discussion section."""
    # Simple: cut before references
    ref_pos = len(full_text)
    for marker in ["\nREFERENCES", "\nReferences", "\nBIBLIOGRAPHY", "\nACKNOWLEDGMENTS"]:
        pos = full_text.find(marker)
        if pos != -1 and pos < ref_pos:
            ref_pos = pos
    return full_text[:ref_pos]


def _find_target_around(text, pos, window=300):
    """Find a target mention near a position."""
    context = text[max(0, pos - 100) : min(len(text), pos + window)]
    # Check for known targets
    targets = {
        "5-HT2A": ["5-HT2A", "5HT2A", "5-hydroxytryptamine 2A", "serotonin 2A", "HTR2A"],
        "5-HT1A": ["5-HT1A", "5HT1A", "serotonin 1A"],
        "5-HT2C": ["5-HT2C", "5HT2C", "serotonin 2C"],
        "D2": ["D2", "dopamine D2", "D2 receptor", "DRD2"],
        "D1": ["D1", "dopamine D1", "D1 receptor", "DRD1"],
        "MOR": ["MOR", "μ-opioid", "mu-opioid", "OPRM1"],
        "KOR": ["KOR", "κ-opioid", "kappa-opioid", "OPRK1"],
        "SERT": ["SERT", "serotonin transporter", "SLC6A4"],
        "DAT": ["DAT", "dopamine transporter", "SLC6A3"],
        "NET": ["NET", "norepinephrine transporter", "SLC6A2"],
    }
    for canon, aliases in targets.items():
        for alias in aliases:
            if alias.lower() in context.lower():
                return canon
    return None


def _find_compound_around(text, pos, window=150):
    """Find a compound identifier near a position."""
    context = text[max(0, pos - 200) : min(len(text), pos + window)]
    m = re.search(r"(?:compound|analog|derivative|ligand)\s+([\w\-]+(?:\([^)]+\))?)", context, re.IGNORECASE)
    if m:
        return m.group(1)
    return "unknown"
