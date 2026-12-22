"""
MNEME - Entity resolution stage.
Resolves compound names to PubChem CIDs and target names to UniProt IDs.
"""

from mneme.core.compound_dict import resolve_name_to_cid
from mneme.core.target_dict import load_targets, match_target_by_regex, resolve_target
from mneme.db import get_conn


def _ensure_substance(conn, cur, name, cid=None):
    """Insert a substance row if it doesn't exist. Returns substance_id."""
    if cid:
        # Check if we already have this CID
        cur.execute("SELECT id FROM substances WHERE cid = %s", (cid,))
        row = cur.fetchone()
        if row:
            return row[0]

    # Check by exact name
    cur.execute("SELECT id FROM substances WHERE name = %s", (name,))
    row = cur.fetchone()
    if row:
        return row[0]

    # Create new substance entry
    substance_id = f"mneme:{name.lower().replace(' ', '_')}"
    cur.execute(
        """INSERT INTO substances (id, name, cid, source)
           VALUES (%s, %s, %s, 'extracted')
           ON CONFLICT (id) DO UPDATE SET
               cid = COALESCE(EXCLUDED.cid, substances.cid),
               name = EXCLUDED.name
           RETURNING id""",
        (substance_id, name, cid),
    )
    return cur.fetchone()[0]


def resolve_extractions(paper_id, extractions, db_config=None):
    """Resolve compound and target references for a batch of extractions.

    Returns (resolved_count, total_count) for auditing.
    """
    conn = get_conn()
    cur = conn.cursor()

    # Load target dictionary
    load_targets(cur)

    total = len(extractions)
    resolved = 0

    for ext in extractions:
        compound_name = ext.get("compound_original", "")
        target_text = ext.get("target_original", "")
        cid = ext.get("resolved_cid")

        # Resolve compound
        if not cid:
            cid = resolve_name_to_cid(compound_name)

        substance_id = _ensure_substance(conn, cur, compound_name, cid)

        # Resolve target
        target_id = match_target_by_regex(target_text)
        if not target_id:
            target_id, score, _ = resolve_target(target_text)
        else:
            score = 100

        # Update extraction with resolved IDs
        cur.execute(
            """UPDATE extractions SET
               resolved_substance_id = %s,
               resolved_target_id = %s
               WHERE id = %s""",
            (substance_id, target_id, ext.get("db_id")),
        )
        if target_id:
            resolved += 1

        ext["resolved_substance_id"] = substance_id
        ext["resolved_target_id"] = target_id
        ext["target_match_score"] = score

    conn.commit()
    cur.close()
    conn.close()
    return resolved, total


def batch_resolve(conn, cur, paper_id, extractions):
    """Batch resolve extractions in-place (uses existing connection)."""
    load_targets(cur)
    resolved = 0

    for ext in extractions:
        compound_name = ext.get("compound_original", "")
        target_text = ext.get("target_original", "")
        cid = ext.get("resolved_cid")

        if not cid:
            cid = resolve_name_to_cid(compound_name)

        substance_id = _ensure_substance(conn, cur, compound_name, cid)
        target_id = match_target_by_regex(target_text)
        if not target_id:
            target_id, score, _ = resolve_target(target_text)
        else:
            score = 100

        cur.execute(
            """UPDATE extractions SET
               resolved_substance_id = %s,
               resolved_target_id = %s
               WHERE id = %s""",
            (substance_id, target_id, ext.get("db_id")),
        )
        if target_id:
            resolved += 1

        ext["resolved_substance_id"] = substance_id
        ext["resolved_target_id"] = target_id
        ext["target_match_score"] = score

    return resolved, len(extractions)
