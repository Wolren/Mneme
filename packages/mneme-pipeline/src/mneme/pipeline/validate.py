"""
MNEME - Validation and measurement insertion stage.
Applies validation gates and promotes extractions to canonical measurements.
"""

from mneme.core.normalizer import compute_pki, convert_to_nm, flag_near_boundary, sanitize, validate_value
from mneme.core.provenance import source_url_for, study_key_for
from mneme.db import get_conn


def _load_validation_rules(cur):
    """Load validation rules into a lookup dict."""
    rules = {}
    cur.execute("SELECT target_id, metric_type, pathway, min_nm, max_nm FROM validation_rules")
    for tid, metric, pathway, min_nm, max_nm in cur:
        key = (tid, metric, pathway)
        rules[key] = {"min_nm": min_nm, "max_nm": max_nm}
    return rules


def process_extractions(paper_id, extractions):
    """Run validation and insert measurements for a batch of extractions.

    Returns (promoted, flagged, failed).
    """
    conn = get_conn()
    cur = conn.cursor()
    rules = _load_validation_rules(cur)

    # Get source DOI from paper record
    cur.execute("SELECT doi, pmid FROM papers WHERE id = %s", (paper_id,))
    paper_row = cur.fetchone()
    paper_doi = paper_row[0] if paper_row else None
    paper_pmid = paper_row[1] if paper_row else None
    source = paper_doi or paper_pmid or f"mneme:{paper_id}"
    pmid = paper_pmid or ""
    doi = paper_doi or ""

    promoted = 0
    flagged = 0
    failed = 0

    for ext in extractions:
        db_id = ext.get("db_id")
        if not db_id:
            continue

        # Skip entries without a resolvable compound name
        compound_name = ext.get("compound_original", "")
        if not compound_name or compound_name == "unknown":
            cur.execute(
                "UPDATE extractions SET confidence = 'failed' WHERE id = %s",
                (db_id,),
            )
            failed += 1
            continue

        # Get metric type for log detection
        metric_type = ext.get("metric_type", "Ki")

        # Normalise raw text before converting to nM.
        raw_val = ext.get("value_original")
        raw_unit = ext.get("unit_original")

        # If value is still a string, sanitize it
        if isinstance(raw_val, str):
            s = sanitize(raw_val)
            if s["is_missing"]:
                cur.execute(
                    "UPDATE extractions SET confidence = 'failed' WHERE id = %s",
                    (db_id,),
                )
                failed += 1
                continue
            sanitized_val = s["value"]
            # Use sanitized unit if none was provided
            if not raw_unit and s["unit"]:
                raw_unit = s["unit"]
            # Sanitizer found a relation not already extracted
            if not ext.get("relation") and s["relation"]:
                ext["relation"] = s["relation"]
            # Sanitizer found a metric hint
            if s["metric_hint"] and not metric_type:
                metric_type = s["metric_hint"]
        else:
            sanitized_val = raw_val

        # Convert to nM
        value_nm, conv_ok, relation_hint, conv_flags = convert_to_nm(
            sanitized_val,
            raw_unit,
            metric_type=metric_type,
        )
        # Update relation from conversion if not already set
        existing_relation = ext.get("relation")
        relation = existing_relation or relation_hint

        if not conv_ok or value_nm is None:
            cur.execute(
                "UPDATE extractions SET confidence = 'failed' WHERE id = %s",
                (db_id,),
            )
            failed += 1
            continue

        # Update extraction with converted value and relation
        pki = compute_pki(value_nm)
        cur.execute(
            """UPDATE extractions SET value_nm = %s, pki_value = %s, relation = COALESCE(%s, relation) WHERE id = %s""",
            (value_nm, pki, relation, db_id),
        )

        # Run validation
        target_id = ext.get("resolved_target_id")
        metric_type = ext.get("metric_type", "Ki")
        pathway = ext.get("pathway_original")  # may be None (binding assays)

        # Look up validation rule — try pathway-specific first, then generic
        target_info = (
            rules.get((target_id, metric_type, pathway)) if (target_id, metric_type, pathway) in rules else None
        )
        if not target_info and target_id:
            target_info = rules.get((target_id, metric_type, None))
        # Fall back to generic metric-level rule
        if not target_info:
            for (tid, metric, pw), info in rules.items():
                if metric == metric_type and metric != "Ki":
                    # Use first non-Ki rule as generic
                    target_info = info
                    break

        is_valid, val_flags = validate_value(value_nm, metric_type, target_info)

        # Additional boundary checks
        boundary_flags = flag_near_boundary(value_nm, metric_type)
        all_flags = conv_flags + val_flags + boundary_flags

        # Determine confidence
        if not is_valid:
            confidence = "flagged"
        elif all_flags:
            confidence = "low"
        elif ext.get("resolved_target_id") and ext.get("resolved_substance_id"):
            confidence = "high"
        else:
            confidence = "medium"

        cur.execute(
            "UPDATE extractions SET confidence = %s WHERE id = %s",
            (confidence, db_id),
        )

        # Create extraction audit entry
        cur.execute(
            """INSERT INTO extraction_audit
               (extraction_id, status, flagged_reason)
               VALUES (%s, %s, %s)""",
            (db_id, confidence, "; ".join(all_flags) if all_flags else None),
        )

        # Extract action_type and pathway for canonical measurement
        action_type = ext.get("action_type_original") or None
        signaling_pathway = ext.get("pathway_original") or None
        assay_id = ext.get("assay_id")

        # Promote to measurements with full source attribution
        substance_id = ext.get("resolved_substance_id")
        if confidence in ("high", "medium", "low") and target_id and substance_id:
            source_priority = 3 if confidence == "high" else 5
            source_record_id = f"extraction:{db_id}"
            study_key = study_key_for(source, source_record_id, doi, pmid)
            source_url = source_url_for(source, source_record_id, doi, pmid)
            try:
                cur.execute(
                    """INSERT INTO measurements
                       (substance_id, target_id, assay_id, metric_type, value_nm, pki_value,
                        action_type, signaling_pathway,
                        species, tissue,
                        source, source_priority, pmid, doi, confidence,
                        source_record_id, study_key, source_url, evidence_tier)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                               %s, %s, %s, 'primary')
                       ON CONFLICT (source, source_record_id) WHERE source_record_id IS NOT NULL
                       DO UPDATE SET
                           value_nm = EXCLUDED.value_nm,
                           pki_value = EXCLUDED.pki_value,
                           confidence = EXCLUDED.confidence,
                           study_key = EXCLUDED.study_key,
                           source_url = COALESCE(EXCLUDED.source_url, measurements.source_url),
                           updated_at = now()""",
                    (
                        substance_id,
                        target_id,
                        assay_id,
                        metric_type,
                        value_nm,
                        pki,
                        action_type,
                        signaling_pathway,
                        ext.get("species_original", "human"),
                        ext.get("tissue_original"),
                        source,
                        source_priority,
                        pmid,
                        doi,
                        confidence,
                        source_record_id,
                        study_key,
                        source_url,
                    ),
                )
                promoted += 1
            except Exception as e:
                print(f"    Measurement insert error: {e}")
                failed += 1

        elif confidence == "flagged":
            flagged += 1

    conn.commit()
    cur.close()
    conn.close()
    return promoted, flagged, failed
