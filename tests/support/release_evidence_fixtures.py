"""Replayable evidence artifacts for the system release gate's tests (#2111).

Gates 1 and 10 are produced by the real producers' ``qualify`` on test inputs.
VoiceRig's artifact is a real producer-valid acceptance input. The others are
shaped like their producers' receipts, with the digest computed by the
producers' own ``_canonical`` -- so a replay rule that drifts from its producer
fails these tests.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

M = "1" * 40
B = "2" * 40
V = "3" * 40
VOICE = "4" * 40
PINS = {"Ternedal/ModelRig": M, "Ternedal/BodyRig": B, "Ternedal/VisionRig": V, "Ternedal/VoiceRig": VOICE}


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def software_exact_green() -> dict[str, Any]:
    producer = _load("kaliv_software_exact_green_qualifier")
    return producer.qualify({
        "schema": producer.SCHEMA,
        "repositories": [
            {"repository": repo, "git_sha": sha, "exact_head_qualified": True, "software_green": True,
             "evidence_ref": f"github-actions:{repo}:{sha[:8]}"}
            for repo, sha in PINS.items()
        ],
        "production_activation": False,
    })


def repository_authority() -> dict[str, Any]:
    producer = _load("kaliv_repository_authority_qualifier")
    return producer.qualify({
        "schema": producer.SCHEMA,
        "repositories": [
            {"repository": repo, "git_sha": sha, "live_repository_authority_passed": True,
             "evidence_ref": f"repository-authority:{repo}:{sha[:8]}"}
            for repo, sha in PINS.items()
        ],
        "production_activation": False,
    })


def consciousness_live_lifecycle() -> dict[str, Any]:
    producer = _load("consciousness_live_lifecycle_qualifier")
    verdict = {
        "schema": producer.VERDICT_SCHEMA, "qualification_id": "live-lifecycle-" + "c" * 32,
        "candidate_git_sha": M, "state": "QUALIFIED", "evidence_refs": {"live_cycle": "x"},
        "live_cycle_qualified": True, "dormancy_restart_qualified": True, "model_swap_qualified": True,
        "identity_lineage_preserved": True, "full_lifecycle_qualified": True,
        "consciousness_live_lifecycle_gate_satisfied": True, "raw_chain_of_thought_persisted": False,
        "identity_authority": False, "persistent_state_authority": False,
        "durable_memory_write_authority": False, "execution_authority": False,
        "scheduling_authority": False, "model_authority": False, "production_activation": False,
    }
    verdict["release_evidence_ref"] = f"consciousness-live-lifecycle:{M}:{_sha(producer._canonical(verdict))}"
    return verdict


def end_to_end_latency() -> dict[str, Any]:
    producer = _load("kaliv_end_to_end_latency_qualifier")
    verdict = {
        "schema": producer.VERDICT_SCHEMA, "candidate_git_sha": M, "event_id": "e1", "runtime_epoch": "r1",
        "observer_id": "o1", "state": "MEASURED", "real_event": True, "simulated": False, "replay": False,
        "outward_kind": "speech", "source_receipts": [], "perception_to_cognition_ms": 10,
        "cognition_to_outward_ms": 20, "end_to_end_ms": 30, "threshold_applied": False,
        "end_to_end_latency_gate_satisfied": True, "release_gate_satisfied": False,
        "production_activation": False,
    }
    verdict["release_evidence_ref"] = f"kaliv-end-to-end-latency:{M}:{_sha(producer._canonical(verdict))}"
    return verdict


def recovery_soak() -> dict[str, Any]:
    producer = _load("kaliv_recovery_soak_qualification")
    receipt = {
        "schema": producer.RECEIPT_SCHEMA, "candidate_sha": M, "qualified": True, "production_activation": False,
        "observed_duration_seconds": 3600, "required_duration_seconds": 3600, "sample_count": 60,
        "max_observed_gap_seconds": 60, "required_recovery_kinds": ["worker_restart"],
        "observations_sha256": "d" * 64, "stage_b_evidence_ref": "stage-b:" + "e" * 64,
    }
    receipt["release_evidence_ref"] = f"kaliv-recovery-soak:{M}:{_sha(producer._canonical(receipt))}"
    return receipt


def visionrig_physical_perception() -> dict[str, Any]:
    # VisionRig's release_evidence._canonical_json: sort_keys, compact, ensure_ascii=True.
    report = {
        "schema": "visionrig/physical-perception-qualification/v2",
        "visionrig": {"service_revision": V, "service_version": "x", "perception_schema": "visionrig/perception-event/v4"},
        "physical_source": {"source_id": "windows-webcam", "source_type": "camera", "presence": "online"},
        "gate": {"passed": True, "physical_perception_qualified": True, "raw_sensor_authority_granted": False,
                 "identity_authority_granted": False, "production_activation": False},
        "note": "kamera på riggen",
    }
    raw = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    report["release_evidence_ref"] = f"visionrig-physical-perception:{V}:{_sha(raw)}"
    return report


def voicerig_acceptance() -> dict[str, Any]:
    def art(seed: str) -> dict[str, Any]:
        return {"path": f"C:/validation/{seed}.bin", "exists": True, "bytes": 123, "sha256": seed * 64, "validated": True}

    return {
        "ok": True, "stage": "release-ready",
        "source": {"available": True, "revision": VOICE, "dirty": False, "branch": "main", "root": "C:/VoiceRig"},
        "quality": {"pass": True, "note": "Dansk stemme og talerlighed godkendt."},
        "speaker_similarity": {"available": True, "cosine": 0.81},
        "gpu": {"after_build": {"peak_reserved_gb": 8.5}, "after_synthesis": {"peak_reserved_gb": 9.0}},
        "modelrig": {"reachable": True, "authenticated": True, "tts": True, "provider": "voicerig", "package_matches": True},
        "fallback": {"before_provider": "voicerig", "before_package": "voice.mrvoice", "provider": "piper",
                     "piper_synthesis": {"provider": "piper", "riff": True}, "restored_provider": "voicerig",
                     "restored_package": "voice.mrvoice"},
        "artifacts": {
            "validation_report": {"path": "C:/validation/report.json", "bytes": 10, "sha256": "1" * 64},
            "fallback_report": {"path": "C:/validation/fallback.json", "bytes": 11, "sha256": "2" * 64},
            "package": art("3"), "reference_wav": art("4"), "validation_wav": art("5"), "piper_fallback_wav": art("6"),
        },
        "blockers": [], "warnings": [],
    }


def voicerig_ref(acceptance: dict[str, Any]) -> str:
    producer = _load("kaliv_voicerig_physical_qualifier")
    return producer.qualify(acceptance, expected_voicerig_sha=VOICE)["release_evidence_ref"]


def bodyrig_android_live_body() -> dict[str, Any]:
    result = {
        "schema": "modelrig.kaliv-body.android-physical-gate/v1", "status": "pass", "exact_head": M,
        "production_activation": False, "release_gate_satisfied": False, "apk_path": "a.apk",
        "apk_sha256": "a" * 64, "apk_size_bytes": 1, "logcat_path": "l.txt", "logcat_sha256": "b" * 64,
        "logcat_size_bytes": 1, "host_receipt_sha256": "c" * 64, "visual_receipt_sha256": "d" * 64,
        "rig_link_qualified": True, "arcore_runtime_qualified": True, "plane_placement_qualified": True,
        "avatar_from_rig_qualified": True, "live_frame_qualified": True, "live_body_qualified": True,
        "visual_acceptance": True,
    }
    raw = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")
    result["evidence_ref"] = f"kaliv-body-android-physical-gate:{M}:{_sha(raw)}"
    return result


V1_BUILDERS = {
    "software_exact_green": software_exact_green,
    "consciousness_live_lifecycle": consciousness_live_lifecycle,
    "visionrig_physical_perception": visionrig_physical_perception,
    "end_to_end_latency": end_to_end_latency,
    "recovery_soak": recovery_soak,
    "repository_authority": repository_authority,
}


def write_v1_artifacts(directory: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Write one replayable artifact per V1 gate. Returns (refs, evidence_artifacts)."""
    directory.mkdir(parents=True, exist_ok=True)
    refs: dict[str, str] = {}
    paths: dict[str, str] = {}
    for gate, build in V1_BUILDERS.items():
        artifact = build()
        name = f"{gate}.json"
        (directory / name).write_text(json.dumps(artifact, indent=2, ensure_ascii=False), encoding="utf-8")
        refs[gate] = artifact["release_evidence_ref"]
        paths[gate] = name
    acceptance = voicerig_acceptance()
    (directory / "voicerig_physical_acceptance.json").write_text(
        json.dumps(acceptance, indent=2, ensure_ascii=False), encoding="utf-8")
    refs["voicerig_physical_acceptance"] = voicerig_ref(acceptance)
    paths["voicerig_physical_acceptance"] = "voicerig_physical_acceptance.json"
    return refs, paths


def tampered(artifact: dict[str, Any]) -> dict[str, Any]:
    value = copy.deepcopy(artifact)
    value["production_activation_note"] = "x"
    return value
