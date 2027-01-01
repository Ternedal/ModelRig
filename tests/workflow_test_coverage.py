"""Contract test: every repository and landed DevControl test is reached by CI.

Run: python3 tests/workflow_test_coverage.py
"""
from __future__ import annotations

import fnmatch
import importlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

root = Path(__file__).resolve().parents[1]
workflow = code_of(root / ".github/workflows/_tests.yml")
ci_workflow = code_of(root / ".github/workflows/ci.yml")
release_workflow = code_of(root / ".github/workflows/build-and-release.yml")
stage_b_workflow = code_of(root / ".github/workflows/_stage_b_slices.yml")
exact_head_workflow = code_of(root / ".github/workflows/exact-head-qualification.yml")
agent3_full_workflow = code_of(root / ".github/workflows/agent3-full-diagnostics.yml")
stage_b_driver = code_of(
    root / "tests/support/rsi_pilot_exact_task_execution_admission_stage_b_driver.py"
)
midchain_driver = code_of(
    root / "tests/support/rsi_pilot_exact_task_stage_b_midchain_driver.py"
)
downstream_driver = code_of(
    root / "tests/support/rsi_pilot_exact_task_release_transaction_contract.py"
)
sys.path.insert(0, str(root / "devcontrol/src"))

from kaliv_dev_control.catalog import (
    CatalogError,
    ModelRigCommandCatalog,
    ProjectCommandSpec,
    TaskBoundCommandRegistry,
    modelrig_command_catalog,
)
from kaliv_dev_control.commands import CommandPolicyError, CommandTemplate
from kaliv_dev_control.contract import DevelopmentTask

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


match = re.search(r"for f in ([^;]+); do", workflow)
check(match is not None, "the workflow still runs repository tests through a readable glob loop")
if match is None:
    raise SystemExit(1)
patterns = match.group(1).split()
check(len(patterns) >= 2, f"repository test globs found: {' '.join(patterns)}")

repository_tests = sorted(
    path.relative_to(root).as_posix() for path in (root / "tests").glob("*.py")
)
missed = [
    path
    for path in repository_tests
    if not any(fnmatch.fnmatch(path, pattern) for pattern in patterns)
]
check(len(repository_tests) > 10, f"{len(repository_tests)} repository test files on disk")
check(not missed, "every repository test file matches a CI pattern" if not missed else f"unreached: {missed}")

self_test = ["tests/agent_smoke.py", "tests/worker_unit.py"]
self_test_missed = [
    path
    for path in self_test
    if not any(fnmatch.fnmatch(path, pattern) for pattern in patterns)
]
check(self_test_missed == ["tests/agent_smoke.py"], "coverage self-test detects a file outside CI globs")

delegation_guard = 'if [ "$f" = "tests/workflow_stage_b_physical_gate.py" ]; then'
for label, caller in (
    ("shared CI", workflow),
    ("exact-head", exact_head_workflow),
    ("Agent 3 full diagnostics", agent3_full_workflow),
):
    check(
        delegation_guard in caller,
        f"{label} delegates the monolithic Stage-B file to bounded shard jobs",
    )
    check(
        "uses: ./.github/workflows/_stage_b_slices.yml" in caller,
        f"{label} includes the reusable Stage-B shard workflow",
    )

check(
    "run_stage_b:" in workflow
    and "default: true" in workflow
    and "if: inputs.run_stage_b" in workflow,
    "the shared test workflow keeps Stage-B default-on and explicitly gated",
)
check(
    "run_stage_b: ${{ github.event_name == 'workflow_dispatch' }}" in ci_workflow,
    "CI skips the duplicate Stage-B invocation on PRs and main; only dispatch keeps it",
)
agent3_stage_b = agent3_full_workflow.split("  stage-b-slices:", 1)[1]
check(
    "if: github.event_name == 'workflow_dispatch'" in agent3_stage_b,
    "Agent 3 full diagnostics delegates PR and main Stage-B ownership to exact-head qualification",
)
exact_head_stage_b = exact_head_workflow.split("  stage-b-slices:", 1)[1]
# CI-tiering (#2413): the condition is folded and draft-aware. Main pushes and
# dispatch still run Stage-B unconditionally; PRs run it when open and not a
# draft. The literal pieces are pinned so the policy cannot drift by rewording.
check(
    "(github.event_name != 'pull_request' && github.event_name != 'merge_group') ||" in exact_head_stage_b
    and "github.event.action != 'closed'" in exact_head_stage_b
    and "github.event.pull_request.draft != true" in exact_head_stage_b
    and "uses: ./.github/workflows/_stage_b_slices.yml" in exact_head_stage_b,
    "exact-head qualification is the sole Stage-B authority for non-draft PRs and pushes to main",
)
check(
    "needs.release-class.outputs.docs_only != 'true'" in exact_head_stage_b
    and 'git show "$BASE_SHA:scripts/release_class.sh"' in exact_head_workflow
    and "release_fingerprint.py" in (root / "scripts" / "release_class.sh").read_text(encoding="utf-8"),
    "exact-head qualification skips Stage-B for documentation-only PRs as classified by the ADR-SYS-002 fingerprint tool",
)
# Merge queue (ADR-SYS-003, contract test 3): every workflow that produces a
# name in REQUIRED_STATUS_CHECKS must fire on merge_group, or the queue waits
# forever for a check that never reports. The map is maintained by hand on
# purpose: a new required check must be placed here, and a workflow that stops
# producing one must be removed.
required_check_workflows = {
    "ci.yml": ("test / test", "test / test-windows-appliance", "test / test-windows-tool-isolation",
               "browser-use-runtime-contract", "android-compile", "desktop-compile",
               "desktop-dpapi-windows", "agent3-memory-dpapi-windows"),
    "codeql.yml": ("analyze (go)", "analyze (python)"),
    "agent3-diagnostics.yml": ("agent3-python",),
    "agent3-full-diagnostics.yml": ("full-test-log",),
    "exact-head-qualification.yml": ("exact-head-core", "legacy-merge-tree-equivalence"),
}
import sys as _sys
_sys.path.insert(0, str(root / "scripts"))
import repository_authority as _ra  # noqa: E402
mapped = {name for names in required_check_workflows.values() for name in names}
check(mapped == set(_ra.REQUIRED_STATUS_CHECKS), "the required-check → workflow map covers exactly REQUIRED_STATUS_CHECKS")
queue_extra = set(_ra.QUEUE_REQUIRED_STATUS_CHECKS) - set(_ra.REQUIRED_STATUS_CHECKS)
freeze_guard_workflow = (root / ".github" / "workflows" / "freeze-guard.yml").read_text(encoding="utf-8")
check(queue_extra == {"stage-b-verdict", "freeze-guard"}
      and re.search(r"(?m)^  stage-b-verdict:$", exact_head_workflow) is not None
      and re.search(r"(?m)^  freeze-guard:$", freeze_guard_workflow) is not None
      and re.search(r"(?m)^  merge_group:\n(?:    .*\n)*?    types: \[checks_requested\]", freeze_guard_workflow.split("jobs:", 1)[0]) is not None,
      "the two extra queue-mode required checks (stage-b-verdict, freeze-guard) are produced by workflows that fire on merge_group")
for wf_name in required_check_workflows:
    wf_on = (root / ".github" / "workflows" / wf_name).read_text(encoding="utf-8").split("jobs:", 1)[0]
    check(re.search(r"(?m)^  merge_group:\n(?:    .*\n)*?    types: \[checks_requested\]", wf_on) is not None,
          f"{wf_name} produces required checks and therefore fires on merge_group checks_requested (ADR-SYS-003)")

check(
    "ready_for_review" in exact_head_workflow.split("jobs:", 1)[0],
    "a draft that becomes ready triggers exact-head qualification with Stage-B",
)
check(
    "on:\n  push:\n    branches: [main]" in exact_head_workflow,
    "exact-head qualification runs on every push to main, so main is still Stage-B qualified once",
)
release_server_tests = release_workflow.split("  server-tests:", 1)[1].split(
    "\n  android-build:", 1
)[0]
check(
    "uses: ./.github/workflows/_tests.yml" in release_server_tests
    and "run_stage_b:" not in release_server_tests,
    "release keeps the shared workflow's default-on Stage-B gate",
)

expected_stage_b_names = (
    "midchain-1",
    "midchain-2",
    "midchain-2b",
    "midchain-3",
    "downstream-1",
    "downstream-2",
    "downstream-3",
    "downstream-4",
)
check(
    "stage-b-admission:" in stage_b_workflow
    and "name: stage-b-admission" in stage_b_workflow,
    "Stage-B reusable workflow owns one admission/bootstrap authority job",
)
check(
    "needs: stage-b-admission" in stage_b_workflow,
    "all Stage-B contract shards require successful admission/bootstrap",
)
for name in expected_stage_b_names:
    check(
        f"- name: {name}" in stage_b_workflow,
        f"Stage-B reusable workflow retains {name} qualification",
    )
# Midchain keeps its strided thirds (2/3 split into the serial 2a/2b cohorts);
# downstream's four cost-weighted shards are checked further down.
for shard in ("1/3", "2a/3", "2b/3", "3/3"):
    check(
        f'shard: "{shard}"' in stage_b_workflow,
        f"Stage-B reusable workflow retains midchain shard {shard}",
    )
# The 355-minute hosted job limit cannot accommodate 12 slow contracts
# serially in midchain-2. Keep the original required status context, but
# split its workload into two independently REQUIRED matrix participants.
check(
    '- name: midchain-2\n            slice: midchain\n            shard: "2a/3"'
    in stage_b_workflow
    and '- name: midchain-2b\n            slice: midchain\n            shard: "2b/3"'
    in stage_b_workflow,
    "midchain-2 keeps its original status name and requires the second half",
)
_midchain_spec = importlib.util.spec_from_file_location(
    "stage_b_midchain_partition_under_test",
    root / "tests/support/rsi_pilot_exact_task_stage_b_midchain_driver.py",
)
assert _midchain_spec is not None and _midchain_spec.loader is not None
_midchain_module = importlib.util.module_from_spec(_midchain_spec)
_midchain_spec.loader.exec_module(_midchain_module)
_old_shard = os.environ.get("MODELRIG_STAGE_B_CONTRACT_SHARD")
_partitions = {}
try:
    for _shard in ("1/3", "2/3", "2a/3", "2b/3", "3/3"):
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _shard
        _partitions[_shard] = _midchain_module._selected_contract_files()
finally:
    if _old_shard is None:
        os.environ.pop("MODELRIG_STAGE_B_CONTRACT_SHARD", None)
    else:
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _old_shard
_hosted_parts = (
    list(_partitions["1/3"]) + list(_partitions["2a/3"])
    + list(_partitions["2b/3"]) + list(_partitions["3/3"])
)
check(
    len(_hosted_parts) == len(set(_hosted_parts))
    == len(_midchain_module._CONTRACT_FILES)
    and set(_hosted_parts) == set(_midchain_module._CONTRACT_FILES)
    and set(_partitions["2a/3"]).isdisjoint(_partitions["2b/3"])
    and set(_partitions["2a/3"]) | set(_partitions["2b/3"])
    == set(_partitions["2/3"]),
    "the hosted shards execute every original midchain contract exactly once",
)
_deep_worker_counts = {}
try:
    for _shard in ("2a/3", "2b/3"):
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _shard
        _deep_worker_counts[_shard] = _midchain_module._worker_count(
            len(_partitions[_shard])
        )
finally:
    if _old_shard is None:
        os.environ.pop("MODELRIG_STAGE_B_CONTRACT_SHARD", None)
    else:
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _old_shard
check(
    all(_deep_worker_counts[_shard] == 1 for _shard in ("2a/3", "2b/3")),
    "each deep half-shard remains serial to avoid nested runner oversubscription",
)

check(
    stage_b_workflow.count("timeout-minutes: 355") == 2,
    "admission and shard jobs stay below the GitHub-hosted six-hour job ceiling",
)
check(
    stage_b_workflow.count(
        "run: PYTHONPATH=worker python3 -u tests/workflow_stage_b_physical_gate.py"
    )
    == 3,
    "admission prefix, admission chain and shards all enter through the locked physical-gate test",
)
check(
    'MODELRIG_STAGE_B_SLICE: admission' in stage_b_workflow
    and 'MODELRIG_STAGE_B_SLICE: ${{ matrix.slice }}' in stage_b_workflow
    and 'MODELRIG_STAGE_B_CONTRACT_SHARD: ${{ matrix.shard }}'
    in stage_b_workflow,
    "Stage-B workflow passes explicit admission, slice and shard authority",
)
check(
    stage_b_workflow.count(
        'MODELRIG_STAGE_B_CACHE_ROOT: ${{ runner.temp }}/modelrig-stage-b-cache'
    )
    == 2,
    "admission and shards bind one canonical cache-root location per hosted job",
)
check(
    'name: stage-b-cache-${{ inputs.head_sha }}' in stage_b_workflow
    and "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
    in stage_b_workflow
    and "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
    in stage_b_workflow,
    "Stage-B cache handoff is exact-head named and uses pinned artifact actions",
)
check(
    '_SUPPORTED_STAGE_B_SLICES = ("all", "admission", "midchain", "downstream")'
    in stage_b_driver
    and '_CACHE_ROOT_ENV = "MODELRIG_STAGE_B_CACHE_ROOT"' in stage_b_driver
    and "_NONCE_REUSE_TIMEOUT_SECONDS = 7200" in stage_b_driver,
    "Stage-B driver locks slice modes, cache-root authority and bounded nonce bootstrap",
)
check(
    "Stage-B preloaded cache root must contain proofs.json and start-ledger/"
    in stage_b_driver
    and 'stage_b_slice in ("midchain", "downstream")' in stage_b_driver,
    "midchain/downstream consume only a validated preloaded proof+ledger root",
)
# #1682 slice 3: midchain cohorts are cost-weighted within their parallelism
# class. The deep cohort (2/3 = 2a ∪ 2b) must stay exactly the strided second
# third, so serial execution and deep timeouts keep covering the same contracts.
check(
    "_REQUIRED_SHARD_COUNT = 3" in midchain_driver
    and "_CONTRACT_COST_SECONDS = {" in midchain_driver
    and "_DEEP_CONTRACT_FILES = _CONTRACT_FILES[1::_REQUIRED_SHARD_COUNT]" in midchain_driver
    and "_CONTRACT_FILES[index - 1 :: total]" not in midchain_driver,
    "midchain uses cost-weighted cohorts with the deep set pinned to the strided second third",
)
check(
    set(_partitions["2/3"]) == set(_midchain_module._CONTRACT_FILES[1::3])
    and set(_midchain_module._CONTRACT_COST_SECONDS) == set(_midchain_module._CONTRACT_FILES)
    and all(isinstance(v, int) and v > 0 for v in _midchain_module._CONTRACT_COST_SECONDS.values()),
    "midchain deep cohort is exactly the historical second third; cost table names exactly the contracts",
)
_mc_cost = _midchain_module._CONTRACT_COST_SECONDS
_mc_deep_loads = [sum(_mc_cost[f] for f in _partitions[s]) for s in ("2a/3", "2b/3")]
_mc_shallow_loads = [sum(_mc_cost[f] for f in _partitions[s]) for s in ("1/3", "3/3")]
check(
    max(_mc_deep_loads) <= min(_mc_deep_loads) * 1.15
    and max(_mc_shallow_loads) <= min(_mc_shallow_loads) * 1.15,
    f"midchain cohorts are balanced within 15 % (deep CPU-min {[round(l / 60) for l in _mc_deep_loads]}, "
    f"shallow {[round(l / 60) for l in _mc_shallow_loads]})",
)
check(
    all(
        list(_partitions[s]) == [f for f in _midchain_module._CONTRACT_FILES if f in _partitions[s]]
        for s in ("1/3", "2a/3", "2b/3", "3/3")
    ),
    "each midchain cohort keeps the original contract order",
)
# #1682: downstream shards are cost-weighted. The table must name exactly the
# contracts, every contract must land in exactly one shard, each shard must be
# non-empty and keep _CONTRACT_FILES order, and the CPU load must be balanced
# to within 15 % -- otherwise the table has drifted and needs refreshing.
check(
    "_REQUIRED_SHARD_COUNT = 4" in downstream_driver
    and "_CONTRACT_COST_SECONDS = {" in downstream_driver
    and "_shard_assignment(total)[index]" in downstream_driver
    and "_CONTRACT_FILES[index - 1 :: total]" not in downstream_driver,
    "downstream uses the cost-weighted four-way shard partition, not the strided one",
)
_downstream_spec = importlib.util.spec_from_file_location(
    "stage_b_downstream_partition_under_test",
    root / "tests/support/rsi_pilot_exact_task_release_transaction_contract.py",
)
assert _downstream_spec is not None and _downstream_spec.loader is not None
_downstream_module = importlib.util.module_from_spec(_downstream_spec)
_downstream_spec.loader.exec_module(_downstream_module)
_ds_assignment = _downstream_module._shard_assignment()
_ds_all = [f for index in sorted(_ds_assignment) for f in _ds_assignment[index]]
_DS_SHARDS = (1, 2, 3, 4)
check(
    sorted(_ds_assignment) == list(_DS_SHARDS)
    and len(_ds_all) == len(set(_ds_all)) == len(_downstream_module._CONTRACT_FILES)
    and set(_ds_all) == set(_downstream_module._CONTRACT_FILES)
    and all(_ds_assignment[i] for i in _DS_SHARDS),
    "downstream shards execute every contract exactly once, none empty",
)
check(
    set(_downstream_module._CONTRACT_COST_SECONDS) == set(_downstream_module._CONTRACT_FILES)
    and all(isinstance(v, int) and v > 0 for v in _downstream_module._CONTRACT_COST_SECONDS.values()),
    "downstream cost table names exactly the contracts, with positive integer seconds",
)
_ds_loads = [
    sum(_downstream_module._CONTRACT_COST_SECONDS[f] for f in _ds_assignment[i]) for i in _DS_SHARDS
]
check(
    max(_ds_loads) <= min(_ds_loads) * 1.15,
    f"downstream shard loads are balanced within 15 % (CPU-minutes {[round(l / 60) for l in _ds_loads]})",
)
check(
    all(
        list(_ds_assignment[i])
        == [f for f in _downstream_module._CONTRACT_FILES if f in _ds_assignment[i]]
        for i in _DS_SHARDS
    ),
    "each downstream shard keeps the original contract order",
)
_old_ds_shard = os.environ.get("MODELRIG_STAGE_B_CONTRACT_SHARD")
try:
    _ds_selected = {}
    for _shard in ("1/4", "2/4", "3/4", "4/4"):
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _shard
        _ds_selected[_shard] = _downstream_module._selected_contract_files()
    os.environ.pop("MODELRIG_STAGE_B_CONTRACT_SHARD", None)
    _ds_unsharded = _downstream_module._selected_contract_files()
finally:
    if _old_ds_shard is None:
        os.environ.pop("MODELRIG_STAGE_B_CONTRACT_SHARD", None)
    else:
        os.environ["MODELRIG_STAGE_B_CONTRACT_SHARD"] = _old_ds_shard
check(
    _ds_selected == {f"{i}/4": _ds_assignment[i] for i in _DS_SHARDS}
    and _ds_unsharded == _downstream_module._CONTRACT_FILES,
    "the shard env selects the weighted partition; no shard runs everything",
)
check(
    all(f'shard: "{i}/4"' in stage_b_workflow for i in _DS_SHARDS)
    and 'shard: "1/3"\n' not in stage_b_workflow.split("downstream-1")[1],
    "the hosted matrix runs the four downstream shards and no strided downstream shard",
)

command = (
    "PYTHONPATH=devcontrol/src python3 -m unittest discover "
    "-s devcontrol/tests -p 'test_*.py' -v"
)
check(command in workflow, "CI runs the exact DevControl unittest discovery command")

expected_modules = {
    "test_asymmetric_authority.py",
    "test_bounded_subprocess.py",
    "test_campaign_review.py",
    "test_draft_pr_readiness_durable_h10.py",
    "test_durable_publication.py",
    "test_foundation.py",
    "test_h10k_tier_a_environment_extraction.py",
    "test_h10l_tier_a_error_extraction.py",
    "test_h10m_tier_a_lease_model_extraction.py",
    "test_h10n_tier_a_path_authority_extraction.py",
    "test_h10o_tier_a_materialization_extraction.py",
    "test_h10q_tier_a_legacy_plan_extraction.py",
    "test_h10r_tier_a_legacy_runner_extraction.py",
    "test_h5d_public_authorization_surface.py",
    "test_publisher_authorization_chain_v2.py",
    "test_publisher_authorization_v2.py",
    "test_publisher_keyring_state.py",
    "test_publisher_recovery_authorization_h6.py",
    "test_publisher_recovery_primary_h9.py",
    "test_publisher_recovery_receipt_finalizer_h8.py",
    "test_publisher_recovery_receipt_v3_h7.py",
    "test_publisher_recovery_signature_window_h6.py",
    "test_dc_l13_local_candidate_boundary.py",
    "test_dc_l14_reproducible_packaging.py",
    "test_dc_l16_exact_task_authorization_single_read.py",
    "test_dc_l16_exact_task_single_read.py",
    "test_dc_l16_execution_admission_single_read.py",
    "test_dc_l16_human_selection_single_read.py",
    "test_dc_l16_live_chain_walks.py",
    "test_dc_l16_preflight_attestation_single_read.py",
    "test_dc_l16_single_read_helper.py",
    "test_dc_l16_start_authorization_single_read.py",
    "test_h10i_tier_a_bundle_inventory.py",
    "test_h10j_tier_a_execution_core_split_contract.py",
    "test_h10p_tier_a_legacy_toolhost_extraction.py",
    "test_publisher_protocol_inventory_h10f.py",
    "test_tier_a_authority_bundle_closure.py",
    "test_slice10k_publisher_authorization.py",
    "test_slice10l_local_candidate_materialization.py",
    "test_physical_isolation_durable_publication_h10b.py",
    "test_proposal_reload.py",
    "test_publisher_dry_run_durable_publication_h10c.py",
    "test_review_reload.py",
    "test_runtime_staging_concurrency_h10h.py",
    "test_semantic_review_core_cleanup_h10e.py",
    "test_semantic_review_durable_publication_h10d.py",
    "test_slice10_runtime_staging.py",
    "test_slice10b_runtime_binding.py",
    "test_slice10c_output_result.py",
    "test_slice10d_runtime_closure.py",
    "test_slice10e_version_check_closure.py",
    "test_slice10g_command_receipt.py",
    "test_slice10h_semantic_review.py",
    "test_slice10i_draft_pr_readiness.py",
    "test_slice10j_publisher_dry_run.py",
    "test_slice2.py",
    "test_slice5.py",
    "test_slice6.py",
    "test_slice6_hardening.py",
    "test_slice9.py",
    "test_slice9_schemas.py",
    "test_store_proposal.py",
    "test_streaming_publication_h10g.py",
    "test_trusted_git_runtime.py",
    "test_trusted_git_runtime_recovery.py",
}
observed_modules = {
    path.name for path in (root / "devcontrol/tests").glob("test_*.py")
}
check(
    observed_modules == expected_modules,
    f"the sixty-five DC-L01–L16 test modules are present: {sorted(observed_modules)}",
)

worker_requirements = code_of(root / "worker/requirements.txt")
pyproject = code_of(root / "devcontrol/pyproject.toml")
check(
    # Reviewed 4/9/2026 for the 50.0.0 -> 50.0.1 move: src/rust/src/backend/ed25519.rs
    # and hazmat/primitives/asymmetric/ed25519.py are byte-identical between the
    # sdists; the only source change is a clippy allow in serialization.rs, and
    # the changelog's only entry is wheels rebuilt with OpenSSL 4.0.2.
    # Reviewed 5/11/2026 for the 50.0.1 -> 50.0.2 move (#2332): the same two files are
    # byte-identical between the PyPI sdists (sha256 verified against the PyPI JSON);
    # the source changes are PyO3 0.29.0 -> 0.29.2 (Cargo.lock), a no-op
    # `use openssl_sys as _;` in cryptography-cffi, version metadata and a 3.15
    # classifier; the changelog: wheels on OpenSSL 4.0.3, abi3t wheels for 3.15+,
    # PyO3 0.29.2 (Cygwin/MSYS2 builds).
    # Reviewed 11/12/2026 for the 50.0.2 -> 51.0.1 move (supersedes #2547): both PyPI sdists
    # verified against the PyPI JSON sha256 (50.0.2 7b46165b..., 51.0.1 1f763c5b...);
    # hazmat/primitives/asymmetric/ed25519.py is byte-identical; src/rust/src/backend/ed25519.rs
    # differs only by two comments and NO-COVERAGE markers. Production use here is
    # Ed25519PublicKey.from_public_bytes + verify only. Changelog: wheels on OpenSSL 4.1.1
    # (the Ed25519 primitive itself), no Ed25519 entry; Fernet regressions fixed in 51.0.1
    # (Fernet unused here), DSA deprecated, *_into overlap now ValueError, stricter X.509.
    worker_requirements.count("cryptography==51.0.1") == 1,
    "the CI/runtime environment pins the reviewed Ed25519 implementation exactly once",
)
check(
    pyproject.count('"cryptography==51.0.1"') == 1,
    "the DevControl package metadata pins the same Ed25519 implementation",
)

asymmetric = importlib.import_module("kaliv_dev_control.asymmetric_authority")
semantic = importlib.import_module("kaliv_dev_control.semantic_review")
readiness = importlib.import_module("kaliv_dev_control.draft_pr_readiness")
publisher_dry_run = importlib.import_module("kaliv_dev_control.publisher_dry_run")
check(
    callable(asymmetric.Ed25519AuthorityVerifier),
    "DC-L10 exposes verification-only Ed25519 authority",
)
check(
    callable(semantic.SemanticReviewApprovalGate.ready),
    "DC-L10 exposes the offline semantic-review approval gate",
)
check(
    callable(readiness.DraftPrReadinessGate.ready),
    "DC-L11 exposes deterministic authenticated draft readiness",
)
check(
    callable(publisher_dry_run.PublisherDryRunGate.valid),
    "DC-L11 exposes authenticated publisher dry-run evidence",
)
asymmetric_source = (
    root / "devcontrol/src/kaliv_dev_control/asymmetric_authority.py"
).read_text(encoding="utf-8")
check(
    all(
        token not in asymmetric_source
        for token in (
            "Ed25519PrivateKey",
            "class Ed25519AuthorityIssuer",
            "load_private",
            ".sign(",
        )
    ),
    "the landed asymmetric runtime contains no private-key or signer boundary",
)
readiness_source = (
    root / "devcontrol/src/kaliv_dev_control/draft_pr_readiness.py"
).read_text(encoding="utf-8")
publisher_source = (
    root / "devcontrol/src/kaliv_dev_control/publisher_dry_run.py"
).read_text(encoding="utf-8")
check(
    all(
        token not in readiness_source + publisher_source
        for token in (
            "Authorization:",
            "requests.",
            "urllib",
            "subprocess",
            "create_pull_request",
            "update_pull_request",
            "merge_pull_request",
        )
    ),
    "DC-L11 contains no GitHub, HTTP, credential or process adapter",
)
publisher_authorization = importlib.import_module(
    "kaliv_dev_control.publisher_authorization"
)
publisher_chain = importlib.import_module(
    "kaliv_dev_control.publisher_authorization_chain_v2"
)
publisher_keyring = importlib.import_module(
    "kaliv_dev_control.publisher_keyring_state"
)
publisher_recovery = importlib.import_module(
    "kaliv_dev_control.publisher_recovery_authorization"
)
check(
    callable(publisher_authorization.PublisherAuthorizationVerifierV2)
    and callable(publisher_authorization.PublisherReplayLedgerV2),
    "DC-L12 exposes one-time Ed25519 authorization and replay evidence",
)
check(
    callable(publisher_recovery.PublisherReplayRecoveryAuthorizationVerifierV1),
    "DC-L12 exposes authenticated dual-role recovery verification",
)
check(
    callable(publisher_keyring.RollbackSafeEd25519AuthorityVerifier),
    "DC-L12 requires a rollback-safe external keyring-state verifier",
)
local_materialization = importlib.import_module(
    "kaliv_dev_control.local_candidate_materialization"
)
asymmetric_local_materialization = importlib.import_module(
    "kaliv_dev_control.local_candidate_materialization_h5c"
)
local_support = importlib.import_module(
    "kaliv_dev_control._local_candidate_materialization_legacy"
)
check(
    callable(local_materialization.materialize_local_candidate)
    and callable(local_materialization.verify_local_candidate_materialization)
    and callable(
        asymmetric_local_materialization.materialize_asymmetric_local_candidate
    ),
    "DC-L13 exposes verified local-only candidate materialization",
)
check(
    Path(local_support.__file__).name == "__init__.py"
    and not (
        root
        / "devcontrol/src/kaliv_dev_control/_local_candidate_materialization_legacy.py"
    ).exists()
    and not (
        root / "devcontrol/src/kaliv_dev_control/_compatibility_v1"
    ).exists(),
    "DC-L13 distributes static support without rejected compatibility files",
)
local_support_source = Path(local_support.__file__).read_text(encoding="utf-8")
local_source = (
    root / "devcontrol/src/kaliv_dev_control/local_candidate_materialization.py"
).read_text(encoding="utf-8")
local_h5c_source = (
    root / "devcontrol/src/kaliv_dev_control/local_candidate_materialization_h5c.py"
).read_text(encoding="utf-8")
check(
    all(
        token not in local_support_source
        for token in (
            "import subprocess",
            "globals().update",
            "._compatibility_v1",
            "TrustedLocalGit",
            "subprocess.run",
            "Popen(",
        )
    ),
    "DC-L13 support contains no legacy executable runner or dynamic proxy",
)
check(
    all(
        token not in local_source + local_h5c_source
        for token in (
            "requests.",
            "urllib",
            "http.client",
            "socket.",
            "paramiko",
            "Ed25519PrivateKey",
            "private_key",
            ".sign(",
            "credential.helper",
            "git push",
        )
    ),
    "DC-L13 contains no network, credential, signer or remote-push adapter",
)
support_path = (
    root
    / "devcontrol/src/kaliv_dev_control/_publisher_authorization_legacy/__init__.py"
)
support_source = support_path.read_text(encoding="utf-8")
keyring_source = (
    root / "devcontrol/src/kaliv_dev_control/publisher_keyring_state.py"
).read_text(encoding="utf-8")
check(
    not (
        root
        / "devcontrol/src/kaliv_dev_control/_publisher_authorization_legacy.py"
    ).exists()
    and not (
        root / "devcontrol/src/kaliv_dev_control/_compatibility_v1"
    ).exists(),
    "rejected dynamic legacy and v1 compatibility files are not distributed",
)
check(
    all(
        token not in support_source + keyring_source
        for token in (
            "import hmac",
            "HmacPublisherAuthorizationIssuer",
            "TrustedAuthorizationIssuerKey",
            "Ed25519PrivateKey",
            "private_key",
            ".sign(",
            "globals().update",
            "sys.modules",
            "subprocess",
            "requests.",
        )
    ),
    "DC-L12 support and external-state verifier contain no signing, secret, process or transport boundary",
)
check(
    all(
        token not in keyring_source
        for token in ("Path(", "open(", "read_text", "read_bytes")
    ),
    "rollback-safe keyring state cannot be sourced from a local file",
)

bundle_lock = json.loads(
    code_of(root / "devcontrol/TIER_A_BUNDLE_INVENTORY.json")
)
split_contract = json.loads(
    code_of(root / "devcontrol/TIER_A_EXECUTION_CORE_SPLIT_CONTRACT.json")
)
build_script = code_of(root / "scripts/build_devcontrol_artifacts.py")
protocol_inventory = code_of(root / "devcontrol/PUBLISHER_PROTOCOL_INVENTORY.md")
check(
    "Install exact DevControl packaging toolchain" in workflow
    and "build==1.3.0 wheel==0.46.2 setuptools==75.8.2" in workflow,
    "DC-L14 CI installs the exact local packaging toolchain",
)
check(
    "DevControl DC-L14 final authority closure and reproducible packaging boundary"
    in workflow,
    "DC-L14 has an explicit final authority and packaging boundary gate",
)
check(
    bundle_lock.get("file_count") == 50,
    "DC-L14 locks the complete fifty-file Tier-A authority bundle",
)
check(
    split_contract.get("schema")
    == "kaliv-tier-a-execution-core-split-contract/v10"
    and split_contract.get("import_only") is True,
    "DC-L14 records the final import-only core split contract",
)
check(
    "_normalize_sdist" in build_script
    and "SOURCE_DATE_EPOCH" in build_script
    and all(
        token not in build_script.lower()
        for token in ("twine", "repository-url", "api-token")
    ),
    "DC-L14 builds deterministic local artifacts without upload authority",
)
check(
    "physically excluded from wheel and sdist artifacts" in protocol_inventory
    and not (
        root / "devcontrol/src/kaliv_dev_control/_compatibility_v1"
    ).exists(),
    "DC-L14 physically excludes rejected compatibility code from supported artifacts",
)

receipt_schema = json.loads(
    code_of(root / "devcontrol/schemas/development-github-read-receipt-v1.schema.json")
)
repository_pattern = re.compile(receipt_schema["properties"]["repository"]["pattern"])
check(repository_pattern.fullmatch("Ternedal/ModelRig") is not None, "receipt schema accepts canonical ModelRig repository")
check(
    all(
        repository_pattern.fullmatch(value) is None
        for value in ("./ModelRig", "Ternedal/..", "Ternedal/Model Rig", "Ternedal/\x00ModelRig")
    ),
    "receipt schema rejects dot segments, whitespace and NUL authority",
)

catalog = modelrig_command_catalog()
check(isinstance(catalog, ModelRigCommandCatalog) and catalog.command_ids == (), "DC-L03 default command catalog is empty and dormant")
removed_ids = (
    "modelrig.version.check",
    "modelrig.devcontrol.tests",
    "modelrig.workflow.test-coverage",
    "modelrig.backend.vet",
    "modelrig.backend.tests",
)
removed = True
for command_id in removed_ids:
    try:
        catalog.resolve(command_id)
    except CatalogError:
        continue
    removed = False
check(removed, "no Python or Go command ID is exposed by the default catalog")

runtime_closed = True
for tool_id in ("python", "go", "sandbox"):
    try:
        ProjectCommandSpec(
            "modelrig.runtime.probe",
            tool_id,
            ("probe",),
            ".",
            10,
            {},
        )
    except CatalogError:
        continue
    runtime_closed = False
check(runtime_closed, "Python, Go and direct sandbox command runtimes fail closed")

static_spec = ProjectCommandSpec(
    "modelrig.static.probe",
    "statictool",
    ("probe",),
    ".",
    10,
    {"CI": "1"},
)
check(
    dict(static_spec.env)
    == {
        "CI": "1",
        "PATH": "/usr/bin:/bin",
        "LANG": "C",
        "LC_ALL": "C",
        "LC_CTYPE": "C",
        "TZ": "UTC",
    },
    "custom static commands receive the fixed reviewed process environment",
)

blocked_environment = True
for key, value in (
    ("PATH", "/attacker/bin"),
    ("PYTHONPATH", "."),
    ("PYTHONUSERBASE", "."),
    ("GOROOT", "."),
    ("GOTOOLCHAIN", "auto"),
    ("LD_PRELOAD", "/tmp/x.so"),
):
    try:
        ProjectCommandSpec(
            "modelrig.static.probe",
            "statictool",
            ("probe",),
            ".",
            10,
            {key: value},
        )
    except CatalogError:
        continue
    blocked_environment = False
check(blocked_environment, "ambient loader, interpreter, toolchain and PATH authority is rejected")

snapshot_task = DevelopmentTask.from_mapping(
    {
        "schema": "kaliv-development-task/v1",
        "task_id": "DC_L03_SNAPSHOT",
        "repository": "Ternedal/ModelRig",
        "base_sha": "a" * 40,
        "goal": "Prove exact task binding.",
        "acceptance_criteria": ["Registry cannot be retargeted."],
        "risk": "low",
        "allowed_paths": ["devcontrol/**"],
        "protected_paths": [".github/**"],
        "allowed_command_ids": ["modelrig.static.probe"],
        "required_tests": ["exact task binding"],
        "budget": {
            "max_changed_files": 1,
            "max_added_lines": 1,
            "max_deleted_lines": 0,
            "max_attempts": 1,
            "max_runtime_seconds": 30,
            "max_output_bytes": 4096,
        },
        "merge_authority": "human",
    }
)
registry = TaskBoundCommandRegistry(
    (
        CommandTemplate(
            "modelrig.static.probe",
            ("/proc/self/fd/100", "probe"),
            ".",
            30,
            {"PATH": "/usr/bin:/bin"},
        ),
    ),
    snapshot_task,
    object(),
    "/proc/self/fd/101",
)
private_task = registry.execution_task(snapshot_task)
check(private_task is not snapshot_task and private_task.canonical_json() == snapshot_task.canonical_json(), "registry reconstructs one private exact-task snapshot")
check(registry.sandbox_bootstrap_mode(private_task) == "static", "task-bound registry uses the static sandbox protocol")
retargeted = DevelopmentTask.from_mapping({**snapshot_task.to_dict(), "base_sha": "b" * 40})
try:
    registry.resolve(retargeted, "modelrig.static.probe")
except CommandPolicyError:
    retarget_rejected = True
else:
    retarget_rejected = False
check(retarget_rejected, "task-bound registry rejects cross-task retargeting")

native_windows_contracts = (
    "tests/support/windows_job_contract.py",
    "tests/support/windows_job_close_contract.py",
    "tests/support/windows_bounded_subprocess_contract.py",
    "tests/support/windows_restricted_contract.py",
    "tests/support/windows_tier_a_environment_contract.py",
    "tests/worker_toolhost.py",
    "tests/support/windows_catalog_tier_a_contract.py",
    "tests/support/windows_tier_a_receipt_contract.py",
    "tests/support/windows_media_volume_contract.py",
    "tests/support/windows_media_work_area_contract.py",
    "tests/support/windows_media_preflight_contract.py",
    "tests/support/windows_lease_dir_acl_contract.py",
    # Run in four parts by the runner beside it; tests/workflow_windows_egress_lock_parts.py
    # holds that the runner is bound to the contract and that the parts cover all of it.
    "tests/support/windows_ollama_egress_lock_parts.py",
    "tests/support/windows_media_env_set_contract.py",
    "tests/workflow_media_release_preflight.py",
    "tests/worker_media_staged_video_sink.py",
    "tests/workflow_media_gallery_index_writer.py",
)
check(
    all(path in workflow for path in native_windows_contracts),
    "CI reaches every landed product-side and DC-L09 native Windows contract",
)
check(
    "tests/support/windows_bounded_subprocess_contract.py" in workflow
    and "tests/support/windows_tier_a_receipt_contract.py" in workflow,
    "DC-L09 activates bounded trusted-Git and command-receipt Windows contracts",
)
check(
    "DevControl DC-L10 asymmetric and semantic-review boundary" in workflow,
    "CI contains an explicit offline DC-L10 authority boundary gate",
)
check(
    "DevControl DC-L11 readiness and publisher dry-run boundary" in workflow,
    "CI contains an explicit non-mutating DC-L11 intent boundary gate",
)
check(
    "DevControl DC-L12 authorization and authenticated recovery boundary" in workflow,
    "CI contains an explicit offline DC-L12 authorization/recovery boundary gate",
)

facade = importlib.import_module("kaliv_dev_control.tier_a_execution")
modern = importlib.import_module("kaliv_dev_control.tier_a_execution_v3")
receipt = importlib.import_module("kaliv_dev_control.tier_a_command_receipt")
check(
    facade.run_verified_tier_a_command is modern.run_verified_tier_a_command,
    "the final public facade routes to the sole v3 verified executor",
)
check(
    facade.run_single_verified_tier_a_command_with_receipt
    is receipt.run_single_verified_tier_a_command_with_receipt,
    "the final public facade routes to the sole Git-aware receipt orchestrator",
)

product_modules = (
    "worker/app/toolhost.py",
    "worker/app/windows_capture.py",
    "worker/app/windows_job.py",
    "worker/app/windows_restricted.py",
    "worker/app/windows_runtime_guard.py",
    "worker/app/windows_tier_a.py",
)
check(
    all(
        "kaliv_dev_control" not in (root / path).read_text(encoding="utf-8")
        for path in product_modules
    ),
    "landed product code does not import DevControl",
)

allowlist = json.loads(
    code_of(root / "docs/devcontrol/dc-l03/exact-path-allowlist.json")
)
paths = allowlist.get("paths") or allowlist.get("allowed_paths")
check(isinstance(paths, list) and len(paths) == 16 and len(set(paths)) == 16, "DC-L03 exact path allowlist contains 16 unique paths")

print(f"\n===== TEST COVERAGE: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)