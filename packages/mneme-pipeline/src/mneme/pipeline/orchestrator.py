"""
MNEME - Pipeline orchestrator.
Ties together: fetch -> extract -> llm_label -> create_assays -> resolve -> validate -> promote.
"""

import argparse
import os

from mneme.db import (
    get_conn,
    insert_activity_property,
    insert_extraction,
    upsert_assay,
    upsert_file,
    upsert_paper,
)

from .extract import extract_tables
from .fetch import classify_file_type, fetch_doi_metadata, fetch_pmc, fetch_supplemental
from .llm_extract import process_table as llm_process_table
from .prose_miner import extract_from_text
from .resolve import batch_resolve
from .validate import process_extractions

# Mapping from metric type → method type
METRIC_TO_METHOD = {
    "Ki": "binding",
    "Kd": "binding",
    "Ka": "binding",
    "Kb": "binding",
    "pKi": "binding",
    "pKd": "binding",
    "IC50": "binding",  # could be functional too, but displacement IC50s are binding
    "pIC50": "binding",
    "EC50": "functional",
    "pEC50": "functional",
    "Emax": "functional",
    "Efficacy": "functional",
    "%inhibition": "functional",
    "%stimulation": "functional",
    "Potency": "functional",
    "GTPγS": "functional",
    "cAMP": "functional",
    "IP1": "functional",
    "β-arrestin": "functional",
    "Tango": "functional",
    "BRET": "functional",
    "NanoBRET": "functional",
    "FLIPR": "functional",
    "logP": "adme",
    "logD": "adme",
    "solubility": "adme",
    "permeability": "adme",
    "hepatocyte": "adme",
}


def _infer_method_type(metric_type, pathway=None):
    """Infer the method type from metric type and pathway.

    Returns (method_type, flags).
    method_type: 'binding', 'functional', 'adme', 'toxicity', 'other', or None for ambiguous
    flags: list of warnings
    """
    mt = metric_type.lower()
    flags = []

    # Deterministic: Ki/Kd/Ka are always binding
    if mt in ("ki", "kd", "ka", "pki", "pkd"):
        return "binding", flags

    # IC50 is ambiguous — could be binding or functional
    if mt in ("ic50", "pic50"):
        if pathway and pathway.lower() in (
            "gi/o",
            "gs",
            "gq/11",
            "g12/13",
            "beta-arrestin",
            "beta-arrestin1",
            "beta-arrestin2",
        ):
            return "functional", flags
        # Ambiguous — flag for review
        flags.append("ambiguous_IC50_could_be_binding_or_functional")
        return None, flags  # None = ambiguous, needs human review

    # EC50 with pathway → functional
    if pathway and pathway.lower() in (
        "gi/o",
        "gs",
        "gq/11",
        "g12/13",
        "beta-arrestin",
        "beta-arrestin1",
        "beta-arrestin2",
    ):
        return "functional", flags

    if mt in ("ec50", "pec50", "emax", "efficacy"):
        return "functional", flags

    if mt in ("logp", "logd", "solubility", "permeability"):
        return "adme", flags

    return "other", flags


def _normalize_pathway(text):
    """Normalize pathway text to controlled values."""
    if not text:
        return None
    t = text.lower().strip()
    if t in ("gi/o", "gi", "go", "g_i", "g_o", "campi", "cAMP inhibition"):
        return "Gi/o"
    if t in ("gs", "g_s", "camp", "cAMP"):
        return "Gs"
    if t in ("gq", "gq/11", "g_11", "g_11", "ip1", "ip-1", "PLC"):
        return "Gq/11"
    if t in ("g12", "g12/13"):
        return "G12/13"
    if t in ("beta-arrestin", "β-arrestin", "beta-arrestin1", "β-arrestin1", "βarr1"):
        return "β-arrestin1"
    if t in ("beta-arrestin2", "β-arrestin2", "βarr2", "βarr"):
        return "β-arrestin2"
    if t in ("beta-arrestin (pan)", "β-arrestin (pan)"):
        return "β-arrestin (non-specific)"
    return text


def _normalize_action_type(text):
    """Normalize action type to controlled values."""
    if not text:
        return None
    t = text.lower().strip()
    if t in ("agonist", "agon"):
        return "agonist"
    if t in ("antagonist", "antag", "blocker"):
        return "antagonist"
    if t in ("inverse agonist", "inverse agon"):
        return "inverse agonist"
    if t in ("partial agonist", "partial agon"):
        return "partial agonist"
    if t in ("biased agonist", "functionally selective"):
        return "biased agonist"
    if t in ("allosteric modulator", "allosteric"):
        return "allosteric modulator"
    if t in ("pam", "positive allosteric modulator"):
        return "positive allosteric modulator"
    if t in ("nam", "negative allosteric modulator"):
        return "negative allosteric modulator"
    if t in ("binder", "ligand", "binding agent"):
        return "binder"
    return text


def run_pipeline(doi=None, pmid=None, file_path=None, dry_run=False, llm_endpoint=None, llm_model=None):
    """Run the full MNEME pipeline for a paper."""
    print(f"\n{'=' * 60}")
    print("MNEME Pipeline")

    metadata = {}
    if doi:
        print(f"DOI: {doi}")
        metadata = fetch_doi_metadata(doi) or {}
        if metadata:
            print(f"  Title: {metadata.get('title', '')[:80]}")
            print(f"  Journal: {metadata.get('journal', '')}")
            print(f"  Year: {metadata.get('year', '')}")

    source_doi = doi or ""

    if not dry_run:
        paper_id = upsert_paper(
            doi=doi,
            pmid=pmid,
            title=metadata.get("title") if doi else None,
            journal=metadata.get("journal") if doi else None,
            year=metadata.get("year") if doi else None,
            authors=metadata.get("authors") if doi else None,
        )
        print(f"  Paper ID: {paper_id}")
    else:
        paper_id = -1

    # 2. Acquire files
    acquired_files = []
    if file_path:
        if not os.path.exists(file_path):
            print(f"  ERROR: File not found: {file_path}")
            return
        acquired_files.append((file_path, "pdf", "main"))
    elif doi:
        print("  Fetching paper from PMC...")
        pdf_path, pdf_hash, pdf_type = fetch_pmc(doi=doi, pmid=pmid)
        if pdf_path:
            acquired_files.append((pdf_path, pdf_type, "main"))
            print(f"  Downloaded: {pdf_path}")
        else:
            print("  No OA PDF available")

        print("  Fetching supplemental files...")
        supp_files = fetch_supplemental(doi, paper_id if not dry_run else None)
        for path, sha, ext in supp_files:
            ftype = classify_file_type(ext, os.path.basename(path))
            if ftype in ("xlsx_table", "csv"):
                acquired_files.append((path, ftype, "supplemental"))
                print(f"  Supplemental: {path}")
        if not supp_files:
            print("  No supplemental files found")

    if not acquired_files:
        print("  No files to process")
        return

    # 3. Register files + extract tables
    all_extractions = []
    for file_path, file_type, file_role in acquired_files:
        print(f"\n  Processing: {os.path.basename(file_path)} ({file_type})")

        if not dry_run:
            file_id = upsert_file(
                paper_id=paper_id,
                file_type=file_type,
                file_role=file_role,
                local_path=file_path,
            )
        else:
            file_id = None

        print("  Extracting tables...")
        tables = extract_tables(file_path)

        if not tables:
            print("    No tables found")
            continue

        for table in tables:
            rows = table.get("rows", [])
            headers = table.get("headers", [])
            if not rows:
                continue
            print(
                f"    Table {table.get('table_index', 0) + 1}: {len(rows)} rows, {len(headers)} cols [method: {table.get('method', '?')}]"
            )

            llm_extractions = llm_process_table(
                table,
                endpoint_url=llm_endpoint,
                model=llm_model,
                dry_run=dry_run,
            )
            if not llm_extractions:
                print("      No extractions from LLM")
                continue

            print(f"      LLM returned {len(llm_extractions)} extraction(s)")

            for ext_item in llm_extractions:
                if not dry_run:
                    # Infer method type from metric + pathway
                    metric_type = ext_item.get("metric_type", "Ki")
                    pathway_raw = ext_item.get("pathway_original")
                    pathway = _normalize_pathway(pathway_raw)
                    action_raw = ext_item.get("action_type_original")
                    action_type = _normalize_action_type(action_raw)
                    method_type, method_flags = _infer_method_type(metric_type, pathway)

                    # Ambiguous assays default to the other method type.
                    assay_method = method_type if method_type else "other"
                    assay_id, is_new = upsert_assay(
                        paper_id=paper_id,
                        method_type=assay_method,
                        source=source_doi or "manual",
                        action_type=action_type,
                        signaling_pathway=pathway,
                        organism=ext_item.get("species_original", "human"),
                    )

                    db_id = insert_extraction(
                        paper_id=paper_id,
                        compound_original=ext_item["compound_original"],
                        target_original=ext_item["target_original"],
                        metric_type=metric_type,
                        relation=ext_item.get("relation"),
                        value_original=ext_item.get("value_original"),
                        unit_original=ext_item.get("unit_original", ""),
                        action_type_original=action_raw,
                        pathway_original=pathway_raw,
                        species_original=ext_item.get("species_original"),
                        value_nm=ext_item.get("value_nm"),
                        pki_value=ext_item.get("pki_value"),
                        extraction_method=table.get("method", "table"),
                        file_id=file_id,
                        assay_id=assay_id,
                        source_location=(
                            f"page_{table.get('page', 0)}_table_{table.get('table_index', 0)}"
                            if table.get("page") is not None
                            else None
                        ),
                        footnote=ext_item.get("footnote"),
                        llm_model=llm_model,
                        raw_llm_response=ext_item.get("raw_llm_response"),
                    )
                    ext_item["db_id"] = db_id
                    ext_item["assay_id"] = assay_id

                    # Insert activity properties (Emax, Hill slope, etc.)
                    for prop_name, prop_data in ext_item.get("activity_properties", {}).items():
                        insert_activity_property(
                            extraction_id=db_id,
                            property_type=prop_data["property_type"],
                            value=prop_data.get("value"),
                            units=prop_data.get("units"),
                        )
                else:
                    ext_item["db_id"] = None
                    ext_item["assay_id"] = None

                all_extractions.append(ext_item)

    # 3b. Prose mining — extract affinity values from body text
    print("\n  Mining body text for affinity statements...")
    pdf_text_path = None
    for fp, ft, fr in acquired_files:
        if ft == "pdf" and fr == "main":
            pdf_text_path = fp
            break
    if pdf_text_path and not dry_run:
        try:
            # Extract text from PDF using pdfplumber
            import pdfplumber

            full_text = ""
            with pdfplumber.open(pdf_text_path) as pdf:
                for page in pdf.pages:
                    text = page.extract_text()
                    if text:
                        full_text += text + "\n"
            if full_text.strip():
                prose_extractions = extract_from_text(full_text)
                print(f"  Found {len(prose_extractions)} affinity statements in body text")
                for ext_item in prose_extractions:
                    if not ext_item.get("value_original"):
                        continue  # skip inactive-only entries for now
                    # Insert as extractions
                    db_id = insert_extraction(
                        paper_id=paper_id,
                        compound_original=ext_item["compound_original"],
                        target_original=ext_item["target_original"],
                        metric_type=ext_item["metric_type"],
                        value_original=ext_item.get("value_original"),
                        unit_original=ext_item.get("unit_original", ""),
                        action_type_original=ext_item.get("action_type_original"),
                        value_nm=None,
                        pki_value=None,
                        extraction_method=ext_item.get("extraction_method", "prose_mining"),
                        footnote=ext_item.get("footnote"),
                    )
                    ext_item["db_id"] = db_id
                    ext_item["assay_id"] = None
                    all_extractions.append(ext_item)
            else:
                print("  PDF text extraction returned empty content")
        except Exception as e:
            print(f"  Prose mining skipped: {e}")
    else:
        print("  No text to mine (dry run or no PDF)")

    print(f"\n  Total extractions (tables + prose): {len(all_extractions)}")

    if dry_run:
        print("\n  [DRY RUN — no DB writes]")
        print("  First 3 extractions:")
        for ext in all_extractions[:3]:
            print(
                f"    {ext.get('compound_original', '')} -> {ext.get('target_original', '')} "
                f"[{ext.get('metric_type')}: {ext.get('value_original')} {ext.get('unit_original')}]"
                f"{' [' + ext.get('pathway_original', '') + ']' if ext.get('pathway_original') else ''}"
                f"{' [' + ext.get('action_type_original', '') + ']' if ext.get('action_type_original') else ''}"
            )
        return

    # 4. Resolve entities
    print("\n  Resolving compounds and targets...")
    r_conn = get_conn()
    r_cur = r_conn.cursor()
    resolved, total = batch_resolve(r_conn, r_cur, paper_id, all_extractions)
    r_cur.close()
    r_conn.close()
    print(f"  Resolved {resolved}/{total} targets to UniProt IDs")

    # 5. Validate and promote to measurements
    print("\n  Validating and promoting...")
    promoted, flagged, failed = process_extractions(paper_id, all_extractions)
    print(f"  Promoted: {promoted} (inserted as canonical measurements)")
    print(f"  Flagged:  {flagged}")
    print(f"  Failed:   {failed}")

    # 6. Update paper status
    conn = get_conn()
    cur = conn.cursor()
    status = "complete" if promoted > 0 else "partial" if len(all_extractions) > 0 else "failed"
    cur.execute(
        "UPDATE papers SET extraction_status = %s, updated_at = now() WHERE id = %s",
        (status, paper_id),
    )
    conn.commit()
    cur.close()
    conn.close()

    print(f"\n  Pipeline status: {status}")
    print("  Done.")


def main():
    parser = argparse.ArgumentParser(description="MNEME Affinity Extraction Pipeline")
    parser.add_argument("--doi", help="DOI of paper to process")
    parser.add_argument("--pmid", help="PMID of paper to process")
    parser.add_argument("--file", help="Local PDF/XLSX file to process")
    parser.add_argument("--dry-run", action="store_true", help="Test extraction without DB writes")
    parser.add_argument("--llm-endpoint", help="LLM API endpoint URL")
    parser.add_argument("--llm-model", help="LLM model name")
    args = parser.parse_args()

    run_pipeline(
        doi=args.doi,
        pmid=args.pmid,
        file_path=args.file,
        dry_run=args.dry_run,
        llm_endpoint=args.llm_endpoint,
        llm_model=args.llm_model,
    )


if __name__ == "__main__":
    main()
