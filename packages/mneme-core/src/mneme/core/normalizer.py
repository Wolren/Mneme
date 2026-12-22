"""
MNEME - Robust, deterministic value normalization and conversion.

Two-stage pipeline:
  Stage 1: sanitize(cell_text) → (numeric, relation, unit, note, components)
  Stage 2: convert(numeric, unit, metric_type) → (value_nM, ok, relation, flags)

Handles every format encountered in pharmacology tables.
"""

import math
import re

# Patterns that indicate "no data" / "inactive" at the cutoff
_INACTIVE_PATTERNS = re.compile(
    r"^(nd|n\.?d\.?|nt|n\.?t\.?|na|n/?a|n\.?a\.?|not\s*determined"
    r"|not\s*tested|not\s*active|inactive"
    r"|no\s*binding|not\s*bound|no\s*affinity"
    r"|--?|—|−|×|\.\.\.|tbd|pending)$",
    re.IGNORECASE,
)

# Patterns that indicate explicitly non-numeric textual activity descriptions
_TEXTUAL_ACTIVITY = re.compile(
    r"^(active|inactive|weak|potent|very\s*active|not\s*active"
    r"|toxic|non\-?toxic|cytotoxic|nontoxic"
    r"|positive|negative|equivocal"
    r"|nt\b|not\s*tested|not\s*determined)$",
    re.IGNORECASE,
)

_NO_BINDING = re.compile(r"^(?:no\s*bind(?:ing)?|not\s*bound|no\s*affinity)\b", re.IGNORECASE)

# Footnote markers: trailing (a), [a], ^a, a, *, †, ‡
_FOOTNOTE_REGEX = re.compile(
    r"\s*[\(\[][a-z*†‡§¶#]+[\)\]]\s*$"  # (a), [b], *
    r"|\s*\^[a-z0-9*†‡§¶#]+\s*$"  # ^a, ^1
    r"|\s*[a-z*†‡§¶#]\s*$"  # trailing a, *
)

# Embedded unit at end of numeric string
_EMBEDDED_UNIT = re.compile(
    r"([\d.,eE+\-()±\s]+)\s*"
    r"(nM|uM|µM|μM|mM|pM|fM|M|nmol|μmol|µg\/?mL|mg\/?mL|ng\/?mL|%|percent)"
    r"(?:\s*eq\.?)?\s*$",
    re.IGNORECASE,
)

# p-value prefix: pKi, pIC50, pEC50, pKd, pA2, pD2
_PVALUE_PREFIX = re.compile(
    r"^p\s*([Kk][Ii]|[Ii][Cc]50|[Ee][Cc]50|[Kk][Dd]|[Aa]2|[Dd]2|[Kk][Bb])\s*"
    r"[=:]?\s*([\d.]+)",
    re.IGNORECASE,
)

# log prefix: "log Ki = -8", "Log Ki -8.0", "log IC50 -7.5"
_LOG_PREFIX = re.compile(r"^log(10)?\s+([A-Za-z0-9]+)\s*[=:]?\s*(-?[\d.]+)", re.IGNORECASE)

# Numeric patterns in match order: the first match wins.
_NUMERIC_PATTERNS = [
    # 1. Range with ± and unit: "1.2-3.4 ± 0.2 nM" or "1.2 ± 0.3 nM"
    (re.compile(r"(-?[\d.]+)\s*[–\-]\s*(-?[\d.]+)\s*(?:[±±±±]|\(?\+/?-|plus/minus)\s*([\d.]+)"), "range_sem"),
    # 2. Range: "1.2-3.4", "1.2 to 3.4"
    (re.compile(r"(-?[\d.]+)\s*(?:[–\-]|to)\s*(-?[\d.]+)"), "range"),
    # 3. ± notation: "1.2 ± 0.3", "1.2 +/- 0.3", "1.2 (±0.3)"
    (re.compile(r"(-?[\d.]+)\s*(?:[±±±±]|\(?\+/?-|plus/minus)\s*\(?([\d.]+)\)?"), "sem"),
    # 4. Simple inequality with optional digits ">10000"
    (re.compile(r"([><=~])\s*(-?[\d.]+(?:[eE][+-]?\d+)?)"), "inequality"),
    # 5. Approximate: "~1.2", "ca. 1.2", "approx. 1.2"
    (re.compile(r"(?:~|ca\.?\s*|approx\.?\s*|circa\.?\s*)([\d.]+)"), "approximate"),
    # 6. Pure numeric: "1.2", "0.05", "10000"
    (re.compile(r"^([+-]?[\d.]+(?:[eE][+-]?\d+)?)$"), "numeric"),
    # 7. Negative numeric: "-1.2" (minus sign)
    (re.compile(r"^-?\s*([\d.]+(?:[eE][+-]?\d+)?)$"), "numeric"),
    # 8. Parenthetical: "(1.2)", "[1.2]"
    (re.compile(r"^[\(\[][\s]*([\d.]+(?:[eE][+-]?\d+)?)[\s]*[\)\]]$"), "numeric"),
    # 9. Percentage first: "85%", "95.3%", ">95%"
    (re.compile(r"([><~=]?\s*[\d.]+)\s*%"), "percent"),
    # 10. p-value prefix: "pKi 7.5", "pIC50 8.0"
    (_PVALUE_PREFIX, "pvalue"),
    # 11. log prefix: "log Ki = -8.0"
    (_LOG_PREFIX, "logvalue"),
]


def sanitize(cell_text):
    """Sanitize a raw table cell value into structured components.

    Returns a dict:
        value: float or None - the numeric value (midpoint for ranges)
        relation: str or None - ">", "<", "=", "~", None
        unit: str or None - extracted unit if embedded
        note: str - human-readable note about the value
        metric_hint: str or None - suggested metric type from pKi/log format
        is_missing: bool - True if cell indicates no data
        components: dict - parsed sub-components (range min/max, sem, etc.)
    """
    result = {
        "value": None,
        "relation": None,
        "unit": None,
        "note": "",
        "metric_hint": None,
        "is_missing": False,
        "components": {},
    }

    if cell_text is None:
        result["is_missing"] = True
        return result

    text = str(cell_text).strip()
    if not text:
        result["is_missing"] = True
        return result

    # Check for missing/NA indicators
    if _INACTIVE_PATTERNS.match(text) or _NO_BINDING.match(text):
        result["is_missing"] = True
        result["note"] = text
        return result

    # Check for footnote markers and strip them
    text_clean = _FOOTNOTE_REGEX.sub("", text).strip()
    text_clean = text_clean.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    text_clean = re.sub(r"^-{2,}", "-", text_clean)
    text_clean = re.sub(
        r"(?<=\d)[\u00a0\u202f ](?=\d{3}(?:[\u00a0\u202f ]\d{3})*(?:[.,]\d+)?(?:\D|$))",
        "",
        text_clean,
    )
    text_clean = re.sub(r"(?<!\b0),(?=\d{3}(?:\D|$))", "", text_clean)
    text_clean = re.sub(r"(?<=\d),(?=\d)", ".", text_clean)
    footnote = text != text_clean
    if footnote:
        result["note"] = f"footnote in original: {text}"

    text_clean = re.sub(
        r"^(?:(?:log(?:10)?\s*)?(?:(?:IC|EC)\s*50|K\s*[id])|pK\s*[id]|p?IC\s*50|p?EC\s*50)\s*(?=[<>~=+\-]?\s*-?\d)",
        "",
        text_clean,
        flags=re.IGNORECASE,
    ).strip()
    approximate_range = False
    if re.match(r"^[~\u2248]\s*-?[\d.]+\s*(?:[\u2013\-]|to)\s*-?[\d.]+", text_clean, re.IGNORECASE):
        text_clean = text_clean.lstrip("~\u2248 ").strip()
        approximate_range = True

    # Extract unit embedded in value string: "1.2 nM", "12.3 ± 1.2 µM"
    unit_match = _EMBEDDED_UNIT.search(text_clean)
    if unit_match:
        result["unit"] = _normalize_unit(unit_match.group(2))
        text_clean = unit_match.group(1).strip()
    else:
        # Try to detect pKi/log Ki as metric hint
        pv_match = _PVALUE_PREFIX.match(text_clean)
        if pv_match:
            result["metric_hint"] = f"p{pv_match.group(1).upper()}"
            text_clean = pv_match.group(2)

        log_match = _LOG_PREFIX.match(text_clean)
        if log_match:
            result["metric_hint"] = f"log_{log_match.group(2).upper()}"
            text_clean = log_match.group(3)

    # Clean up remaining whitespace and punctuation
    text_clean = text_clean.strip().rstrip(".")

    # Try each pattern
    for pattern, kind in _NUMERIC_PATTERNS:
        m = pattern.match(text_clean)
        if not m:
            continue

        if kind == "range_sem":
            # "1.2-3.4 ± 0.2" - use midpoint of range
            low = float(m.group(1))
            high = float(m.group(2))
            sem = float(m.group(3))
            result["value"] = (low + high) / 2
            result["components"] = {"range_low": low, "range_high": high, "sem": sem}
            result["note"] = f"range: {low}-{high} ± {sem}"
            break

        elif kind == "range":
            low = float(m.group(1))
            high = float(m.group(2))
            result["value"] = (low + high) / 2
            result["components"] = {"range_low": low, "range_high": high}
            result["note"] = f"range: {low}-{high}"
            break

        elif kind == "sem":
            val = float(m.group(1))
            sem = float(m.group(2))
            result["value"] = val
            result["components"] = {"sem": sem}
            result["note"] = f"± {sem}"
            break

        elif kind == "inequality":
            rel_char = m.group(1)
            val = float(m.group(2))
            result["value"] = val
            result["relation"] = rel_char
            if rel_char == ">":
                result["note"] = f"> {val}"
            elif rel_char == "<":
                result["note"] = f"< {val}"
            elif rel_char == "~":
                result["note"] = f"~ {val}"
            break

        elif kind == "approximate":
            val = float(m.group(1))
            result["value"] = val
            result["relation"] = "~"
            result["note"] = f"~ {val}"
            break

        elif kind == "numeric":
            result["value"] = float(m.group(1))
            break

        elif kind == "percent":
            s = m.group(1).strip()
            if s.startswith(">"):
                s = s[1:]
                result["relation"] = ">"
            elif s.startswith("<"):
                s = s[1:]
                result["relation"] = "<"
            elif s.startswith("~"):
                s = s[1:]
                result["relation"] = "~"
            result["value"] = float(s)
            result["unit"] = "%"
            break

        elif kind == "pvalue":
            result["value"] = float(m.group(2))
            break

        elif kind == "logvalue":
            result["value"] = float(m.group(3))
            break

    # Final fallback: try to extract any number
    if approximate_range and result["relation"] is None and result["value"] is not None:
        result["relation"] = "~"
    if result["value"] is None:
        last_chance = re.search(r"(-?[\d.]+(?:[eE][+-]?\d+)?)", text_clean)
        if last_chance:
            try:
                result["value"] = float(last_chance.group(1))
                result["note"] = (
                    result["note"] + "; extracted from complex text"
                    if result["note"]
                    else "extracted from complex text"
                )
            except ValueError:
                pass

    # Validate numeric range
    if result["value"] is not None and (math.isnan(result["value"]) or math.isinf(result["value"])):
        result["value"] = None
        result["is_missing"] = True

    return result


# ── Unit normalization ─────────────────────────────────────────────────────

_UNIT_MAP = {
    "nm": "nM",
    "nano": "nM",
    "nanomolar": "nM",
    "nm eq": "nM",
    "nm eq.": "nM",
    "nm equivalent": "nM",
    "µm": "µM",
    "um": "µM",
    "μm": "µM",
    "μM": "µM",
    "micromolar": "µM",
    "micro": "µM",
    "µm eq": "µM",
    "um eq": "µM",
    "mm": "mM",
    "millimolar": "mM",
    "pm": "pM",
    "picomolar": "pM",
    "fm": "fM",
    "femtomolar": "fM",
    "m": "M",
    "molar": "M",
    "%": "%",
    "percent": "%",
    "percentage": "%",
    "µg/ml": "µg/mL",
    "ug/ml": "µg/mL",
    "μg/ml": "µg/mL",
    "mg/ml": "mg/mL",
    "ng/ml": "ng/mL",
    "log m": "log M",
    "log nm": "log nM",
    "n/a": "",
    "na": "",
    "none": "",
}


def _normalize_unit(unit_str):
    """Normalize a unit string to standard form."""
    if not unit_str:
        return None
    key = unit_str.strip().lower()
    # Remove trailing periods
    key = key.rstrip(".")
    return _UNIT_MAP.get(key, unit_str.strip())


# Metric types that are log-scale (pKi, pIC50, etc.) → mapped to linear type
_LOG_METRICS = {
    "PKI": "Ki",
    "PK_I": "Ki",
    "PIC50": "IC50",
    "PEC50": "EC50",
    "PKD": "Kd",
    "PA2": "Kb",
    "PKB": "Kb",
    "PD2": "EC50",
    "PCHEMBL": "Ki",
    # Log format - store normalized variants
    "LOGKI": "Ki",
    "LOGIC50": "IC50",
    "LOGEC50": "EC50",
    "LOGKD": "Kd",
}

# Metric types whose values pass through directly (not converted to nM)
_DIRECT_METRICS = {
    "EMAX",
    "EFFICACY",
    "%INHIBITION",
    "%STIMULATION",
    "HILL",
    "HILL SLOPE",
    "N",
    "SLOPE",
    "R²",
    "RSQ",
    "FOLD",
    "FOLD CHANGE",
    "RATIO",
    "T₁/₂",
    "T1/2",
    "HALF-LIFE",
    "HALF LIFE",
    "PENETRATION",
    "PERMEABILITY",
    "LOG P",
    "LOGP",
    "LOG D",
    "LOGD",
    "SOLUBILITY",
    "DOSE",
}

# μ→nM multipliers
_MULTIPLIERS = {
    "M": 1e9,
    "mM": 1e6,
    "µM": 1e3,
    "μm": 1e3,
    "um": 1e3,
    "nM": 1.0,
    "pM": 1e-3,
    "fM": 1e-6,
    "aM": 1e-9,
}

# ChEMBL-like typical range thresholds
_TYPICAL_RANGES = {
    "Ki": {"min": 1e-5, "max": 100000, "pmin": 2, "pmax": 14},
    "IC50": {"min": 1e-5, "max": 100000, "pmin": 2, "pmax": 14},
    "EC50": {"min": 1e-6, "max": 100000, "pmin": 2, "pmax": 14},
    "Kd": {"min": 1e-5, "max": 100000, "pmin": 2, "pmax": 14},
    "Emax": {"min": 0, "max": 100},
    "%INHIBITION": {"min": 0, "max": 100},
}


def detect_log_metric(metric_type_str):
    """Detect if metric_type indicates a log-scale value (pKi, pIC50, etc.)

    Returns (is_log: bool, linear_metric: str or None, format: str).
    format is 'pvalue' for pKi/pIC50, 'log10' for log Ki/log IC50.
    """
    if not metric_type_str:
        return False, None, None
    key = metric_type_str.strip().upper().replace(" ", "").replace("_", "")
    if key in _LOG_METRICS:
        fmt = "pvalue"
        if key.startswith("LOG") and not key.startswith("LOGP"):
            fmt = "log10"
        return True, _LOG_METRICS[key], fmt
    if key.startswith("P") and key[1:] in ("KI", "IC50", "EC50", "KD", "A2", "KB"):
        return True, _LOG_METRICS.get(key, key[1:]), "pvalue"
    return False, None, None


def is_direct_metric(metric_type_str):
    """Check if metric type passes through without nM conversion."""
    if not metric_type_str:
        return False
    key = metric_type_str.strip().upper()
    return key in _DIRECT_METRICS


def convert_pvalue_to_nm(p_val):
    """Convert a p-value (pKi, pIC50, etc.) to nM.

    pKi = -log10(Ki in M)
    Ki in M = 10^(-pKi)
    Ki in nM = 10^(-pKi) × 10^9 = 10^(9-pKi)
    """
    if p_val is None:
        return None
    try:
        v = float(p_val)
    except (ValueError, TypeError):
        return None
    # Clamp negative p-values - these indicate non-binders
    if v < 0:
        return 1e9  # > 1M = > 1e9 nM, effectively inactive
    return 10 ** (9 - v)


def convert_to_nm(value, unit, metric_type=None):
    """Convert a pharmacologically-relevant value to nM.

    Args:
        value: numeric value (float or int)
        unit: unit string (nM, µM, mM, %, etc.) or None
        metric_type: metric type (Ki, IC50, EC50, pKi, pIC50, Emax, etc.)

    Returns:
        (value_nm, ok_flag, relation, flags_list)
    """
    flags = []

    if value is None:
        return None, False, None, ["missing_value"]

    try:
        val = float(value)
    except (ValueError, TypeError):
        return None, False, None, ["non_numeric"]

    # Detect log metric from metric_type
    is_log, linear_metric, log_fmt = detect_log_metric(metric_type)
    if is_log:
        if log_fmt == "log10":
            # log Ki / log IC50: Ki(nM) = 10^(logVal + 9)
            try:
                nm = 10 ** (val + 9)
            except (OverflowError, ValueError):
                return None, False, None, ["log_conversion_overflow"]
        else:
            nm = convert_pvalue_to_nm(val)
            if nm is None:
                return None, False, None, ["pvalue_conversion_failed"]
        flags = _validate_magnitude(nm, linear_metric or metric_type)
        return round(nm, 4), True, None, flags

    # Detect from unit
    unit_norm = _normalize_unit(unit) if unit else None
    if unit_norm and unit_norm.upper() in ("LOG M", "LOG NM", "LOG"):
        # log10 molar values convert as Ki(nM) = 10^(logVal + 9).
        try:
            nm = 10 ** (val + 9)
        except (OverflowError, ValueError):
            return None, False, None, ["log_conversion_overflow"]
        flags = _validate_magnitude(nm, metric_type or "Ki")
        return round(nm, 4), True, None, flags

    # Direct metrics (Emax, Hill, etc.)
    metric_key = (metric_type or "").upper().strip()
    if is_direct_metric(metric_type):
        if metric_key in ("EMAX", "EFFICACY", "%INHIBITION", "%STIMULATION"):
            if val > 150:
                flags.append("emax_above_150_suspect")
            if val < -10:
                flags.append("emax_negative_suspect")
        return round(val, 4), True, None, flags

    # If no unit, infer from metric type
    if not unit_norm:
        # For Ki/IC50/EC50/Kd with no unit, assume nM
        if metric_key in ("KI", "IC50", "EC50", "KD", "POTENCY"):
            flags = _validate_magnitude(val, metric_type or "Ki")
            return round(val, 4), True, None, flags
        # For percentages with no unit but metric suggests it
        if metric_key in ("%INHIBITION", "INHIBITION"):
            return round(val, 4), True, None, flags
        # Unknown - pass through with warning
        return round(val, 4), True, None, ["unknown_unit_passthrough"]

    # Molar unit conversion
    if unit_norm in _MULTIPLIERS:
        mult = _MULTIPLIERS[unit_norm]
        nm = val * mult
        flags = _validate_magnitude(nm, metric_type or "Ki")
        return round(nm, 4), True, None, flags

    # "nM eq" - already in nM (ChEMBL standard)
    if "eq" in unit_norm.lower() and "nM" in unit_norm:
        flags = _validate_magnitude(val, metric_type or "Ki")
        return round(val, 4), True, None, flags

    # Percentage
    if unit_norm == "%":
        if metric_key in ("EMAX", "EFFICACY", "%INHIBITION"):
            if val > 150:
                flags.append("emax_above_150_suspect")
            if val < -10:
                flags.append("emax_negative_suspect")
        return round(val, 4), True, None, flags

    # Weight/volume - can't convert to nM without MW
    if "/ml" in unit_norm.lower() or "/mL" in unit_norm:
        return round(val, 4), True, None, ["weight_per_volume_no_mw"]

    # Unknown unit - pass through
    return round(val, 4), True, None, [f"unknown_unit: {unit_norm}"]


def compute_pki(value_nm):
    """Compute pKi/pIC50 from nM value: pKi = 9 - log10(value_nm)."""
    if value_nm is None or value_nm <= 0:
        return None
    return round(9 - math.log10(value_nm), 2)


def _validate_magnitude(value_nm, metric_type):
    """Check physical plausibility of a nM value. Returns list of flags."""
    flags = []
    if value_nm is None or value_nm <= 0:
        return flags
    if value_nm < 1e-6:
        flags.append("sub_femtomolar_suspect")
    elif value_nm < 1e-5:
        flags.append("sub_picomolar_suspect")
    if value_nm >= 1e7:
        flags.append("above_10mM_suspect")
    elif value_nm >= 1e6:
        flags.append("above_1mM_suspect")

    # pKi-based sanity
    pki = 9 - math.log10(value_nm)
    if pki > 14:
        flags.append("pKi_above_14_suspect")
    elif pki < 0:
        flags.append("pKi_negative_suspect")

    return flags


def validate_value(value_nm, metric_type="Ki", target_info=None):
    """Run validation checks on a converted value.

    Returns (is_valid: bool, flags: list[str]).
    """
    flags = []
    if value_nm is None:
        return False, ["missing_value"]

    metric_key = (metric_type or "").upper().strip()

    # Direct metrics
    if metric_key in _DIRECT_METRICS:
        if metric_key in ("EMAX", "EFFICACY", "%INHIBITION"):
            if value_nm < -10:
                flags.append("negative_percentage")
            if value_nm > 150:
                flags.append("above_150pct_suspect")
        return len(flags) == 0, flags

    # Affinity metrics - magnitude check
    phys_flags = _validate_magnitude(value_nm, metric_type)
    flags.extend(phys_flags)

    # Target-specific range
    if target_info:
        min_nm = target_info.get("min_nm")
        max_nm = target_info.get("max_nm")
        if min_nm is not None and value_nm < min_nm:
            flags.append(f"below_typical_range_min_{min_nm}nM")
        if max_nm is not None and value_nm > max_nm:
            flags.append(f"above_typical_range_max_{max_nm}nM")

    return len(flags) == 0, flags


def flag_near_boundary(value_nm, metric_type="Ki"):
    """Flag suspicious values near common cutoffs."""
    flags = []
    if value_nm is None:
        return flags
    metric_key = (metric_type or "").upper().strip()
    if metric_key in ("KI", "IC50", "EC50", "KD"):
        # Common cutoff thresholds that often represent "inactive without exact value"
        for cutoff in (10000, 5000, 1000, 100):
            if value_nm == cutoff:
                flags.append(f"exact_cutoff_{cutoff}nM_suspect")
                break
        if value_nm >= 10000:
            flags.append("over_10uM_inactive_boundary")
    return flags
