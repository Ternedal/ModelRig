#!/usr/bin/env python3
"""Deterministic contract for tests/support/process_tree.py.

The Windows egress-lock contract builds the frozen worker's process tree from Win32_Process.
On #2662 (cc0652b9, job 157076394915) a reused PID made the "tree" 123 system processes, and
the cleanup check named them all survivors. This replays that table shape on any OS.

Run: python3 tests/workflow_process_tree.py
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("process_tree", HERE / "support" / "process_tree.py")
pt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pt)

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


# Boot-time system processes (created at t=10..12) whose parent 756 died long ago. The worker
# started at t=1000 was given PID 756; its child 2672 (the onefile bootloader's child) at 1001.
SYSTEM = {652: 756, 720: 756, 772: 652, 780: 652}
parents = {**SYSTEM, 756: 1968, 2672: 756, 1968: 4, 4: 0}
created = {652: 10, 720: 11, 772: 12, 780: 12, 756: 1000, 2672: 1001, 1968: 5, 4: 1}

print("-- a reused parent PID does not pull boot-time processes into the tree")
tree = pt.tree_of(756, parents, created)
check(tree == {756, 2672}, f"the tree of the worker is the worker and its child, not the system ({sorted(tree)})")
check(pt.tree_of(756, parents, {}) == {756}, "without creation times nothing is linked (no guess)")
old = pt.tree_of(756, parents, {pid: 0 for pid in parents})
check({652, 720, 772, 780} <= old,
      "the old rule (ParentProcessId alone, equal times) is the bug: it pulls in the system processes")

print("\n-- survivors")
recorded = {756: 1000, 2672: 1001}
gone = {k: v for k, v in parents.items() if k not in (756, 2672)}
gone_created = {k: v for k, v in created.items() if k not in (756, 2672)}
check(pt.survivors(tree, recorded, gone, gone_created, set(), set()) == [],
      "worker and child gone: no survivors, even though system processes still name PID 756 as parent")
orphan = {**gone, 2672: 756}
orphan_created = {**gone_created, 2672: 1001}
check(pt.survivors(tree, recorded, orphan, orphan_created, set(), set()) == [2672],
      "the root is gone but its child lives on: the orphan is a survivor (the recorded root time decides)")
reused = {**orphan, 756: 3000}
reused_created = {**orphan_created, 756: 5000}
check(pt.survivors(tree, recorded, reused, reused_created, set(), set()) == [2672],
      "the root's PID now belongs to a newer process: the recorded time still links the orphan")
newcomer = {**gone, 9000: 2672, 2672: 4}
newcomer_created = {**gone_created, 9000: 6000, 2672: 7000}
check(pt.survivors(tree, recorded, newcomer, newcomer_created, set(), set()) == [],
      "an unrelated process that got the child's PID is not a survivor")
check(pt.survivors(tree, recorded, gone, gone_created, {5555, 6666}, {6666}) == [5555],
      "a process running the frozen exe that was not there before still counts")

print("\n-- is_child")
check(not pt.is_child(652, 756, parents, created), "a process older than its named parent is not its child")
check(pt.is_child(2672, 756, parents, created), "a process started after its parent is its child")
check(not pt.is_child(756, 756, {756: 756}, {756: 1}), "a process is not its own child")

print("\n-- the Windows contract uses this module")
sys.path.insert(0, str(HERE))
from support.source_code import code_of  # noqa: E402

src = code_of(HERE / "support" / "windows_ollama_egress_lock_contract.py")
check("process_tree.tree_of(frozen_state[\"proc\"].pid, parents, created)" in src
      and "process_tree.survivors(" in src and "def tree_of(" not in src,
      "frozen_tree_binding and frozen_survivors use process_tree; no local tree_of is left")
check("CreationDate" in src and "Ticks" in src, "process_snapshot asks Windows for each process's creation time")

print(f"\n===== PROCESS TREE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
