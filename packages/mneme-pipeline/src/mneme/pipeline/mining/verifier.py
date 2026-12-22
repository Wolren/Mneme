"""LLM verification gate for mined observations with a deterministic response cache."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

from .models import Observation, VerificationResult
from .tabular import canonical_json, sha256_bytes

PROMPT_VERSION = "verify-observation-v1"
MIN_CONFIDENCE = 0.8

SYSTEM_PROMPT = """You verify extracted pharmacology observations against source evidence.
Return ONLY a JSON object with these keys:
- observation_id: string copied from the input
- verdict: "verified", "flagged", or "rejected"
- confidence: number from 0 to 1
- issues: array of short strings
- corrected: object with corrected fields, or null
- reason: one short sentence

Rules:
1. Confirm the substance, target, metric, value, unit, relation, species and context match the source evidence.
2. Check unit conversion and canonical value when present.
3. Mark flagged when evidence is ambiguous or a field is missing.
4. Mark rejected when the value or identity contradicts the source.
5. Use corrected only for a clear correction; never invent values.
6. Use verified only when every extracted field is supported by the evidence."""

Transport = Callable[[list[dict[str, str]]], str]


class VerificationError(RuntimeError):
    """Raised when the LLM response is unavailable or invalid."""


def _strip_json(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    return cleaned.strip()


def verification_payload(observation: Observation, evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the canonical evidence payload sent to a verifier."""
    data = observation.to_row()
    for key in (
        "verification_status",
        "verification_id",
        "verifier_model",
        "verifier_prompt_version",
        "verifier_confidence",
        "verifier_reason",
        "verifier_issues",
    ):
        data.pop(key, None)
    return {
        "observation": data,
        "source_evidence": evidence if evidence is not None else observation.source,
    }


def build_verification_payload(observation: Observation, evidence: dict[str, Any] | None = None) -> str:
    return canonical_json(verification_payload(observation, evidence))


def verification_identity(model: str, prompt_version: str, input_hash: str) -> tuple[str, str]:
    """Return the verification id and cache key for one model and input."""
    cache_key = sha256_bytes(
        canonical_json({"model": model, "prompt_version": prompt_version, "input_hash": input_hash}).encode()
    )
    return "ver_" + cache_key[:24], cache_key


def parse_verification_response(
    raw: str,
    *,
    observation_id: str,
    model: str,
    prompt_version: str,
    input_hash: str,
    verification_id: str,
    cached: bool = False,
) -> VerificationResult:
    text = _strip_json(raw)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise VerificationError(f"verifier returned invalid JSON: {error}") from error
    if not isinstance(data, dict):
        raise VerificationError("verifier response must be a JSON object")
    verdict = data.get("verdict")
    if verdict not in {"verified", "flagged", "rejected"}:
        raise VerificationError(f"invalid verdict: {verdict!r}")
    confidence = data.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= float(confidence) <= 1:
        raise VerificationError("confidence must be a number between 0 and 1")
    issues = data.get("issues", [])
    if not isinstance(issues, list) or any(not isinstance(item, str) for item in issues):
        raise VerificationError("issues must be an array of strings")
    corrected = data.get("corrected")
    if corrected is not None and not isinstance(corrected, dict):
        raise VerificationError("corrected must be an object or null")
    reason = data.get("reason")
    if not isinstance(reason, str):
        raise VerificationError("reason must be a string")
    response_id = data.get("observation_id")
    if response_id is not None and str(response_id) != observation_id:
        raise VerificationError("verifier response observation_id does not match")
    return VerificationResult(
        verification_id=verification_id,
        observation_id=observation_id,
        model=model,
        prompt_version=prompt_version,
        input_hash=input_hash,
        verdict=str(verdict),
        confidence=float(confidence),
        issues=tuple(issues),
        corrected=corrected,
        reason=reason,
        cached=cached,
    )


class LLMVerifier:
    """OpenAI-compatible verifier with content-addressed response cache."""

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        cache_dir: str | Path | None = None,
        timeout: int = 120,
        retries: int = 3,
        transport: Transport | None = None,
        prompt_version: str = PROMPT_VERSION,
    ):
        self.endpoint = endpoint or os.environ.get("MNEME_LLM_ENDPOINT", "http://127.0.0.1:11435/v1/chat/completions")
        self.model = model or os.environ.get("MNEME_LLM_MODEL", "lunaris")
        self.api_key = api_key or os.environ.get("MNEME_LLM_API_KEY")
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.timeout = timeout
        self.retries = retries
        self.transport = transport
        self.prompt_version = prompt_version

    def _http_transport(self, messages: list[dict[str, str]]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": 1024,
        }
        headers = {"Content-Type": "application/json", "User-Agent": "MNEME/1.0"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.endpoint, data=json.dumps(payload).encode(), headers=headers)
        with urlopen(request, timeout=self.timeout) as response:
            data = json.loads(response.read())
        try:
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as error:
            raise VerificationError("endpoint response lacks choices[0].message.content") from error

    def _call(self, messages: list[dict[str, str]]) -> str:
        transport = self.transport or self._http_transport
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                return transport(messages)
            except (URLError, TimeoutError, VerificationError, json.JSONDecodeError) as error:
                last_error = error
                if attempt < self.retries - 1:
                    time.sleep(2**attempt)
        raise VerificationError(f"verifier call failed: {last_error}")

    def verify(self, observation: Observation) -> VerificationResult:
        payload = build_verification_payload(observation)
        input_hash = sha256_bytes(payload.encode())
        verification_id, cache_key = verification_identity(self.model, self.prompt_version, input_hash)
        cache_path = self.cache_dir / f"{cache_key}.json" if self.cache_dir else None
        if cache_path and cache_path.exists():
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            return parse_verification_response(
                json.dumps(cached, ensure_ascii=False),
                observation_id=observation.observation_id,
                model=self.model,
                prompt_version=self.prompt_version,
                input_hash=input_hash,
                verification_id=verification_id,
                cached=True,
            )

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": payload},
        ]
        raw = self._call(messages)
        result = parse_verification_response(
            raw,
            observation_id=observation.observation_id,
            model=self.model,
            prompt_version=self.prompt_version,
            input_hash=input_hash,
            verification_id=verification_id,
        )
        if cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = cache_path.with_suffix(".tmp")
            stored = result.to_dict()
            stored.pop("cached", None)
            temp_path.write_text(canonical_json(stored) + "\n", encoding="utf-8")
            os.replace(temp_path, cache_path)
        return result


def apply_verification(observation: Observation, result: VerificationResult) -> Observation:
    """Apply the acceptance policy to one verified observation."""
    if observation.validation_flags:
        status = "flagged"
    elif result.verdict == "rejected":
        status = "rejected"
    elif result.verdict == "flagged":
        status = "flagged"
    elif (
        result.verdict == "verified"
        and result.confidence >= MIN_CONFIDENCE
        and result.corrected is None
        and not result.issues
    ):
        status = "verified"
    else:
        status = "flagged"
    return replace(
        observation,
        verification_status=status,
        verification_id=result.verification_id,
        verifier_model=result.model,
        verifier_prompt_version=result.prompt_version,
        verifier_confidence=result.confidence,
        verifier_reason=result.reason,
        verifier_issues=result.issues,
    )


def verify_observations(
    observations: list[Observation], verifier: LLMVerifier
) -> tuple[list[Observation], list[VerificationResult]]:
    """Verify every observation and return updated rows with results."""
    updated: list[Observation] = []
    results: list[VerificationResult] = []
    for observation in sorted(observations, key=lambda item: item.observation_id):
        result = verifier.verify(observation)
        results.append(result)
        updated.append(apply_verification(observation, result))
    return updated, results
