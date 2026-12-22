"""
MNEME - Paper acquisition stage.
Downloads papers from DOI/PMID via PMC and fetches supplemental files.
"""

import hashlib
import json
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from mneme.core.http import user_agent
from mneme.core.paths import data_dir


def _headers():
    return {"User-Agent": user_agent()}


def _main_dir():
    return data_dir() / "papers" / "main"


def _supp_dir():
    return data_dir() / "papers" / "supplemental"


def _fetch_url(url, retries=3):
    """Download a URL with retries."""
    for i in range(retries):
        try:
            req = Request(url, headers=_headers())
            with urlopen(req, timeout=30) as resp:
                return resp.read()
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(2**i)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch_pmc(doi=None, pmid=None):
    """Download a paper PDF from PMC or publisher.

    Tries: PMC -> Europe PMC -> publisher direct PDF.
    """
    if doi:
        # 1. Try PMC
        pmc_id = _doi_to_pmcid(doi)
        if pmc_id:
            url = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/pdf/"
            data = _fetch_url(url, retries=2)
            if data and data[:4] == b"%PDF" and len(data) > 10000:
                return _save_pdf(data, doi, "pdf")

    # 2. Try Europe PMC API
    ident = pmid or doi or ""
    url = f"https://www.ebi.ac.uk/europepmc/api/download?articleId={ident}&fileType=pdf"
    try:
        data = _fetch_url(url, retries=2)
        if data and data[:4] == b"%PDF" and len(data) > 10000:
            return _save_pdf(data, ident, "pdf")
    except Exception:
        pass

    # 3. Try publisher direct PDF (OA journals)
    if doi:
        article_id = doi.split("/", 1)[1] if "/" in doi else doi
        # Nature / Springer
        for pattern, url_tmpl in _PUBLISHER_PATTERNS:
            url = url_tmpl.format(article_id=article_id, doi=doi)
            try:
                data = _fetch_url(url, retries=2)
                if data and data[:4] == b"%PDF" and len(data) > 10000:
                    return _save_pdf(data, doi, "pdf")
            except Exception:
                continue

    return None, None, None


_PUBLISHER_PATTERNS = [
    # Nature, Springer, BMC
    ("nature", "https://www.nature.com/articles/{article_id}.pdf"),
    ("springer", "https://link.springer.com/content/pdf/{doi}.pdf"),
    ("bmc", "https://bmcpublichealth.biomedcentral.com/counter/pdf/{doi}"),
    # Elsevier
    ("elsevier", "https://www.sciencedirect.com/science/article/pii/{article_id}/pdfft"),
    # PLoS
    ("plos", "https://journals.plos.org/plosone/article/file?id={doi}"),
    # ACS
    ("acs", "https://pubs.acs.org/doi/pdf/{doi}"),
    # Wiley
    ("wiley", "https://onlinelibrary.wiley.com/doi/pdf/{doi}"),
    # Frontiers
    ("frontiers", "https://www.frontiersin.org/journals/*/articles/{article_id}/pdf"),
    # Royal Society of Chemistry
    ("rsc", "https://pubs.rsc.org/en/content/articlepdf/{doi}"),
    # MDPI
    ("mdpi", "https://mdpi.com/{article_id}/pdf"),
]


def _save_pdf(data, ident, file_type):
    """Save PDF data to disk and return path + hash."""
    fname = f"{ident.replace('/', '_').replace(':', '_')}.pdf"
    main_dir = _main_dir()
    main_dir.mkdir(parents=True, exist_ok=True)
    path = str(main_dir / fname)
    with open(path, "wb") as f:
        f.write(data)
    return path, _sha256(data), file_type


def _doi_to_pmcid(doi):
    """Convert DOI to PMC ID via NCBI ID converter."""
    try:
        url = f"https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?ids={quote(doi)}&format=json"
        req = Request(url, headers=_headers())
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            records = data.get("records", [])
            if records and "pmcid" in records[0]:
                return records[0]["pmcid"]
    except Exception:
        pass
    return None


def fetch_doi_metadata(doi):
    """Fetch paper metadata from Crossref by DOI."""
    try:
        url = f"https://api.crossref.org/works/{quote(doi)}"
        req = Request(url, headers=_headers())
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            msg = data.get("message", {})
            title = msg.get("title", [""])[0] if msg.get("title") else None
            journal = msg.get("container-title", [""])[0] if msg.get("container-title") else None
            year = None
            if msg.get("published-print", {}).get("date-parts"):
                year = msg["published-print"]["date-parts"][0][0]
            elif msg.get("published-online", {}).get("date-parts"):
                year = msg["published-online"]["date-parts"][0][0]
            authors = None
            if msg.get("author"):
                names = [f"{a.get('given', '')} {a.get('family', '')}" for a in msg["author"]]
                authors = "; ".join(names)
            return {"title": title, "journal": journal, "year": year, "authors": authors}
    except Exception:
        pass
    return {}


def fetch_supplemental(doi, paper_id):
    """Find and download supplemental files for a paper by DOI."""
    files = []
    # Try via Europe PMC supplementary API
    try:
        url = f"https://www.ebi.ac.uk/europepmc/api/supplementaryFiles?articleId={quote(doi)}"
        req = Request(url, headers=_headers())
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            for item in data.get("results", []):
                supp_url = item.get("fileUrl", "")
                if supp_url:
                    supp_data = _fetch_url(supp_url)
                    if supp_data:
                        fname = item.get("fileName", f"supp_{len(files)}")
                        ext = fname.split(".")[-1].lower() if "." in fname else "unknown"
                        supp_dir = _supp_dir()
                        supp_dir.mkdir(parents=True, exist_ok=True)
                        path = str(supp_dir / f"{paper_id}_{fname}")
                        with open(path, "wb") as f:
                            f.write(supp_data)
                        files.append((path, _sha256(supp_data), ext))
    except Exception:
        pass
    return files


def classify_file_type(ext, filename=""):
    """Classify a file by its extension and name."""
    ext = ext.lower()
    fname_lower = filename.lower()
    if ext in ("xlsx", "xls"):
        # Could be suppl data table, could be SOM
        if "table" in fname_lower or "data" in fname_lower:
            return "xlsx_table"
        return "xlsx"
    elif ext == "csv":
        return "csv"
    elif ext in ("doc", "docx"):
        return "docx"
    elif ext == "pdf":
        return "pdf"
    elif ext in ("zip", "tar", "gz"):
        return "archive"
    return "other"
