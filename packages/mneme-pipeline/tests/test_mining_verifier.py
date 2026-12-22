"""Tests for the LLM verification gate and deterministic cache."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mneme.pipeline.mining.tabular import mine_tabular
from mneme.pipeline.mining.verifier import (
    LLMVerifier,
    VerificationError,
    apply_verification,
    verify_observations,
)

FIXTURES = Path(__file__).parent / "fixtures" / "mining"


def _observations():
    return mine_tabular(FIXTURES / "receptor_affinity.csv", FIXTURES / "receptor_affinity.mapping.json").observations


def _transport(verdict="verified", confidence=0.95, issues=None, corrected=None, calls=None):
    def send(messages):
        if calls is not None:
            calls.append(messages)
        payload = json.loads(messages[-1]["content"])
        observation = payload["observation"]
        return json.dumps(
            {
                "observation_id": observation["observation_id"],
                "verdict": verdict,
                "confidence": confidence,
                "issues": issues or [],
                "corrected": corrected,
                "reason": "checked against source row",
            }
        )

    return send


def test_verified_observations_are_accepted_and_cached(tmp_path):
    observations = _observations()
    calls = []
    verifier = LLMVerifier(model="test-model", cache_dir=tmp_path, transport=_transport(calls=calls))
    updated, results = verify_observations(observations, verifier)
    assert len(calls) == len(observations)
    assert all(item.verification_status == "verified" for item in updated)
    assert all(result.cached is False for result in results)
    assert len(list(tmp_path.glob("*.json"))) == len(observations)

    second_calls = []
    second_verifier = LLMVerifier(
        model="test-model",
        cache_dir=tmp_path,
        transport=_transport(calls=second_calls),
    )
    updated_again, results_again = verify_observations(observations, second_verifier)
    assert second_calls == []
    assert [item.verification_status for item in updated_again] == [item.verification_status for item in updated]
    assert all(result.cached is True for result in results_again)
    assert [result.verification_id for result in results_again] == [result.verification_id for result in results]


def test_acceptance_policy_requires_clean_high_confidence_verdict(tmp_path):
    observation = _observations()[0]
    low = LLMVerifier(model="test", cache_dir=tmp_path / "low", transport=_transport(confidence=0.5)).verify(
        observation
    )
    assert apply_verification(observation, low).verification_status == "flagged"

    issues = LLMVerifier(
        model="test", cache_dir=tmp_path / "issues", transport=_transport(issues=["unit differs"])
    ).verify(observation)
    assert apply_verification(observation, issues).verification_status == "flagged"

    corrected = LLMVerifier(
        model="test", cache_dir=tmp_path / "corrected", transport=_transport(corrected={"value_canonical": 99.0})
    ).verify(observation)
    assert apply_verification(observation, corrected).verification_status == "flagged"

    rejected = LLMVerifier(
        model="test", cache_dir=tmp_path / "rejected", transport=_transport(verdict="rejected")
    ).verify(observation)
    assert apply_verification(observation, rejected).verification_status == "rejected"


def test_validation_flags_block_acceptance_even_with_verified_llm(tmp_path):
    observation = _observations()[0]
    from dataclasses import replace

    flagged = replace(observation, validation_flags=("unsupported_unit:banana",))
    result = LLMVerifier(model="test", cache_dir=tmp_path, transport=_transport()).verify(flagged)
    assert apply_verification(flagged, result).verification_status == "flagged"


def test_malformed_llm_response_fails_closed(tmp_path):
    observation = _observations()[0]
    verifier = LLMVerifier(
        model="test",
        retries=1,
        cache_dir=tmp_path,
        transport=lambda messages: "not json",
    )
    with pytest.raises(VerificationError):
        verifier.verify(observation)
    assert list(tmp_path.glob("*.json")) == []


def test_cache_is_keyed_by_model_and_prompt_version(tmp_path):
    observation = _observations()[0]
    first = LLMVerifier(model="model-a", cache_dir=tmp_path, transport=_transport()).verify(observation)
    other_model = LLMVerifier(model="model-b", cache_dir=tmp_path, transport=_transport()).verify(observation)
    assert first.verification_id != other_model.verification_id
    assert other_model.cached is False
