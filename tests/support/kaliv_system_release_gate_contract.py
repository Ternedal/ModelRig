from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "kaliv_system_release_gate_contract",
    ROOT / "scripts" / "kaliv_system_release_gate.py",
)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)


def _evidence_ref(name: str) -> str:
    if name == "software_exact_green":
        return (
            "kaliv-software-exact-green:"
            + "1" * 40 + ":"
            + "2" * 40 + ":"
            + "3" * 40 + ":"
            + "4" * 40 + ":"
            + "7" * 64
        )
    if name == "bodyrig_photoreal_likeness":
        return "bodyrig-photoreal-likeness:" + "2" * 40 + ":" + "d" * 64
    if name == "bodyrig_digital_twin_m6":
        return "bodyrig-digital-twin-m6:" + "2" * 40 + ":" + "f" * 64
    if name == "bodyrig_android_live_body":
        return "kaliv-body-android-physical-gate:" + "1" * 40 + ":" + "a" * 64
    if name == "consciousness_live_lifecycle":
        return "consciousness-live-lifecycle:" + "1" * 40 + ":" + "c" * 64
    if name == "visionrig_physical_perception":
        return "visionrig-physical-perception:" + "3" * 40 + ":" + "e" * 64
    if name == "voicerig_physical_acceptance":
        return "voicerig-physical-acceptance:" + "4" * 40 + ":" + "d" * 64
    if name == "end_to_end_latency":
        return "kaliv-end-to-end-latency:" + "1" * 40 + ":" + "9" * 64
    if name == "repository_authority":
        return (
            "kaliv-repository-authority:"
            + "1" * 40 + ":"
            + "2" * 40 + ":"
            + "3" * 40 + ":"
            + "4" * 40 + ":"
            + "6" * 64
        )
    if name == "recovery_soak":
        return "kaliv-recovery-soak:" + "1" * 40 + ":" + "5" * 64
    return f"evidence:{name}:1"


def _manifest() -> dict:
    return {
        "schema": gate.SCHEMA,
        "release_id": "kaliv-rc-contract",
        "release_scope": "embodied",
        "repositories": [
            {"repository": repo, "git_sha": ch * 40}
            for repo, ch in (
                ("Ternedal/ModelRig", "1"),
                ("Ternedal/BodyRig", "2"),
                ("Ternedal/VisionRig", "3"),
                ("Ternedal/VoiceRig", "4"),
            )
        ],
        "gates": {
            name: {
                "status": "PASS",
                "evidence_refs": [_evidence_ref(name)],
            }
            for name in gate.REQUIRED_GATES
        },
        "production_activation": False,
    }


def _must_reject(manifest: dict, fragment: str) -> None:
    try:
        gate.evaluate_manifest(manifest)
    except gate.SystemReleaseManifestError as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"manifest unexpectedly accepted; wanted {fragment!r}")


def _test_modelrig_clean_merge_equivalence_helper() -> None:
    """ADR-SYS-002 D4: the helper answers through release_fingerprint.equivalent()
    and nothing else; unknown commits are non-equivalent, an unusable exclusion
    list is an authority error."""
    original_seam = gate._release_equivalent
    original_load = gate.release_fingerprint.load_exclusions
    try:
        gate._release_equivalent = lambda a, b: (True, "ancestor with the same release fingerprint")
        assert gate._modelrig_evidence_matches_pin("a" * 40, "b" * 40) is True

        gate._release_equivalent = lambda a, b: (False, "release fingerprint differs")
        assert gate._modelrig_evidence_matches_pin("a" * 40, "b" * 40) is False

        def unknown_commit(a, b):
            raise gate.release_fingerprint.FingerprintError("not a commit")

        gate._release_equivalent = unknown_commit
        assert gate._modelrig_evidence_matches_pin("a" * 40, "b" * 40) is False

        # identical sha short-circuits before any lineage question
        def must_not_be_called(a, b):
            raise AssertionError("lineage asked for identical shas")

        gate._release_equivalent = must_not_be_called
        assert gate._modelrig_evidence_matches_pin("a" * 40, "a" * 40) is True

        def git_missing(a, b):
            raise OSError("git not found")

        gate._release_equivalent = git_missing
        try:
            gate._modelrig_evidence_matches_pin("a" * 40, "b" * 40)
        except gate.SystemReleaseManifestError:
            pass
        else:
            raise AssertionError("missing git must be an authority error, not False")

        def bad_list(_root):
            raise gate.release_fingerprint.FingerprintError("glob would exclude protected path")

        gate._release_equivalent = lambda a, b: (True, "would have passed")
        gate.release_fingerprint.load_exclusions = bad_list
        try:
            gate._modelrig_evidence_matches_pin("a" * 40, "b" * 40)
        except gate.SystemReleaseManifestError as exc:
            assert "exclusion list" in str(exc)
        else:
            raise AssertionError("an unusable exclusion list must be an authority error")
    finally:
        gate._release_equivalent = original_seam
        gate.release_fingerprint.load_exclusions = original_load

    # The real seam, against real commits in this checkout: HEAD is equivalent
    # to itself and to nothing that is not its ancestor.
    import subprocess as _sp
    head = _sp.run(["git", "rev-parse", "HEAD"], cwd=str(gate._REPO_ROOT), capture_output=True, text=True).stdout.strip()
    if len(head) == 40:
        assert gate._modelrig_evidence_matches_pin(head, head) is True
        assert gate._modelrig_evidence_matches_pin("f" * 40, head) is False


def _structurally_ready(verdict) -> bool:
    """#2111: refs in this contract are invented, so a complete manifest is
    STRUCTURAL_ONLY -- never release-ready -- until its evidence is replayed
    (tests/workflow_release_evidence_replay.py covers the replayed QUALIFIED)."""
    return (
        verdict.state == "STRUCTURAL_ONLY"
        and verdict.release_ready is False
        and verdict.evidence_replayed is False
        and verdict.pending_gates == ()
        and verdict.failed_gates == ()
    )


def run_contract() -> None:
    _test_modelrig_clean_merge_equivalence_helper()
    valid = _manifest()
    verdict = gate.evaluate_manifest(valid)
    assert _structurally_ready(verdict)
    assert verdict.production_activation is False
    assert set(verdict.pinned_repositories) >= set(gate.REQUIRED_REPOSITORIES)
    assert verdict.pending_gates == ()
    assert verdict.failed_gates == ()

    pending = copy.deepcopy(valid)
    pending["gates"]["bodyrig_photoreal_likeness"]["status"] = "PENDING"
    pending["gates"]["bodyrig_photoreal_likeness"]["evidence_refs"] = []
    verdict = gate.evaluate_manifest(pending)
    assert verdict.state == "BLOCKED"
    assert verdict.release_ready is False
    assert verdict.pending_gates == ("bodyrig_photoreal_likeness",)
    assert verdict.production_activation is False

    software_mutable_ref = copy.deepcopy(valid)
    software_mutable_ref["gates"]["software_exact_green"]["evidence_refs"] = [
        "operator-says-all-repos-green"
    ]
    _must_reject(
        software_mutable_ref,
        "requires canonical kaliv-software-exact-green evidence",
    )

    software_wrong_body = copy.deepcopy(valid)
    software_wrong_body["gates"]["software_exact_green"]["evidence_refs"] = [
        "kaliv-software-exact-green:"
        + "1" * 40 + ":"
        + "f" * 40 + ":"
        + "3" * 40 + ":"
        + "4" * 40 + ":"
        + "7" * 64
    ]
    _must_reject(
        software_wrong_body,
        "repository SHAs do not match the pinned release revisions",
    )

    software_multiple_refs = copy.deepcopy(valid)
    software_multiple_refs["gates"]["software_exact_green"]["evidence_refs"] = [
        "kaliv-software-exact-green:"
        + "1" * 40 + ":"
        + "2" * 40 + ":"
        + "3" * 40 + ":"
        + "4" * 40 + ":"
        + "7" * 64,
        "kaliv-software-exact-green:"
        + "1" * 40 + ":"
        + "2" * 40 + ":"
        + "3" * 40 + ":"
        + "4" * 40 + ":"
        + "8" * 64,
    ]
    _must_reject(
        software_multiple_refs,
        "requires exactly one cross-repository qualification evidence ref",
    )

    repository_mutable_ref = copy.deepcopy(valid)
    repository_mutable_ref["gates"]["repository_authority"]["evidence_refs"] = [
        "operator-says-protection-is-good"
    ]
    _must_reject(
        repository_mutable_ref,
        "requires canonical kaliv-repository-authority evidence",
    )

    repository_wrong_voice = copy.deepcopy(valid)
    repository_wrong_voice["gates"]["repository_authority"]["evidence_refs"] = [
        "kaliv-repository-authority:"
        + "1" * 40 + ":"
        + "2" * 40 + ":"
        + "3" * 40 + ":"
        + "f" * 40 + ":"
        + "6" * 64
    ]
    _must_reject(
        repository_wrong_voice,
        "repository SHAs do not match the pinned release revisions",
    )

    repository_multiple_refs = copy.deepcopy(valid)
    repository_multiple_refs["gates"]["repository_authority"]["evidence_refs"] = [
        "kaliv-repository-authority:"
        + "1" * 40 + ":"
        + "2" * 40 + ":"
        + "3" * 40 + ":"
        + "4" * 40 + ":"
        + "6" * 64,
        "kaliv-repository-authority:"
        + "1" * 40 + ":"
        + "2" * 40 + ":"
        + "3" * 40 + ":"
        + "4" * 40 + ":"
        + "5" * 64,
    ]
    _must_reject(
        repository_multiple_refs,
        "requires exactly one cross-repository authority evidence ref",
    )

    recovery_mutable_ref = copy.deepcopy(valid)
    recovery_mutable_ref["gates"]["recovery_soak"]["evidence_refs"] = [
        "operator-says-soak-passed"
    ]
    _must_reject(
        recovery_mutable_ref,
        "requires canonical kaliv-recovery-soak evidence",
    )

    recovery_wrong_head = copy.deepcopy(valid)
    recovery_wrong_head["gates"]["recovery_soak"]["evidence_refs"] = [
        "kaliv-recovery-soak:" + "f" * 40 + ":" + "5" * 64
    ]
    _must_reject(
        recovery_wrong_head,
        "not release-fingerprint-equivalent to the pinned ModelRig revision",
    )

    recovery_multiple_refs = copy.deepcopy(valid)
    recovery_multiple_refs["gates"]["recovery_soak"]["evidence_refs"] = [
        "kaliv-recovery-soak:" + "1" * 40 + ":" + "5" * 64,
        "kaliv-recovery-soak:" + "1" * 40 + ":" + "4" * 64,
    ]
    _must_reject(
        recovery_multiple_refs,
        "requires exactly one qualification evidence ref",
    )

    consciousness_mutable_ref = copy.deepcopy(valid)
    consciousness_mutable_ref["gates"]["consciousness_live_lifecycle"]["evidence_refs"] = [
        "operator-says-consciousness-is-good"
    ]
    _must_reject(
        consciousness_mutable_ref,
        "requires exact-head-bound consciousness-live-lifecycle evidence",
    )

    consciousness_wrong_head = copy.deepcopy(valid)
    consciousness_wrong_head["gates"]["consciousness_live_lifecycle"]["evidence_refs"] = [
        "consciousness-live-lifecycle:" + "f" * 40 + ":" + "d" * 64
    ]
    _must_reject(
        consciousness_wrong_head,
        "not release-fingerprint-equivalent to the pinned ModelRig revision",
    )

    consciousness_multiple_refs = copy.deepcopy(valid)
    consciousness_multiple_refs["gates"]["consciousness_live_lifecycle"]["evidence_refs"] = [
        "consciousness-live-lifecycle:" + "1" * 40 + ":" + "c" * 64,
        "consciousness-live-lifecycle:" + "1" * 40 + ":" + "d" * 64,
    ]
    _must_reject(
        consciousness_multiple_refs,
        "requires exactly one lifecycle qualification evidence ref",
    )

    vision_mutable_ref = copy.deepcopy(valid)
    vision_mutable_ref["gates"]["visionrig_physical_perception"]["evidence_refs"] = [
        "operator-says-vision-is-good"
    ]
    _must_reject(
        vision_mutable_ref,
        "requires exact-head-bound visionrig-physical-perception evidence",
    )

    vision_wrong_head = copy.deepcopy(valid)
    vision_wrong_head["gates"]["visionrig_physical_perception"]["evidence_refs"] = [
        "visionrig-physical-perception:" + "f" * 40 + ":" + "e" * 64
    ]
    _must_reject(
        vision_wrong_head,
        "bound to a different VisionRig Git SHA",
    )

    vision_multiple_refs = copy.deepcopy(valid)
    vision_multiple_refs["gates"]["visionrig_physical_perception"]["evidence_refs"] = [
        "visionrig-physical-perception:" + "3" * 40 + ":" + "e" * 64,
        "visionrig-physical-perception:" + "3" * 40 + ":" + "f" * 64,
    ]
    _must_reject(
        vision_multiple_refs,
        "requires exactly one physical qualification evidence ref",
    )

    photoreal_mutable_ref = copy.deepcopy(valid)
    photoreal_mutable_ref["gates"]["bodyrig_photoreal_likeness"]["evidence_refs"] = [
        "operator-says-photoreal-passed"
    ]
    _must_reject(
        photoreal_mutable_ref,
        "requires canonical bodyrig-photoreal-likeness evidence",
    )

    photoreal_wrong_body = copy.deepcopy(valid)
    photoreal_wrong_body["gates"]["bodyrig_photoreal_likeness"]["evidence_refs"] = [
        "bodyrig-photoreal-likeness:" + "f" * 40 + ":" + "d" * 64
    ]
    _must_reject(
        photoreal_wrong_body,
        "bound to a different BodyRig Git SHA",
    )

    photoreal_multiple_refs = copy.deepcopy(valid)
    photoreal_multiple_refs["gates"]["bodyrig_photoreal_likeness"]["evidence_refs"] = [
        "bodyrig-photoreal-likeness:" + "2" * 40 + ":" + "d" * 64,
        "bodyrig-photoreal-likeness:" + "2" * 40 + ":" + "e" * 64,
    ]
    _must_reject(
        photoreal_multiple_refs,
        "requires exactly one canonical Photoreal evidence ref",
    )

    m6_mutable_ref = copy.deepcopy(valid)
    m6_mutable_ref["gates"]["bodyrig_digital_twin_m6"]["evidence_refs"] = [
        "operator-says-m6-is-good"
    ]
    _must_reject(
        m6_mutable_ref,
        "requires canonical bodyrig-digital-twin-m6 evidence",
    )

    m6_wrong_body = copy.deepcopy(valid)
    m6_wrong_body["gates"]["bodyrig_digital_twin_m6"]["evidence_refs"] = [
        "bodyrig-digital-twin-m6:" + "f" * 40 + ":" + "f" * 64
    ]
    _must_reject(
        m6_wrong_body,
        "bound to a different BodyRig Git SHA",
    )

    m6_multiple_refs = copy.deepcopy(valid)
    m6_multiple_refs["gates"]["bodyrig_digital_twin_m6"]["evidence_refs"] = [
        "bodyrig-digital-twin-m6:" + "2" * 40 + ":" + "f" * 64,
        "bodyrig-digital-twin-m6:" + "2" * 40 + ":" + "e" * 64,
    ]
    _must_reject(
        m6_multiple_refs,
        "requires exactly one canonical M6 evidence ref",
    )

    android_pending = copy.deepcopy(valid)
    android_pending["gates"]["bodyrig_android_live_body"]["status"] = "PENDING"
    android_pending["gates"]["bodyrig_android_live_body"]["evidence_refs"] = []
    verdict = gate.evaluate_manifest(android_pending)
    assert verdict.state == "BLOCKED"
    assert verdict.release_ready is False
    assert verdict.pending_gates == ("bodyrig_android_live_body",)
    assert verdict.production_activation is False

    android_mutable_ref = copy.deepcopy(valid)
    android_mutable_ref["gates"]["bodyrig_android_live_body"]["evidence_refs"] = [
        "operator-says-android-is-good"
    ]
    _must_reject(
        android_mutable_ref,
        "requires exact-head-bound kaliv-body-android-physical-gate evidence refs",
    )

    android_wrong_head = copy.deepcopy(valid)
    android_wrong_head["gates"]["bodyrig_android_live_body"]["evidence_refs"] = [
        "kaliv-body-android-physical-gate:" + "f" * 40 + ":" + "b" * 64
    ]
    _must_reject(
        android_wrong_head,
        "not release-fingerprint-equivalent to the pinned ModelRig revision",
    )

    # A normal GitHub merge commit gets a new commit SHA even when it
    # preserves the exact qualified tree. The release gate may translate that
    # identity only through the dedicated ancestry+tree-equivalence helper.
    original_matcher = gate._modelrig_evidence_matches_pin
    try:
        gate._modelrig_evidence_matches_pin = (
            lambda evidence_sha, pinned_sha:
            evidence_sha == pinned_sha
            or (evidence_sha == "a" * 40 and pinned_sha == "1" * 40)
        )
        merge_equivalent = copy.deepcopy(valid)
        merge_equivalent["gates"]["bodyrig_android_live_body"]["evidence_refs"] = [
            "kaliv-body-android-physical-gate:" + "a" * 40 + ":" + "b" * 64
        ]
        verdict = gate.evaluate_manifest(merge_equivalent)
        assert _structurally_ready(verdict)
    finally:
        gate._modelrig_evidence_matches_pin = original_matcher

    android_multiple_refs = copy.deepcopy(valid)
    android_multiple_refs["gates"]["bodyrig_android_live_body"]["evidence_refs"] = [
        "kaliv-body-android-physical-gate:" + "1" * 40 + ":" + "a" * 64,
        "kaliv-body-android-physical-gate:" + "1" * 40 + ":" + "b" * 64,
    ]
    _must_reject(
        android_multiple_refs,
        "requires exactly one independent physical gate evidence ref",
    )

    latency_mutable_ref = copy.deepcopy(valid)
    latency_mutable_ref["gates"]["end_to_end_latency"]["evidence_refs"] = [
        "operator-says-latency-is-fine"
    ]
    _must_reject(
        latency_mutable_ref,
        "requires exact-head-bound kaliv-end-to-end-latency evidence",
    )

    latency_wrong_head = copy.deepcopy(valid)
    latency_wrong_head["gates"]["end_to_end_latency"]["evidence_refs"] = [
        "kaliv-end-to-end-latency:" + "f" * 40 + ":" + "9" * 64
    ]
    _must_reject(
        latency_wrong_head,
        "not release-fingerprint-equivalent to the pinned ModelRig revision",
    )

    latency_multiple_refs = copy.deepcopy(valid)
    latency_multiple_refs["gates"]["end_to_end_latency"]["evidence_refs"] = [
        "kaliv-end-to-end-latency:" + "1" * 40 + ":" + "9" * 64,
        "kaliv-end-to-end-latency:" + "1" * 40 + ":" + "8" * 64,
    ]
    _must_reject(
        latency_multiple_refs,
        "requires exactly one measurement qualification evidence ref",
    )

    failed = copy.deepcopy(valid)
    failed["gates"]["recovery_soak"]["status"] = "FAIL"
    verdict = gate.evaluate_manifest(failed)
    assert verdict.state == "BLOCKED"
    assert verdict.failed_gates == ("recovery_soak",)

    no_evidence = copy.deepcopy(valid)
    no_evidence["gates"]["visionrig_physical_perception"]["evidence_refs"] = []
    _must_reject(no_evidence, "cannot PASS without explicit evidence")

    mutable_ref = copy.deepcopy(valid)
    mutable_ref["repositories"][0]["git_sha"] = "main"
    _must_reject(mutable_ref, "lowercase 40-hex Git SHA")

    missing_repo = copy.deepcopy(valid)
    missing_repo["repositories"] = [
        item
        for item in missing_repo["repositories"]
        if item["repository"] != "Ternedal/VoiceRig"
    ]
    _must_reject(missing_repo, "missing required repository pins")

    duplicate_repo = copy.deepcopy(valid)
    duplicate_repo["repositories"].append(copy.deepcopy(duplicate_repo["repositories"][0]))
    _must_reject(duplicate_repo, "duplicate repository pin")

    missing_gate = copy.deepcopy(valid)
    del missing_gate["gates"]["end_to_end_latency"]
    _must_reject(missing_gate, "missing end_to_end_latency")

    invented_gate = copy.deepcopy(valid)
    invented_gate["gates"]["ci_says_everything_is_fine"] = {
        "status": "PASS",
        "evidence_refs": ["evidence:fake"],
    }
    _must_reject(invented_gate, "unknown ci_says_everything_is_fine")

    activation = copy.deepcopy(valid)
    activation["production_activation"] = True
    _must_reject(activation, "cannot activate production")

    # A software-only manifest must remain blocked even if every repository is
    # exact-pinned. CI is deliberately only one of nine independent gates.
    software_only = copy.deepcopy(valid)
    for name in gate.REQUIRED_GATES:
        if name == "software_exact_green":
            continue
        software_only["gates"][name] = {"status": "PENDING", "evidence_refs": []}
    verdict = gate.evaluate_manifest(software_only)
    assert verdict.release_ready is False
    assert verdict.state == "BLOCKED"
    assert set(verdict.pending_gates) == set(gate.REQUIRED_GATES) - {
        "software_exact_green"
    }

    _test_release_scope(valid)


def _test_release_scope(valid: dict) -> None:
    """ADR-SYS-001 contract tests 1-7."""
    body = set(gate.BODY_GATES)
    assert len(gate.V1_GATES) == 7 and len(body) == 3
    assert set(gate.V1_GATES) | body == set(gate.REQUIRED_GATES)
    assert set(gate.RELEASE_SCOPE_GATES) == {"v1", "embodied"}
    assert gate.RELEASE_SCOPE_GATES["embodied"] == gate.REQUIRED_GATES
    assert gate.evaluate_manifest(valid).deferred_gates == ()

    def with_body(status: str, scope: str) -> dict:
        manifest = copy.deepcopy(valid)
        manifest["release_scope"] = scope
        for name in body:
            manifest["gates"][name] = {
                "status": status,
                "evidence_refs": [] if status == "PENDING" else ["evidence:x:1"],
            }
        return manifest

    # 1. Seven PASS, three body gates PENDING: V1 is qualified, and the body
    #    gates are reported as deferred rather than silently dropped.
    verdict = gate.evaluate_manifest(with_body("PENDING", "v1"))
    assert _structurally_ready(verdict)
    assert verdict.release_scope == "v1"
    assert set(verdict.deferred_gates) == body
    assert verdict.pending_gates == () and verdict.failed_gates == ()
    assert verdict.as_dict()["release_scope"] == "v1"
    assert set(verdict.as_dict()["deferred_gates"]) == body

    # A failed body gate does not block V1 either, and is still reported.
    verdict = gate.evaluate_manifest(with_body("FAIL", "v1"))
    assert _structurally_ready(verdict) and set(verdict.deferred_gates) == body

    # 2. The same manifest is blocked as Embodied.
    verdict = gate.evaluate_manifest(with_body("PENDING", "embodied"))
    assert verdict.state == "BLOCKED" and verdict.release_ready is False
    assert set(verdict.pending_gates) == body and verdict.deferred_gates == ()

    # 3. No scope, or an unknown one, is rejected.
    missing_scope = copy.deepcopy(valid)
    del missing_scope["release_scope"]
    _must_reject(missing_scope, "missing release_scope")
    for bad in ("core", "V1", "", None, ["v1"]):
        unknown = copy.deepcopy(valid)
        unknown["release_scope"] = bad
        _must_reject(unknown, "release_scope must be one of")

    # 4. BodyRig stays in the V1 pin set.
    unpinned = with_body("PENDING", "v1")
    unpinned["repositories"] = [
        pin for pin in unpinned["repositories"]
        if pin["repository"] != "Ternedal/BodyRig"
    ]
    _must_reject(unpinned, "missing required repository pins: Ternedal/BodyRig")

    # 5 and 7. Every one of the seven blocks V1 on its own. Iterating the
    #    literal list here, not gate.V1_GATES, is what makes dropping a gate
    #    from the source turn this red.
    for name in (
        "software_exact_green",
        "consciousness_live_lifecycle",
        "visionrig_physical_perception",
        "voicerig_physical_acceptance",
        "end_to_end_latency",
        "recovery_soak",
        "repository_authority",
    ):
        for status in ("PENDING", "FAIL"):
            blocked = with_body("PENDING", "v1")
            blocked["gates"][name] = {
                "status": status,
                "evidence_refs": [] if status == "PENDING" else ["evidence:x:1"],
            }
            verdict = gate.evaluate_manifest(blocked)
            assert verdict.release_ready is False and verdict.state == "BLOCKED", name
            listed = verdict.pending_gates if status == "PENDING" else verdict.failed_gates
            assert listed == (name,), (name, status, listed)

    # 6. Every one of the ten blocks Embodied on its own.
    for name in gate.REQUIRED_GATES:
        blocked = copy.deepcopy(valid)
        blocked["gates"][name] = {"status": "PENDING", "evidence_refs": []}
        verdict = gate.evaluate_manifest(blocked)
        assert verdict.release_ready is False and verdict.pending_gates == (name,), name

    # A body gate claimed PASS inside a V1 manifest is still held to its
    # evidence rules: V1 cannot carry an unbacked body claim.
    claimed = with_body("PENDING", "v1")
    claimed["gates"]["bodyrig_digital_twin_m6"] = {
        "status": "PASS",
        "evidence_refs": ["operator-says-m6-passed"],
    }
    try:
        gate.evaluate_manifest(claimed)
    except gate.SystemReleaseManifestError:
        pass
    else:
        raise AssertionError("unbacked body PASS accepted in a V1 manifest")


if __name__ == "__main__":
    run_contract()
    print("Kaliv system release gate contract: PASS")
