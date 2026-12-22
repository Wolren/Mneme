"""Study identity and source URLs stay stable across aggregators."""

from mneme.core.provenance import normalize_doi, normalize_pmid, source_url_for, study_key_for


def test_normalize_doi_removes_url_prefix_case_and_trailing_punctuation():
    assert normalize_doi("https://doi.org/10.1000/ABC.") == "10.1000/abc"
    assert normalize_doi("doi: 10.1000/XYZ;") == "10.1000/xyz"
    assert normalize_doi(None) == ""


def test_normalize_pmid_reads_leading_digits():
    assert normalize_pmid(" 12345678 ") == "12345678"
    assert normalize_pmid("12345678, 87654321") == "12345678"
    assert normalize_pmid("") == ""


def test_study_key_groups_same_doi_across_aggregators():
    bindingdb = study_key_for("bindingdb", "b-1", doi="https://doi.org/10.1/ABC.")
    chembl = study_key_for("chembl", "c-2", doi="10.1/abc")
    assert bindingdb == chembl == "doi:10.1/abc"


def test_study_key_uses_pmid_then_source_record_and_keeps_wikipedia_separate():
    assert study_key_for("bindingdb", "b-1", pmid="123") == "pmid:123"
    assert study_key_for("gtopdb", "g-1") == "source:gtopdb:g-1"
    assert study_key_for("wikipedia", "w-1") == "source:wikipedia:w-1"


def test_source_url_prefers_explicit_url_then_doi_then_pmid():
    assert (
        source_url_for("wikipedia", "w-1", url="https://en.wikipedia.org/?oldid=1")
        == "https://en.wikipedia.org/?oldid=1"
    )
    assert source_url_for("bindingdb", "b-1", doi="10.1/abc", pmid="123") == "https://doi.org/10.1/abc"
    assert source_url_for("bindingdb", "b-1", pmid="123") == "https://pubmed.ncbi.nlm.nih.gov/123/"
    assert source_url_for("gtopdb", "g-1") is None
