"""Deterministic PDF table extraction behind the shared observation contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import DatasetRecord
from .profiles import get_profile
from .tabular import (
    MiningResult,
    _cell_text,
    _header_key,
    observations_from_table,
    prepare_mapping,
    sha256_bytes,
    sha256_file,
)

PDF_PARSER_VERSION = "pdf-1.0.0"


def extract_pdf_tables(path: Path) -> list[dict[str, Any]]:
    """Extract table grids with one-based page numbers using pdfplumber."""
    import pdfplumber

    tables: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            for table_index, table in enumerate(page.extract_tables() or []):
                if not table or len(table) < 2:
                    continue
                headers = [_cell_text(cell) for cell in table[0]]
                if not any(headers):
                    continue
                rows = [[_cell_text(cell) for cell in row] for row in table[1:]]
                tables.append(
                    {
                        "page": page_number,
                        "table_index": table_index,
                        "method": "pdfplumber",
                        "headers": headers,
                        "rows": rows,
                    }
                )
    return tables


def _matches_filter(value: int, selected: Any) -> bool:
    if selected is None:
        return True
    if isinstance(selected, list):
        return value in [int(item) for item in selected]
    return value == int(selected)


def mine_pdf_tables(
    input_path: str | Path,
    mapping_path: str | Path,
    *,
    title: str | None = None,
    doi: str | None = None,
    pmid: str | None = None,
) -> MiningResult:
    """Extract observations from tables in a PDF using an explicit column mapping."""
    source_path = Path(input_path)
    mapping_file = Path(mapping_path)
    mapping_bytes = mapping_file.read_bytes()
    mapping = json.loads(mapping_bytes.decode("utf-8"))
    profile = get_profile(str(mapping.get("profile")))
    columns, _defaults, _context_columns = prepare_mapping(mapping, profile)
    source_sha = sha256_file(source_path)
    mapping_sha = sha256_bytes(mapping_bytes)
    dataset_id = (
        "ds_"
        + sha256_bytes(f"{source_sha}|{mapping_sha}|{profile.name}|{profile.version}|{PDF_PARSER_VERSION}".encode())[
            :16
        ]
    )

    selected_tables: list[dict[str, Any]] = []
    for table in extract_pdf_tables(source_path):
        if not _matches_filter(table["page"], mapping.get("page")):
            continue
        if not _matches_filter(table["table_index"], mapping.get("table_index")):
            continue
        header_keys = {_header_key(header) for header in table["headers"]}
        if any(_header_key(header) not in header_keys for header in columns.values()):
            continue
        selected_tables.append(table)
    if not selected_tables:
        raise ValueError(f"no tables in {source_path.name} match the mapped headers and filters")

    all_observations = []
    all_skipped = []
    for table in selected_tables:
        sheet = f"page-{table['page']}-table-{table['table_index']}"
        rows = []
        for row_number, values in enumerate(table["rows"], start=2):
            if not any(value.strip() for value in values):
                continue
            rows.append((sheet, row_number, values))
        observations, skipped = observations_from_table(
            profile,
            mapping,
            table["headers"],
            rows,
            dataset_id=dataset_id,
            source_filename=source_path.name,
            source_sha256=source_sha,
            sheet_extra={
                sheet: {
                    "page": table["page"],
                    "table_index": table["table_index"],
                    "method": table["method"],
                }
            },
        )
        all_observations.extend(observations)
        all_skipped.extend(skipped)
    all_observations.sort(key=lambda item: item.observation_id)
    all_skipped.sort(key=lambda item: (item["sheet"], item["row"], item["reason"]))
    dataset = DatasetRecord(
        dataset_id=dataset_id,
        title=title or source_path.stem,
        study_type=profile.study_type,
        profile_name=profile.name,
        profile_version=profile.version,
        parser_version=PDF_PARSER_VERSION,
        source_filename=source_path.name,
        source_sha256=source_sha,
        source_path=str(source_path.resolve()),
        mapping_sha256=mapping_sha,
        doi=doi,
        pmid=pmid,
    )
    return MiningResult(dataset=dataset, observations=all_observations, skipped=all_skipped)
