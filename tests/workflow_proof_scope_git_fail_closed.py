#!/usr/bin/env python3
"""Fail-closed regression for proof-scope Git failures (#674)."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import proof_scope as P  # noqa: E402

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


print("proof_scope Git failure semantics:")

# The low-level adapter must preserve the distinction between successful empty
# output and a failed Git command. A non-repository directory is a deterministic
# local failure and needs no network or repository fixture.
with tempfile.TemporaryDirectory(prefix="modelrig-proof-scope-not-repo-") as td:
    check(
        P._git(Path(td), "rev-parse", "HEAD") is None,
        "_git returns None when Git exits non-zero",
    )

# Unknown proof names are unanswered questions, never reusable evidence.
check(
    P.scope_unchanged(ROOT, "not-a-proof", "a" * 40, "a" * 40) is None,
    "unknown proof name returns None even when the SHAs are equal",
)

# Equal strings are not enough. The commit must actually be readable before an
# exact-SHA receipt can be accepted.
with patch.object(P, "_git", return_value=None):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "a" * 40) is None,
        "unknown/unreadable exact SHA returns None rather than True",
    )

with patch.object(P, "_git", return_value="commit"):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "a" * 40) is True,
        "readable exact SHA remains reusable",
    )

# A failed name-only diff means the scope question is unanswered.
def fail_name_only(_root: Path, *args: str) -> str | None:
    if args[:2] == ("cat-file", "-t"):
        return "commit"
    if args[:2] == ("diff", "--name-only"):
        return None
    raise AssertionError(f"unexpected git call: {args!r}")


with patch.object(P, "_git", side_effect=fail_name_only):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "b" * 40) is None,
        "failed scope diff returns None rather than True",
    )
    check(
        P.changed_paths(ROOT, "workflows", "a" * 40, "b" * 40) == [],
        "changed_paths does not crash when Git cannot answer",
    )

# A content diff failure for a version-bearing file can never be used to claim
# that the change was only version bookkeeping.
with patch.object(P, "_git", return_value=None):
    check(
        P._kun_versionsbogholderi(
            ROOT,
            "worker/app/main.py",
            "a" * 40,
            "b" * 40,
        )
        is False,
        "failed content diff is not classified as version bookkeeping",
    )

# Reproduce the dangerous direction without constructing a damaged Git pack:
# name-only sees a version-site change, while the content diff is unreadable.
def changed_but_unreadable(_root: Path, *args: str) -> str | None:
    if args[:2] == ("cat-file", "-t"):
        return "commit"
    if args[:2] == ("diff", "--name-only"):
        return "worker/app/main.py"
    if args[:2] == ("diff", "--unified=0"):
        return None
    raise AssertionError(f"unexpected git call: {args!r}")


with patch.object(P, "_git", side_effect=changed_but_unreadable):
    check(
        P.scope_unchanged(ROOT, "workflows", "a" * 40, "b" * 40) is False,
        "unreadable changed version-site fails closed instead of permitting reuse",
    )

# Real commits that change one file each.
WIZARD = 'BRANCH = "physical-proof/2.0.23"\nVERSION = "2.0.23"\n_REPORT_MAX_AGE_HOURS = 24.0\n'
FILES = {
    "worker/app/tools.py": "a", "worker/app/rag.py": "a", "worker/app/memory/retrieval.py": "a", "worker/app/voice_tts.py": "a",
    "backend/internal/x.go": "a", "backend/go.mod": "a", "worker/app/main.py": 'APP_VERSION = "1.0.0"\n', "docs/x.md": "a",
    "scripts/scheduler_pilot_wizard.py": WIZARD,
}
MEASURED = {  # each proof's report, and the scripts a person starts to get it
    "preflight": ["rig_preflight.py"],
    "agent3": ["run-agent3-rig-validation.ps1"],
    "model_eval": ["stage_a_agent3_model_eval.py"],
    "voice": ["voice_baseline.py", "stage_a_voice_observations.py"],
    "rag": ["rag_benchmark.py"],
    "scheduler_pilot": ["run-stage-a-scheduler-pilot.ps1", "scheduler_pilot_wizard.py", "stage_a_scheduler_pilot_easy.py"],
    "forced_recovery": ["forced_recovery_test.py"],
}
CHAIN = [*MEASURED, "voice_manual"]


def felled(changed: str, after: str, before: str | None = None) -> set[str] | None:
    """The proofs that fall after a commit that changes only this file. None: no answer for one."""
    with tempfile.TemporaryDirectory(prefix="modelrig-proof-scope-") as td:
        root = Path(td)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]

        def commit(files: dict[str, str]) -> str:
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            subprocess.run([*git, "add", "-A"], cwd=root, check=True)
            subprocess.run([*git, "commit", "-qm", "x"], cwd=root, check=True)
            return subprocess.run([*git, "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        first = commit(FILES if before is None else {**FILES, changed: before})
        second = commit({changed: after})
        answers = {name: P.scope_unchanged(root, name, first, second) for name in CHAIN}
        return None if None in answers.values() else {name for name, same in answers.items() if not same}


print("\nevery proof depends on the whole chain:")
for changed in ("worker/app/tools.py", "worker/app/rag.py", "worker/app/memory/retrieval.py", "worker/app/voice_tts.py",
                "worker/app/new_module.py", "backend/internal/x.go", "backend/go.mod"):
    got = felled(changed, "b")
    check(got == set(CHAIN), f"{changed} changed: all {len(CHAIN)} fall {sorted(set(CHAIN) - (got or set()))}")
for changed, after in (("docs/x.md", "b"), ("worker/app/main.py", 'APP_VERSION = "1.0.1"\n')):
    check(felled(changed, after) == set(), f"{changed}, no behaviour changed: all are carried")

print("\na changed measuring script fells its own proof:")
for changed, proof in (("scripts/rag_benchmark.py", "rag"), ("scripts/rig_preflight.py", "preflight"),
                       ("scripts/agent3_rig_validation.py", "agent3"), ("eval/agent3_model_tasks.json", "model_eval"),
                       ("scripts/scheduler_pilot_report.py", "scheduler_pilot"), ("scripts/forced_recovery_test.py", "forced_recovery")):
    check(felled(changed, "b", "a") == {proof}, f"{changed}: {proof} alone")
WIZARD_FILE, BUMPED = "scripts/scheduler_pilot_wizard.py", WIZARD.replace("2.0.23", "2.0.24")
for after, want, label in (
    (BUMPED, set(), "only the candidate's version and branch: carried"),
    (BUMPED.replace("24.0", "48.0"), {"scheduler_pilot"}, "a bump that also changes a limit: falls"),
    (WIZARD.replace("physical-proof/2.0.23", "main"), {"scheduler_pilot"}, "a branch that is no candidate's: falls"),
    (WIZARD.replace('VERSION = "2.0.23"', 'VERSION = read()'), {"scheduler_pilot"}, "a version that is worked out: falls"),
):
    check(felled(WIZARD_FILE, after) == want, f"the pilot's wizard, {label}")

# Follow the scripts from where a person starts them. Every script or task file that is named on
# the way must be in the proof's scope, or stand here with the reason why not.
NOT_A_MEASURER = {
    "physical_validation_campaign.py": "judge; asked again for each carried report",
    "voice_manual_evidence.py": "judge; asked again for each carried report",
    "activation_readiness.py": "writes a page about the report when it is done",
    "freeze_check.py": "only mentioned in a comment",
    "run-agent3-rig-validation.ps1": "for preflight: only named in advice to the operator",
    "kaliv-autostart.ps1": "only named in advice to the operator",
}


def named_in(path: Path) -> set[Path]:
    text = path.read_text(encoding="utf-8-sig")
    names = set(re.findall(r"[\w-]+\.(?:py|ps1|json|retained)\b", text))
    names |= {f"{name}.py" for name in re.findall(r"^\s*(?:from|import) (\w+)", text, re.M)}
    return {ROOT / folder / name for name in names for folder in ("scripts", "eval") if (ROOT / folder / name).is_file()}


print("\nno measuring script is left out:")
for proof, starts in MEASURED.items():
    waiting, seen = [ROOT / "scripts" / name for name in starts], set()
    while waiting:
        path = waiting.pop()
        if path in seen or (path.name in NOT_A_MEASURER and path.name not in starts):
            continue
        seen.add(path)
        waiting += named_in(path)
    missing = {path.relative_to(ROOT).as_posix() for path in seen} - set(P.PROOF_SCOPES[proof])
    check(not missing, f"{proof}: {len(seen)} followed, missing {sorted(missing)}")
for name, paths in P.PROOF_SCOPES.items():
    gone = [path for path in paths if path != "backend/go.sum" and not (ROOT / path).exists()]
    check(not gone, f"{name}: every path exists {gone}")

print(f"\n===== PROOF SCOPE FAIL-CLOSED: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
