#!/usr/bin/env python3
"""Fail-closed cross-repository Kaliv system release qualification.

This gate binds a release candidate to exact Git commit SHAs for the core rigs
and to explicit evidence for the physical/runtime gates that repository CI
cannot prove. It never activates production and never treats CI as a substitute
for physical or human acceptance.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_fingerprint  # noqa: E402  (ADR-SYS-002 D4: the one lineage rule)
import release_evidence_replay  # noqa: E402  (#2111: QUALIFIED only when every PASS ref replays)

SCHEMA = "kaliv-system-release-manifest/v2"
VERDICT_SCHEMA = "kaliv-system-release-verdict/v3"
_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_RELEASE_ID = re.compile(r"^kaliv-rc-[A-Za-z0-9._-]{1,64}$")
_ANDROID_LIVE_BODY_REF = re.compile(
    r"^kaliv-body-android-physical-gate:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_SOFTWARE_EXACT_GREEN_REF = re.compile(
    r"^kaliv-software-exact-green:"
    r"([0-9a-f]{40}):([0-9a-f]{40}):([0-9a-f]{40}):([0-9a-f]{40}):"
    r"([0-9a-f]{64})$"
)
_REPOSITORY_AUTHORITY_REF = re.compile(
    r"^kaliv-repository-authority:"
    r"([0-9a-f]{40}):([0-9a-f]{40}):([0-9a-f]{40}):([0-9a-f]{40}):"
    r"([0-9a-f]{64})$"
)
_RECOVERY_SOAK_REF = re.compile(
    r"^kaliv-recovery-soak:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_CONSCIOUSNESS_LIFECYCLE_REF = re.compile(
    r"^consciousness-live-lifecycle:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_VISIONRIG_PHYSICAL_REF = re.compile(
    r"^visionrig-physical-perception:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_VOICERIG_PHYSICAL_REF = re.compile(
    r"^voicerig-physical-acceptance:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_END_TO_END_LATENCY_REF = re.compile(
    r"^kaliv-end-to-end-latency:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_BODYRIG_M6_REF = re.compile(
    r"^bodyrig-digital-twin-m6:([0-9a-f]{40}):([0-9a-f]{64})$"
)
_BODYRIG_PHOTOREAL_REF = re.compile(
    r"^bodyrig-photoreal-likeness:([0-9a-f]{40}):([0-9a-f]{64})$"
)

REQUIRED_REPOSITORIES = (
    "Ternedal/ModelRig",
    "Ternedal/BodyRig",
    "Ternedal/VisionRig",
    "Ternedal/VoiceRig",
)

REQUIRED_GATES = (
    "software_exact_green",
    "consciousness_live_lifecycle",
    "visionrig_physical_perception",
    "voicerig_physical_acceptance",
    "bodyrig_photoreal_likeness",
    "bodyrig_digital_twin_m6",
    "bodyrig_android_live_body",
    "end_to_end_latency",
    "recovery_soak",
    "repository_authority",
)

# ADR-SYS-001: two named releases over the same ten gates. Kaliv Embodied
# requires all ten. Kaliv V1 requires the seven that do not depend on a human
# accepting a photoreal body. The three body gates keep their evidence rules in
# both scopes; in a V1 manifest they are reported as deferred, never as passed
# by omission. BodyRig stays in the pin set for both scopes.
BODY_GATES = (
    "bodyrig_photoreal_likeness",
    "bodyrig_digital_twin_m6",
    "bodyrig_android_live_body",
)
V1_GATES = tuple(gate for gate in REQUIRED_GATES if gate not in BODY_GATES)
RELEASE_SCOPE_GATES: Mapping[str, tuple[str, ...]] = {
    "v1": V1_GATES,
    "embodied": REQUIRED_GATES,
}

_ALLOWED_STATUS = {"PASS", "PENDING", "FAIL"}
_MAX_EVIDENCE_REFS = 32
_MAX_REF_LEN = 512


class SystemReleaseManifestError(RuntimeError):
    """The supplied release manifest is malformed or overclaims authority."""


def _release_equivalent(evidence_sha: str, pinned_sha: str) -> tuple[bool, str]:
    """Seam for the contract tests; production path is ADR-SYS-002 D4."""
    exclusions = release_fingerprint.load_exclusions(_REPO_ROOT)
    return release_fingerprint.equivalent(_REPO_ROOT, evidence_sha, pinned_sha, exclusions)


def _modelrig_evidence_matches_pin(evidence_sha: str, pinned_sha: str) -> bool:
    """ADR-SYS-002 D4: the evidence commit is the pin, or an ancestor of the pin
    with the same release fingerprint.

    Before ADR-SYS-002 the rule was "ancestor with the identical Git tree",
    which a documentation-only commit on main broke. The fingerprint leaves
    the documentation class out and keeps everything the rig runs in
    (``scripts/release_fingerprint.py``). Unknown or unavailable commits are
    non-equivalent evidence: fail closed without turning that into an
    infrastructure authority error. An unusable exclusion list, or no git at
    all, IS an authority error.
    """
    if evidence_sha == pinned_sha:
        return True
    try:
        exclusions = release_fingerprint.load_exclusions(_REPO_ROOT)
    except release_fingerprint.FingerprintError as exc:
        raise SystemReleaseManifestError(
            "release fingerprint exclusion list is unusable: " + str(exc)
        ) from exc
    del exclusions  # loaded only to fail loudly before any lineage answer
    try:
        ok, _reason = _release_equivalent(evidence_sha, pinned_sha)
    except release_fingerprint.FingerprintError:
        return False
    except OSError as exc:
        raise SystemReleaseManifestError(
            "cannot verify ModelRig evidence ancestry/fingerprint equivalence"
        ) from exc
    return bool(ok)


@dataclass(frozen=True)
class SystemReleaseVerdict:
    schema: str
    release_id: str
    state: str
    release_scope: str
    release_ready: bool
    production_activation: bool
    pinned_repositories: dict[str, str]
    pinned_release_fingerprints: dict[str, str | None]
    pending_gates: tuple[str, ...]
    failed_gates: tuple[str, ...]
    deferred_gates: tuple[str, ...]
    # #2111: True only when every in-scope PASS ref was recomputed from its artifact.
    evidence_replayed: bool = False
    replay_failures: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "release_id": self.release_id,
            "state": self.state,
            "release_scope": self.release_scope,
            "release_ready": self.release_ready,
            "production_activation": self.production_activation,
            "pinned_repositories": dict(self.pinned_repositories),
            "pinned_release_fingerprints": dict(self.pinned_release_fingerprints),
            "pending_gates": list(self.pending_gates),
            "failed_gates": list(self.failed_gates),
            "deferred_gates": list(self.deferred_gates),
            "evidence_replayed": self.evidence_replayed,
            "replay_failures": list(self.replay_failures),
        }


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SystemReleaseManifestError(f"{name} must be an object")
    return value


def _exact_keys(value: Mapping[str, Any], expected: set[str], name: str) -> None:
    keys = set(value)
    missing = sorted(expected - keys)
    extra = sorted(keys - expected)
    if missing or extra:
        detail = []
        if missing:
            detail.append("missing " + ", ".join(missing))
        if extra:
            detail.append("unknown " + ", ".join(extra))
        raise SystemReleaseManifestError(f"{name} has invalid fields: {'; '.join(detail)}")


def _validate_repositories(value: Any) -> dict[str, str]:
    if not isinstance(value, list) or not value:
        raise SystemReleaseManifestError("repositories must be a non-empty list")

    pinned: dict[str, str] = {}
    for index, raw in enumerate(value):
        item = _require_mapping(raw, f"repositories[{index}]")
        _exact_keys(item, {"repository", "git_sha"}, f"repositories[{index}]")
        repository = item["repository"]
        git_sha = item["git_sha"]
        if not isinstance(repository, str) or not repository.strip():
            raise SystemReleaseManifestError(
                f"repositories[{index}].repository must be nonblank"
            )
        repository = repository.strip()
        if repository in pinned:
            raise SystemReleaseManifestError(f"duplicate repository pin: {repository}")
        if not isinstance(git_sha, str) or _SHA40.fullmatch(git_sha) is None:
            raise SystemReleaseManifestError(
                f"{repository} must be pinned to a lowercase 40-hex Git SHA"
            )
        pinned[repository] = git_sha

    missing = [name for name in REQUIRED_REPOSITORIES if name not in pinned]
    if missing:
        raise SystemReleaseManifestError(
            "missing required repository pins: " + ", ".join(missing)
        )
    return pinned


def _validate_evidence_refs(value: Any, gate: str, *, require: bool) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > _MAX_EVIDENCE_REFS:
        raise SystemReleaseManifestError(
            f"{gate}.evidence_refs must be a bounded list"
        )
    refs: list[str] = []
    for index, ref in enumerate(value):
        if (
            not isinstance(ref, str)
            or not ref.strip()
            or len(ref.strip()) > _MAX_REF_LEN
        ):
            raise SystemReleaseManifestError(
                f"{gate}.evidence_refs[{index}] must be a bounded nonblank reference"
            )
        refs.append(ref.strip())
    if len(set(refs)) != len(refs):
        raise SystemReleaseManifestError(f"{gate}.evidence_refs contains duplicates")
    if require and not refs:
        raise SystemReleaseManifestError(
            f"{gate} cannot PASS without explicit evidence"
        )
    return tuple(refs)


def _validate_gates(
    value: Any,
    *,
    modelrig_sha: str,
    bodyrig_sha: str,
    visionrig_sha: str,
    voicerig_sha: str,
    scope_gates: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    gates = _require_mapping(value, "gates")
    expected = set(REQUIRED_GATES)
    _exact_keys(gates, expected, "gates")

    pending: list[str] = []
    failed: list[str] = []
    deferred: list[str] = []
    for gate in REQUIRED_GATES:
        entry = _require_mapping(gates[gate], gate)
        _exact_keys(entry, {"status", "evidence_refs"}, gate)
        status = entry["status"]
        if status not in _ALLOWED_STATUS:
            raise SystemReleaseManifestError(
                f"{gate}.status must be PASS, PENDING or FAIL"
            )
        refs = _validate_evidence_refs(
            entry["evidence_refs"],
            gate,
            require=status == "PASS",
        )
        if gate == "software_exact_green" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "software_exact_green PASS requires exactly one "
                    "cross-repository qualification evidence ref"
                )
            match = _SOFTWARE_EXACT_GREEN_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "software_exact_green PASS requires canonical "
                    "kaliv-software-exact-green evidence"
                )
            expected_pins = (
                modelrig_sha,
                bodyrig_sha,
                visionrig_sha,
                voicerig_sha,
            )
            if match.groups()[:4] != expected_pins:
                raise SystemReleaseManifestError(
                    "software_exact_green evidence repository SHAs do not match "
                    "the pinned release revisions"
                )
        if gate == "repository_authority" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "repository_authority PASS requires exactly one "
                    "cross-repository authority evidence ref"
                )
            match = _REPOSITORY_AUTHORITY_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "repository_authority PASS requires canonical "
                    "kaliv-repository-authority evidence"
                )
            expected_pins = (
                modelrig_sha,
                bodyrig_sha,
                visionrig_sha,
                voicerig_sha,
            )
            if match.groups()[:4] != expected_pins:
                raise SystemReleaseManifestError(
                    "repository_authority evidence repository SHAs do not match "
                    "the pinned release revisions"
                )
        if gate == "recovery_soak" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "recovery_soak PASS requires exactly one "
                    "qualification evidence ref"
                )
            match = _RECOVERY_SOAK_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "recovery_soak PASS requires canonical "
                    "kaliv-recovery-soak evidence"
                )
            if not _modelrig_evidence_matches_pin(match.group(1), modelrig_sha):
                raise SystemReleaseManifestError(
                    "recovery_soak evidence is not release-fingerprint-equivalent "
                    "to the pinned ModelRig revision (ADR-SYS-002 D4)"
                )
        if gate == "consciousness_live_lifecycle" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "consciousness_live_lifecycle PASS requires exactly one "
                    "lifecycle qualification evidence ref"
                )
            match = _CONSCIOUSNESS_LIFECYCLE_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "consciousness_live_lifecycle PASS requires exact-head-bound "
                    "consciousness-live-lifecycle evidence"
                )
            if not _modelrig_evidence_matches_pin(match.group(1), modelrig_sha):
                raise SystemReleaseManifestError(
                    "consciousness_live_lifecycle evidence is not release-fingerprint-equivalent "
                    "to the pinned ModelRig revision (ADR-SYS-002 D4)"
                )
        if gate == "visionrig_physical_perception" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "visionrig_physical_perception PASS requires exactly one "
                    "physical qualification evidence ref"
                )
            match = _VISIONRIG_PHYSICAL_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "visionrig_physical_perception PASS requires exact-head-bound "
                    "visionrig-physical-perception evidence"
                )
            if match.group(1) != visionrig_sha:
                raise SystemReleaseManifestError(
                    "visionrig_physical_perception evidence is bound to a different "
                    "VisionRig Git SHA"
                )
        if gate == "voicerig_physical_acceptance" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "voicerig_physical_acceptance PASS requires exactly one "
                    "physical acceptance evidence ref"
                )
            match = _VOICERIG_PHYSICAL_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "voicerig_physical_acceptance PASS requires canonical "
                    "voicerig-physical-acceptance evidence"
                )
            if match.group(1) != voicerig_sha:
                raise SystemReleaseManifestError(
                    "voicerig_physical_acceptance evidence is bound to a different "
                    "VoiceRig Git SHA"
                )
        if gate == "bodyrig_photoreal_likeness" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "bodyrig_photoreal_likeness PASS requires exactly one "
                    "canonical Photoreal evidence ref"
                )
            match = _BODYRIG_PHOTOREAL_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "bodyrig_photoreal_likeness PASS requires canonical "
                    "bodyrig-photoreal-likeness evidence"
                )
            if match.group(1) != bodyrig_sha:
                raise SystemReleaseManifestError(
                    "bodyrig_photoreal_likeness evidence is bound to a different "
                    "BodyRig Git SHA"
                )
        if gate == "bodyrig_digital_twin_m6" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "bodyrig_digital_twin_m6 PASS requires exactly one "
                    "canonical M6 evidence ref"
                )
            match = _BODYRIG_M6_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "bodyrig_digital_twin_m6 PASS requires canonical "
                    "bodyrig-digital-twin-m6 evidence"
                )
            if match.group(1) != bodyrig_sha:
                raise SystemReleaseManifestError(
                    "bodyrig_digital_twin_m6 evidence is bound to a different "
                    "BodyRig Git SHA"
                )
        if gate == "bodyrig_android_live_body" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "bodyrig_android_live_body PASS requires exactly one "
                    "independent physical gate evidence ref"
                )
            match = _ANDROID_LIVE_BODY_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "bodyrig_android_live_body PASS requires exact-head-bound "
                    "kaliv-body-android-physical-gate evidence refs"
                )
            if not _modelrig_evidence_matches_pin(match.group(1), modelrig_sha):
                raise SystemReleaseManifestError(
                    "bodyrig_android_live_body evidence is not release-fingerprint-equivalent "
                    "to the pinned ModelRig revision (ADR-SYS-002 D4)"
                )
        if gate == "end_to_end_latency" and status == "PASS":
            if len(refs) != 1:
                raise SystemReleaseManifestError(
                    "end_to_end_latency PASS requires exactly one "
                    "measurement qualification evidence ref"
                )
            match = _END_TO_END_LATENCY_REF.fullmatch(refs[0])
            if match is None:
                raise SystemReleaseManifestError(
                    "end_to_end_latency PASS requires exact-head-bound "
                    "kaliv-end-to-end-latency evidence"
                )
            if not _modelrig_evidence_matches_pin(match.group(1), modelrig_sha):
                raise SystemReleaseManifestError(
                    "end_to_end_latency evidence is not release-fingerprint-equivalent "
                    "to the pinned ModelRig revision (ADR-SYS-002 D4)"
                )
        if gate not in scope_gates:
            # Outside the release scope a gate cannot block and cannot be
            # claimed: anything but PASS is deferred, and a PASS was held to
            # the same evidence rules above.
            if status != "PASS":
                deferred.append(gate)
        elif status == "PENDING":
            pending.append(gate)
        elif status == "FAIL":
            failed.append(gate)
    return tuple(pending), tuple(failed), tuple(deferred)


_MANIFEST_KEYS = {"schema", "release_id", "release_scope", "repositories", "gates", "production_activation"}


def _artifact_paths(root: Mapping[str, Any]) -> dict[str, str]:
    raw = root.get("evidence_artifacts", {})
    if not isinstance(raw, Mapping):
        raise SystemReleaseManifestError("evidence_artifacts must be an object")
    paths: dict[str, str] = {}
    for gate, rel in raw.items():
        if gate not in REQUIRED_GATES:
            raise SystemReleaseManifestError(f"evidence_artifacts names an unknown gate: {gate}")
        if not isinstance(rel, str) or not rel or len(rel) > 256:
            raise SystemReleaseManifestError(f"evidence_artifacts.{gate} must be a bounded relative path")
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts or rel.startswith(("/", "\\")) or ":" in rel:
            raise SystemReleaseManifestError(f"evidence_artifacts.{gate} must stay inside the artifacts directory")
        paths[gate] = rel
    return paths


def _replay(root: Mapping[str, Any], scope_gates: Sequence[str], artifacts_root: Path | None) -> tuple[bool, tuple[str, ...]]:
    """(replayed, failures). Not replayed when no artifacts directory or no artifact map is given."""
    paths = _artifact_paths(root)
    if artifacts_root is None or not paths:
        return False, ()
    base = artifacts_root.resolve()
    failures: list[str] = []
    for gate in scope_gates:
        entry = root["gates"][gate]
        if entry["status"] != "PASS":
            continue
        rel = paths.get(gate)
        if rel is None:
            failures.append(f"{gate}: no evidence artifact")
            continue
        path = (base / rel).resolve()
        if base not in path.parents:
            failures.append(f"{gate}: evidence artifact escapes the artifacts directory")
            continue
        try:
            release_evidence_replay.replay(gate, entry["evidence_refs"][0], path)
        except release_evidence_replay.EvidenceReplayError as exc:
            failures.append(str(exc))
    return not failures, tuple(failures)


def evaluate_manifest(manifest: Mapping[str, Any], artifacts_root: Path | None = None) -> SystemReleaseVerdict:
    """Structural validation, then (#2111) a replay of every in-scope PASS ref from its artifact.

    ``QUALIFIED`` / ``release_ready=true`` require both. A manifest that is
    structurally complete but was not replayed is ``STRUCTURAL_ONLY`` and never
    release-ready; one whose replay fails is ``BLOCKED`` with ``replay_failures``.
    """
    root = _require_mapping(manifest, "manifest")
    keys = set(root)
    _exact_keys(
        {k: root[k] for k in keys - {"evidence_artifacts"}},
        _MANIFEST_KEYS,
        "manifest",
    )

    if root["schema"] != SCHEMA:
        raise SystemReleaseManifestError("unsupported release manifest schema")
    release_id = root["release_id"]
    if not isinstance(release_id, str) or _RELEASE_ID.fullmatch(release_id) is None:
        raise SystemReleaseManifestError("release_id must be kaliv-rc-<bounded-id>")

    release_scope = root["release_scope"]
    if not isinstance(release_scope, str) or release_scope not in RELEASE_SCOPE_GATES:
        raise SystemReleaseManifestError(
            "release_scope must be one of: " + ", ".join(sorted(RELEASE_SCOPE_GATES))
        )

    # This qualification surface deliberately cannot activate production.
    if root["production_activation"] is not False:
        raise SystemReleaseManifestError(
            "system release qualification cannot activate production"
        )

    pinned = _validate_repositories(root["repositories"])
    pending, failed, deferred = _validate_gates(
        root["gates"],
        modelrig_sha=pinned["Ternedal/ModelRig"],
        bodyrig_sha=pinned["Ternedal/BodyRig"],
        visionrig_sha=pinned["Ternedal/VisionRig"],
        voicerig_sha=pinned["Ternedal/VoiceRig"],
        scope_gates=RELEASE_SCOPE_GATES[release_scope],
    )
    structurally_ready = not pending and not failed
    replayed, replay_failures = (
        _replay(root, RELEASE_SCOPE_GATES[release_scope], artifacts_root)
        if structurally_ready else (False, ())
    )
    if structurally_ready:
        _artifact_paths(root)  # validate the map even when no directory was given
    ready = structurally_ready and replayed
    if ready:
        state = "QUALIFIED"
    elif structurally_ready and not replay_failures:
        state = "STRUCTURAL_ONLY"
    else:
        state = "BLOCKED"
    return SystemReleaseVerdict(
        schema=VERDICT_SCHEMA,
        release_id=release_id,
        state=state,
        release_scope=release_scope,
        release_ready=ready,
        production_activation=False,
        pinned_repositories=pinned,
        pinned_release_fingerprints={
            "Ternedal/ModelRig": _release_fingerprint_or_none(pinned["Ternedal/ModelRig"])
        },
        pending_gates=pending,
        failed_gates=failed,
        deferred_gates=deferred,
        evidence_replayed=replayed,
        replay_failures=replay_failures,
    )


def _release_fingerprint_or_none(sha: str) -> str | None:
    """ADR-SYS-002 D7: the pinned ModelRig fingerprint, when this checkout holds the commit.

    None when the commit is not in this checkout (the gate also runs on
    manifests built elsewhere); never an error, because the verdict's authority
    comes from the gate rules, not from this annotation.
    """
    try:
        return release_fingerprint.fingerprint(_REPO_ROOT, sha)
    except (release_fingerprint.FingerprintError, OSError):
        return None


def load_manifest(path: Path) -> Mapping[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SystemReleaseManifestError("release manifest cannot be read") from exc
    if len(raw) > 1024 * 1024:
        raise SystemReleaseManifestError("release manifest is too large")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemReleaseManifestError("release manifest is not valid UTF-8 JSON") from exc
    return _require_mapping(value, "manifest")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--artifacts-dir", type=Path, default=None,
                        help="directory holding the evidence_artifacts (default: the manifest's directory)")
    args = parser.parse_args(argv)
    try:
        artifacts = args.artifacts_dir if args.artifacts_dir is not None else args.manifest.resolve().parent
        verdict = evaluate_manifest(load_manifest(args.manifest), artifacts)
    except SystemReleaseManifestError as exc:
        print(json.dumps({"schema": VERDICT_SCHEMA, "state": "INVALID", "error": str(exc)}))
        return 2
    print(json.dumps(verdict.as_dict(), indent=2, sort_keys=True))
    return 0 if verdict.release_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
