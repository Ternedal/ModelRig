#!/usr/bin/env python3
"""Deterministic contract for tests/support/egress_lease_quiesce.py.

The Windows egress-lock contract changes the maintenance lease with the watchdog task
paused and waits for a pass that saw the change. This runs that logic against a
simulated task and attestation on any OS: the A/B/C ordering that made main 0f6b4f4c
flake, a transient read failure, a pass that never ends, and failures while changing
or enabling again (ChatGPT review 6428977172, P2.1a/P2.1b).

Run: python3 tests/workflow_egress_lease_quiesce.py
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "egress_lease_quiesce", Path(__file__).resolve().parent / "support" / "egress_lease_quiesce.py")
q = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(q)

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


class Rig:
    """A simulated watchdog task. `script` is what happens on each sleep: lets a running
    pass finish, or a scheduled pass write a new attestation."""

    def __init__(self, *, checked_at="A", running_for=0, disable_ok=True, enable_ok=True, reads=None):
        self.checked_at = checked_at
        self.running_for = running_for
        self.disable_ok = disable_ok
        self.enable_ok = enable_ok
        self.enabled = True
        self.reads = list(reads or [])  # scripted read results; None = transient failure
        self.log: list[str] = []
        self.on_sleep = []  # callables run at each sleep, in order, then the last repeats

    def disable(self) -> bool:
        self.log.append("disable")
        if self.disable_ok:
            self.enabled = False
        return self.disable_ok

    def state(self) -> str:
        if self.running_for > 0:
            return "Running"
        return "Disabled" if not self.enabled else "Ready"

    def enable(self) -> bool:
        self.log.append("enable")
        if self.enable_ok:
            self.enabled = True
        return self.enable_ok

    def read(self):
        if self.reads:
            return self.reads.pop(0)
        return self.checked_at

    def sleep(self, _seconds) -> None:
        if self.running_for > 0:
            self.running_for -= 1
        if self.on_sleep:
            (self.on_sleep.pop(0) if len(self.on_sleep) > 1 else self.on_sleep[0])(self)


def run(rig: Rig, change=None, **kw):
    def default_change():
        rig.log.append("change")
    try:
        return q.quiesce(disable=rig.disable, state=rig.state, read_checked_at=rig.read, enable=rig.enable,
                         change=change or default_change, sleep=rig.sleep, **kw), None
    except Exception as exc:  # noqa: BLE001 - recorded for the assertions
        return None, exc


print("-- normal order")
rig = Rig(checked_at="B", running_for=3)
base, err = run(rig)
check(err is None and base == "B" and rig.log == ["disable", "change", "enable"] and rig.enabled,
      "a running pass is waited out; the baseline is read while paused, then change, then enable")

print("\n-- A/B/C: the answer is the pass after the change, never the scheduled one before it")
# A = previous case's pass; B = a scheduled pass that attested before the pause; C = ours.
rig = Rig(checked_at="B")
base, err = run(rig)
check(base == "B", "the baseline is B, not the previous case's A")
seen = []
rig.on_sleep = [lambda r: setattr(r, "checked_at", "C")]
check(q.wait_past(base, read_checked_at=lambda: (seen.append(rig.checked_at), rig.checked_at)[1], sleep=rig.sleep)
      and rig.checked_at == "C" and seen[0] == "B",
      "wait_past ignores B, which is already there, and returns on C")
check(q.wait_past("A", read_checked_at=lambda: "B", sleep=lambda _s: None),
      "with A as baseline (the old way) B is taken at once: the bug the baseline closes")

print("\n-- P2.1a: a transient read failure does not produce an empty baseline")
rig = Rig(checked_at="B", reads=[None, None, "B"])
base, err = run(rig)
check(err is None and base == "B" and rig.log == ["disable", "change", "enable"],
      "two failed reads are retried while paused; the baseline is B")
rig = Rig(checked_at="B", reads=[None] * 50)
base, err = run(rig, read_attempts=20)
check(isinstance(err, q.QuiesceError) and err.changed is False and "change" not in rig.log
      and rig.log[-1] == "enable" and rig.enabled,
      "reads that keep failing: no change, the task is enabled again, the error says nothing changed")
try:
    q.wait_past(None, read_checked_at=lambda: "B", sleep=lambda _s: None)
    check(False, "wait_past refuses an empty baseline")
except ValueError:
    check(True, "wait_past refuses an empty baseline (None would take any attestation as new)")
check(not q.wait_past("B", read_checked_at=lambda: None, sleep=lambda _s: None, attempts=5),
      "wait_past does not take a failed read as a new attestation")

print("\n-- P2.1b: no change without a confirmed pause")
rig = Rig(running_for=10_000)
base, err = run(rig, pause_attempts=300)
check(isinstance(err, q.QuiesceError) and err.changed is False and "change" not in rig.log
      and rig.log == ["disable", "enable"],
      "a pass still running at the deadline: no change, the task is enabled again")
rig = Rig(disable_ok=False)
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and err.changed is False and rig.log == ["disable"],
      "Disable fails: no change, nothing else touched")
rig = Rig(running_for=10_000, enable_ok=False)
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and "enabling the task again also failed" in str(err) and "change" not in rig.log,
      "timeout and a failed Enable: both are in the error")

print("\n-- failures while changing or enabling again")
rig = Rig(checked_at="B")


def boom():
    rig.log.append("change")
    raise OSError("icacls failed")


base, err = run(rig, change=boom)
check(isinstance(err, OSError) and rig.log == ["disable", "change", "enable"] and rig.enabled,
      "the change raises: the task is enabled again and the error propagates")
rig = Rig(checked_at="B", enable_ok=False)
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and err.changed is True and rig.log == ["disable", "change", "enable"],
      "Enable fails after the change: an error that says the change was made")

print(f"\n===== EGRESS LEASE QUIESCE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
