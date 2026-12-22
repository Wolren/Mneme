"""
MNEME - LLM-based grid labeling extraction.
Takes extracted tables and uses an LLM to identify:
 - Compound identifiers
 - Target names
 - Affinity/potency values and metric types
 - Action type (agonist/antagonist/etc.)
 - Signaling pathway (Gi/o, Gs, beta-arrestin, etc.)
 - Assay method context
 - Units, footnotes, and additional parameters (Emax, Hill slope)
"""

import json
import os
import re
from urllib.request import Request, urlopen

SYSTEM_PROMPT = """You are a pharmacology data extraction assistant. Given a table from a research paper, identify columns containing pharmacological data.

For each row, output a JSON array of objects with these fields:
- compound: compound identifier (number, name, abbreviation)
- target: target identifier (protein/receptor/gene name)
- metric_type: affinity metric type (Ki, IC50, EC50, Kd, pIC50, pEC50, Emax, %inhibition, etc.)
- relation: inequality symbol if present (">", "<", "=", "~", or null)
- value: the numeric value as a float
- unit: unit string (nM, uM, mM, pM, %, etc.)
- action_type: pharmacological action if specified in the table ("agonist", "antagonist", "inverse agonist", "partial agonist", "allosteric modulator", "binder", "PAM", "NAM", or null)
- pathway: signaling pathway if specified ("Gi/o", "Gs", "Gq/11", "beta-arrestin", "beta-arrestin2", or null)
- species: organism if specified (default "human")
- emax: Emax value if present (float or null)
- hill_slope: Hill slope if present (float or null)
- notes: footnotes or annotations

Rules:
1. Infer metric_type from column headers. "Ki (nM)" -> metric_type=Ki, unit=nM
2. Infer action_type from column headers like "5-HT2A EC50 (Gi/o)" -> pathway=Gi/o, metric_type=EC50
3. Infer pathway from column headers like "D2 Gi/o" or "D2 cAMP" or "beta-arrestin recruitment"
4. Detect action type from table title or column group labels like "Agonist activity" or "Antagonist potency"
5. Convert units to standard form (uM->nM, microM->nM, etc.)
6. For "ND", "nt", ">10000" etc., include value as null and put text in notes
7. For ranged values (e.g., "1.2-3.4"), use the midpoint
8. For ">X" or "<X" values, include the numeric X as value and set the relation field
9. Empty cells should be marked as null
10. Extract Emax and Hill slope when present in adjacent columns

Return ONLY the JSON array, no other text."""


def build_table_prompt(table):
    """Build the table extraction prompt for the LLM."""
    headers = table.get("headers", [])
    rows = table.get("rows", [])
    table_title = table.get("title", "")
    footnotes = table.get("footnotes", "")

    # Format as markdown table
    md_parts = []
    if table_title:
        md_parts.append(f"Table title: {table_title}")
    if footnotes:
        md_parts.append(f"Footnotes: {footnotes}")

    md_parts.append("| " + " | ".join(headers) + " |\n" + "| " + " | ".join(["---"] * len(headers)) + " |\n")

    for row in rows[:50]:
        md_parts.append("| " + " | ".join([str(c) if c else "" for c in row]) + " |\n")

    if len(rows) > 50:
        md_parts.append(f"\n... ({len(rows) - 50} more rows truncated)\n")

    prompt = "Extract binding affinity data from this table:\n\n" + "".join(md_parts)
    return prompt


def parse_llm_response(raw_response):
    """Parse the LLM's JSON response into structured extractions."""
    text = raw_response.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", text, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
            except json.JSONDecodeError:
                return []
        else:
            return []

    if not isinstance(data, list):
        data = [data]

    results = []
    for item in data:
        entry = {
            "compound_original": str(item.get("compound", item.get("compound_id", item.get("compound_name", "")))),
            "target_original": str(item.get("target", item.get("target_name", item.get("receptor", "")))),
            "metric_type": str(item.get("metric_type", item.get("metric", item.get("type", "Ki")))),
            "relation": str(item.get("relation")) if item.get("relation") else None,
            "value_original": _sanitize_value(item.get("value")),
            "unit_original": str(item.get("unit", item.get("units", ""))),
            "action_type_original": str(item.get("action_type")) if item.get("action_type") else None,
            "pathway_original": str(item.get("pathway")) if item.get("pathway") else None,
            "species_original": str(item.get("species", "human")),
            "footnote": str(item.get("notes", item.get("note", ""))),
        }
        # Activity properties (Emax, Hill slope)
        props = {}
        emax = item.get("emax")
        if emax is not None:
            try:
                props["Emax"] = {"property_type": "Emax", "value": float(emax), "units": "%"}
            except (ValueError, TypeError):
                pass
        hill = item.get("hill_slope")
        if hill is not None:
            try:
                props["Hill slope"] = {"property_type": "Hill slope", "value": float(hill), "units": None}
            except (ValueError, TypeError):
                pass
        entry["activity_properties"] = props

        if entry["compound_original"] and entry["target_original"]:
            results.append(entry)

    return results


def _sanitize_value(val):
    """Convert a value to float or None."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        pass
    s = str(val).strip()
    if s.lower() in ("", "nd", "nt", "n.d.", "n.t.", "-", "na", "n/a"):
        return None
    match = re.match(r">\s*([\d.]+)", s)
    if match:
        return float(match.group(1))
    match = re.match(r"<\s*([\d.]+)", s)
    if match:
        return float(match.group(1))
    match = re.match(r"([\d.]+)\s*[–-]\s*([\d.]+)", s)
    if match:
        return (float(match.group(1)) + float(match.group(2))) / 2
    try:
        return float(s)
    except ValueError:
        return None


def call_llm(prompt, endpoint_url=None, model=None, retries=3):
    """Call an LLM endpoint for grid labeling with retries and confidence scoring."""
    endpoint = endpoint_url or os.environ.get("MNEME_LLM_ENDPOINT", "http://127.0.0.1:11435/v1/chat/completions")
    model_name = model or os.environ.get("MNEME_LLM_MODEL", "lunaris")

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
    }

    last_error = None
    for attempt in range(retries):
        try:
            req = Request(
                endpoint,
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "MNEME/1.0",
                },
            )
            with urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read())
                content = result["choices"][0]["message"]["content"]

            # Validate the response parses as JSON
            parsed = json.loads(content) if content.strip().startswith("[") else content
            if isinstance(parsed, list) and len(parsed) > 0:
                return content, "high"
            elif isinstance(parsed, list):
                return content, "empty"
            else:
                return content, "medium"

        except json.JSONDecodeError as e:
            last_error = str(e)
            if attempt < retries - 1:
                wait = 2**attempt
                print(f"  LLM retry {attempt + 1}/{retries} after JSON error: {e}")
                import time

                time.sleep(wait)
            continue
        except Exception as e:
            if attempt < retries - 1:
                wait = 2**attempt
                print(f"  LLM retry {attempt + 1}/{retries} after error: {e}")
                import time

                time.sleep(wait)
            last_error = str(e)
            continue

    print(f"  LLM call failed after {retries} retries: {last_error}")
    return None, "failed"


def process_table(table, endpoint_url=None, model=None, dry_run=False):
    """Process a table through LLM extraction."""
    prompt = build_table_prompt(table)

    if dry_run:
        print(f"Prompt ({len(prompt)} chars):")
        print(prompt[:1000])
        return []

    raw, confidence = call_llm(prompt, endpoint_url, model)
    if raw is None:
        return []

    extractions = parse_llm_response(raw)
    for ext in extractions:
        ext["raw_llm_response"] = raw
        ext["llm_model"] = model or os.environ.get("MNEME_LLM_MODEL", "lunaris")
        ext["llm_confidence"] = confidence

    return extractions
