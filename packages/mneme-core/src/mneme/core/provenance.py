"""Stable study and source identifiers shared by ingestion and paper extraction."""

from __future__ import annotations

import re

_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)


def normalize_doi(value: str | None) -> str:
    """Normalize DOI text to a bare lowercase identifier without trailing punctuation."""
    text = _DOI_PREFIX.sub("", (value or "").strip())
    return text.rstrip(".,;").strip().lower()


def normalize_pmid(value: str | int | None) -> str:
    """Return the leading numeric PubMed identifier, or an empty string."""
    match = re.match(r"^\s*(\d+)", str(value or ""))
    return match.group(1) if match else ""


def study_key_for(
    source: str,
    source_record_id: str,
    doi: str | None = None,
    pmid: str | int | None = None,
) -> str:
    """Group the same study across aggregators by DOI or PMID, then source record."""
    if source == "wikipedia":
        return f"source:wikipedia:{source_record_id}"
    doi_key = normalize_doi(doi)
    if doi_key:
        return f"doi:{doi_key}"
    pmid_key = normalize_pmid(pmid)
    if pmid_key:
        return f"pmid:{pmid_key}"
    return f"source:{source}:{source_record_id}"


def source_url_for(
    source: str,
    source_record_id: str,
    doi: str | None = None,
    pmid: str | int | None = None,
    url: str | None = None,
) -> str | None:
    """Return a public link for a source record when one can be constructed."""
    if url:
        return url
    doi_key = normalize_doi(doi)
    if doi_key:
        return f"https://doi.org/{doi_key}"
    pmid_key = normalize_pmid(pmid)
    if pmid_key:
        return f"https://pubmed.ncbi.nlm.nih.gov/{pmid_key}/"
    return None
