#!/usr/bin/env python3
"""Fail-closed regression for proof-scope Git failures (#674)."""
from __future__ import annotations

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

# Four proofs go through most of the worker, by way of other modules. Real commits, one file each.
print("\nproofs bound to the whole worker:")
FILES = {
    "worker/app/tools.py": "a", "worker/app/ollama_client.py": "a", "worker/app/memory/retrieval.py": "a",
    "worker/app/scheduler_time.py": "a", "worker/app/voice_tts.py": "a", "scripts/forced_recovery_test.py": "a",
    "worker/app/main.py": 'APP_VERSION = "1.0.0"\n', "docs/x.md": "a",
}
FOUR = ("agent3", "model_eval", "scheduler_pilot", "forced_recovery")


def carried_over(changed: str, after: str) -> dict[str, bool | None]:
    """Which of the four are still carried after a commit that changes only this file."""
    with tempfile.TemporaryDirectory(prefix="modelrig-proof-scope-") as td:
        root = Path(td)

        def commit(files: dict[str, str]) -> str:
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
            subprocess.run([*git, "add", "-A"], cwd=root, check=True)
            subprocess.run([*git, "commit", "-qm", "x"], cwd=root, check=True)
            return subprocess.run([*git, "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        first = commit(FILES)
        second = commit({changed: after})
        return {name: P.scope_unchanged(root, name, first, second) for name in FOUR}


for changed in ("worker/app/tools.py", "worker/app/ollama_client.py", "worker/app/memory/retrieval.py",
                "worker/app/scheduler_time.py", "worker/app/voice_tts.py", "worker/app/new_module.py"):
    got = carried_over(changed, "b")
    check(not any(got.values()) and None not in got.values(), f"{changed} changed: none of the four is carried {got}")
for changed, after in (("docs/x.md", "b"), ("worker/app/main.py", 'APP_VERSION = "1.0.1"\n')):
    got = carried_over(changed, after)
    check(all(got.values()), f"{changed}, no behaviour changed: all four are carried {got}")
got = carried_over("scripts/forced_recovery_test.py", "b")
check(got == {**dict.fromkeys(FOUR, True), "forced_recovery": False}, f"its own harness fells forced_recovery alone {got}")

print(f"\n===== PROOF SCOPE FAIL-CLOSED: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
