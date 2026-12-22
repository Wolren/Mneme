"""
MNEME - Table extraction stage.
Tiered approach: camelot lattice -> camelot stream -> gmft (TATR) -> pdfplumber fallback.
"""

import json
import os

try:
    import camelot

    HAS_CAMELOT = True
except ImportError:
    HAS_CAMELOT = False

try:
    import pdfplumber

    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

try:
    from gmft.auto import AutoTableDetector, AutoTableFormatter

    HAS_GMFT = True
except ImportError:
    HAS_GMFT = False


def extract_tables(file_path, tiered=True):
    """Extract tables from a PDF using tiered approach.

    Returns list of dicts:
        {
            "method": str,          # extraction method used
            "table_index": int,     # page-local index
            "page": int,            # page number (0-indexed)
            "headers": list[str],   # column headers
            "rows": list[list],     # data rows as strings
            "raw": str,             # raw LLM input or debug info
        }
    """
    ext = os.path.splitext(file_path)[1].lower()

    if ext == ".xlsx":
        return _extract_xlsx(file_path)
    elif ext == ".csv":
        return _extract_csv(file_path)
    elif ext == ".pdf":
        return _extract_pdf(file_path, tiered)
    else:
        return []


def _extract_xlsx(file_path):
    """Extract tables from XLSX files using openpyxl."""
    import openpyxl

    tables = []
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows_data = []
        for row in ws.iter_rows(values_only=True):
            rows_data.append([str(c) if c is not None else "" for c in row])
        if rows_data:
            tables.append(
                {
                    "method": "xlsx",
                    "table_index": len(tables),
                    "page": 0,
                    "title": sheet_name,
                    "headers": rows_data[0] if rows_data else [],
                    "rows": rows_data[1:],
                    "raw": json.dumps({"sheet": sheet_name, "rows": rows_data}),
                }
            )
    wb.close()
    return tables


def _extract_csv(file_path):
    """Extract tables from CSV files."""
    import csv

    tables = []
    with open(file_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        rows = list(reader)
    if rows:
        tables.append(
            {
                "method": "csv",
                "table_index": 0,
                "page": 0,
                "headers": rows[0],
                "rows": rows[1:],
                "raw": json.dumps(rows),
            }
        )
    return tables


def _extract_pdf(file_path, tiered):
    """Extract tables from PDF using tiered approach."""
    tables = []

    # Tier 1: Camelot lattice (best for explicit grid lines)
    if HAS_CAMELOT and tiered:
        tables = _try_camelot(file_path, flavor="lattice")
        if tables:
            _tag_method(tables, "camelot_lattice")
            return tables

    # Tier 2: Camelot stream (for implicit grid / whitespace-separated)
    if HAS_CAMELOT and tiered:
        tables = _try_camelot(file_path, flavor="stream")
        if tables:
            _tag_method(tables, "camelot_stream")
            return tables

    # Tier 3: gmft (TATR deep learning)
    if HAS_GMFT:
        tables = _try_gmft(file_path)
        if tables:
            _tag_method(tables, "gmft_tatr")
            return tables

    # Tier 4: pdfplumber fallback (last resort)
    if HAS_PDFPLUMBER:
        tables = _try_pdfplumber(file_path)
        if tables:
            _tag_method(tables, "pdfplumber")
            return tables

    return []


def _try_camelot(file_path, flavor="lattice"):
    """Try extracting tables with camelot."""
    try:
        extracted = camelot.read_pdf(file_path, flavor=flavor, pages="all", suppress_stdout=True)
        if extracted.n > 0:
            tables = []
            for i, table in enumerate(extracted):
                rows = table.data
                tables.append(
                    {
                        "method": f"camelot_{flavor}",
                        "table_index": i,
                        "page": table.page,
                        "title": "",
                        "headers": rows[0] if rows else [],
                        "rows": rows[1:],
                        "raw": table.parsing_report,
                    }
                )
            return tables
    except Exception:
        pass
    return []


def _try_gmft(file_path):
    """Try extracting tables with gmft (TATR-based)."""
    try:
        detector = AutoTableDetector()
        formatter = AutoTableFormatter()
        tables = []
        with open(file_path, "rb") as f:
            data = f.read()
        from gmft.pdf_bindings import PyMuPDFIngestor

        ingestor = PyMuPDFIngestor.from_bytes(file_path, data)
        for page_idx, page in enumerate(ingestor):
            detected = detector.detect(page)
            for table_idx, ft in enumerate(detected):
                try:
                    formatted = formatter.extract(ft)
                    rows_data = formatted.data()
                    tables.append(
                        {
                            "method": "gmft_tatr",
                            "table_index": table_idx,
                            "page": page_idx,
                            "headers": rows_data[0] if rows_data else [],
                            "rows": rows_data[1:],
                            "raw": str(formatted),
                        }
                    )
                except Exception:
                    continue
        return tables
    except Exception:
        pass
    return []


def _try_pdfplumber(file_path):
    """Fallback: extract tables with pdfplumber."""
    tables = []
    try:
        with pdfplumber.open(file_path) as pdf:
            for page_idx, page in enumerate(pdf.pages):
                tbls = page.extract_tables()
                for table_idx, table in enumerate(tbls):
                    if table:
                        tables.append(
                            {
                                "method": "pdfplumber",
                                "table_index": table_idx,
                                "page": page_idx,
                                "headers": table[0] if table else [],
                                "rows": table[1:],
                                "raw": "",
                            }
                        )
    except Exception:
        pass
    return tables


def _tag_method(tables, method):
    for t in tables:
        t["method"] = method
