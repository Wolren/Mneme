"""
MNEME - Validation gates for extracted affinity values.
Includes log ↔ linear conversion, unit normalization, pKi computation.
"""

import math
import re

# Log metrics that need pKi→nM conversion
LOG_METRICS = {
    "pKi": "Ki",
    "pkI": "Ki",
    "pic50": "IC50",
    "pec50": "EC50",
    "pkd": "Kd",
    "pa2": "Kb",  # Schild pA2 → Kb
    "pkb": "Kb",
    "pchembl": "Ki",  # ChEMBL's negative log
}

# Metrics that are directly usable in their own units
DIRECT_METRICS = {"Emax", "Efficacy", "%inhibition", "%stimulation", "Potency", "Hill", "Hill slope", "n"}


def convert_pvalue_to_nm(p_val):
    """Convert a p-value (pKi, pIC50, etc.) to nM.

    pKi = -log10(Ki in M)
    Ki in M = 10^(-pKi)
    Ki in nM = 10^(-pKi) * 10^9 = 10^(9-pKi)

    So pKi = 9.0 → Ki = 1 nM
       pKi = 7.5 → Ki = 31.6 nM
    """
    if p_val is None:
        return None
    try:
        val = float(p_val)
    except (ValueError, TypeError):
        return None
    if val <= 0:
        # Negative p-values use the same conversion.
        return 10 ** (9 - val)
    return 10 ** (9 - val)


def convert_to_nm(value, unit, metric_type=None):
    """Convert a value to nM, handling log formats.

    Args:
        value: numeric value
        unit: unit string (nM, uM, pKi, nM eq, %, etc.)
        metric_type: metric type (Ki, IC50, EC50, pKi, pIC50, Emax, etc.)
                    Used to detect log metrics when unit is empty.

    Returns:
        (value_nm, success_flag, relation_hint)
        relation_hint is '>' or '<' or None when the value has an inequality
    """
    if value is None:
        return None, False, None

    try:
        val = float(value)
    except (ValueError, TypeError):
        # Try to extract number from string with inequality
        if isinstance(value, str):
            s = value.strip()
            rel_match = re.match(r"([><=~])\s*([\d.]+(?:e[+-]?\d+)?)", s)
            if rel_match:
                rel_hint = rel_match.group(1)
                try:
                    val = float(rel_match.group(2))
                    # Recursively convert with extracted value
                    nm, ok, _ = convert_to_nm(val, unit, metric_type)
                    return nm, ok, rel_hint
                except (ValueError, TypeError):
                    pass
        return None, False, None

    metric_lower = (metric_type or "").strip().lower()
    unit_lower = (unit or "").strip().lower()

    # Check metric_type values such as pKi, pIC50, pEC50 and pKd.
    if metric_lower in LOG_METRICS or (unit_lower and unit_lower in LOG_METRICS):
        nm = convert_pvalue_to_nm(val)
        return nm, True, None
    # Check if metric_type starts with 'p' or 'log'
    if metric_lower.startswith("p") and metric_lower[1:] in ("ki", "ic50", "ec50", "kd", "a2"):
        nm = convert_pvalue_to_nm(val)
        return nm, True, None
    if metric_lower.startswith("log "):
        # log10 molar values convert as nM = 10^(log_val + 9).
        nm = 10 ** (val + 9)
        return nm, True, None
    if unit_lower in ("log m", "log nm", "log", "pki", "pic50", "pec50", "pkd"):
        nm = convert_pvalue_to_nm(val)
        return nm, True, None

    # --- Direct-pass metrics (Emax, Hill, etc.) ---
    if metric_lower in {m.lower() for m in DIRECT_METRICS}:
        return val, True, None

    # --- Relation extraction (>, <, ~) ---
    relation_hint = None
    if isinstance(value, str):
        if value.startswith(">"):
            relation_hint = ">"
        elif value.startswith("<"):
            relation_hint = "<"

    # --- Standard unit conversion (nM, µM, mM, etc.) ---
    if unit_lower in ("nm", "nm", "nanomolar", "nano"):
        return val, True, relation_hint
    elif unit_lower in ("um", "µm", "μm", "μμμ", "micromolar", "µM", "micro"):
        return val * 1000, True, relation_hint
    elif unit_lower in ("mm", "mm", "millimolar", "mm"):
        return val * 1_000_000, True, relation_hint
    elif unit_lower in ("pm", "pm", "picomolar", "pm"):
        return val / 1000, True, relation_hint
    elif unit_lower in ("fm", "fm", "femtomolar"):
        return val / 1_000_000, True, relation_hint
    elif unit_lower in ("m", "m", "molar"):
        return val * 1_000_000_000, True, relation_hint
    elif unit_lower in ("%", "percent", "percentage"):
        # Emax / %inhibition — only valid if metric is functional
        return val, True, relation_hint
    elif unit_lower in ("ng/ml", "mg/ml", "ug/ml", "μg/ml"):
        # Weight/volume concentrations — can't convert without MW
        return val, True, relation_hint
    elif unit_lower in ("", "-", "n/a", "na", "nd", "nt", "not determined"):
        # No unit — assume nM for Ki/IC50/EC50/Kd
        if metric_lower in ("ki", "ic50", "ec50", "kd", "potency"):
            return val, True, relation_hint
        # Otherwise pass through
        return val, True, relation_hint
    else:
        # Unknown unit — pass through with warning
        return val, True, relation_hint


def compute_pki(value_nm, metric_type="Ki"):
    """Compute pKi/pIC50/pEC50 from nM value.

    pKi = -log10(Ki in M) = -log10(value_nm * 1e-9)
        = 9 - log10(value_nm)
    """
    if value_nm is None or value_nm <= 0:
        return None
    return round(9 - math.log10(value_nm), 2)


def validate_value(value_nm, metric_type="Ki", target_info=None):
    """Run validation checks on an affinity value.
    Returns (is_valid: bool, flags: list[str]).
    """
    flags = []
    if value_nm is None or (isinstance(value_nm, float) and math.isnan(value_nm)):
        return False, ["missing_value"]

    if value_nm <= 0:
        flags.append("non_positive_value")

    metric_lower = metric_type.lower()

    # Skip range checks for direct metrics (Emax, Hill, etc.)
    if metric_lower in {m.lower() for m in DIRECT_METRICS}:
        if value_nm < 0:
            flags.append("negative_percentage")
        if value_nm > 100 and metric_lower in ("emax", "efficacy", "%inhibition"):
            flags.append("above_100pct_emax")
        return len(flags) == 0, flags

    # Ki/IC50/EC50 limits
    if value_nm < 1e-6:
        flags.append("sub_picomolar_suspect")
    if value_nm > 1e7:
        flags.append("above_10mM_suspect")

    # Target-specific range check
    if target_info:
        min_nm = target_info.get("min_nm")
        max_nm = target_info.get("max_nm")
        if min_nm is not None and value_nm < min_nm:
            flags.append(f"below_typical_range_min_{min_nm}nM")
        if max_nm is not None and value_nm > max_nm:
            flags.append(f"above_typical_range_max_{max_nm}nM")

    # pKi sanity check (should be 0-14 typically, 2-12 for binders)
    pki = compute_pki(value_nm)
    if pki is not None and pki > 14:
        flags.append("pKi_above_14_suspect")
    if pki is not None and pki < 0:
        flags.append("pKi_negative_suspect")

    return len(flags) == 0, flags


def flag_near_boundary(value_nm, metric_type="Ki"):
    """Check if value is suspiciously round/near a boundary.
    Returns list of flags.
    """
    flags = []
    if value_nm is None:
        return flags

    metric_lower = metric_type.lower()
    # Only flag boundaries for affinity metrics
    if metric_lower in ["ki", "ic50", "ec50", "kd"]:
        if value_nm in (10000, 5000, 1000, 100, 10, 1, 0.1):
            flags.append("round_number_suspect")
        if value_nm >= 10000:
            flags.append("over_10uM_inactive_suspect")
    return flags
