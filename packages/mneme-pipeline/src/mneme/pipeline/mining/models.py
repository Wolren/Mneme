"""Typed contracts for deterministic dataset mining and LLM verification."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceRef:
    """Location of one extracted value inside its source artifact."""

    filename: str
    sha256: str
    sheet: str
    row: int
    column: str
    cell: str
    header: str
    raw_row: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Observation:
    """One normalized study observation with provenance and verification state."""

    observation_id: str
    dataset_id: str
    study_type: str
    substance_name: str | None
    target_name: str | None
    metric: str
    value_raw: str
    value_numeric: float | None
    unit: str | None
    value_canonical: float | None
    canonical_unit: str | None
    relation: str | None
    statistic: str | None
    n: int | None
    variance: float | None
    variance_type: str | None
    dose: float | None
    dose_unit: str | None
    timepoint: float | None
    timepoint_unit: str | None
    species: str | None
    tissue: str | None
    method: str | None
    assay_context: dict[str, Any]
    source: dict[str, Any]
    validation_flags: tuple[str, ...] = ()
    verification_status: str = "unverified"
    verification_id: str | None = None
    verifier_model: str | None = None
    verifier_prompt_version: str | None = None
    verifier_confidence: float | None = None
    verifier_reason: str | None = None
    verifier_issues: tuple[str, ...] = ()

    def to_row(self) -> dict[str, Any]:
        data = asdict(self)
        data["validation_flags"] = list(self.validation_flags)
        data["verifier_issues"] = list(self.verifier_issues)
        return data


@dataclass(frozen=True)
class DatasetRecord:
    """Dataset identity and immutable run inputs."""

    dataset_id: str
    title: str
    study_type: str
    profile_name: str
    profile_version: str
    parser_version: str
    source_filename: str
    source_sha256: str
    source_path: str
    mapping_sha256: str
    doi: str | None = None
    pmid: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VerificationResult:
    """Structured LLM verdict for one observation."""

    verification_id: str
    observation_id: str
    model: str
    prompt_version: str
    input_hash: str
    verdict: str
    confidence: float
    issues: tuple[str, ...]
    corrected: dict[str, Any] | None
    reason: str
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["issues"] = list(self.issues)
        return data


OBSERVATION_COLUMNS = (
    "observation_id",
    "dataset_id",
    "study_type",
    "substance_name",
    "target_name",
    "metric",
    "value_raw",
    "value_numeric",
    "unit",
    "value_canonical",
    "canonical_unit",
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
    "assay_context",
    "source",
    "validation_flags",
    "verification_status",
    "verification_id",
    "verifier_model",
    "verifier_prompt_version",
    "verifier_confidence",
    "verifier_reason",
    "verifier_issues",
)
