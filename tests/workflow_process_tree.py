#!/usr/bin/env python3
"""Deterministic contract for tests/support/process_tree.py.

The Windows egress-lock contract builds the frozen worker's process tree from Win32_Process.
On #2662 (cc0652b9, job 157076394915) a reused PID made the "tree" 123 system processes, and
the cleanup check named them all survivors. This replays that table shape on any OS, plus the
cases from ChatGPT review 6449307213: an unknown creation time must not pass the cleanup
check (P2.1), and parent and child PIDs reused at the same time must not fool it (P2.2).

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


# Boot-time processes (t=10..12) whose parent 756 died long ago. The worker started at t=1000
# was given PID 756; its child 2672 (the onefile bootloader's child) at 1001.
SYSTEM = {652: 756, 720: 756, 772: 652, 780: 652}
parents = {**SYSTEM, 756: 1968, 2672: 756, 1968: 4, 4: 0}
created = {652: 10, 720: 11, 772: 12, 780: 12, 756: 1000, 2672: 1001, 1968: 5, 4: 1}
recorded = {756: 1000, 2672: 1001}


def without(table: dict, *pids: int) -> dict:
    return {k: v for k, v in table.items() if k not in pids}


print("-- tree_of: a reused parent PID does not pull boot-time processes in")
check(pt.tree_of(756, parents, created) == {756, 2672},
      "the tree of the worker is the worker and its child, not the system")
old = pt.tree_of(756, parents, {pid: 0 for pid in parents})
check({652, 720, 772, 780} <= (old or set()),
      "the old rule (ParentProcessId alone; equal times) is the bug: it pulls in the system processes")
check(pt.tree_of(756, parents, without(created, 2672)) is None,
      "P2.1: a process naming the root as parent with no creation time -> undetermined, not left out")
check(pt.tree_of(756, parents, without(created, 756)) is None, "an unknown root time -> undetermined")
check(pt.tree_of(756, {756: 1, 2672: 756}, {756: 1000, 2672: 1000}) == {756, 2672},
      "a child created in the same tick as its parent is its child")

print("\n-- survivors")
gone_p, gone_c = without(parents, 756, 2672), without(created, 756, 2672)
check(pt.survivors(recorded, gone_p, gone_c, set(), set()) == [],
      "worker and child gone: none, though system processes still name PID 756 as parent")
check(pt.survivors(recorded, parents, created, set(), set()) == [756, 2672],
      "both still there with their recorded times: both survive")
check(pt.survivors(recorded, {**gone_p, 2672: 756}, {**gone_c, 2672: 1001}, set(), set()) == [2672],
      "the root is gone, its child lives on: the orphan survives")
check(pt.survivors(recorded, {**gone_p, 2672: 756, 756: 3000}, {**gone_c, 2672: 1001, 756: 5000},
                   set(), set()) == [2672],
      "the root's PID now belongs to a newer process: the orphan still survives, the reuser does not")
check(pt.survivors(recorded, {**gone_p, 2672: 9}, {**gone_c, 2672: 7000}, set(), set()) == [],
      "the child's PID now belongs to an unrelated newer process: not a survivor")
check(pt.survivors(recorded, {**gone_p, 756: 3000, 2672: 756}, {**gone_c, 756: 5000, 2672: 5001},
                   set(), set()) == [],
      "P2.2: root AND child PIDs both reused (child of the reuser): not a survivor")
check(pt.survivors(recorded, {**gone_p, 2672: 756, 3100: 2672}, {**gone_c, 2672: 1001, 3100: 1500},
                   set(), set()) == [2672, 3100],
      "a grandchild started by the orphan after the binding survives too")
check(pt.survivors(recorded, {**gone_p, 2672: 756, 8000: 756, 756: 3000},
                   {**gone_c, 2672: 1001, 8000: 6000, 756: 5000}, set(), set()) == [2672],
      "a child of the PID's new owner is not ours; the real orphan is")
check(pt.survivors(recorded, {**gone_p, 2672: 756, 3100: 2672}, {**gone_c, 2672: 1001}, set(), set()) is None,
      "P2.1: a possible descendant with no creation time -> undetermined, the cleanup check cannot pass")
check(pt.survivors(recorded, {**gone_p, 2672: 756}, gone_c, set(), set()) is None,
      "P2.1: a recorded PID is there with no creation time -> undetermined")
check(pt.survivors(recorded, gone_p, gone_c, {5555, 6666}, {6666}) == [5555],
      "a process running the frozen exe that was not there before still counts")
check(pt.survivors({756: 1000, 2672: 1001, 3100: 1500}, {**gone_p, 2672: 756, 3100: 2672, 4000: 3100},
                   {**gone_c, 2672: 1001, 3100: 1500, 4000: 2000}, set(), set()) == [2672, 3100, 4000],
      "a chain of recorded members and a new great-grandchild all survive")
# P2.3: member 2672 has died; the orphaned worker child 3100 (alive) started a new process that
# was given PID 2672. Keyed by PID alone, the new 2672 looked like the dead member and was skipped.
check(pt.survivors({756: 1000, 2672: 1001, 3100: 1500}, {**gone_p, 3100: 2672, 2672: 3100},
                   {**gone_c, 3100: 1500, 2672: 4000}, set(), set()) == [2672, 3100],
      "P2.3: a new descendant that got a dead member's PID is found, not taken for the dead member")
check(pt.survivors({756: 1000, 2672: 1001}, {**gone_p, 2672: 756, 756: 9},
                   {**gone_c, 2672: 1001, 756: 1000}, set(), set()) == [756, 2672],
      "a recorded member whose parent PID is outside the tree still counts while its identity holds")
check(pt.survivors(None, parents, created, set(), set()) is None,
      "P2.1a: no recorded tree -> undetermined, not 'no survivors'")
check(pt.survivors({}, gone_p, gone_c, set(), set()) is None,
      "P2.1a: an empty recorded tree -> undetermined")

print("\n-- parse_snapshot (N1)")
got = pt.parse_snapshot("4:0:1,756:1968:1000,2672:756:,1968:4:5|2672")
check(got is not None and got[0] == {4: 0, 756: 1968, 2672: 756, 1968: 4} and got[1] == {2672}
      and got[2] == {4: 1, 756: 1000, 1968: 5},
      "a row with an empty ticks field keeps its parent and has no creation time")
check(got is not None and pt.tree_of(756, got[0], got[2]) is None,
      "and from such a table the tree is undetermined, not shrunk")
check(pt.parse_snapshot("4:0:1|") == ({4: 0}, set(), {4: 1}), "no frozen-exe processes is an empty set")
check(pt.parse_snapshot("|") is None and pt.parse_snapshot("|2672") is None,
      "N2: an empty process table -> None (Windows always has processes)")
for bad in ("no separator", "4:0|", "4:0:x|", "a:0:1|", "1:2:3|4|5"):
    check(pt.parse_snapshot(bad) is None, f"malformed line {bad!r} -> None")

print("\n-- the Windows contract uses this module")
sys.path.insert(0, str(HERE))
from support.source_code import code_of  # noqa: E402

src = code_of(HERE / "support" / "windows_ollama_egress_lock_contract.py")
check("process_tree.tree_of(frozen_state[\"proc\"].pid, parents, created)" in src
      and "process_tree.survivors(frozen_state.get(\"tree_created\")" in src
      and "process_tree.parse_snapshot(" in src and "def tree_of(" not in src,
      "binding, survivors and parsing use process_tree; no local tree_of is left")
check("if tree is None:" in src and "could not be determined" in src,
      "the binding check fails when the tree is undetermined")
check("process_tree.survivors(frozen_state.get(\"tree_created\"), parents" in src
      and "frozen_state.get(\"tree_created\") or {}" not in src,
      "P2.1a: frozen_survivors passes a missing tree as None, not as an empty tree")

print(f"\n===== PROCESS TREE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
