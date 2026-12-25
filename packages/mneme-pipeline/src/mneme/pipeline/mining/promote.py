"""Promote verified mining observations into measurements with study-aware deduplication."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from psycopg2.extras import Json, RealDictCursor

from mneme.core.cheminfo import strip_salt
from mneme.core.provenance import normalize_doi, normalize_pmid, source_url_for, study_key_for
from mneme.core.substances import CatalogSubstance, SubstanceResolver, normalize_name

PK_METRICS = frozenset({"Cmax", "Tmax", "t1/2", "AUC", "CL", "Vd", "F", "Protein binding", "Cp"})
METRIC_FAMILIES = {
    "Ki": "Ki",
    "pKi": "Ki",
    "Log Kd": "Kd",
    "pKd": "Kd",
    "Kd": "Kd",
    "EC50": "EC50",
    "pEC50": "EC50",
    "IC50": "IC50",
    "pIC50": "IC50",
    "Log IC50": "IC50",
    "Emax": "Emax",
    "Kb": "Kb",
    "Ke": "Ke",
}
TARGET_ALIASES = {
    "5ht1a": "P08908",
    "5ht1b": "P28222",
    "5ht1d": "P28221",
    "5ht1e": "P28566",
    "5ht1f": "P30939",
    "5ht2a": "P28223",
    "5ht2b": "P41595",
    "5ht2c": "Q13639",
    "5ht2": "P28223",
    "5ht3": "P46098",
    "5ht3a": "P46098",
    "5ht4": "P35345",
    "5ht5": "P47898",
    "5ht5a": "P47898",
    "5ht6": "P50406",
    "5ht7": "P34969",
    "5ht1c": "Q13639",
    "5ht": "P31645",
    "5htuptake": "P31645",
    "alpha1a": "P35348",
    "alpha1b": "P35368",
    "alpha1d": "P25100",
    "alpha2a": "P08913",
    "alpha2b": "P18089",
    "alpha2c": "P18825",
    "beta1": "P08588",
    "beta2": "P07550",
    "beta3": "P13945",
    "d1": "P21728",
    "d2": "P14416",
    "d3": "P35462",
    "d4": "P21917",
    "d5": "P21918",
    "mu": "P35372",
    "mor": "P35372",
    "muopioid": "P35372",
    "hmu": "P35372",
    "kappa": "P41145",
    "kor": "P41145",
    "kappaopioid": "P41145",
    "delta": "P41143",
    "dor": "P41143",
    "deltaopioid": "P41143",
    "nop": "P41146",
    "oprl1": "P41146",
    "sert": "P31645",
    "dat": "Q01959",
    "net": "P23975",
    "ne": "P23975",
    "da": "Q01959",
    "maoa": "P21397",
    "maob": "P27338",
    "taar1": "Q96RJ0",
    "sigma1": "Q99720",
    "sigma2": "Q5BJF2",
    "h1": "P35367",
    "h2": "P25021",
    "h3": "Q9Y5N1",
    "h4": "Q9H3N8",
    "m1": "P11229",
    "m2": "P08172",
    "m3": "P20309",
    "m4": "P08173",
    "m5": "P08912",
    "cb1": "P21554",
    "cb2": "P34972",
    "nmda": "Q05586",
    "cyp3a4": "P08684",
    "pbr": "P30536",
    "tspo": "P30536",
    "oprm1": "P35372",
    "oprk1": "P41145",
    "oprd1": "P41143",
}
SALT_SUFFIX_RE = re.compile(
    r"\s+(?:hydrochloride|dihydrochloride|hydrobromide|benzoate|fumarate|succinate|hemisuccinate|"
    r"tartrate|bitartrate|malate|mesylate|maleate|racemate|sulfate|phosphate|citrate|pamoate|embonate)\s*$",
    re.IGNORECASE,
)
RACEMIC_PREFIX_RE = re.compile(r"^\s*(?:\(±\)|\(\+/?-\)|\(rs\)|rac(?:emic)?[\s-]+|dl[\s-]+)[\s-]*", re.IGNORECASE)
PAREN_SUFFIX_RE = re.compile(r"\s*\([^()]*\)\s*$")
GREEK_TRANSLATION = str.maketrans({"α": "alpha", "β": "beta", "σ": "sigma", "μ": "mu", "κ": "kappa", "δ": "delta"})
SUBSTANCE_SYNONYMS = {"(+)-lsd": "LSD", "(+)-lysergic acid diethylamide": "LSD"}


def canonical_metric(metric: str | None) -> str | None:
    """Fold reported affinity metrics into the measurement families used by canonical views."""
    text = " ".join((metric or "").split())
    if text in PK_METRICS:
        return text
    return METRIC_FAMILIES.get(text)


def target_key(name: str | None) -> str:
    """Normalize receptor aliases to compact form for dictionary lookup."""
    text = unicodedata.normalize("NFKD", (name or "").strip().lower().translate(GREEK_TRANSLATION))
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    words = text.split()
    if words and words[0] in {"dopamine", "serotonin", "histamine", "muscarinic", "adrenergic"}:
        words = words[1:]
    while words and words[-1] in {"receptor", "receptors", "site"}:
        words = words[:-1]
    compact = "".join(words)
    if compact in TARGET_ALIASES:
        return compact
    if len(compact) > 1 and compact[0] in {"h", "r", "m"} and compact[1:] in TARGET_ALIASES:
        return compact[1:]
    if compact.endswith("or") and compact[:-2] in TARGET_ALIASES:
        return compact[:-2]
    return compact


def resolve_target_name(name: str | None) -> str | None:
    """Return the canonical human target accession for a mined target label."""
    if not name or not name.strip():
        return None
    return TARGET_ALIASES.get(target_key(name))


def name_candidates(raw_name: str) -> list[str]:
    """Generate resolver candidates without discarding stereochemistry."""
    raw = " ".join((raw_name or "").split())
    if not raw:
        return []
    bases = [raw]
    cleaned = PAREN_SUFFIX_RE.sub("", raw).strip()
    if cleaned and cleaned not in bases:
        bases.append(cleaned)
    for base in list(bases):
        without_race = RACEMIC_PREFIX_RE.sub("", base).strip()
        if without_race and without_race not in bases:
            bases.append(without_race)
    results: list[str] = []
    for base in bases:
        for candidate in (base,):
            if candidate and candidate not in results:
                results.append(candidate)
        salt_base, salt = strip_salt(base)
        if salt and salt_base and salt_base not in results:
            results.append(salt_base)
        extra = SALT_SUFFIX_RE.sub("", base).strip()
        if extra and extra not in results:
            results.append(extra)
    return results


def local_substance_id(namespace: str, raw_name: str) -> str:
    """Keep distinct unresolved labels in the same paper separate."""
    slug = re.sub(r"[^a-z0-9]+", "_", normalize_name(raw_name)).strip("_")[:60] or "unnamed"
    digest = hashlib.sha1(normalize_name(raw_name).encode("utf-8")).hexdigest()[:8]
    return f"paper:{namespace}:{slug}:{digest}"


def canonical_species(value: str | None) -> str:
    """Normalize species labels while keeping mixed or unspecified labels explicit."""
    text = " ".join((value or "").strip().lower().replace("-", " ").split())
    if not text or text in {"unknown", "undefined", "unspecified", "n/a"}:
        return "unspecified"
    map_value = {
        "homo sapiens": "human",
        "human": "human",
        "rattus norvegicus": "rat",
        "rat": "rat",
        "mus musculus": "mouse",
        "mouse": "mouse",
        "cavia porcellus": "guinea pig",
        "guinea pig": "guinea pig",
        "sus scrofa": "pig",
        "pig": "pig",
        "porcine": "pig",
        "oryctolagus cuniculus": "rabbit",
        "rabbit": "rabbit",
        "bos taurus": "cow",
        "bovine": "cow",
        "cow": "cow",
        "canis lupus familiaris": "dog",
        "dog": "dog",
        "macaca mulatta": "monkey",
        "monkey": "monkey",
    }
    return map_value.get(text, text[:64])


def _normalize_action(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).strip().lower().split())
    return text or None


def _normalize_pathway(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).strip().lower().split())
    return text or None


def _round_sig(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if number == 0:
        return 0.0
    return float(f"{number:.6g}")


def _compact(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _title_matches(candidate: str, title: str) -> bool:
    cand = _compact(candidate)
    title_key = _compact(title)
    if not cand or not title_key:
        return False
    if cand == title_key:
        return True
    base, salt = strip_salt(candidate)
    if salt and _compact(base) == title_key:
        return True
    if re.match(r"^[dl][\s-]+", candidate.strip(), re.IGNORECASE) and _compact(candidate[2:]) == title_key:
        return True
    return False


class PubChemNameLookup:
    """Cached PubChem name lookup with exact-title or synonym validation."""

    def __init__(self, cache_path: str | Path | None = None, session: Any = None, delay: float = 0.22):
        self.cache_path = Path(cache_path) if cache_path else None
        self.session = session
        self.delay = delay
        self.cache: dict[str, Any] = {}
        if self.cache_path and self.cache_path.exists():
            self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def _get(self, url: str) -> Any:
        import requests

        if self.session is None:
            self.session = requests.Session()
            self.session.headers["User-Agent"] = "MNEME/1.0 (mailto:mneme@example.org)"
        for attempt in range(3):
            time.sleep(self.delay)
            try:
                response = self.session.get(url, timeout=20)
            except Exception:
                time.sleep(1 + attempt)
                continue
            if response.status_code == 200:
                return response.json()
            if response.status_code == 429:
                time.sleep(3 + attempt * 2)
                continue
            return None
        return None

    def lookup(self, name: str) -> dict[str, Any] | None:
        if name in self.cache:
            return self.cache[name]
        key = _compact(name)
        result: dict[str, Any] | None = None
        if len(key) >= 4 and any(char.isalpha() for char in key) and not key.isdigit():
            url = (
                "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/"
                f"{quote(name, safe='')}/property/Title,MolecularWeight,ConnectivitySMILES,InChIKey/JSON"
            )
            data = self._get(url)
            props = ((data or {}).get("PropertyTable") or {}).get("Properties") or []
            if props:
                prop = props[0]
                title = prop.get("Title") or ""
                accepted = _title_matches(name, title)
                if not accepted and " " in name and len(key) >= 6 and not (name.isupper() and len(key) <= 5):
                    syn_data = self._get(
                        f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{prop.get('CID')}/synonyms/JSON"
                    )
                    synonyms = (((syn_data or {}).get("InformationList") or {}).get("Information") or [{}])[0].get(
                        "Synonym"
                    ) or []
                    accepted = any(_compact(synonym) == key for synonym in synonyms)
                if accepted and prop.get("CID"):
                    result = {
                        "cid": int(prop["CID"]),
                        "title": title,
                        "molecular_weight": prop.get("MolecularWeight"),
                        "smiles": prop.get("ConnectivitySMILES"),
                        "inchikey": prop.get("InChIKey"),
                    }
        self.cache[name] = result
        self._save()
        return result


class SubstanceDirectory:
    """Resolve substance labels and add verified new identities when needed."""

    def __init__(
        self, conn: Any, resolver: SubstanceResolver, pubchem: Callable[[str], dict[str, Any] | None] | None = None
    ):
        self.conn = conn
        self.resolver = resolver
        self.pubchem = pubchem
        self.overlay: dict[str, str] = {}
        self.cid_index: dict[int, str] = {}
        cur = conn.cursor()
        cur.execute("SELECT id, cid FROM substances WHERE cid IS NOT NULL")
        for substance_id, cid in cur.fetchall():
            self.cid_index.setdefault(int(cid), substance_id)
        cur.execute("SELECT id FROM substances")
        self.known_ids = {row[0] for row in cur.fetchall()}
        cur.close()

    def _register_alias(self, substance_id: str, alias: str) -> None:
        cleaned = " ".join((alias or "").split())
        if not cleaned:
            return
        key = normalize_name(cleaned)
        self.overlay.setdefault(key, substance_id)
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO substance_aliases (substance_id, alias) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (substance_id, cleaned),
        )
        cur.close()

    def _insert_substance(self, record: dict[str, Any]) -> None:
        substance_id = record["id"]
        cur = self.conn.cursor()
        cur.execute(
            """INSERT INTO substances (id, name, cid, smiles, inchikey, mw, source)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (id) DO NOTHING""",
            (
                substance_id,
                record["name"],
                record.get("cid"),
                record.get("smiles"),
                record.get("inchikey"),
                record.get("mw"),
                record.get("source") or "paper_mining",
            ),
        )
        cur.close()
        self.known_ids.add(substance_id)
        if record.get("cid") is not None:
            self.cid_index.setdefault(int(record["cid"]), substance_id)

    def resolve(self, raw_name: str, study_namespace: str) -> str | None:
        if not raw_name or not raw_name.strip():
            return None
        synonym = SUBSTANCE_SYNONYMS.get(normalize_name(raw_name))
        if synonym:
            existing = self.resolver.resolve_id(name=synonym)
            if existing:
                self._register_alias(existing, raw_name)
                return existing
        candidates = name_candidates(raw_name)
        for candidate in candidates:
            key = normalize_name(candidate)
            existing = self.overlay.get(key) or self.resolver.resolve_id(name=candidate)
            if existing:
                self._register_alias(existing, raw_name)
                return existing
        for candidate in candidates:
            info = self.pubchem(candidate) if self.pubchem else None
            if not info or not info.get("cid"):
                continue
            cid = int(info["cid"])
            existing = self.cid_index.get(cid)
            if existing is None:
                existing = f"cid:{cid}"
                if existing not in self.known_ids:
                    try:
                        mw = float(info["molecular_weight"]) if info.get("molecular_weight") not in (None, "") else None
                    except (TypeError, ValueError):
                        mw = None
                    self._insert_substance(
                        {
                            "id": existing,
                            "name": info.get("title") or candidate,
                            "cid": cid,
                            "smiles": info.get("smiles"),
                            "inchikey": info.get("inchikey"),
                            "mw": mw,
                            "source": "paper_mining",
                        }
                    )
                self.cid_index[cid] = existing
            self._register_alias(existing, raw_name)
            self._register_alias(existing, candidate)
            if info.get("title"):
                self._register_alias(existing, info["title"])
            return existing
        local_id = local_substance_id(study_namespace, raw_name)
        if local_id not in self.known_ids:
            self._insert_substance({"id": local_id, "name": raw_name.strip(), "source": "paper_mining"})
        self._register_alias(local_id, raw_name)
        return local_id


def _load_resolver(conn: Any) -> SubstanceResolver:
    cur = conn.cursor()
    cur.execute("SELECT id, name, cid, inchikey FROM substances")
    records = [CatalogSubstance(id=row[0], name=row[1], cid=row[2], inchikey=row[3]) for row in cur.fetchall()]
    cur.execute("SELECT substance_id, alias FROM substance_aliases")
    aliases = cur.fetchall()
    cur.close()
    return SubstanceResolver(records, aliases)


def sync_catalog_substances(conn: Any, scope_path: str | Path | None) -> int:
    """Load catalog substances named by the Journal scope into the local table."""
    if not scope_path or not Path(scope_path).exists():
        return 0
    scope = json.loads(Path(scope_path).read_text(encoding="utf-8"))
    cur = conn.cursor()
    cur.execute("SELECT id FROM substances")
    known = {row[0] for row in cur.fetchall()}
    cur.execute("SELECT cid FROM substances WHERE cid IS NOT NULL")
    known_cids = {int(row[0]) for row in cur.fetchall()}
    added = 0
    for substance_id, data in sorted((scope.get("catalog_substances") or {}).items()):
        if substance_id in known:
            continue
        cid = data.get("cid")
        if cid is not None and int(cid) in known_cids:
            continue
        cur.execute(
            """INSERT INTO substances (id, name, cid, inchikey, source)
               VALUES (%s, %s, %s, %s, 'catalog')
               ON CONFLICT (id) DO NOTHING""",
            (substance_id, data.get("name") or substance_id, cid, data.get("inchikey")),
        )
        added += 1
        known.add(substance_id)
        if cid is not None:
            known_cids.add(int(cid))
    conn.commit()
    cur.close()
    return added


def _study_context(obs: dict[str, Any]) -> tuple[str, str, str, list[str]]:
    doi = normalize_doi(obs.get("dataset_doi"))
    pmid = normalize_pmid(obs.get("dataset_pmid"))
    record_id = f"dataset:{obs['dataset_id']}:{obs['observation_id']}"
    study_key = study_key_for("paper_mining", record_id, doi, pmid)
    aliases = [study_key]
    if doi:
        aliases.append(f"doi:{doi}")
    if pmid:
        aliases.append(f"pmid:{pmid}")
    namespace = hashlib.sha1((study_key or obs["dataset_id"]).encode("utf-8")).hexdigest()[:10]
    return record_id, study_key, namespace, sorted(set(aliases))


def _measurement_identity(
    metric_type: str,
    substance_id: str,
    target_id: str | None,
    relation: str | None,
    value: float,
    species: str,
    action_type: str | None,
    signaling_pathway: str | None,
    dose: float | None,
    dose_unit: str | None,
    timepoint: float | None,
    timepoint_unit: str | None,
) -> tuple:
    return (
        metric_type,
        substance_id,
        target_id or "",
        relation or "",
        _round_sig(value),
        species,
        action_type or "",
        signaling_pathway or "",
        _round_sig(dose),
        (dose_unit or "").strip().lower(),
        _round_sig(timepoint),
        (timepoint_unit or "").strip().lower(),
    )


def _existing_identity(row: dict[str, Any]) -> tuple | None:
    metric_type = canonical_metric(row.get("metric_type")) or row.get("metric_type")
    if not metric_type:
        return None
    if metric_type == "Emax":
        value = row.get("emax")
    elif row.get("value_nm") is not None:
        value = row.get("value_nm")
    elif row.get("value_canonical") is not None:
        value = row.get("value_canonical")
    else:
        return None
    if value is None or row.get("substance_id") is None:
        return None
    return _measurement_identity(
        metric_type,
        row["substance_id"],
        row.get("target_id"),
        row.get("relation"),
        float(value),
        canonical_species(row.get("species")),
        _normalize_action(row.get("action_type")),
        _normalize_pathway(row.get("signaling_pathway")),
        row.get("dose"),
        row.get("dose_unit"),
        row.get("timepoint"),
        row.get("timepoint_unit"),
    )


def _extract_context(obs: dict[str, Any]) -> tuple[str | None, str | None]:
    context = obs.get("assay_context") or {}
    if isinstance(context, str):
        try:
            context = json.loads(context)
        except json.JSONDecodeError:
            context = {}
    action = context.get("action_type") or context.get("action")
    pathway = context.get("signaling_pathway") or context.get("pathway")
    return _normalize_action(action), _normalize_pathway(pathway)


def _build_measurement_row(
    obs: dict[str, Any],
    substance_id: str,
    target_id: str | None,
    metric_type: str,
    record_id: str,
    study_key: str,
) -> dict[str, Any]:
    context = obs.get("assay_context") or {}
    if isinstance(context, str):
        try:
            context = json.loads(context)
        except json.JSONDecodeError:
            context = {}
    action_type, signaling_pathway = _extract_context(obs)
    species = canonical_species(obs.get("species"))
    value = float(obs["value_canonical"])
    is_pk = metric_type in PK_METRICS
    value_nm = None
    pki_value = None
    emax = None
    if metric_type == "Emax":
        emax = value
    elif not is_pk:
        value_nm = value
        if value > 0:
            pki_value = 9.0 - math.log10(value)
    doi = normalize_doi(obs.get("dataset_doi")) or None
    pmid = normalize_pmid(obs.get("dataset_pmid"))
    confidence_raw = obs.get("verifier_confidence")
    try:
        confidence_value = float(confidence_raw) if confidence_raw is not None else None
    except (TypeError, ValueError):
        confidence_value = None
    confidence = "high" if confidence_value is not None and confidence_value >= 0.95 else "medium"
    return {
        "substance_id": substance_id,
        "target_id": None if is_pk else target_id,
        "assay_id": None,
        "metric_type": metric_type,
        "reported_metric": obs.get("metric"),
        "relation": obs.get("relation") or None,
        "value_nm": value_nm,
        "pki_value": pki_value,
        "value_canonical": value,
        "canonical_unit": obs.get("canonical_unit")
        or ("%" if metric_type == "Emax" else ("nM" if not is_pk else None)),
        "action_type": action_type,
        "signaling_pathway": signaling_pathway,
        "emax": emax,
        "hill_slope": None,
        "n_value": obs.get("n"),
        "variance": obs.get("variance"),
        "variance_type": obs.get("variance_type"),
        "dose": obs.get("dose"),
        "dose_unit": obs.get("dose_unit"),
        "timepoint": obs.get("timepoint"),
        "timepoint_unit": obs.get("timepoint_unit"),
        "species": species,
        "tissue": obs.get("tissue") or None,
        "method": obs.get("method") or None,
        "source": "paper_mining",
        "source_priority": 2,
        "pmid": pmid or "",
        "doi": doi,
        "confidence": confidence,
        "source_record_id": record_id,
        "source_version": None,
        "dataset_id": obs.get("dataset_id"),
        "observation_id": obs.get("observation_id"),
        "upstream_source": "paper_mining",
        "evidence_tier": "primary",
        "study_key": study_key,
        "source_url": source_url_for("paper_mining", record_id, doi, pmid or None),
        "assay_context": context,
        "verifier_confidence": confidence_value,
    }


MEASUREMENT_COLUMNS = (
    "substance_id",
    "target_id",
    "assay_id",
    "metric_type",
    "reported_metric",
    "relation",
    "value_nm",
    "pki_value",
    "value_canonical",
    "canonical_unit",
    "action_type",
    "signaling_pathway",
    "emax",
    "hill_slope",
    "n_value",
    "variance",
    "variance_type",
    "dose",
    "dose_unit",
    "timepoint",
    "timepoint_unit",
    "species",
    "tissue",
    "method",
    "source",
    "source_priority",
    "pmid",
    "doi",
    "confidence",
    "source_record_id",
    "source_version",
    "dataset_id",
    "observation_id",
    "upstream_source",
    "evidence_tier",
    "study_key",
    "source_url",
    "assay_context",
    "verifier_confidence",
)


def promote_verified_datasets(
    conn: Any,
    scope_path: str | Path | None = None,
    pubchem: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Insert verified mining observations into measurements, skipping study duplicates."""
    added_catalog = sync_catalog_substances(conn, scope_path)
    resolver = _load_resolver(conn)
    directory = SubstanceDirectory(conn, resolver, pubchem)
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        """SELECT o.*, d.doi AS dataset_doi, d.pmid AS dataset_pmid, d.title AS dataset_title
           FROM dataset_observations o
           JOIN datasets d ON d.dataset_id = o.dataset_id
           WHERE o.verification_status = 'verified' AND o.value_canonical IS NOT NULL
           ORDER BY o.dataset_id, o.observation_id"""
    )
    observations = cur.fetchall()
    cur.execute("SELECT id, observation_id FROM measurements WHERE observation_id IS NOT NULL")
    existing_by_observation = {row["observation_id"]: row["id"] for row in cur.fetchall()}
    cur.execute(
        """SELECT id, substance_id, target_id, metric_type, relation, value_nm, pki_value, emax,
                  value_canonical, action_type, signaling_pathway, species, dose, dose_unit,
                  timepoint, timepoint_unit, study_key, doi, pmid
           FROM measurements WHERE evidence_tier = 'primary' ORDER BY id"""
    )
    existing_index: dict[tuple, int] = {}
    for row in cur.fetchall():
        identity = _existing_identity(row)
        if identity is None:
            continue
        keys = {row.get("study_key") or ""}
        doi = normalize_doi(row.get("doi"))
        pmid = normalize_pmid(row.get("pmid"))
        if doi:
            keys.add(f"doi:{doi}")
        if pmid:
            keys.add(f"pmid:{pmid}")
        for study in keys:
            existing_index.setdefault((study,) + identity, row["id"])

    cur.execute(
        """DELETE FROM dataset_measurement_links l
           USING dataset_observations o
           WHERE l.observation_id = o.observation_id
             AND (o.verification_status <> 'verified' OR o.value_canonical IS NULL)"""
    )
    cur.execute(
        """DELETE FROM measurements m
           USING dataset_observations o
           WHERE m.observation_id = o.observation_id AND m.source = 'paper_mining'
             AND (o.verification_status <> 'verified' OR o.value_canonical IS NULL)"""
    )

    counts = {
        "total": len(observations),
        "inserted": 0,
        "deduplicated": 0,
        "unresolved_substance": 0,
        "unresolved_target": 0,
        "unsupported_metric": 0,
    }
    dedup_reasons: dict[str, int] = {}
    batch_index: dict[tuple, int] = {}
    for obs in observations:
        obs = dict(obs)
        metric = obs.get("metric")
        metric_type = canonical_metric(metric)
        record_id, study_key, namespace, study_aliases = _study_context(obs)
        if metric_type is None:
            status = "unsupported_metric"
            counts[status] += 1
            cur.execute(
                """INSERT INTO dataset_measurement_links
                   (observation_id, dataset_id, measurement_id, status, dedup_reason)
                   VALUES (%s, %s, NULL, %s, %s)
                   ON CONFLICT (observation_id) DO UPDATE SET
                       measurement_id = NULL, status = EXCLUDED.status,
                       dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
                (obs["observation_id"], obs["dataset_id"], status, f"metric:{metric}"),
            )
            continue
        is_pk = metric_type in PK_METRICS
        target_id = None
        if not is_pk:
            target_id = resolve_target_name(obs.get("target_name"))
            if target_id is None:
                counts["unresolved_target"] += 1
                cur.execute(
                    """INSERT INTO dataset_measurement_links
                       (observation_id, dataset_id, measurement_id, status, dedup_reason)
                       VALUES (%s, %s, NULL, 'unresolved_target', %s)
                       ON CONFLICT (observation_id) DO UPDATE SET
                           measurement_id = NULL, status = EXCLUDED.status,
                           dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
                    (obs["observation_id"], obs["dataset_id"], f"target:{obs.get('target_name') or ''}"),
                )
                continue
        substance_id = directory.resolve(obs.get("substance_name") or "", namespace)
        if substance_id is None:
            counts["unresolved_substance"] += 1
            cur.execute(
                """INSERT INTO dataset_measurement_links
                   (observation_id, dataset_id, measurement_id, status, dedup_reason)
                   VALUES (%s, %s, NULL, 'unresolved_substance', %s)
                   ON CONFLICT (observation_id) DO UPDATE SET
                       measurement_id = NULL, status = EXCLUDED.status,
                       dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
                (obs["observation_id"], obs["dataset_id"], f"substance:{obs.get('substance_name') or ''}"),
            )
            continue
        row = _build_measurement_row(obs, substance_id, target_id, metric_type, record_id, study_key)
        action_type, signaling_pathway = _extract_context(obs)
        identity = _measurement_identity(
            metric_type,
            substance_id,
            row["target_id"],
            row["relation"],
            row["emax"]
            if metric_type == "Emax"
            else (row["value_nm"] if row["value_nm"] is not None else row["value_canonical"]),
            row["species"],
            action_type,
            signaling_pathway,
            row["dose"],
            row["dose_unit"],
            row["timepoint"],
            row["timepoint_unit"],
        )
        existing_id = existing_by_observation.get(obs["observation_id"])
        if existing_id is not None:
            _update_measurement(cur, existing_id, row)
            counts["inserted"] += 1
            cur.execute(
                """INSERT INTO dataset_measurement_links
                   (observation_id, dataset_id, measurement_id, status, dedup_reason)
                   VALUES (%s, %s, %s, 'inserted', %s)
                   ON CONFLICT (observation_id) DO UPDATE SET
                       measurement_id = EXCLUDED.measurement_id, status = EXCLUDED.status,
                       dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
                (obs["observation_id"], obs["dataset_id"], existing_id, "idempotent refresh"),
            )
            for study in study_aliases:
                batch_index[(study,) + identity] = existing_id
            continue
        duplicate_id = None
        reason = None
        for study in study_aliases:
            duplicate_id = existing_index.get((study,) + identity) or batch_index.get((study,) + identity)
            if duplicate_id is not None:
                reason = (
                    "existing_primary_study_duplicate" if (study,) + identity in existing_index else "batch_duplicate"
                )
                break
        if duplicate_id is not None:
            counts["deduplicated"] += 1
            dedup_reasons[reason] = dedup_reasons.get(reason, 0) + 1
            cur.execute(
                """INSERT INTO dataset_measurement_links
                   (observation_id, dataset_id, measurement_id, status, dedup_reason)
                   VALUES (%s, %s, %s, 'deduplicated', %s)
                   ON CONFLICT (observation_id) DO UPDATE SET
                       measurement_id = EXCLUDED.measurement_id, status = EXCLUDED.status,
                       dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
                (obs["observation_id"], obs["dataset_id"], duplicate_id, reason),
            )
            continue
        new_id = _insert_measurement(cur, row)
        counts["inserted"] += 1
        existing_by_observation[obs["observation_id"]] = new_id
        for study in study_aliases:
            batch_index[(study,) + identity] = new_id
        cur.execute(
            """INSERT INTO dataset_measurement_links
               (observation_id, dataset_id, measurement_id, status, dedup_reason)
               VALUES (%s, %s, %s, 'inserted', %s)
               ON CONFLICT (observation_id) DO UPDATE SET
                   measurement_id = EXCLUDED.measurement_id, status = EXCLUDED.status,
                   dedup_reason = EXCLUDED.dedup_reason, updated_at = now()""",
            (obs["observation_id"], obs["dataset_id"], new_id, "new verified observation"),
        )
    conn.commit()
    cur.close()
    return {
        "catalog_substances_added": added_catalog,
        "counts": counts,
        "dedup_reasons": dedup_reasons,
    }


def _insert_measurement(cur: Any, row: dict[str, Any]) -> int:
    columns = list(MEASUREMENT_COLUMNS)
    placeholders = ", ".join(["%s"] * len(columns))
    values = [Json(row[name]) if name == "assay_context" else row[name] for name in columns]
    cur.execute(
        f"INSERT INTO measurements ({', '.join(columns)}) VALUES ({placeholders}) RETURNING id",
        values,
    )
    return cur.fetchone()["id"]


def _update_measurement(cur: Any, measurement_id: int, row: dict[str, Any]) -> None:
    columns = [name for name in MEASUREMENT_COLUMNS if name not in {"source", "upstream_source", "evidence_tier"}]
    assignments = ", ".join(f"{name} = %s" for name in columns)
    values = [Json(row[name]) if name == "assay_context" else row[name] for name in columns]
    cur.execute(
        f"UPDATE measurements SET {assignments}, updated_at = now() WHERE id = %s",
        values + [measurement_id],
    )
