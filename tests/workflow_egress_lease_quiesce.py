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

    def __init__(self, *, checked_at="A", running_for=0, disable_ok=True, enable_ok=True, reads=None,
                 in_flight_writes=None, state_raises=None, enable_raises=None, disable_raises=None):
        self.disable_raises = disable_raises
        self.checked_at = checked_at
        self.running_for = running_for
        self.in_flight_writes = in_flight_writes  # what the running pass attests when it ends
        self.state_raises = state_raises
        self.enable_raises = enable_raises
        self.disable_ok = disable_ok
        self.enable_ok = enable_ok
        self.enabled = True
        self.reads = list(reads or [])  # scripted read results; None = transient failure
        self.log: list[str] = []
        self.on_sleep = []  # callables run at each sleep, in order, then the last repeats

    def disable(self) -> bool:
        self.log.append("disable")
        if self.disable_raises:  # the cmdlet ran (task disabled) but the call timed out
            self.enabled = False
            raise self.disable_raises
        if self.disable_ok:
            self.enabled = False
        return self.disable_ok

    def state(self) -> str:
        if self.state_raises:
            raise self.state_raises
        if self.running_for > 0:
            return "Running"
        return "Disabled" if not self.enabled else "Ready"

    def enable(self) -> bool:
        self.log.append("enable")
        if self.enable_raises:
            raise self.enable_raises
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
            if self.running_for == 0 and self.in_flight_writes:
                self.checked_at = self.in_flight_writes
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
got = q.wait_past(base, read=lambda: (seen.append(rig.checked_at), {"checked_at": rig.checked_at, "who": rig.checked_at})[1],
                  sleep=rig.sleep)
check(got == {"checked_at": "C", "who": "C"} and seen[0] == "B",
      "wait_past ignores B, which is already there, and returns C's attestation itself")
check(q.wait_past("A", read=lambda: {"checked_at": "B"}, sleep=lambda _s: None) == {"checked_at": "B"},
      "with A as baseline (the old way) B is taken at once: the bug the baseline closes")

print("\n-- the baseline is read only after the pass in flight has ended")
# A is on file; pass B is running when Disable lands and attests B only as it ends, before
# the change. A baseline read before the wait would be A, and B would then pass for C.
rig = Rig(checked_at="A", running_for=3, in_flight_writes="B")
base, err = run(rig)
check(err is None and base == "B",
      "a pass in flight at Disable attests B before the change; the baseline is B, not A")
check(q.wait_past(base, read=lambda: {"checked_at": rig.checked_at}, sleep=lambda _s: None, attempts=3) is None,
      "so B is not taken as the answer: wait_past still waits for a pass after the change")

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
    q.wait_past(None, read=lambda: {"checked_at": "B"}, sleep=lambda _s: None)
    check(False, "wait_past refuses an empty baseline")
except ValueError:
    check(True, "wait_past refuses an empty baseline (None would take any attestation as new)")
check(q.wait_past("B", read=lambda: {}, sleep=lambda _s: None, attempts=5) is None,
      "wait_past does not take a failed read ({}) as a new attestation")
reads = iter([{"checked_at": "B"}, {"checked_at": "C", "state": "locked"}])
got = q.wait_past("B", read=lambda: next(reads), sleep=lambda _s: None)
check(got == {"checked_at": "C", "state": "locked"},
      "the attestation returned is the one that passed the check: no second read that could fail")

print("\n-- P2.1b: no change without a confirmed pause")
rig = Rig(running_for=10_000)
base, err = run(rig, pause_attempts=300)
check(isinstance(err, q.QuiesceError) and err.changed is False and "change" not in rig.log
      and rig.log == ["disable", "enable"],
      "a pass still running at the deadline: no change, the task is enabled again")
rig = Rig(disable_ok=False)
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and err.changed is False and rig.log == ["disable", "enable"],
      "Disable reports failure: no change, and Enable is still run (it may have taken effect)")
rig = Rig(disable_raises=TimeoutError("Disable-ScheduledTask timed out"))
base, err = run(rig)
check(isinstance(err, TimeoutError) and rig.log == ["disable", "enable"] and rig.enabled and "change" not in rig.log,
      "Disable raises after disabling the task: Enable restores it, the original error propagates")
rig = Rig(disable_raises=TimeoutError("Disable timed out"), enable_ok=False)
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and "also failed" in str(err) and isinstance(err.__cause__, TimeoutError)
      and err.changed is False,
      "Disable raises and Enable fails: a QuiesceError with the original as cause, nothing changed")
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

print("\n-- P2.1b: Enable on every exit once Disable was attempted")
rig = Rig(state_raises=TimeoutError("Get-ScheduledTask timed out"))
base, err = run(rig)
check(isinstance(err, TimeoutError) and rig.log == ["disable", "enable"] and rig.enabled and "change" not in rig.log,
      "state() raises after Disable: no change, the task is enabled again, the error propagates")
rig = Rig(checked_at="B")
rig.read = lambda: (_ for _ in ()).throw(PermissionError("attestation locked"))
base, err = run(rig)
check(isinstance(err, PermissionError) and rig.log == ["disable", "enable"] and "change" not in rig.log,
      "the baseline read raises: no change, the task is enabled again")
rig = Rig(checked_at="B", enable_ok=False)


def boom2():
    rig.log.append("change")
    raise OSError("icacls failed")


base, err = run(rig, change=boom2)
check(isinstance(err, q.QuiesceError) and err.changed is None and "enabling the task again also failed" in str(err)
      and isinstance(err.__cause__, OSError),
      "the change raises and Enable fails too: both reported, the original as cause, changed unknown (None)")
rig = Rig(state_raises=TimeoutError("timed out"), enable_raises=TimeoutError("Enable timed out"))
base, err = run(rig)
check(isinstance(err, q.QuiesceError) and "also failed" in str(err) and isinstance(err.__cause__, TimeoutError)
      and any("Enable timed out" in n for n in getattr(err.__cause__, "__notes__", [])),
      "state() raises and Enable raises too: a QuiesceError naming both")

print("\n-- the Windows contract's adapter uses wait_past's attestation, never a second read")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from support.source_code import code_of  # noqa: E402

contract = code_of(Path(__file__).resolve().parent / "support" / "windows_ollama_egress_lock_contract.py")
start = contract.find("def run_task_past(")
end = contract.find("\n    def ", start + 1)
body = contract[start:end] if start >= 0 else ""
check(bool(body) and "wait_past(seen, read=last_run" in body and "last_run()" not in body
      and "return lease_quiesce.wait_past(" in body,
      "run_task_past returns wait_past's own attestation: no last_run() call that could fail after the check")
check(contract.count("run_task_past(seen)") == 6 and "run_task(seen)" not in contract,
      "the five lease cases and until_state_after go through run_task_past with the baseline from quiesced")
ua = contract.find("def until_state_after(")
ua_body = contract[ua:contract.find("\n    def ", ua + 1)] if ua >= 0 else ""
check(bool(ua_body) and "seen = quiesced(change)" in ua_body and "if seen is None" in ua_body
      and "seen = got.get(\"checked_at\")" in ua_body and "last_run()" not in ua_body,
      "until_state_after: baseline from quiesced, each further pass must be newer than the last one seen")
for label in ("back on loopback -> locked and admitted", "\"restored\")", "parent protected again -> locked and admitted",
              "foreign content gone -> locked and admitted", "task DACL restored -> locked and admitted"):
    at = contract.find(label)
    window = contract[max(0, at - 700):at]
    check(at >= 0 and "until_state_after(" in window and "until_state(\"locked\")" not in window.split("until_state_after(")[-1]
          and "run_task(r.get(" not in window.split("until_state_after(")[-1],
          f"main 6e4eaa7c 141/5: {label.strip(chr(34)+')')} waits for a pass after the restoring change")


print("\n-- one identified pass (#2703 review 6496111454, P2.2)")
RUNNING, NEVER = ("Running", 0x41301), ("Ready", 0x41303)


def one(statuses, *, start_ok=True, writes=True, result=None, attempts=20):
    """One simulated run. `statuses` are what the scheduler says, in order; the last repeats."""
    seq, starts, stamps = list(statuses), [], [1]

    def start():
        starts.append(1)
        return start_ok

    def status():
        now = seq.pop(0) if len(seq) > 1 else seq[0]
        if writes and now not in (RUNNING, NEVER):
            stamps[0] = 2
        return now

    try:
        got = q.run_one_pass(stamp=lambda: stamps[0], start=start, status=status, read=lambda: result,
                             sleep=lambda _s: None, attempts=attempts)
        return got, None, len(starts)
    except RuntimeError as exc:
        return None, str(exc), len(starts)


good = {"checked_at": "T", "state": "locked"}
bad = {"checked_at": "T", "state": "not-locked"}
got, err, starts = one([NEVER, RUNNING, RUNNING, ("Ready", 0)], result=good)
check(got == good and starts == 1, "not seen as ended before it has run; its attestation is returned")
got, err, starts = one([RUNNING, ("Ready", 1)], result=bad)
check(got == bad and starts == 1, "a wrong first answer is returned as it is, and no second pass is started")
for label, kwargs, want in [
    ("the start fails", dict(statuses=[("Ready", 0)], start_ok=False, result=good), "could not be started"),
    ("the run never ends", dict(statuses=[RUNNING], result=good), "did not end"),
    ("it never begins", dict(statuses=[NEVER], result=good), "did not end"),
    ("the run is killed", dict(statuses=[("Ready", 0x41306)], result=good), "not a verdict"),
    ("nothing is written", dict(statuses=[("Ready", 1)], writes=False, result=good), "wrote no attestation"),
    ("the result is unreadable", dict(statuses=[("Ready", 1)], result={}), "could not be read"),
    ("the exit code says refused, the file says locked", dict(statuses=[("Ready", 1)], result=good), "does not fit"),
    ("the exit code says locked, the file does not", dict(statuses=[("Ready", 0)], result=bad), "does not fit"),
]:
    got, err, starts = one(**kwargs)
    check(got is None and want in (err or "") and starts == 1, f"{label}: fails, not replaced by another pass ({err})")
op = contract.find("def one_pass_after(")
op_body = contract[op:contract.find("\n    def ", contract.find("return got if", op))] if op >= 0 else ""
check("return got if quiesced(change_and_run) is not None else {}" in op_body and "run_task" not in op_body
      and op_body.find("change()") < op_body.find("Register-ScheduledTask") < op_body.find("run_one_pass("),
      "one_pass_after: the change and the single pass both happen while the scheduled task is paused")
check("Trigger" not in op_body and contract.count("= one_pass_after(") == 5,
      "the single pass has no trigger, and the five changed cases use it")

for name in ("task_state", "quiesced", "run_task_past", "until_state_after", "one_pass_after"):
    defined = contract.find(f"def {name}(")
    uses = [i for i in range(len(contract)) if contract.startswith(f"{name}(", i) and not contract.startswith("def ", i - 4)]
    check(defined >= 0 and uses and min(uses) > defined,
          f"{name} is defined before its first use (the contract runs top to bottom; a49315a8 hit NameError)")

print(f"\n===== EGRESS LEASE QUIESCE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
