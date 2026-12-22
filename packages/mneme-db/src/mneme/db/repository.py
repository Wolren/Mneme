"""
MNEME - Database connection and query helpers.
"""

from .config import get_conn


def upsert_paper(doi=None, pmid=None, title=None, journal=None, year=None, authors=None):
    """Insert or update a paper record."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO papers (doi, pmid, title, journal, year, authors)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (doi) DO UPDATE SET
               pmid = COALESCE(EXCLUDED.pmid, papers.pmid),
               title = COALESCE(EXCLUDED.title, papers.title),
               journal = COALESCE(EXCLUDED.journal, papers.journal),
               year = COALESCE(EXCLUDED.year, papers.year),
               authors = COALESCE(EXCLUDED.authors, papers.authors),
               updated_at = now()
           RETURNING id""",
        (doi, pmid, title, journal, year, authors),
    )
    paper_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return paper_id


def upsert_file(paper_id, file_type, file_role, local_path, original_url=None, sha256=None, page_count=None):
    """Register a downloaded file."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO files (paper_id, file_type, file_role, original_url, local_path, sha256, page_count)
           VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (sha256) DO NOTHING
           RETURNING id""",
        (paper_id, file_type, file_role, original_url, local_path, sha256, page_count),
    )
    row = cur.fetchone()
    file_id = row[0] if row else None
    conn.commit()
    cur.close()
    conn.close()
    return file_id


def upsert_assay(
    paper_id,
    method_type,
    source,
    source_id=None,
    assay_category=None,
    readout_technology=None,
    action_type=None,
    signaling_pathway=None,
    cell_type=None,
    tissue=None,
    subcellular_fraction=None,
    organism="human",
    radioligand=None,
    radioligand_concentration=None,
    incubation_time=None,
    incubation_temp=None,
    assay_description=None,
    confidence="medium",
):
    """Insert or find an assay row.

    Returns (assay_id, created_flag).
    """
    conn = get_conn()
    cur = conn.cursor()

    # Try to find existing assay with matching signature
    cur.execute(
        """SELECT id FROM assays
           WHERE paper_id = %s
             AND method_type = %s
             AND COALESCE(signaling_pathway, '') = COALESCE(%s, '')
             AND COALESCE(action_type, '') = COALESCE(%s, '')
           LIMIT 1""",
        (paper_id, method_type, signaling_pathway, action_type),
    )
    row = cur.fetchone()
    if row:
        cur.close()
        conn.close()
        return row[0], False

    # Create new assay
    cur.execute(
        """INSERT INTO assays
           (paper_id, method_type, source, source_id, assay_category, readout_technology,
            action_type, signaling_pathway, cell_type, tissue, subcellular_fraction,
            organism, radioligand, radioligand_concentration,
            incubation_time, incubation_temp, assay_description, confidence)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           RETURNING id""",
        (
            paper_id,
            method_type,
            source,
            source_id,
            assay_category,
            readout_technology,
            action_type,
            signaling_pathway,
            cell_type,
            tissue,
            subcellular_fraction,
            organism,
            radioligand,
            radioligand_concentration,
            incubation_time,
            incubation_temp,
            assay_description,
            confidence,
        ),
    )
    assay_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return assay_id, True


def insert_extraction(
    paper_id,
    compound_original,
    target_original,
    metric_type,
    value_original,
    unit_original,
    value_nm,
    pki_value,
    extraction_method,
    file_id=None,
    assay_id=None,
    relation=None,
    action_type_original=None,
    pathway_original=None,
    species_original=None,
    tissue_original=None,
    source_location=None,
    footnote=None,
    llm_model=None,
    raw_llm_response=None,
):
    """Insert a raw extraction row."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO extractions
           (paper_id, file_id, assay_id, compound_original, target_original,
            metric_type, relation, value_original, unit_original,
            action_type_original, pathway_original, species_original, tissue_original,
            value_nm, pki_value, extraction_method, source_location,
            footnote, llm_model, raw_llm_response)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s, %s, %s)
           RETURNING id""",
        (
            paper_id,
            file_id,
            assay_id,
            compound_original,
            target_original,
            metric_type,
            relation,
            value_original,
            unit_original,
            action_type_original,
            pathway_original,
            species_original,
            tissue_original,
            value_nm,
            pki_value,
            extraction_method,
            source_location,
            footnote,
            llm_model,
            raw_llm_response,
        ),
    )
    ext_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return ext_id


def insert_activity_property(extraction_id, property_type, value=None, units=None, relation=None, text_value=None):
    """Insert an activity property (Emax, Hill slope, etc.)."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO activity_properties
           (extraction_id, property_type, value, units, relation, text_value)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (extraction_id, property_type) DO UPDATE SET
               value = COALESCE(EXCLUDED.value, activity_properties.value),
               units = COALESCE(EXCLUDED.units, activity_properties.units),
               text_value = COALESCE(EXCLUDED.text_value, activity_properties.text_value)
           RETURNING id""",
        (extraction_id, property_type, value, units, relation, text_value),
    )
    prop_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return prop_id


def update_extraction_resolution(extraction_id, substance_id, target_id, confidence="auto"):
    """Update entity resolution on an extraction row."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "UPDATE extractions SET resolved_substance_id = %s, resolved_target_id = %s, confidence = %s WHERE id = %s",
        (substance_id, target_id, confidence, extraction_id),
    )
    conn.commit()
    cur.close()
    conn.close()


def close_conn(conn):
    if conn:
        conn.close()
