"""Multi-source acquisition of study papers, full-text XML and supplementary files."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import requests
from rapidfuzz import fuzz

from .tabular import sha256_bytes
from .zotero_index import match_zotero, normalize_title

HEADERS = {"User-Agent": "MNEME/1.0 (mailto:mneme@example.org)"}
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_REST = "https://www.ebi.ac.uk/europepmc/webservices/rest"
OPENALEX_WORKS = "https://api.openalex.org/works"
SEMANTIC_SCHOLAR = "https://api.semanticscholar.org/graph/v1/paper"
SUPPLEMENT_EXTENSIONS = {".xlsx", ".xls", ".csv", ".tsv", ".docx", ".doc", ".zip", ".pdf", ".txt", ".json"}
_THREAD = threading.local()
_THROTTLE_LOCK = threading.Lock()
_THROTTLE_NEXT: dict[str, float] = {}
_S2_BLOCKED_UNTIL = 0.0


def _throttle(source: str, interval: float) -> None:
    with _THROTTLE_LOCK:
        now = time.monotonic()
        wait = _THROTTLE_NEXT.get(source, 0.0) - now
        if wait > 0:
            time.sleep(wait)
        _THROTTLE_NEXT[source] = time.monotonic() + interval


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session() -> requests.Session:
    if not hasattr(_THREAD, "session"):
        session = requests.Session()
        session.headers.update(HEADERS)
        _THREAD.session = session
    return _THREAD.session


def _get(url: str, *, params: dict[str, Any] | None = None, timeout: int = 30, retries: int = 2, stream: bool = False):
    session = _session()
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            response = session.get(url, params=params, timeout=timeout, stream=stream)
            if response.status_code == 429:
                last_error = RuntimeError(f"http_{response.status_code}")
                time.sleep(3 + attempt * 2)
                continue
            if response.status_code >= 500:
                last_error = RuntimeError(f"http_{response.status_code}")
                time.sleep(1 + attempt)
                continue
            return response
        except requests.RequestException as error:
            last_error = error
            time.sleep(1 + attempt)
    raise RuntimeError(f"request failed: {last_error}")


def _safe_name(name: str, fallback: str = "file") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("._")
    return cleaned[:120] or fallback


def _pdf_text(data: bytes, pages: int = 2) -> str:
    try:
        import pdfplumber

        with pdfplumber.open(BytesIO(data)) as pdf:
            return "\n".join((page.extract_text() or "") for page in pdf.pages[:pages])
    except Exception:
        return ""


def _title_overlap(text: str, title: str | None) -> float:
    words = [word for word in normalize_title(title).split() if len(word) >= 3]
    pairs = [f"{left} {right}" for left, right in zip(words, words[1:])]
    if not pairs:
        return 0.0
    flat = " " + normalize_title(text) + " "
    return sum(1 for pair in pairs if pair in flat) / len(pairs)


def verify_pdf(data: bytes, doi: str | None, title: str | None) -> tuple[bool, str]:
    if not data.startswith(b"%PDF-") or len(data) < 10_000:
        return False, "not_pdf"
    text = _pdf_text(data)
    if not text.strip():
        return True, "scan"
    if doi and doi.lower() in text.lower():
        return True, "doi"
    score = _title_overlap(text, title)
    if title and score >= 0.35:
        return True, f"title_{score:.2f}"
    if not doi and not title:
        return True, "unchecked"
    return False, f"mismatch_{score:.2f}"


def _source_entry(source: str, status: str, **extra: Any) -> dict[str, Any]:
    entry = {"source": source, "status": status}
    for key, value in extra.items():
        if value is not None:
            entry[key] = value
    return entry


def _save_pdf(
    data: bytes, dest: Path, source: str, url: str | None, doi: str | None, title: str | None
) -> tuple[bool, dict[str, Any]]:
    ok, reason = verify_pdf(data, doi, title)
    if not ok:
        return False, _source_entry(source, "rejected", url=url, reason=reason, bytes=len(data))
    dest.write_bytes(data)
    return True, _source_entry(
        source, "downloaded", url=url, bytes=len(data), sha256=sha256_bytes(data), verification=reason
    )


def _download_pdf(
    url: str | None, dest: Path, source: str, doi: str | None, title: str | None, timeout: int = 45
) -> tuple[bool, dict[str, Any]]:
    if not url or not str(url).startswith("http"):
        return False, _source_entry(source, "no_url")
    try:
        response = _get(url, timeout=timeout, retries=1)
    except Exception as error:
        return False, _source_entry(source, "error", url=url, reason=type(error).__name__)
    if response.status_code != 200:
        return False, _source_entry(source, "http_error", url=url, reason=str(response.status_code))
    return _save_pdf(response.content, dest, source, url, doi, title)


def _fetch_fulltext_xml(pmcid: str, dest: Path) -> tuple[bool, dict[str, Any]]:
    url = f"{EPMC_REST}/{pmcid}/fullTextXML"
    try:
        _throttle("europepmc", 0.15)
        response = _get(url, timeout=45, retries=1)
    except Exception as error:
        return False, _source_entry("europepmc_xml", "error", url=url, reason=type(error).__name__)
    content = response.content
    if response.status_code == 200 and content.lstrip().startswith(b"<?xml") and b"<article" in content[:2000]:
        dest.write_bytes(content)
        return True, _source_entry(
            "europepmc_xml", "downloaded", url=url, bytes=len(content), sha256=sha256_bytes(content)
        )
    return False, _source_entry("europepmc_xml", "unavailable", url=url, reason=str(response.status_code))


def _extract_urls(value: Any) -> list[str]:
    urls: list[str] = []
    if isinstance(value, str):
        urls.extend(re.findall(r"https?://[^\s\"'<>]+", value))
    elif isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in {"fileurl", "url", "href", "downloadurl", "supplementaryfileurl"} and isinstance(
                item, str
            ):
                urls.append(item)
            else:
                urls.extend(_extract_urls(item))
    elif isinstance(value, list):
        for item in value:
            urls.extend(_extract_urls(item))
    return urls


def _supplement_urls_from_xml(xml_path: Path, pmcid: str) -> list[str]:
    if not xml_path.exists():
        return []
    try:
        from lxml import etree

        root = etree.fromstring(xml_path.read_bytes())
    except Exception:
        return []
    urls = []
    for element in root.xpath("//supplementary-material|//media|//inline-supplementary-material"):
        for key, value in element.attrib.items():
            if key.endswith("href") and value:
                if value.startswith("http"):
                    urls.append(value)
                else:
                    name = value.lstrip("./")
                    urls.append(f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}/bin/{name}")
    return urls


def valid_supplement_bytes(content: bytes, suffix: str) -> tuple[bool, str]:
    """Reject HTML challenge pages and mismatched binaries before saving supplements."""
    if not content or len(content) < 100:
        return False, "too_small"
    head = content[:512].lower().lstrip()
    if (
        head.startswith(b"<!doctype html")
        or head.startswith(b"<html")
        or b"recaptcha" in head
        or b"just a moment" in head
    ):
        return False, "html_challenge_or_page"
    if suffix == ".pdf":
        return (True, "pdf") if content.startswith(b"%PDF-") else (False, "not_pdf")
    if suffix in (".xlsx", ".docx", ".zip"):
        return (True, "zip") if content.startswith(b"PK") else (False, "not_zip_container")
    if suffix in (".xls", ".doc"):
        ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        return (True, "ole") if content.startswith(ole) else (False, "not_ole_container")
    if suffix in (".csv", ".tsv", ".txt", ".json"):
        return (True, "text")
    return (False, f"unsupported_suffix:{suffix}")


def _fallback_supplement_urls(doi: str | None, raw_name: str) -> list[str]:
    urls: list[str] = []
    if not doi:
        return urls
    if doi.startswith("10.1371/journal.pone."):
        match = re.search(r"\.(s\d+)\.", raw_name, re.IGNORECASE)
        if match:
            supplement_id = match.group(1).lower()
            urls.append(
                f"https://journals.plos.org/plosone/article/file?id={quote(doi, safe='')}.{supplement_id}&type=supplementary"
            )
    if doi.startswith(("10.1038/", "10.1007/", "10.1186/")):
        urls.append(f"https://static-content.springer.com/esm/art%3A{quote(doi, safe='')}/MediaObjects/{raw_name}")
    return urls


def _fetch_supplements(
    pmcid: str,
    xml_path: Path,
    dest_dir: Path,
    doi: str | None = None,
    fallback_filenames: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    attempts: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    candidates: list[tuple[str, str, str]] = []
    seen_names: set[str] = set()
    for url in _supplement_urls_from_xml(xml_path, pmcid):
        url = unquote(url).rstrip(".,;")
        raw_name = Path(url.split("?", 1)[0]).name
        suffix = Path(raw_name).suffix.lower()
        if suffix in SUPPLEMENT_EXTENSIONS and raw_name not in seen_names:
            seen_names.add(raw_name)
            candidates.append((url, raw_name, suffix))
    for raw_name in fallback_filenames or []:
        suffix = Path(raw_name).suffix.lower()
        if suffix in SUPPLEMENT_EXTENSIONS and raw_name not in seen_names:
            seen_names.add(raw_name)
            candidates.append(("", raw_name, suffix))
    for original_url, raw_name, suffix in candidates:
        filename = _safe_name(raw_name, f"supplement_{len(files)}")
        target = dest_dir / filename
        if target.exists():
            existing = target.read_bytes()
            ok, _ = valid_supplement_bytes(existing, suffix)
            if ok:
                files.append(
                    {
                        "file": f"supplements/{filename}",
                        "url": original_url,
                        "sha256": sha256_bytes(existing),
                        "bytes": len(existing),
                    }
                )
                continue
            target.unlink()
        urls = _fallback_supplement_urls(doi, raw_name)
        if original_url and "/pmc/articles/" not in original_url and original_url not in urls:
            urls.insert(0, original_url)
        if suffix not in SUPPLEMENT_EXTENSIONS:
            continue
        downloaded = False
        for url in urls:
            try:
                response = _get(url, timeout=30, retries=1)
            except Exception as error:
                attempts.append(_source_entry("supplement_download", "error", url=url, reason=type(error).__name__))
                continue
            if response.status_code != 200:
                attempts.append(
                    _source_entry("supplement_download", "http_error", url=url, reason=str(response.status_code))
                )
                continue
            ok, reason = valid_supplement_bytes(response.content, suffix)
            if not ok:
                attempts.append(
                    _source_entry(
                        "supplement_download", "rejected", url=url, reason=reason, bytes=len(response.content)
                    )
                )
                continue
            target.write_bytes(response.content)
            files.append(
                {
                    "file": f"supplements/{filename}",
                    "url": url,
                    "sha256": sha256_bytes(response.content),
                    "bytes": len(response.content),
                }
            )
            attempts.append(_source_entry("supplement_download", "downloaded", url=url, bytes=len(response.content)))
            downloaded = True
            break
        if not downloaded and not urls:
            attempts.append(_source_entry("supplement_download", "unavailable", url=original_url or raw_name))
    return files, attempts


def _europepmc_lookup(study: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    doi = (study.get("doi") or "").strip()
    pmid = str(study.get("pmid") or "").strip()
    pmcid = (study.get("pmcid") or "").strip().upper()
    title = (study.get("title") or "").strip()
    if doi:
        query = f'DOI:"{doi}"'
    elif pmid:
        query = f"EXT_ID:{pmid} AND SRC:MED"
    elif pmcid:
        query = f"PMCID:{pmcid}"
    elif title:
        query = f'TITLE:"{title[:200]}"'
    else:
        return None, _source_entry("europepmc", "no_identifier")
    try:
        _throttle("europepmc", 0.15)
        response = _get(
            EPMC_SEARCH, params={"query": query, "format": "json", "resultType": "core", "pageSize": 3}, timeout=30
        )
        results = response.json().get("resultList", {}).get("result", [])
    except Exception as error:
        return None, _source_entry("europepmc", "error", reason=type(error).__name__)
    if not results:
        return None, _source_entry("europepmc", "not_found")
    for result in results:
        if not doi and title:
            score = fuzz.ratio(normalize_title(result.get("title")), normalize_title(title))
            if score < 88:
                continue
        return result, _source_entry(
            "europepmc", "found", pmcid=result.get("pmcid"), open_access=result.get("isOpenAccess")
        )
    return None, _source_entry("europepmc", "not_found")


def _openalex_lookup(study: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    doi = (study.get("doi") or "").strip()
    pmid = str(study.get("pmid") or "").strip()
    if doi:
        url = f"{OPENALEX_WORKS}/doi:{quote(doi, safe='/')}"
    elif pmid:
        url = f"{OPENALEX_WORKS}/pmid:{pmid}"
    else:
        return None, _source_entry("openalex", "no_identifier")
    try:
        _throttle("openalex", 0.5)
        response = _get(url, timeout=30)
    except Exception as error:
        return None, _source_entry("openalex", "error", reason=str(error)[:120])
    if response.status_code == 404:
        return None, _source_entry("openalex", "not_found")
    if response.status_code != 200:
        return None, _source_entry("openalex", "http_error", reason=str(response.status_code))
    data = response.json()
    return data, _source_entry("openalex", "found", is_oa=(data.get("open_access") or {}).get("is_oa"))


def _openalex_pdf_urls(data: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for location in [data.get("best_oa_location"), *(data.get("locations") or [])]:
        if isinstance(location, dict):
            pdf_url = location.get("pdf_url")
            if pdf_url and pdf_url not in urls:
                urls.append(pdf_url)
    oa_url = (data.get("open_access") or {}).get("oa_url")
    if oa_url and oa_url not in urls:
        urls.append(oa_url)
    return urls


def _semantic_scholar_lookup(study: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    global _S2_BLOCKED_UNTIL
    doi = (study.get("doi") or "").strip()
    pmid = str(study.get("pmid") or "").strip()
    if doi:
        identifier = f"DOI:{quote(doi, safe='/')}"
        url = f"{SEMANTIC_SCHOLAR}/{identifier}"
        params = {"fields": "title,openAccessPdf,externalIds"}
    elif pmid:
        identifier = f"PMID:{pmid}"
        url = f"{SEMANTIC_SCHOLAR}/{identifier}"
        params = {"fields": "title,openAccessPdf,externalIds"}
    else:
        return None, _source_entry("semantic_scholar", "no_identifier")
    if time.monotonic() < _S2_BLOCKED_UNTIL:
        return None, _source_entry("semantic_scholar", "rate_limited")
    try:
        _throttle("semantic_scholar", 1.1)
        response = _get(url, params=params, timeout=20, retries=1)
    except Exception as error:
        if "429" in str(error):
            _S2_BLOCKED_UNTIL = time.monotonic() + 300
            return None, _source_entry("semantic_scholar", "rate_limited", reason="http_429")
        return None, _source_entry("semantic_scholar", "error", reason=str(error)[:120])
    if response.status_code == 429:
        _S2_BLOCKED_UNTIL = time.monotonic() + 300
        return None, _source_entry("semantic_scholar", "rate_limited", reason="http_429")
    if response.status_code != 200:
        return None, _source_entry("semantic_scholar", "http_error", reason=str(response.status_code))
    return response.json(), _source_entry("semantic_scholar", "found")


def _derive_identifiers(study: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    doi = (study.get("doi") or "").strip() or None
    pmid = str(study.get("pmid") or "").strip() or None
    pmcid = (study.get("pmcid") or "").strip().upper() or None
    url = unquote(study.get("url") or "")
    if not doi:
        match = re.search(r"doi\.org/(10\.[^\s?#]+)", url, re.I)
        if match:
            doi = match.group(1).rstrip(".,;")
    if not pmid:
        match = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", url, re.I)
        if match:
            pmid = match.group(1)
    if not pmcid:
        match = re.search(r"/articles/(PMC\d+)", url, re.I)
        if match:
            pmcid = match.group(1).upper()
    return doi, pmid, pmcid


def acquire_study(
    study: dict[str, Any],
    out_dir: Path,
    *,
    zotero_index: dict[str, Any] | None = None,
    local_dirs: list[Path] | None = None,
    retry: bool = False,
) -> dict[str, Any]:
    """Acquire one study from all configured sources and write its manifest."""
    study_id = study.get("study_id") or "study_unknown"
    dest = out_dir / study_id
    manifest_path = dest / "manifest.json"
    if manifest_path.exists():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if existing.get("status") == "available" or (existing.get("status") == "missing" and not retry):
                return existing
        except json.JSONDecodeError:
            pass
    dest.mkdir(parents=True, exist_ok=True)
    doi, pmid, pmcid = _derive_identifiers(study)
    title = study.get("title")
    lookup_study = {**study, "doi": doi, "pmid": pmid, "pmcid": pmcid}
    attempts: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    pdf_path: Path | None = None
    xml_path: Path | None = None
    supplements: list[dict[str, Any]] = []

    if zotero_index:
        match = match_zotero(lookup_study, zotero_index)
        if match:
            for pdf in match.get("pdfs") or []:
                source_path = Path(pdf)
                if not source_path.exists():
                    continue
                data = source_path.read_bytes()
                ok, entry = _save_pdf(
                    data,
                    dest / "paper.pdf",
                    "zotero_local",
                    str(source_path),
                    doi or match.get("doi"),
                    title or match.get("title"),
                )
                attempts.append(entry)
                if ok:
                    pdf_path = dest / "paper.pdf"
                    metadata["zotero_key"] = match.get("zotero_key")
                    break
        else:
            attempts.append(_source_entry("zotero_local", "not_found"))

    if pdf_path is None and local_dirs:
        for directory in local_dirs:
            if not directory.exists():
                continue
            for candidate in sorted(directory.glob("*.pdf")):
                stem = candidate.stem.lower().replace("_", "/")
                if doi and doi.lower() in stem:
                    data = candidate.read_bytes()
                    ok, entry = _save_pdf(data, dest / "paper.pdf", "local_papers", str(candidate), doi, title)
                    attempts.append(entry)
                    if ok:
                        pdf_path = dest / "paper.pdf"
                        break
            if pdf_path is not None:
                break

    epmc, epmc_attempt = _europepmc_lookup(lookup_study)
    attempts.append(epmc_attempt)
    if epmc:
        metadata.update(
            {
                "epmc_pmid": epmc.get("pmid"),
                "epmc_pmcid": epmc.get("pmcid"),
                "epmc_doi": epmc.get("doi"),
                "epmc_title": epmc.get("title"),
                "epmc_journal": epmc.get("journalTitle"),
                "epmc_year": epmc.get("pubYear"),
                "epmc_is_open_access": epmc.get("isOpenAccess"),
            }
        )
        pmcid = pmcid or (epmc.get("pmcid") or "").upper() or None
        if pmcid:
            xml_ok, xml_entry = _fetch_fulltext_xml(pmcid, dest / "fulltext.xml")
            attempts.append(xml_entry)
            if xml_ok:
                xml_path = dest / "fulltext.xml"
            has_supplements = str(epmc.get("hasSuppl") or "").upper() == "Y"
            if xml_path and b"supplementary-material" in xml_path.read_bytes():
                has_supplements = True
            if has_supplements:
                supplement_files, supplement_attempts = _fetch_supplements(
                    pmcid, xml_path or (dest / "fulltext.xml"), dest / "supplements", doi=doi
                )
                supplements.extend(supplement_files)
                attempts.extend(supplement_attempts)
            if pdf_path is None:
                urls = []
                for item in (epmc.get("fullTextUrlList") or {}).get("fullTextUrl") or []:
                    if (
                        isinstance(item, dict)
                        and str(item.get("documentStyle", "")).lower() == "pdf"
                        and item.get("url")
                    ):
                        urls.append(item["url"])
                urls.append(f"https://europepmc.org/articles/{pmcid}?pdf=render")
                for url in urls:
                    ok, entry = _download_pdf(url, dest / "paper.pdf", "europepmc_pdf", doi, title)
                    attempts.append(entry)
                    if ok:
                        pdf_path = dest / "paper.pdf"
                        break

    if pdf_path is None:
        openalex, openalex_attempt = _openalex_lookup(lookup_study)
        attempts.append(openalex_attempt)
        if openalex:
            metadata.update(
                {
                    "openalex_id": openalex.get("id"),
                    "openalex_doi": openalex.get("doi"),
                    "openalex_title": openalex.get("title"),
                    "openalex_is_oa": (openalex.get("open_access") or {}).get("is_oa"),
                }
            )
            for url in _openalex_pdf_urls(openalex):
                ok, entry = _download_pdf(url, dest / "paper.pdf", "openalex_pdf", doi, title)
                attempts.append(entry)
                if ok:
                    pdf_path = dest / "paper.pdf"
                    break

    if pdf_path is None:
        scholar, scholar_attempt = _semantic_scholar_lookup(lookup_study)
        attempts.append(scholar_attempt)
        if scholar:
            pdf_url = (scholar.get("openAccessPdf") or {}).get("url")
            ok, entry = _download_pdf(pdf_url, dest / "paper.pdf", "semantic_scholar_pdf", doi, title)
            attempts.append(entry)
            if ok:
                pdf_path = dest / "paper.pdf"

    if pdf_path is None and study.get("url"):
        url = str(study["url"])
        if url.lower().split("?", 1)[0].endswith(".pdf"):
            ok, entry = _download_pdf(url, dest / "paper.pdf", "study_url_pdf", doi, title)
            attempts.append(entry)
            if ok:
                pdf_path = dest / "paper.pdf"

    status = "available" if pdf_path or xml_path else "missing"
    manifest = {
        "study_id": study_id,
        "doi": doi,
        "pmid": pmid,
        "pmcid": pmcid,
        "title": title,
        "year": study.get("year"),
        "status": status,
        "has_pdf": bool(pdf_path),
        "has_xml": bool(xml_path),
        "pdf": "paper.pdf" if pdf_path else None,
        "fulltext_xml": "fulltext.xml" if xml_path else None,
        "supplements": supplements,
        "metadata": metadata,
        "sources": attempts,
        "fetched_at": _now(),
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def acquire_studies(
    studies: list[dict[str, Any]],
    out_dir: str | Path,
    *,
    zotero_index: dict[str, Any] | None = None,
    local_dirs: list[Path] | None = None,
    workers: int = 6,
    retry: bool = False,
    limit: int | None = None,
    offset: int = 0,
    progress: Any | None = None,
) -> list[dict[str, Any]]:
    """Acquire studies concurrently and return their manifests."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    selected = studies[offset:] if limit is None else studies[offset : offset + limit]
    manifests: list[dict[str, Any]] = []
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {
            executor.submit(
                acquire_study,
                study,
                target_dir,
                zotero_index=zotero_index,
                local_dirs=local_dirs,
                retry=retry,
            ): study
            for study in selected
        }
        for future in as_completed(futures):
            manifest = future.result()
            manifests.append(manifest)
            done += 1
            if progress and (done % 25 == 0 or done == len(selected)):
                progress(done, len(selected), manifest)
    manifests.sort(key=lambda item: item.get("study_id", ""))
    return manifests


def summarize_manifests(manifests: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "studies": len(manifests),
        "available": sum(1 for item in manifests if item.get("status") == "available"),
        "missing": sum(1 for item in manifests if item.get("status") == "missing"),
        "with_pdf": sum(1 for item in manifests if item.get("has_pdf")),
        "with_xml": sum(1 for item in manifests if item.get("has_xml")),
        "with_supplements": sum(1 for item in manifests if item.get("supplements")),
        "supplement_files": sum(len(item.get("supplements") or []) for item in manifests),
        "with_doi": sum(1 for item in manifests if item.get("doi")),
        "with_pmid": sum(1 for item in manifests if item.get("pmid")),
        "with_pmcid": sum(1 for item in manifests if item.get("pmcid")),
    }


def summarize_directory(out_dir: str | Path) -> dict[str, Any]:
    manifests = []
    for path in sorted(Path(out_dir).glob("*/manifest.json")):
        try:
            manifests.append(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return summarize_manifests(manifests)


def load_studies(path: str | Path) -> list[dict[str, Any]]:
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records
