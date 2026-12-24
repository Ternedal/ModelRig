#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "stage_b_physical_gate.py"

_STAGE_B_SLICE = os.environ.get("MODELRIG_STAGE_B_SLICE", "all").strip() or "all"
if _STAGE_B_SLICE not in {"all", "admission", "midchain", "downstream"}:
    raise AssertionError(f"unsupported Stage-B slice: {_STAGE_B_SLICE!r}")

# ADR-SYS-005 (draft): the admission slice has two parts with different inputs.
# "prefix" is the Stage B gate checks and the pilot contracts that read product
# code. "chain" is ADR-DC-023 and onward, which reads only the files matched by
# stage_b_chain_inputs.txt and therefore runs in a tree that holds nothing
# else. Unset runs both in one process, exactly as before.
_STAGE_B_PART = os.environ.get("MODELRIG_STAGE_B_PART", "").strip()
if _STAGE_B_PART not in {"", "prefix", "chain"}:
    raise AssertionError(f"unsupported Stage-B part: {_STAGE_B_PART!r}")
if _STAGE_B_PART and _STAGE_B_SLICE not in {"all", "admission"}:
    raise AssertionError("MODELRIG_STAGE_B_PART applies to the admission slice only")


def _run_exact_task_stage_b_router() -> None:
    path = (
        ROOT / "tests" / "support"
        / "rsi_pilot_exact_task_execution_admission_stage_b_driver.py"
    )
    spec = importlib.util.spec_from_file_location(
        "rsi_pilot_exact_task_execution_admission_stage_b_driver",
        path,
    )
    assert spec is not None and spec.loader is not None
    driver = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = driver
    spec.loader.exec_module(driver)
    driver.run_contract()


# Midchain/downstream jobs consume the admission cache and must not replay the
# legacy physical/pilot-prefix contracts. The exact-task router owns shard
# selection, cache validation and isolated contract execution for these slices.
if _STAGE_B_SLICE in {"midchain", "downstream"}:
    print(
        f"Stage B top-level dispatcher: {_STAGE_B_SLICE} slice -> exact-task router",
        flush=True,
    )
    _run_exact_task_stage_b_router()
    raise SystemExit(0)


# Proposed RSI/DC-L16 contracts live under tests/support and are explicitly
# attached to this already-discovered physical gate rather than extending the
# locked top-level test inventory.
def _run_support_contract(filename: str, module_name: str) -> None:
    path = ROOT / "tests" / "support" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    contract = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = contract
    spec.loader.exec_module(contract)
    contract.run_contract()


# The chain part of the admission slice, in run order. The same five contracts
# are attached one by one at the end of this file for the undivided run;
# tests/workflow_stage_b_chain_fingerprint.py pins that the two lists agree.
_CHAIN_ADMISSION_CONTRACTS = (
    (
        "rsi_pilot_runtime_preflight_attestation_proof_contract.py",
        "RSI DC-L16 ADR-DC-023 host-attested preflight packet contract: PASS",
    ),
    (
        "rsi_pilot_start_authorization_contract.py",
        "RSI DC-L16 ADR-DC-024 human pilot-start authorization contract: PASS",
    ),
    (
        "rsi_pilot_start_authorization_preflight_provenance_contract.py",
        "RSI DC-L16 ADR-DC-024 fresh preflight provenance contract: PASS",
    ),
    (
        "rsi_pilot_start_consumption_contract.py",
        "RSI DC-L16 ADR-DC-025 one-shot start consumption contract: PASS",
    ),
    (
        "rsi_pilot_execution_admission_requirements_contract.py",
        "RSI DC-L16 ADR-DC-026 execution-admission requirements contract: PASS",
    ),
)

if _STAGE_B_PART == "chain":
    print("Stage B top-level dispatcher: admission chain part (ADR-DC-023 onward)", flush=True)
    for _filename, _label in _CHAIN_ADMISSION_CONTRACTS:
        _run_support_contract(_filename, _filename[: -len(".py")])
        print(_label, flush=True)
    raise SystemExit(0)


def load_module():
    spec = importlib.util.spec_from_file_location("stage_b_gate_contract", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


module = load_module()
passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


NOW = datetime.now(timezone.utc).replace(microsecond=0)
CANDIDATE = {
    "version": "1.58.147",
    "git_sha": "a" * 40,
    "code_sha256": "b" * 64,
    "branch": "agent/unified-candidate-1.58.147",
    "working_tree_clean": True,
    "dirty_entries": 0,
    "identity_source": "git",
    "version_stamps_consistent": True,
    "version_check_detail": None,
}


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def components(temp: Path) -> tuple[Path, Path, Path]:
    common = {
        "version": CANDIDATE["version"],
        "git_sha": CANDIDATE["git_sha"],
        "code_sha256": CANDIDATE["code_sha256"],
    }
    chain = {
        "schema": module.CHAIN_SCHEMA,
        "candidate": common,
        "gate": {
            "passed": True,
            "updater_chain_complete": True,
            "production_activation": False,
        },
    }
    campaign = {
        "schema": module.CAMPAIGN_SCHEMA,
        "mode": "verify",
        "candidate": common,
        "summary": {
            "total": 8,
            "passed": [
                "preflight",
                "agent3",
                "model_eval",
                "voice",
                "rag",
                "lifecycle",
                "scheduler_pilot",
                "task_ui",
            ],
            "failed": [],
            "missing": [],
            "candidate_errors": [],
        },
        "gate": {
            "passed": True,
            "physical_campaign_complete": True,
            "production_activation": False,
        },
    }
    final = {
        "schema": module.FINAL_SCHEMA,
        "candidate": common,
        "summary": {
            "total": 9,
            "passed": campaign["summary"]["passed"] + ["browser_peer_physical"],
            "errors": [],
        },
        "gate": {
            "passed": True,
            "physical_campaign_complete": True,
            "browser_peer_physical_complete": True,
            "all_physical_evidence_complete": True,
            "production_activation": False,
        },
    }
    chain_path = temp / "chain.json"
    campaign_path = temp / "campaign.json"
    final_path = temp / "final.json"
    write(chain_path, chain)
    write(campaign_path, campaign)
    write(final_path, final)
    return chain_path, campaign_path, final_path


validation = ROOT / "validation"
validation.mkdir(exist_ok=True)
temp = Path(tempfile.mkdtemp(prefix="stage-b-gate-test-", dir=validation))
try:
    chain_path, campaign_path, final_path = components(temp)
    steps = [
        {"label": "release freeze", "exit_code": 0},
        {"label": "updater-chain gate", "exit_code": 0},
        {"label": "eight-proof release campaign", "exit_code": 0},
        {"label": "nine-proof component final gate", "exit_code": 0},
    ]
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=steps,
        now=NOW,
    )
    check(code == 0 and report["gate"]["passed"] is True,
          "all Stage B component gates produce one green final receipt")
    check(report["gate"]["all_physical_evidence_complete"] is True,
          "Stage B wrapper is the complete physical evidence verdict")
    check(report["summary"]["total"] == 9,
          "Stage B preserves eight campaign proofs plus browser peer")
    check(report["gate"]["production_activation"] is False,
          "Stage B wrapper cannot activate production")

    chain_path, campaign_path, final_path = components(temp)
    chain = json.loads(chain_path.read_text(encoding="utf-8"))
    chain["gate"]["updater_chain_complete"] = False
    write(chain_path, chain)
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=steps,
        now=NOW,
    )
    check(code == 1 and any("updater-chain is incomplete" in error
                            for error in report["summary"]["errors"]),
          "weak updater evidence blocks the final Stage B receipt")

    chain_path, campaign_path, final_path = components(temp)
    final = json.loads(final_path.read_text(encoding="utf-8"))
    final["candidate"]["git_sha"] = "c" * 40
    write(final_path, final)
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=steps,
        now=NOW,
    )
    check(code == 1 and any("component final candidate identity mismatch" in error
                            for error in report["summary"]["errors"]),
          "cross-SHA component reports cannot be bundled")

    chain_path, campaign_path, final_path = components(temp)
    campaign = json.loads(campaign_path.read_text(encoding="utf-8"))
    campaign["summary"]["passed"].remove("task_ui")
    write(campaign_path, campaign)
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=steps,
        now=NOW,
    )
    check(code == 1 and any("canonical eight proofs" in error
                            for error in report["summary"]["errors"]),
          "Stage B rejects a campaign missing task_ui proof")

    chain_path, campaign_path, final_path = components(temp)
    final = json.loads(final_path.read_text(encoding="utf-8"))
    final["summary"]["passed"][-1] = "preflight"
    write(final_path, final)
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=steps,
        now=NOW,
    )
    check(code == 1 and any("canonical nine proofs" in error
                            for error in report["summary"]["errors"]),
          "Stage B rejects a duplicated/missing final proof identity")

    chain_path, campaign_path, final_path = components(temp)
    failed_steps = list(steps)
    failed_steps[1] = {"label": "updater-chain gate", "exit_code": 7}
    report, code = module.evaluate_bundle(
        ROOT,
        candidate=CANDIDATE,
        chain_path=chain_path.relative_to(ROOT),
        campaign_path=campaign_path.relative_to(ROOT),
        component_final_path=final_path.relative_to(ROOT),
        steps=failed_steps,
        now=NOW,
    )
    check(code == 1 and any("exit code 7" in error
                            for error in report["summary"]["errors"]),
          "a failed component process remains visible in the final verdict")
finally:
    shutil.rmtree(temp, ignore_errors=True)

source = SCRIPT.read_text(encoding="utf-8")
check(
    source.index('"release freeze"')
    < source.index('"updater-chain gate"')
    < source.index('"eight-proof release campaign"')
    < source.index('"nine-proof component final gate"'),
    "Stage B executes freeze, updater chain, campaign and final gate in order",
)
for forbidden in (
    "git push",
    "git tag",
    "gh release",
    "merge_pull_request",
    "production_activation=true",
):
    check(forbidden not in source.lower(), f"Stage B gate has no forbidden action: {forbidden}")

print(f"Stage B final-gate contracts: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)

_run_support_contract(
    "rsi_physical_campaign_admission_contract.py",
    "rsi_physical_campaign_admission_contract",
)
print("RSI physical campaign admission adversarial contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_admission_provenance_contract.py",
    "rsi_physical_campaign_admission_provenance_contract",
)
print("RSI physical campaign admission provenance contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_production_boundary.py",
    "rsi_physical_campaign_production_boundary",
)
print("RSI physical campaign production boundary contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_evidence_production_boundary.py",
    "rsi_physical_campaign_evidence_production_boundary",
)
print("RSI physical campaign evidence production boundary contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_execution_binding_production_boundary.py",
    "rsi_physical_campaign_execution_binding_production_boundary",
)
print("RSI physical campaign exact-runner execution-binding contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_main_freeze_production_boundary.py",
    "rsi_physical_campaign_main_freeze_production_boundary",
)
print("RSI physical campaign continuous-main-freeze contract: PASS")

_run_support_contract(
    "rsi_physical_campaign_independent_verdict_production_boundary.py",
    "rsi_physical_campaign_independent_verdict_production_boundary",
)
print("RSI physical campaign independent-human-verdict contract: PASS")

_run_support_contract(
    "rsi_human_pilot_decision_production_boundary.py",
    "rsi_human_pilot_decision_production_boundary",
)
print("RSI human pilot GO/NO-GO decision contract: PASS")

_run_support_contract(
    "rsi_pilot_trial_scope_contract.py",
    "rsi_pilot_trial_scope_contract",
)
print("RSI DC-L16 inert single-trial scope contract: PASS")

_run_support_contract(
    "rsi_pilot_preflight_requirements_contract.py",
    "rsi_pilot_preflight_requirements_contract",
)
print("RSI DC-L16 pilot preflight requirements contract: PASS")

_run_support_contract(
    "rsi_pilot_product_integration_inventory_contract.py",
    "rsi_pilot_product_integration_inventory_contract",
)
print("RSI DC-L16 exact-source product integration inventory contract: PASS")

if _STAGE_B_PART == "prefix":
    print("Stage B top-level dispatcher: admission prefix part complete", flush=True)
    raise SystemExit(0)

_run_support_contract(
    "rsi_pilot_runtime_preflight_attestation_proof_contract.py",
    "rsi_pilot_runtime_preflight_attestation_proof_contract",
)
print("RSI DC-L16 ADR-DC-023 host-attested preflight packet contract: PASS")

_run_support_contract(
    "rsi_pilot_start_authorization_contract.py",
    "rsi_pilot_start_authorization_contract",
)
print("RSI DC-L16 ADR-DC-024 human pilot-start authorization contract: PASS")

_run_support_contract(
    "rsi_pilot_start_authorization_preflight_provenance_contract.py",
    "rsi_pilot_start_authorization_preflight_provenance_contract",
)
print("RSI DC-L16 ADR-DC-024 fresh preflight provenance contract: PASS")

_run_support_contract(
    "rsi_pilot_start_consumption_contract.py",
    "rsi_pilot_start_consumption_contract",
)
print("RSI DC-L16 ADR-DC-025 one-shot start consumption contract: PASS")

_run_support_contract(
    "rsi_pilot_execution_admission_requirements_contract.py",
    "rsi_pilot_execution_admission_requirements_contract",
)
print("RSI DC-L16 ADR-DC-026 execution-admission requirements contract: PASS")

# For admission/all, ADR-DC-026 transitively owns ADR-027 -> ADR-028 ->
# ADR-DC-029 and the exact-task Stage-B router. Re-running the router here would
# replay the admission slice against its freshly published cache root and fail
# closed by design. Midchain/downstream are dispatched early above.
print(
    f"Stage B top-level dispatcher: {_STAGE_B_SLICE} slice already qualified "
    "through the ADR-DC-026 transitive exact-task chain",
    flush=True,
)
