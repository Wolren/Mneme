"""Deterministic CSV and XLSX source-data extraction with cell provenance."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from mneme.core.normalizer import sanitize

from .models import DatasetRecord, Observation, SourceRef
from .profiles import StudyProfile, get_profile, normalize_unit

PARSER_VERSION = "1.0.0"

SCALAR_ROLES = (
    "substance_name",
    "target_name",
    "metric",
    "value_raw",
    "unit",
    "relation",
    "statistic",
    "n",
    "variance",
    "variance_type",
    "dose",
    "dose_unit",
    "timepoint",
    "timepoint_unit",
    "species",
    "tissue",
    "method",
)


@dataclass(frozen=True)
class MiningResult:
    dataset: DatasetRecord
    observations: list[Observation]
    skipped: list[dict[str, Any]]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def column_letter(index: int) -> str:
    """Convert a one-based column index to spreadsheet letters."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return format(value, ".15g")
    return str(value).strip()


def clean_value_text(text: str) -> str:
    """Normalize numeric cell text before deterministic sanitizing."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
    cleaned = cleaned.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    cleaned = cleaned.replace("\u00b5", "u").replace("\u03bc", "u")
    cleaned = re.sub(
        r"(?<=\d)[\u00a0\u202f ](?=\d{3}(?:[\u00a0\u202f ]\d{3})*(?:[.,]\d+)?(?:\D|$))",
        "",
        cleaned,
    )
    cleaned = re.sub(r"(?<!\b0),(?=\d{3}(?:\D|$))", "", cleaned)
    cleaned = re.sub(r"(?<=\d),(?=\d)", ".", cleaned)
    cleaned = re.sub(r"^([<>~]=?)\s+", r"\1", cleaned)
    return " ".join(cleaned.split())


def _relation(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip().replace("\u2265", ">=").replace("\u2264", "<=")
    if text in ("", "="):
        return None
    return text


def _header_key(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _iter_rows(path: Path, mapping: dict[str, Any]) -> Iterator[tuple[str, int, list[str]]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            for index, row in enumerate(reader, start=1):
                yield "csv", index, [_cell_text(value) for value in row]
        return
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl

        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet_name = mapping.get("sheet")
            if sheet_name:
                matches = [name for name in workbook.sheetnames if name == sheet_name]
                if not matches:
                    matches = [name for name in workbook.sheetnames if name.lower() == str(sheet_name).lower()]
                if not matches:
                    raise ValueError(f"sheet {sheet_name!r} not found in {path.name}")
                sheet_name = matches[0]
            else:
                sheet_name = workbook.sheetnames[0]
            worksheet = workbook[sheet_name]
            for index, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
                yield sheet_name, index, [_cell_text(value) for value in row]
        finally:
            workbook.close()
        return
    raise ValueError(f"unsupported tabular source type: {path.suffix}")


def load_mapping(path: Path) -> dict[str, Any]:
    mapping = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(mapping, dict):
        raise ValueError("mapping must be a JSON object")
    if not mapping.get("profile"):
        raise ValueError("mapping requires a profile name")
    columns = mapping.get("columns")
    if not isinstance(columns, dict) or not columns:
        raise ValueError("mapping requires a columns object")
    return mapping


def prepare_mapping(mapping: dict[str, Any], profile: StudyProfile) -> tuple[dict[str, str], dict[str, Any], list[str]]:
    """Validate mapping roles against a study profile."""
    if mapping.get("profile_version") not in (None, profile.version):
        raise ValueError(
            f"mapping targets profile version {mapping.get('profile_version')!r}, installed is {profile.version!r}"
        )
    columns: dict[str, str] = {str(role): str(header) for role, header in mapping["columns"].items()}
    unknown_roles = sorted(set(columns) - set(SCALAR_ROLES))
    if unknown_roles:
        raise ValueError(f"unknown mapping columns: {', '.join(unknown_roles)}")
    missing_required = [role for role in profile.required_fields if role not in columns]
    if missing_required:
        raise ValueError(f"mapping lacks required fields for {profile.name}: {', '.join(missing_required)}")
    defaults: dict[str, Any] = dict(mapping.get("defaults") or {})
    context_columns: list[str] = list(mapping.get("context_columns") or [])
    return columns, defaults, context_columns


def resolve_columns(
    columns: dict[str, str], headers: list[str], source_name: str
) -> tuple[dict[str, int], dict[str, int | None]]:
    """Resolve mapped header names to column indexes."""
    header_lookup: dict[str, int] = {}
    for index, header in enumerate(headers):
        key = _header_key(header)
        if not key:
            continue
        if key in header_lookup:
            raise ValueError(f"duplicate header {header!r} in {source_name}")
        header_lookup[key] = index
    role_columns: dict[str, int] = {}
    for role, header in columns.items():
        key = _header_key(header)
        if key not in header_lookup:
            raise ValueError(f"mapped header {header!r} for {role} not found in {source_name}")
        role_columns[role] = header_lookup[key]
    return role_columns, header_lookup


def observations_from_table(
    profile: StudyProfile,
    mapping: dict[str, Any],
    headers: list[str],
    rows: list[tuple[str, int, list[str]]],
    *,
    dataset_id: str,
    source_filename: str,
    source_sha256: str,
    sheet_extra: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[Observation], list[dict[str, Any]]]:
    """Normalize table rows into observations with shared provenance rules."""
    columns, defaults, context_columns = prepare_mapping(mapping, profile)
    role_columns, header_lookup = resolve_columns(columns, headers, source_filename)
    context_indexes = {header: header_lookup.get(_header_key(header)) for header in context_columns}
    sheet_extra = sheet_extra or {}
    observations: list[Observation] = []
    skipped: list[dict[str, Any]] = []
    for sheet, row_number, values in rows:

        def cell(role: str) -> str:
            index = role_columns.get(role)
            if index is None or index >= len(values):
                return ""
            return values[index]

        def field(role: str) -> str | None:
            raw = cell(role).strip()
            if raw:
                return raw
            default = defaults.get(role)
            return None if default is None else str(default).strip()

        substance = field("substance_name")
        target = field("target_name")
        metric_raw = field("metric")
        value_raw = cell("value_raw").strip()
        missing_fields = []
        if not substance:
            missing_fields.append("substance_name")
        if "target_name" in profile.required_fields and not target:
            missing_fields.append("target_name")
        if "metric" in profile.required_fields and not metric_raw:
            missing_fields.append("metric")
        if "value_raw" in profile.required_fields and not value_raw:
            missing_fields.append("value_raw")
        if missing_fields:
            skipped.append({"sheet": sheet, "row": row_number, "reason": "missing_" + missing_fields[0]})
            continue

        cleaned = clean_value_text(value_raw)
        parsed = sanitize(cleaned)
        if parsed["is_missing"] or parsed["value"] is None:
            skipped.append({"sheet": sheet, "row": row_number, "reason": "missing_value"})
            continue
        numeric = float(parsed["value"])
        metric = profile.resolve_metric(metric_raw)
        flags: list[str] = []
        if metric is None:
            metric = metric_raw or "unknown"
            flags.append(f"unsupported_metric:{metric}")

        explicit_unit = field("unit")
        embedded_unit = parsed.get("unit")
        unit = explicit_unit or embedded_unit
        if explicit_unit and embedded_unit and normalize_unit(explicit_unit) != normalize_unit(embedded_unit):
            flags.append(f"unit_conflict:{embedded_unit}:{explicit_unit}")
        value_canonical, canonical_unit, conversion_flags = profile.convert(metric, numeric, unit)
        flags.extend(conversion_flags)

        explicit_relation = field("relation")
        relation = _relation(explicit_relation) or _relation(parsed.get("relation"))
        if (
            explicit_relation
            and parsed.get("relation")
            and _relation(explicit_relation) != _relation(parsed["relation"])
        ):
            flags.append("relation_conflict")
        metric_spec = profile.metrics.get(metric)
        if metric_spec and metric_spec.log_scale and not metric_spec.log10_molar and relation:
            relation = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(relation, relation)

        variance_raw = field("variance")
        variance = None
        variance_type = field("variance_type")
        if variance_raw:
            variance_parsed = sanitize(clean_value_text(variance_raw))
            if variance_parsed["value"] is None:
                flags.append("invalid_variance")
            else:
                variance = float(variance_parsed["value"])
        elif parsed.get("components", {}).get("sem") is not None:
            variance = float(parsed["components"]["sem"])
            variance_type = variance_type or "SEM"

        n_value = None
        n_raw = field("n")
        if n_raw:
            n_parsed = sanitize(clean_value_text(n_raw))
            if n_parsed["value"] is None or float(n_parsed["value"]) < 1:
                flags.append("invalid_n")
            else:
                n_value = int(round(float(n_parsed["value"])))

        def optional_number(role: str, flag: str) -> float | None:
            raw = field(role)
            if not raw:
                return None
            parsed_value = sanitize(clean_value_text(raw))
            if parsed_value["value"] is None:
                flags.append(flag)
                return None
            return float(parsed_value["value"])

        dose = optional_number("dose", "invalid_dose")
        timepoint = optional_number("timepoint", "invalid_timepoint")
        assay_context: dict[str, Any] = dict(defaults.get("assay_context") or {})
        for header, index in context_indexes.items():
            if index is not None and index < len(values) and values[index].strip():
                assay_context[header] = values[index].strip()
        if parsed.get("note"):
            assay_context["value_note"] = parsed["note"]

        raw_row = {
            header: values[index].strip()
            for index, header in enumerate(headers)
            if header and index < len(values) and values[index].strip()
        }
        value_col_index = role_columns["value_raw"] + 1
        source = SourceRef(
            filename=source_filename,
            sha256=source_sha256,
            sheet=sheet,
            row=row_number,
            column=column_letter(value_col_index),
            cell=f"{column_letter(value_col_index)}{row_number}",
            header=headers[role_columns["value_raw"]],
            raw_row=raw_row,
            extra=sheet_extra.get(sheet, {}),
        )
        observation_id = (
            "obs_"
            + sha256_bytes(
                "|".join(
                    [
                        dataset_id,
                        sheet,
                        str(row_number),
                        source.column,
                        substance or "",
                        target or "",
                        metric,
                        value_raw,
                        unit or "",
                        relation or "",
                    ]
                ).encode()
            )[:24]
        )
        observations.append(
            Observation(
                observation_id=observation_id,
                dataset_id=dataset_id,
                study_type=profile.study_type,
                substance_name=substance,
                target_name=target,
                metric=metric,
                value_raw=value_raw,
                value_numeric=numeric,
                unit=unit,
                value_canonical=value_canonical,
                canonical_unit=canonical_unit,
                relation=relation,
                statistic=field("statistic"),
                n=n_value,
                variance=variance,
                variance_type=variance_type,
                dose=dose,
                dose_unit=field("dose_unit"),
                timepoint=timepoint,
                timepoint_unit=field("timepoint_unit"),
                species=field("species"),
                tissue=field("tissue"),
                method=field("method"),
                assay_context=assay_context,
                source=source.to_dict(),
                validation_flags=tuple(flags),
            )
        )

    observations.sort(key=lambda item: item.observation_id)
    skipped.sort(key=lambda item: (item["sheet"], item["row"], item["reason"]))
    return observations, skipped


def mine_tabular(
    input_path: str | Path,
    mapping_path: str | Path,
    *,
    title: str | None = None,
    doi: str | None = None,
    pmid: str | None = None,
) -> MiningResult:
    """Extract normalized observations from a CSV or XLSX source-data file."""
    source_path = Path(input_path)
    mapping_file = Path(mapping_path)
    mapping_bytes = mapping_file.read_bytes()
    mapping = json.loads(mapping_bytes.decode("utf-8"))
    profile: StudyProfile = get_profile(str(mapping.get("profile")))
    prepare_mapping(mapping, profile)
    header_row = int(mapping.get("header_row", 1))
    source_sha = sha256_file(source_path)
    mapping_sha = sha256_bytes(mapping_bytes)
    dataset_id = (
        "ds_"
        + sha256_bytes(f"{source_sha}|{mapping_sha}|{profile.name}|{profile.version}|{PARSER_VERSION}".encode())[:16]
    )

    headers: list[str] | None = None
    rows: list[tuple[str, int, list[str]]] = []
    for sheet, row_number, values in _iter_rows(source_path, mapping):
        if row_number == header_row:
            headers = values
            break
        if row_number > header_row:
            break
    if headers is None:
        raise ValueError(f"header row {header_row} not found in {source_path.name}")
    for sheet, row_number, values in _iter_rows(source_path, mapping):
        if row_number <= header_row:
            continue
        if not any(value.strip() for value in values):
            continue
        rows.append((sheet, row_number, values))

    observations, skipped = observations_from_table(
        profile,
        mapping,
        headers,
        rows,
        dataset_id=dataset_id,
        source_filename=source_path.name,
        source_sha256=source_sha,
    )
    dataset = DatasetRecord(
        dataset_id=dataset_id,
        title=title or source_path.stem,
        study_type=profile.study_type,
        profile_name=profile.name,
        profile_version=profile.version,
        parser_version=PARSER_VERSION,
        source_filename=source_path.name,
        source_sha256=source_sha,
        source_path=str(source_path.resolve()),
        mapping_sha256=mapping_sha,
        doi=doi,
        pmid=pmid,
    )
    return MiningResult(dataset=dataset, observations=observations, skipped=skipped)
