#!/usr/bin/env python3
"""Stage B keeps its first checkpoint when it starts without a state file.

Rig 26/12, round 2 (#2275, 8100693490): the strict wizard proved the interruption, saved it
in a state with no candidate binding, and the inner wizard archived that state as "bundet
til ingen sha". The next start refused. Here the real strict main() and the real load_state
and save_state run; only the rig work around them is replaced.

Run: python3 tests/workflow_stage_b_first_checkpoint.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location("stage_b_strict_under_test", ROOT / "scripts" / "stage_b_one_click_v2.py")
assert SPEC and SPEC.loader
strict: Any = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = strict
SPEC.loader.exec_module(strict)
wizard: Any = strict.legacy

SHA, OTHER = "a" * 40, "b" * 40
CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


def fresh(content: bytes | None) -> Path:
    """An empty validation folder, with `content` as its state file when given."""
    folder = Path(tempfile.mkdtemp()) / "validation"
    wizard.ROOT, wizard.VALIDATION = folder.parent, folder
    wizard.STATE_PATH, wizard.EVIDENCE = folder / "stage-b-easy-state.json", folder / "evidence"
    if content is not None:
        folder.mkdir()
        wizard.STATE_PATH.write_bytes(content)
    return folder


def archived(folder: Path) -> int:
    return len(list((folder / "archive").glob("*"))) if (folder / "archive").exists() else 0


def start(sha: str = SHA) -> tuple[list[str], dict[str, Any]]:
    """One start of the strict wizard: what it did, and the state its inner wizard read."""
    did: list[str] = []
    inner: dict[str, Any] = {}

    def interruption(_candidate: Any, _observations: Any, state: dict[str, Any]) -> None:
        if state.get("appliance_interruption_done"):  # as the retained _run_interruption does
            return
        did.append("interruption")
        state["appliance_interruption_done"] = True
        wizard.save_state(state)

    def inner_main(_argv: list[str]) -> int:
        inner.update(wizard.load_state(sha))
        did.append("inner")
        return 0

    strict._configure = lambda *_a: None
    strict._load_observations = lambda _candidate: {}
    strict._verify_bootstrap = lambda *_a: None
    strict._run_interruption = interruption
    wizard.preflight = lambda: {"git_sha": sha}
    wizard.main = inner_main
    with contextlib.redirect_stdout(io.StringIO()):
        code = strict.main([])
    return [*did, f"exit {code}"], inner


here = os.getcwd()
for label, content in (("no state file", None), ("an empty file", b""), ("a file cut in half", b'{"candidate_git'),
                       ("not text", b"\xff\xfe\x00"), ("not an object", b"[1]\n"), ("an empty object", b"{}\n")):
    folder = fresh(content)
    did, inner = start()
    check(did == ["interruption", "inner", "exit 0"] and inner == {"appliance_interruption_done": True, "candidate_git_sha": SHA}
          and archived(folder) == 0, f"{label}: the inner wizard still has the proven interruption, and nothing is archived")
    did, inner = start()
    check(did == ["inner", "exit 0"] and inner.get("appliance_interruption_done") is True, f"{label}: the next start does not repeat it")

print("\n-- the binding is as strict as before")
done = {"appliance_interruption_done": True, "good_update_done": True}
for label, state in (("another candidate's checkpoint", {**done, "candidate_git_sha": OTHER}), ("a checkpoint without a candidate", done)):
    folder = fresh(json.dumps(state).encode())
    did, inner = start()
    check(did == ["interruption", "inner", "exit 0"] and "good_update_done" not in inner and archived(folder) == 1,
          f"{label}: archived, and the run starts over")
fresh(None)
check(wizard.load_state() == {}, "read without a candidate: no binding is made up")
os.chdir(here)

print(f"\n===== STAGE B FIRST CHECKPOINT: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
