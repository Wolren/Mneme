"""
MNEME - Stereochemistry and structural chemistry gate.
Chirality detection, salt form handling, and compound structure validation.
"""

import re

# ── Chiral prefixes ─────────────────────────────────────────────

_CHIRAL_PREFIXES = [
    (r"\bR[\s\-]?(?=酮|ketamine|albuterol|modafinil|thalidomide|bupivacaine)", "R"),
    (r"\bS[\s\-]?(?=酮|ketamine|albuterol|modafinil|thalidomide|bupivacaine)", "S"),
    (r"\b\(R\)[\s\-]", "R"),
    (r"\b\(S\)[\s\-]", "S"),
    (r"\b\(R,S\)[\s\-]", "RS"),
    (r"\brac[\s\-]", "RS"),
    (r"\b(?:d|D)[\s\-](?=amphetamine|methamphetamine)", "D"),
    (r"\b(?:l|L)[\s\-](?=amphetamine|methamphetamine)", "L"),
    (r"\b(?:\+)[\s\-]", "D"),
    (r"\b(?:-)[\s\-]", "L"),
    (r"\bdextro[\s\-]", "D"),
    (r"\blevo[\s\-]", "L"),
    (r"\bes[c]?[\s\-]??(?=ketamine|oprazepam|oxazepam)", "S"),
    (r"\b[a]r[\s\-]?terol", None),  # albuterol = salbutamol
]

_SALT_SUFFIXES = [
    r"\s*(?:hydrochloride|HCl|HCL|\.HCl|dihydrochloride|2HCl|"
    r"tartrate|bitartrate|mesylate|maleate|fumarate|succinate|"
    r"sulfate|phosphate|nitrate|acetate|citrate|lactate|"
    r"pamoate|embonate|hydrobromide|HBr|"
    r"hydrate|dihydrate|trihydrate|"
    r"sodium|potassium|calcium|magnesium|zinc)\s*",
]

_STEREO_PREFIX_RE = re.compile("|".join(p[0] for p in _CHIRAL_PREFIXES), re.IGNORECASE)
_SALT_SUFFIX_RE = re.compile("|".join(_SALT_SUFFIXES), re.IGNORECASE)


def detect_chirality(compound_name):
    """Detect chirality from a compound name.

    Returns (base_name, chirality_tag, is_chiral).
        base_name: compound name with stereochemistry stripped
        chirality_tag: 'R', 'S', 'RS', 'D', 'L', or None
        is_chiral: bool
    """
    if not compound_name:
        return compound_name, None, False

    name = str(compound_name)
    chirality = None

    for pattern, tag in _CHIRAL_PREFIXES:
        m = re.search(pattern, name, re.IGNORECASE)
        if m:
            chirality = tag
            # Strip the chirality prefix from base name
            name = name[: m.start()] + name[m.end() :]
            break

    return name.strip(), chirality, chirality is not None


def strip_salt(compound_name):
    """Strip salt/counterion suffix from a compound name.

    Returns (base_name, salt_form).
    """
    if not compound_name:
        return compound_name, None

    m = _SALT_SUFFIX_RE.search(compound_name)
    if m:
        base = compound_name[: m.start()].strip()
        salt = m.group(0).strip()
        return base, salt
    return compound_name.strip(), None


def resolve_chiral_cid(base_name, chirality_tag, cid_map=None):
    """Resolve a chiral compound to the correct PubChem CID.

    cid_map: dict of {(base_name, chirality): cid} mapping.
    Returns (cid, resolution_note).
    """
    if not chirality_tag or not cid_map:
        return None, "no_chirality_mapping_available"

    key = (base_name.upper(), chirality_tag.upper())
    cid = cid_map.get(key)
    if cid:
        return cid, f"resolved_{chirality_tag}_isomer"

    return None, f"{chirality_tag}_isomer_not_in_mapping"


# Known compounds keyed by CID for structure gate checks.
_KNOWN_COMPOUNDS = {}  # populated from seed data


def load_known_compounds(cur):
    """Load known compounds from substances table into local cache."""
    cur.execute("SELECT id, name, cid, smiles, mw FROM substances WHERE cid IS NOT NULL")
    for sid, name, cid, smiles, mw in cur:
        if cid:
            _KNOWN_COMPOUNDS[cid] = {"name": name, "smiles": smiles, "mw": mw, "id": sid}
            if name:
                _KNOWN_COMPOUNDS[name.upper()] = {"cid": cid, "smiles": smiles, "mw": mw}


def validate_compound_structure(compound_name, reported_smiles=None, resolved_cid=None):
    """Validate a compound's structural identity.

    Checks:
      1. If resolved_cid is known, verify name matches
      2. If SMILES is reported, check it matches the known SMILES
      3. Check for chirality/salt that might affect resolution

    Returns (is_valid, flags, corrected_cid).
    """
    flags = []
    corrected_cid = resolved_cid

    if not compound_name:
        return False, ["missing_compound_name"], None

    base_name, salt = strip_salt(compound_name)
    base_name, chiral_tag, is_chiral = detect_chirality(base_name)

    # Check for resolved CID
    if resolved_cid:
        known = _KNOWN_COMPOUNDS.get(resolved_cid)
        if known:
            known_name = known.get("name", "").upper()
            if known_name and known_name != compound_name.upper() and known_name != base_name.upper():
                flags.append(f"name_mismatch: compound_name='{compound_name}' != known='{known_name}'")

        if reported_smiles and known and known.get("smiles"):
            if reported_smiles != known["smiles"] and reported_smiles != known["smiles"].replace("\\", ""):
                flags.append("smiles_mismatch")

    # Check for unidentified chirality
    if is_chiral and not chiral_tag:
        flags.append("unresolved_chirality_possible_mixture")

    # Check for salt affecting MW
    if salt:
        flags.append(f"salt_form: {salt}")

    is_valid = len([f for f in flags if "mismatch" in f]) == 0
    return is_valid, flags, corrected_cid
