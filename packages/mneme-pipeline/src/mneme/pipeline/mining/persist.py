"""Idempotent PostgreSQL persistence for mined datasets and verifications."""

from __future__ import annotations

from typing import Any

from psycopg2.extras import Json

from .models import DatasetRecord, Observation, VerificationResult


def persist_dataset(
    conn,
    dataset: DatasetRecord,
    observations: list[Observation],
    verifications: list[VerificationResult] = (),
    manifest: dict[str, Any] | None = None,
) -> None:
    """Upsert one dataset, its observations and their LLM verifications."""
    cur = conn.cursor()
    try:
        cur.execute(
            """INSERT INTO datasets
               (dataset_id, title, study_type, profile_name, profile_version, parser_version,
                source_filename, source_sha256, mapping_sha256, doi, pmid, manifest)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (dataset_id) DO UPDATE SET
                   title = EXCLUDED.title,
                   study_type = EXCLUDED.study_type,
                   profile_name = EXCLUDED.profile_name,
                   profile_version = EXCLUDED.profile_version,
                   parser_version = EXCLUDED.parser_version,
                   source_filename = EXCLUDED.source_filename,
                   source_sha256 = EXCLUDED.source_sha256,
                   mapping_sha256 = EXCLUDED.mapping_sha256,
                   doi = EXCLUDED.doi,
                   pmid = EXCLUDED.pmid,
                   manifest = EXCLUDED.manifest""",
            (
                dataset.dataset_id,
                dataset.title,
                dataset.study_type,
                dataset.profile_name,
                dataset.profile_version,
                dataset.parser_version,
                dataset.source_filename,
                dataset.source_sha256,
                dataset.mapping_sha256,
                dataset.doi,
                dataset.pmid,
                Json(manifest or {}),
            ),
        )
        for observation in sorted(observations, key=lambda item: item.observation_id):
            row = observation.to_row()
            cur.execute(
                """INSERT INTO dataset_observations
                   (observation_id, dataset_id, study_type, substance_name, target_name, metric,
                    value_raw, value_numeric, unit, value_canonical, canonical_unit, relation,
                    statistic, n, variance, variance_type, dose, dose_unit, timepoint, timepoint_unit,
                    species, tissue, method, assay_context, source, validation_flags,
                    verification_status, verification_id, verifier_model, verifier_prompt_version,
                    verifier_confidence, verifier_reason, verifier_issues)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (observation_id) DO UPDATE SET
                       dataset_id = EXCLUDED.dataset_id,
                       study_type = EXCLUDED.study_type,
                       substance_name = EXCLUDED.substance_name,
                       target_name = EXCLUDED.target_name,
                       metric = EXCLUDED.metric,
                       value_raw = EXCLUDED.value_raw,
                       value_numeric = EXCLUDED.value_numeric,
                       unit = EXCLUDED.unit,
                       value_canonical = EXCLUDED.value_canonical,
                       canonical_unit = EXCLUDED.canonical_unit,
                       relation = EXCLUDED.relation,
                       statistic = EXCLUDED.statistic,
                       n = EXCLUDED.n,
                       variance = EXCLUDED.variance,
                       variance_type = EXCLUDED.variance_type,
                       dose = EXCLUDED.dose,
                       dose_unit = EXCLUDED.dose_unit,
                       timepoint = EXCLUDED.timepoint,
                       timepoint_unit = EXCLUDED.timepoint_unit,
                       species = EXCLUDED.species,
                       tissue = EXCLUDED.tissue,
                       method = EXCLUDED.method,
                       assay_context = EXCLUDED.assay_context,
                       source = EXCLUDED.source,
                       validation_flags = EXCLUDED.validation_flags,
                       verification_status = EXCLUDED.verification_status,
                       verification_id = EXCLUDED.verification_id,
                       verifier_model = EXCLUDED.verifier_model,
                       verifier_prompt_version = EXCLUDED.verifier_prompt_version,
                       verifier_confidence = EXCLUDED.verifier_confidence,
                       verifier_reason = EXCLUDED.verifier_reason,
                       verifier_issues = EXCLUDED.verifier_issues""",
                (
                    row["observation_id"],
                    row["dataset_id"],
                    row["study_type"],
                    row["substance_name"],
                    row["target_name"],
                    row["metric"],
                    row["value_raw"],
                    row["value_numeric"],
                    row["unit"],
                    row["value_canonical"],
                    row["canonical_unit"],
                    row["relation"],
                    row["statistic"],
                    row["n"],
                    row["variance"],
                    row["variance_type"],
                    row["dose"],
                    row["dose_unit"],
                    row["timepoint"],
                    row["timepoint_unit"],
                    row["species"],
                    row["tissue"],
                    row["method"],
                    Json(row["assay_context"]),
                    Json(row["source"]),
                    Json(row["validation_flags"]),
                    row["verification_status"],
                    row["verification_id"],
                    row["verifier_model"],
                    row["verifier_prompt_version"],
                    row["verifier_confidence"],
                    row["verifier_reason"],
                    Json(row["verifier_issues"]),
                ),
            )
        known = {observation.observation_id for observation in observations}
        for result in sorted(verifications, key=lambda item: item.verification_id):
            if result.observation_id not in known:
                continue
            cur.execute(
                """INSERT INTO dataset_verifications
                   (verification_id, observation_id, model, prompt_version, input_hash, verdict,
                    confidence, issues, corrected, reason, cached)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (verification_id) DO UPDATE SET
                       model = EXCLUDED.model,
                       prompt_version = EXCLUDED.prompt_version,
                       input_hash = EXCLUDED.input_hash,
                       verdict = EXCLUDED.verdict,
                       confidence = EXCLUDED.confidence,
                       issues = EXCLUDED.issues,
                       corrected = EXCLUDED.corrected,
                       reason = EXCLUDED.reason,
                       cached = EXCLUDED.cached""",
                (
                    result.verification_id,
                    result.observation_id,
                    result.model,
                    result.prompt_version,
                    result.input_hash,
                    result.verdict,
                    result.confidence,
                    Json(list(result.issues)),
                    Json(result.corrected) if result.corrected is not None else None,
                    result.reason,
                    result.cached,
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
