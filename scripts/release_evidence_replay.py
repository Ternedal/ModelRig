#!/usr/bin/env python3
"""Replay a release gate's evidence from bytes on disk (#2111).

The system release gate validates refs structurally. A ref's 64-hex tail is a
digest the gate's producer computed over its own receipt, so a structurally
valid ref proves nothing until that digest is recomputed from the artifact.
This module holds one replay rule per gate. Each rule:

- reads the artifact the producer wrote (or, for VoiceRig, the acceptance input
  the producer hashed);
- requires the producer's own schema and "qualified" flags;
- recomputes the digest exactly the producer's way and requires the artifact's
  ref, and the manifest's ref, to equal it.

The canonical JSON forms are copied from the producers and pinned by
``tests/workflow_release_evidence_replay.py`` against the producers' own
``_canonical`` functions, so the two cannot drift silently. A gate without a
rule cannot be replayed: the caller treats that as not replayed, never as PASS.

This replays digests; it does not re-run physical measurements or authenticate
who produced an artifact (#2265).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024


class EvidenceReplayError(RuntimeError):
    pass


def canonical_ascii(value: Any) -> bytes:
    """sort_keys, compact, ensure_ascii=True -- most producers (allow_nan is moot for valid JSON)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def canonical_utf8(value: Any) -> bytes:
    """sort_keys, compact, ensure_ascii=False -- the VoiceRig acceptance digest."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_artifact(path: Path) -> Mapping[str, Any]:
    try:
        # Bounded read: never more than the limit plus one byte in memory.
        with path.open("rb") as handle:
            raw = handle.read(MAX_ARTIFACT_BYTES + 1)
    except OSError as exc:
        raise EvidenceReplayError(f"evidence artifact cannot be read: {path.name}") from exc
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise EvidenceReplayError(f"evidence artifact is too large: {path.name}")
    def _no_constant(name: str) -> Any:
        raise ValueError(f"non-finite JSON constant {name}")

    def _finite_float(text: str) -> float:
        number = float(text)
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("non-finite JSON number")
        return number

    try:
        # Non-finite numbers (NaN, Infinity, 1e999) are not valid evidence and
        # cannot be canonicalised by the producers: refuse them here.
        value = json.loads(raw.decode("utf-8"), parse_constant=_no_constant, parse_float=_finite_float)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        # ValueError covers JSON syntax, non-finite numbers and integers past
        # Python's digit limit; RecursionError covers absurdly deep nesting.
        raise EvidenceReplayError(f"evidence artifact is not finite UTF-8 JSON: {path.name}") from exc
    if not isinstance(value, dict):
        raise EvidenceReplayError(f"evidence artifact is not a JSON object: {path.name}")
    return value


def _require(value: Mapping[str, Any], fields: Mapping[str, Any], gate: str) -> None:
    for name, expected in fields.items():
        actual = value.get(name)
        same = actual is expected if isinstance(expected, bool) else (type(actual) is type(expected) and actual == expected)
        if not same:
            raise EvidenceReplayError(f"{gate}: artifact {name} is not {expected!r}")


def _unsigned_digest(artifact: Mapping[str, Any], ref_field: str, canonical: Callable[[Any], bytes]) -> tuple[str, str]:
    ref = artifact.get(ref_field)
    if not isinstance(ref, str):
        raise EvidenceReplayError(f"artifact has no {ref_field}")
    unsigned = dict(artifact)
    unsigned.pop(ref_field, None)
    return ref, _sha256(canonical(unsigned))


def _verdict_rule(prefix: str, sha_of: Callable[[Mapping[str, Any]], Any], required: Mapping[str, Any],
                  ref_field: str = "release_evidence_ref",
                  canonical: Callable[[Any], bytes] = canonical_ascii) -> Callable[[str, Mapping[str, Any], str], None]:
    """Producers whose digest is over their own receipt minus the ref field."""

    def rule(gate: str, artifact: Mapping[str, Any], manifest_ref: str) -> None:
        _require(artifact, required, gate)
        ref, digest = _unsigned_digest(artifact, ref_field, canonical)
        sha = sha_of(artifact)
        if not isinstance(sha, str):
            raise EvidenceReplayError(f"{gate}: artifact does not name its Git SHA")
        expected = f"{prefix}:{sha}:{digest}"
        if ref != expected:
            raise EvidenceReplayError(f"{gate}: the artifact's ref does not match its own bytes")
        if manifest_ref != expected:
            raise EvidenceReplayError(f"{gate}: the manifest ref is not the replayed artifact's ref")

    return rule


def _pins(artifact: Mapping[str, Any]) -> str | None:
    repos = artifact.get("repositories")
    if not isinstance(repos, list) or len(repos) != 4:
        return None
    shas = [r.get("git_sha") for r in repos if isinstance(r, dict)]
    return ":".join(shas) if len(shas) == 4 and all(isinstance(s, str) for s in shas) else None


def _voicerig_rule(gate: str, acceptance: Mapping[str, Any], manifest_ref: str) -> None:
    """VoiceRig's ref hashes the acceptance input: re-run the producer's own validation on it."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kaliv_voicerig_physical_qualifier as producer  # noqa: E402

    parts = manifest_ref.split(":")
    if len(parts) != 3:
        raise EvidenceReplayError(f"{gate}: malformed manifest ref")
    try:
        verdict = producer.qualify(acceptance, expected_voicerig_sha=parts[1])
    except producer.VoiceRigPhysicalQualificationError as exc:
        raise EvidenceReplayError(f"{gate}: the producer rejects the acceptance input: {exc}") from exc
    if verdict.get("release_evidence_ref") != manifest_ref:
        raise EvidenceReplayError(f"{gate}: the manifest ref is not the replayed acceptance's ref")


RULES: dict[str, Callable[[str, Mapping[str, Any], str], None]] = {
    "software_exact_green": _verdict_rule(
        "kaliv-software-exact-green", _pins,
        {"schema": "kaliv-system/software-exact-green-verdict/v1", "state": "QUALIFIED",
         "software_exact_green_gate_satisfied": True, "production_activation": False}),
    "repository_authority": _verdict_rule(
        "kaliv-repository-authority", _pins,
        {"schema": "kaliv-system/repository-authority-verdict/v1", "state": "QUALIFIED",
         "repository_authority_gate_satisfied": True, "production_activation": False}),
    "consciousness_live_lifecycle": _verdict_rule(
        "consciousness-live-lifecycle", lambda a: a.get("candidate_git_sha"),
        {"schema": "kaliv-consciousness-core/live-lifecycle-verdict/v1", "state": "QUALIFIED",
         "consciousness_live_lifecycle_gate_satisfied": True, "production_activation": False}),
    "end_to_end_latency": _verdict_rule(
        "kaliv-end-to-end-latency", lambda a: a.get("candidate_git_sha"),
        {"schema": "kaliv-system/end-to-end-latency-verdict/v2",
         "state": "MEASURED", "real_event": True, "simulated": False, "replay": False,
         "end_to_end_latency_gate_satisfied": True, "production_activation": False}),
    "recovery_soak": _verdict_rule(
        "kaliv-recovery-soak", lambda a: a.get("candidate_sha"),
        {"schema": "kaliv-recovery-soak-qualification/v1", "qualified": True, "production_activation": False}),
    "visionrig_physical_perception": _verdict_rule(
        "visionrig-physical-perception", lambda a: a["visionrig"].get("service_revision")
        if isinstance(a.get("visionrig"), dict) else None,
        {"schema": "visionrig/physical-perception-qualification/v2"}),
    "bodyrig_android_live_body": _verdict_rule(
        "kaliv-body-android-physical-gate", lambda a: a.get("exact_head"),
        {"schema": "modelrig.kaliv-body.android-physical-gate/v1", "status": "pass",
         "live_body_qualified": True, "visual_acceptance": True, "production_activation": False},
        ref_field="evidence_ref"),
    "voicerig_physical_acceptance": _voicerig_rule,
}


def replay(gate: str, manifest_ref: str, artifact_path: Path) -> None:
    """Raise EvidenceReplayError unless the artifact replays to exactly ``manifest_ref``."""
    rule = RULES.get(gate)
    if rule is None:
        raise EvidenceReplayError(f"{gate}: no replay rule; this gate's evidence cannot be replayed")
    artifact = load_artifact(artifact_path)
    if gate == "visionrig_physical_perception":
        gate_block = artifact.get("gate")
        if not isinstance(gate_block, dict) or gate_block.get("passed") is not True \
                or gate_block.get("physical_perception_qualified") is not True:
            raise EvidenceReplayError(f"{gate}: artifact gate is not passed and qualified")
        for name in ("raw_sensor_authority_granted", "identity_authority_granted", "production_activation"):
            if gate_block.get(name) is not False:
                raise EvidenceReplayError(f"{gate}: artifact gate {name} must remain false")
    try:
        rule(gate, artifact, manifest_ref)
    except EvidenceReplayError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        # Any other malformation follows the normal failure path, never a traceback.
        raise EvidenceReplayError(f"{gate}: evidence artifact cannot be replayed: {type(exc).__name__}") from exc
