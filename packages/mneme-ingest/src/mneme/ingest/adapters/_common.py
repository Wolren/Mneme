"""Shared parsing helpers for pharmacology source adapters."""

from __future__ import annotations

import bz2
import gzip
import json
import lzma
import re
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from mneme.core.provenance import normalize_doi, normalize_pmid

SPECIES = {
    "homo sapiens": "human",
    "human": "human",
    "rattus norvegicus": "rat",
    "rat": "rat",
    "mus musculus": "mouse",
    "mouse": "mouse",
    "cavia porcellus": "guinea pig",
    "guinea pig": "guinea pig",
    "oryctolagus cuniculus": "rabbit",
    "rabbit": "rabbit",
    "sus scrofa": "pig",
    "pig": "pig",
    "porcine": "pig",
    "bos taurus": "cow",
    "bovine": "cow",
    "calf": "cow",
    "canis lupus familiaris": "dog",
    "canis familiaris": "dog",
    "dog": "dog",
    "macaca mulatta": "rhesus macaque",
    "chlorocebus sabaeus": "green monkey",
    "danio rerio": "zebrafish",
    "xenopus laevis": "frog",
    "frog": "frog",
    "chick": "chicken",
    "chicken": "chicken",
    "gallus gallus": "chicken",
    "equus caballus": "horse",
    "horse": "horse",
    "ovis aries": "sheep",
    "sheep": "sheep",
    "felis catus": "cat",
    "cat": "cat",
    "meriones unguiculatus": "gerbil",
    "cricetulus griseus": "hamster",
    "hamster": "hamster",
}


def normalise_species(text: str | None) -> str:
    raw = (text or "").strip()
    lowered = raw.lower().replace("?", "").strip()
    if not lowered or lowered in {"undefined", "unknown", "not applicable"}:
        return "unspecified"
    if lowered in SPECIES:
        return SPECIES[lowered]
    if lowered.startswith("homo"):
        return "human"
    if lowered.startswith("rattus"):
        return "rat"
    if lowered.startswith("mus "):
        return "mouse"
    return raw[:64]


def p_value_to_nm(value: float) -> float:
    return 10 ** (9 - value)


def invert_relation(relation: str | None) -> str | None:
    return {">": "<", "<": ">", ">=": "<=", "<=": ">="}.get(relation, relation)


def normalize_relation(text: str | None) -> str | None:
    raw = (text or "").strip().replace("≥", ">=").replace("≤", "<=")
    if raw in {"", "="}:
        return None
    return raw


def extract_doi(text: str | None) -> str | None:
    raw = (text or "").strip()
    match = re.search(r"10\.\d{4,9}/[^\s|;,]+", raw)
    return normalize_doi(match.group(0)) if match else None


def extract_pmid(text: str | None) -> str:
    raw = (text or "").strip()
    match = re.search(r"(?:pubmed[^0-9]*|list_uids=|/)(\d{5,9})", raw, re.I)
    if match:
        return match.group(1)
    return normalize_pmid(raw)


def load_resource_json(name: str) -> dict:
    resource = files("mneme.ingest.adapters").joinpath("data", name)
    return json.loads(resource.read_text(encoding="utf-8"))


@contextmanager
def open_text(path: str | Path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".gz":
        handle = gzip.open(path, "rt", encoding="utf-8-sig", errors="replace", newline="")
    elif suffix == ".xz":
        handle = lzma.open(path, "rt", encoding="utf-8-sig", errors="replace", newline="")
    elif suffix == ".bz2":
        handle = bz2.open(path, "rt", encoding="utf-8-sig", errors="replace", newline="")
    else:
        handle = open(path, encoding="utf-8-sig", errors="replace", newline="")
    try:
        yield handle
    finally:
        handle.close()
