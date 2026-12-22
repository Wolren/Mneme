"""Versioned study profiles and deterministic unit conversion rules."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


def normalize_unit(unit: str | None) -> str | None:
    """Normalize unit text to a stable lookup key."""
    if unit is None:
        return None
    text = unit.strip()
    if not text:
        return None
    text = text.replace("\u00b5", "u").replace("\u03bc", "u").replace("\u00d7", "*")
    text = text.lower().replace(" ", "")
    replacements = {
        "hr": "h",
        "hrs": "h",
        "hour": "h",
        "hours": "h",
        "minute": "min",
        "minutes": "min",
        "second": "s",
        "seconds": "s",
        "day": "d",
        "days": "d",
    }
    return replacements.get(text, text)


def normalize_metric_key(text: str | None) -> str:
    """Fold metric text for alias matching."""
    if not text:
        return ""
    value = text.strip().lower().replace("\u00bd", "1/2").replace("\u2011", "-")
    return re.sub(r"[\s_\-\.]+", "", value)


@dataclass(frozen=True)
class MetricSpec:
    """One metric definition with canonical unit and plausibility bounds."""

    name: str
    dimension: str
    canonical_unit: str
    unit_factors: dict[str, float]
    min_value: float | None = None
    max_value: float | None = None
    log_scale: bool = False
    log10_molar: bool = False

    def convert(self, value: float | None, unit: str | None) -> tuple[float | None, str | None, list[str]]:
        flags: list[str] = []
        if value is None:
            return None, None, ["missing_value"]
        if self.log_scale:
            key = normalize_unit(unit)
            if self.log10_molar:
                molar_units = {
                    None,
                    "log",
                    "log(m)",
                    "logm",
                    "log10(m)",
                    "log10m",
                    "log(molar)",
                    "log10(molar)",
                    "log(mol/l)",
                    "log10(mol/l)",
                    "m",
                }
                nano_units = {"log(nm)", "lognm", "log10(nm)", "log10nm"}
                if key in molar_units:
                    converted = 10 ** (value + 9) if -18 <= value <= 3 else None
                    if converted is None:
                        flags.append("logvalue_out_of_range")
                elif key in nano_units:
                    converted = 10**value if -15 <= value <= 6 else None
                    if converted is None:
                        flags.append("logvalue_out_of_range")
                else:
                    flags.append(f"unit_not_allowed_for_log_metric:{key}")
                    converted = None
            else:
                if key not in (None, normalize_unit(self.name), "log"):
                    flags.append(f"unit_not_allowed_for_log_metric:{key}")
                if value <= 0 or value > 14:
                    flags.append("pvalue_out_of_range")
                converted = 10 ** (9 - value) if 0 < value <= 14 else None
        else:
            key = normalize_unit(unit)
            if key is None:
                flags.append("missing_unit")
                return None, None, flags
            factor = self.unit_factors.get(key)
            if factor is None:
                flags.append(f"unsupported_unit:{key}")
                return None, None, flags
            converted = value * factor
        if converted is not None:
            if self.min_value is not None and converted < self.min_value:
                flags.append("below_min")
            if self.max_value is not None and converted > self.max_value:
                flags.append("above_max")
            if not math.isfinite(converted):
                flags.append("non_finite_value")
        return converted, self.canonical_unit, flags


@dataclass(frozen=True)
class StudyProfile:
    """Study-type contract: required fields, metrics and aliases."""

    name: str
    version: str
    study_type: str
    required_fields: tuple[str, ...]
    metrics: dict[str, MetricSpec]
    metric_aliases: dict[str, str]
    default_metric: str | None = None

    def resolve_metric(self, text: str | None) -> str | None:
        key = normalize_metric_key(text)
        if not key:
            return self.default_metric
        if key in self.metric_aliases:
            return self.metric_aliases[key]
        for name in self.metrics:
            if key == normalize_metric_key(name):
                return name
        return None

    def convert(self, metric: str, value: float | None, unit: str | None) -> tuple[float | None, str | None, list[str]]:
        spec = self.metrics.get(metric)
        if spec is None:
            return None, None, [f"unsupported_metric:{metric}"]
        return spec.convert(value, unit)


_NM_UNITS = {"nm": 1.0, "um": 1000.0, "mm": 1_000_000.0, "pm": 0.001, "m": 1_000_000_000.0}


def _receptor_profile() -> StudyProfile:
    concentration = _NM_UNITS
    metrics = {
        "Ki": MetricSpec("Ki", "concentration", "nM", concentration, 1e-4, 1e7),
        "Kd": MetricSpec("Kd", "concentration", "nM", concentration, 1e-4, 1e7),
        "IC50": MetricSpec("IC50", "concentration", "nM", concentration, 1e-4, 1e7),
        "EC50": MetricSpec("EC50", "concentration", "nM", concentration, 1e-4, 1e7),
        "pKi": MetricSpec("pKi", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True),
        "pKd": MetricSpec("pKd", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True),
        "pIC50": MetricSpec("pIC50", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True),
        "pEC50": MetricSpec("pEC50", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True),
        "Log Ki": MetricSpec("Log Ki", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True, log10_molar=True),
        "Log Kd": MetricSpec("Log Kd", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True, log10_molar=True),
        "Log IC50": MetricSpec("Log IC50", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True, log10_molar=True),
        "Log EC50": MetricSpec("Log EC50", "concentration", "nM", {}, 1e-4, 1e7, log_scale=True, log10_molar=True),
        "Kb": MetricSpec("Kb", "concentration", "nM", concentration, 1e-4, 1e7),
        "Ke": MetricSpec("Ke", "concentration", "nM", concentration, 1e-4, 1e7),
        "Emax": MetricSpec("Emax", "percent", "%", {"%": 1.0}, 0.0, 300.0),
    }
    aliases = {
        "ki": "Ki",
        "kd": "Kd",
        "ic50": "IC50",
        "ec50": "EC50",
        "pki": "pKi",
        "pkd": "pKd",
        "pic50": "pIC50",
        "pec50": "pEC50",
        "logki": "Log Ki",
        "logkd": "Log Kd",
        "logic50": "Log IC50",
        "logec50": "Log EC50",
        "kb": "Kb",
        "ke": "Ke",
        "emax": "Emax",
        "efficacy": "Emax",
    }
    return StudyProfile(
        name="receptor_affinity",
        version="1.0.0",
        study_type="receptor_affinity",
        required_fields=("substance_name", "target_name", "metric", "value_raw"),
        metrics=metrics,
        metric_aliases=aliases,
    )


def _pk_profile() -> StudyProfile:
    metrics = {
        "Cmax": MetricSpec(
            "Cmax",
            "concentration",
            "ng/mL",
            {"ng/ml": 1.0, "ug/ml": 1000.0, "ug/l": 1.0, "mg/l": 1000.0, "mg/ml": 1_000_000.0, "ng/l": 0.001},
            0.0,
            1e9,
        ),
        "Tmax": MetricSpec("Tmax", "time", "h", {"s": 1 / 3600, "min": 1 / 60, "h": 1.0, "d": 24.0}, 0.0, 1e5),
        "t1/2": MetricSpec("t1/2", "time", "h", {"s": 1 / 3600, "min": 1 / 60, "h": 1.0, "d": 24.0}, 0.0, 1e5),
        "AUC": MetricSpec(
            "AUC",
            "exposure",
            "ng*h/mL",
            {"ng*h/ml": 1.0, "ug*h/ml": 1000.0, "ng/ml*h": 1.0, "ug/ml*h": 1000.0, "ng*min/ml": 1 / 60},
            0.0,
            1e12,
        ),
        "CL": MetricSpec(
            "CL",
            "clearance",
            "mL/min/kg",
            {"ml/min/kg": 1.0, "l/h/kg": 1000 / 60, "ml/h/kg": 1 / 60},
            0.0,
            1e9,
        ),
        "Vd": MetricSpec("Vd", "volume", "L/kg", {"l/kg": 1.0, "ml/kg": 0.001}, 0.0, 1e6),
        "F": MetricSpec("F", "percent", "%", {"%": 1.0}, 0.0, 100.0),
        "Clint": MetricSpec(
            "Clint",
            "clearance",
            "mL/min/kg",
            {"ml/min/kg": 1.0, "l/h/kg": 1000 / 60, "ml/h/kg": 1 / 60},
            0.0,
            1e9,
        ),
        "Protein binding": MetricSpec("Protein binding", "percent", "%", {"%": 1.0}, 0.0, 100.0),
        "Cp": MetricSpec(
            "Cp",
            "concentration",
            "ng/mL",
            {"ng/ml": 1.0, "ug/ml": 1000.0, "ug/l": 1.0, "mg/l": 1000.0, "mg/ml": 1_000_000.0, "ng/l": 0.001},
            0.0,
            1e9,
        ),
    }
    aliases = {
        "cmax": "Cmax",
        "tmax": "Tmax",
        "t1/2": "t1/2",
        "t12": "t1/2",
        "thalf": "t1/2",
        "halflife": "t1/2",
        "auc": "AUC",
        "aucinf": "AUC",
        "auc0inf": "AUC",
        "auc0t": "AUC",
        "cl": "CL",
        "clearance": "CL",
        "vd": "Vd",
        "volumeofdistribution": "Vd",
        "f": "F",
        "bioavailability": "F",
        "clint": "Clint",
        "proteinbinding": "Protein binding",
        "cp": "Cp",
        "cp12hrspostdose": "Cp",
        "plasmaconcentration": "Cp",
    }
    return StudyProfile(
        name="pharmacokinetics",
        version="1.0.0",
        study_type="pharmacokinetics",
        required_fields=("substance_name", "metric", "value_raw"),
        metrics=metrics,
        metric_aliases=aliases,
    )


_PROFILES = {profile.name: profile for profile in (_receptor_profile(), _pk_profile())}


def get_profile(name: str) -> StudyProfile:
    try:
        return _PROFILES[name]
    except KeyError as error:
        available = ", ".join(sorted(_PROFILES))
        raise ValueError(f"unknown study profile {name!r}; available: {available}") from error


def list_profiles() -> list[str]:
    return sorted(_PROFILES)
