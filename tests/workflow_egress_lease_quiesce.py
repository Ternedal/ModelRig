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

import ast
import importlib.util
import json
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

contract_path = Path(__file__).resolve().parent / "support" / "windows_ollama_egress_lock_contract.py"
contract = code_of(contract_path)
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


def one(statuses, *, start_ok=True, writes=True, result=None, attempts=20, stamp=None):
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
        got = q.run_one_pass(stamp=stamp or (lambda: stamps[0]), start=start, status=status, read=lambda: result,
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
# P2.2b (review 6496564930): the stat fails before the start, and the pass writes nothing.
reads = []


def blind_then_old():
    reads.append(1)
    return None if len(reads) <= 20 else 1


got, err, starts = one([("Ready", 1)], writes=False, result=bad, stamp=blind_then_old)
check(got is None and starts == 0 and "not started" in (err or ""), f"no stamp before: nothing is started ({err})")
reads.clear()
got, err, starts = one([("Ready", 1)], writes=False, result=bad, stamp=lambda: (reads.append(1), None if len(reads) == 1 else 1)[1])
check(got is None and starts == 1 and "wrote no attestation" in (err or ""),
      f"a stat that fails once is read again, and the old file is not a new one ({err})")

print("\n-- a refusal is read from that one pass (jobs 159577966780 and 159602448009)")
OLD, RENEWED = (b"locked", 1), (b"locked", 2)


def refusal(statuses, *, after=OLD, before=OLD, start_ok=True):
    """`after` is what the attestation is once the run has ended."""
    seq, starts, now = list(statuses), [], [before]

    def start():
        starts.append(1)
        return start_ok

    def status():
        got = seq.pop(0) if len(seq) > 1 else seq[0]
        if got not in (RUNNING, NEVER):
            now[0] = after
        return got

    try:
        return *q.refuse_one_pass(snapshot=lambda: now[0], start=start, status=status, sleep=lambda _s: None, attempts=20), len(starts)
    except RuntimeError as exc:
        return None, str(exc), len(starts)


check(refusal([NEVER, RUNNING, ("Ready", 1)])[0] is True, "exit 1 and nothing touched: refused")
for label, kwargs, want in [
    ("it attested and ended with 0 (what the two jobs showed)", dict(statuses=[("Ready", 0)], after=RENEWED), "exit 0, attestation untouched: False"),
    ("exit 0, though nothing was written", dict(statuses=[("Ready", 0)]), "exit 0"),
    ("exit 1, but the attestation was renewed with the same words", dict(statuses=[("Ready", 1)], after=RENEWED), "untouched: False"),
    ("exit 1, but the attestation was removed", dict(statuses=[("Ready", 1)], after=None), "untouched: False"),
]:
    gone, how, starts = refusal(**kwargs)
    check(gone is False and want in how and starts == 1, f"{label}: not a refusal, and no second pass is started ({how})")
for label, kwargs, want, begun in [
    ("no attestation to compare with", dict(statuses=[("Ready", 1)], before=None), "not started", 0),
    ("the start fails", dict(statuses=[("Ready", 1)], start_ok=False), "could not be started", 1),
    ("the run never ends", dict(statuses=[RUNNING]), "did not end", 1),
    ("the run is killed", dict(statuses=[("Ready", 0x41306)]), "not a verdict", 1),
]:
    gone, how, starts = refusal(**kwargs)
    check(gone is None and want in how and starts == begun, f"{label}: no result, not a refusal ({how})")

print("\n-- the one-off task is known to be gone before the real one is enabled (P2.2a)")


class OneOff:
    """The one-off task. `fail` names the calls that raise; `ignore` those that do nothing."""

    def __init__(self, *, fail=(), ignore=(), run_raises=None, register_leaves=True, ends_after=0):
        self.fail, self.ignore, self.run_raises = set(fail), set(ignore), run_raises
        self.register_leaves, self.ends_after = register_leaves, ends_after
        self.there = self.alive = False
        self.log: list[str] = []

    def _do(self, name) -> bool:
        if not self.log or self.log[-1] != name:
            self.log.append(name)
        if name in self.fail:
            raise TimeoutError(f"{name} timed out")
        return name not in self.ignore

    def register(self) -> bool:
        self.there = self.register_leaves
        return self._do("register")

    def run(self) -> dict:
        self.alive = True
        self._do("run")
        if self.run_raises:
            raise self.run_raises
        self.alive = False
        return dict(good)

    def stop(self) -> bool:
        if self._do("stop"):
            self.ends_after -= 1
            self.alive = self.alive and self.ends_after >= 0
        return False  # what the command answers is not evidence

    def ended(self) -> bool:
        self._do("ended")
        return not self.alive

    def remove(self) -> bool:
        if self._do("remove"):
            self.there = False
        return True  # says yes also when it did nothing

    def registered(self) -> bool:
        if "registered" in self.fail and "remove" in self.log:
            raise TimeoutError("Get-ScheduledTask timed out")
        return self.there

    def isolated(self):
        """Through quiesce, as the contract does it: what is known when the real task is enabled?"""
        got: dict = {}
        rig = Rig(checked_at="B")
        rig_enable = rig.enable

        def enable():
            self.log.append("enable original")
            return rig_enable()

        def change():
            got.update(q.run_isolated_pass(register=self.register, run=self.run, registered=self.registered, stop=self.stop,
                                           ended=self.ended, remove=self.remove, sleep=lambda _s: None, attempts=5))
        try:
            q.quiesce(disable=rig.disable, state=rig.state, read_checked_at=rig.read, enable=enable, change=change,
                      sleep=lambda _s: None)
        except Exception as exc:  # noqa: BLE001 - the contract counts it as a failed check
            return None, str(exc), rig
        return got, None, rig


GONE = ["register", "run", "stop", "ended", "remove", "enable original"]
task = OneOff()
got, err, rig = task.isolated()
check(got == good and task.log == GONE and not task.there and rig.enabled,
      f"ended, removed and confirmed absent, and only then the original is enabled ({task.log})")
task = OneOff(run_raises=RuntimeError("the single pass did not end"), ends_after=2)
got, err, rig = task.isolated()
check(got is None and "did not end" in err and not task.alive and not task.there and task.log[-2:] == ["remove", "enable original"],
      f"a run that did not end is stopped, confirmed ended and removed before the original is enabled ({err})")
task = OneOff(ignore=["remove"])
got, err, rig = task.isolated()
check(got is None and "still registered" in err and rig.enabled, f"the removal did nothing: no result, though the pass was good ({err})")
task = OneOff(fail=["registered"])
got, err, rig = task.isolated()
check(got is None and "not known to be removed" in err and rig.enabled, f"whether it is gone cannot be read: no result ({err})")
task = OneOff(run_raises=TimeoutError("status timed out"), ignore=["stop"])
got, err, rig = task.isolated()
check(got is None and "status timed out" in err and "not known to have ended" in err and task.there and rig.enabled,
      f"it cannot be stopped: both errors are told, and it stays registered for the cleanup to find ({err})")
task = OneOff(fail=["ended"])
got, err, rig = task.isolated()
check(got is None and "not known to have ended" in err, f"whether it has ended cannot be read: no result ({err})")
task = OneOff(fail=["register"])
got, err, rig = task.isolated()
check(got is None and "register timed out" in err and not task.there and "remove" in task.log and "run" not in task.log,
      f"the registration timed out but took effect: it is removed, and never run ({err})")
task = OneOff(fail=["register"], register_leaves=False)
got, err, rig = task.isolated()
check(got is None and task.log == ["register", "enable original"], f"the registration left nothing: nothing to remove ({err})")

def defined_as(name: str, last: str = "") -> str:
    """The source of one helper, from its def to the next one after `last`."""
    at = contract.find(f"    def {name}(")
    return contract[at:contract.find("\n    def ", contract.find(last, at) + 1)] if at >= 0 else ""


op_body = defined_as("isolated_pass", "return got[0] if")
check("return got[0] if quiesced(change_and_run) is not None and got else None" in op_body and "run_task" not in op_body
      and 0 < op_body.find("            change()") < op_body.find("lease_quiesce.run_isolated_pass("),
      "isolated_pass: the change and the single pass both happen while the scheduled task is paused")
for name, reads in (("one_pass_after", "lease_quiesce.run_one_pass("), ("one_pass_refused", "lease_quiesce.refuse_one_pass(")):
    helper = defined_as(name)
    check(f"return isolated_pass(change, lambda: {reads}" in helper and "start=start_once" in helper and "run_task" not in helper,
          f"{name} reads its answer from the isolated pass")
check(all(part in op_body for part in ("registered=lambda: task_registered(once)", "ended=lambda: once_status()[0] == ",
                                       "Stop-ScheduledTask", "Disable-ScheduledTask", "Unregister-ScheduledTask")),
      "the contract hands over the real stop, end, removal and absence checks")
check('task_state() in ("Ready", "Running", "Queued")' in Path(contract_path).read_text(encoding="utf-8"),
      "an unknown state after Enable is not an enabled task")
check("Trigger" not in op_body and contract.count("= one_pass_after(") == 9,
      "the single pass has no trigger, and the nine changed cases use it")
# The five that are left: two only want a fresh attestation, two compare with one read while no
# older pass could finish (paused, or already inside the window), and one result is not judged.
check(contract.count(" r = run_task(") == 5 and "run_task(first." not in contract and "run_task(last_run()" not in contract,
      "no pass that follows a change is read as 'the next attestation' of the scheduled task")
tray_case = contract[contract.find("def tray_child("):contract.find("-- a stale attestation and removal")]
check("child.append(one)" in tray_case and "tray_child() == child[0]" in tray_case,
      "the same child is seen before the pass and after Check, so 'locked' is said with it there")
check("stop_the_child(*child[0])" in tray_case and "-like" not in tray_case and "Stop-Process" not in tray_case
      and ".Ticks -ne {ticks}" in tray_case and tray_case.count(".Kill()") == 1,
      "cleanup stops the process with that number AND start time, never one that only has a similar path (P2.2)")
crash_case = contract[contract.find("-- #2555: a Pull killed inside"):contract.find("-- #2562 P1.3")]
check("lease_quiesce.saw_the_live_lease(r, left_behind, crashed_at)" in crash_case and "runs_out + 5 - time.time()" in crash_case,
      "the crash case judges the pass, and waits, by the expiry in the lease itself (P2.1)")

print("\n-- the pass saw THAT lease while it was valid (review 6503319057, P2.1)")
LEASE = {"expires_at": "2026-12-25T03:06:00Z"}
CRASH = q.utc("2026-12-25T03:00:10Z") + 0.7
PASS = {"state": "maintenance", "checked_at": "2026-12-25T03:01:00Z", "maintenance": {"model": "m", "expires_at": "2026-12-25T03:06:00Z"}}
check(q.saw_the_live_lease(PASS, LEASE, CRASH) is None, "the same lease, after the crash, before the expiry")
check(q.saw_the_live_lease({**PASS, "checked_at": "2026-12-25T03:00:10Z"}, LEASE, CRASH) is None, "in the same second as the crash (whole seconds)")
for label, attested, want in [
    ("the pass came at the expiry", {**PASS, "checked_at": "2026-12-25T03:06:00Z"}, "too late"),
    ("the attestation is from before the crash", {**PASS, "checked_at": "2026-12-25T03:00:09Z"}, "before the crash"),
    ("it saw another lease", {**PASS, "maintenance": {"expires_at": "2026-12-25T03:05:59Z"}}, "not until"),
    ("it names no lease", {**PASS, "maintenance": None}, "could not be read"),
    ("it locked", {**PASS, "state": "locked"}, "attested 'locked'"),
    ("there is no attestation", {}, "could not be read"),
    ("an unreadable time", {**PASS, "checked_at": "soon"}, "could not be read"),
]:
    wrong = q.saw_the_live_lease(attested, LEASE, CRASH)
    check(want in (wrong or ""), f"{label}: not accepted ({wrong})")
check("return attestation.read_bytes(), attestation.stat().st_mtime_ns" in defined_as("attestation_snapshot"),
      "untouched means the same bytes AND the same write time: a renewal can write the same words")


def changes_outside_a_pause(source: str) -> list[str]:
    """The task's owner, DACL and arguments may be changed only by a function that is handed to
    a helper which pauses the scheduled task first, and that is called nowhere else (review
    6501464523, P2.1: the owner was changed before the pause).

    A targeted regression rule, not a proof: it reads the syntax, so a change made through an
    alias, or a function handed over in another argument than the change, is not seen."""
    tree = ast.parse(source)
    pausing = {"quiesced", "until_state_after", "one_pass_after", "one_pass_refused"}
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    handed_over = {id(arg) for c in calls if c.func.id in pausing for arg in c.args}
    names = {arg.id for c in calls if c.func.id in pausing for arg in c.args if isinstance(arg, ast.Name)}
    called = {c.func.id for c in calls}
    found = []
    for call in calls:
        by_argument = call.func.id == "ps" and any(isinstance(a, ast.Name) and a.id == "change_group" for a in call.args)
        if call.func.id != "set_task_sddl" and not by_argument:
            continue
        node, paused = call, False
        while node in parent and not paused:  # any enclosing function that runs in the pause will do
            node = parent[node]
            paused = (isinstance(node, ast.Lambda) and id(node) in handed_over) or (
                isinstance(node, ast.FunctionDef) and node.name in names and node.name not in called)
        if not paused:
            found.append(f"line {call.lineno}: {ast.unparse(call)[:80]}")
    return found


print("\n-- only a known 'no' from Windows skips the owner case (review 6501638297, P2.1b)")
GOOD = "O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)"
SEEN = "O:BAD:(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;SY)"  # what the runner answers
OWNED = "O:BUD:(A;;FA;;;SY)(A;;FA;;;BA)(A;;FR;;;SY)"
YES, NO = "owner-change=ok", "owner-change=0x8007051B"


def owner_attempt(*, change=(True, YES), during=(True, SEEN), restore=(True, ""), after=(True, SEEN)):
    """(answer, error, what was done). `during` and `after` are the reads before and after restore."""
    done = []

    def step(name, result):
        done.append(name)
        if isinstance(result, Exception):
            raise result
        return result

    try:
        got = q.try_users_as_owner(change=lambda: step("change", change), restore=lambda: step("restore", restore),
                                   read=lambda: step("read", after if "restore" in done else during))
        return got, None, done
    except Exception as exc:  # noqa: BLE001 - the contract counts any of them as a failed check
        return None, str(exc), done


ORDER = ["change", "read", "restore", "read"]
got, err, done = owner_attempt(during=(True, OWNED))
check(got is not None and got[0] is True and done == ORDER, "Windows lets Users own it: supported, put back and read again")
got, err, done = owner_attempt()
check(got is not None and got[0] is False and "still BA" in got[1] and done == ORDER, "success reported, Administrators kept: a known no")
got, err, done = owner_attempt(change=(True, NO + "\r\n"))
check(got is not None and got[0] is False and "0x8007051B" in got[1], "refused as an invalid owner, Administrators kept: a known no")
for label, kwargs, want in [
    ("the change fails with another code", dict(change=(True, "owner-change=0x80070005")), "the attempt failed"),
    ("the change fails with the Win32 number alone", dict(change=(True, "owner-change=0x0000051B")), "the attempt failed"),
    ("the command fails without a word", dict(change=(False, "")), "gave no result"),
    ("the command succeeds without a word", dict(change=(True, "")), "gave no result"),
    ("the command fails, but printed the code", dict(change=(False, NO)), "gave no result"),
    ("the error text happens to hold 1307", dict(change=(False, "The RPC server is unavailable (PID 1307)")), "gave no result"),
    ("the error text quotes the right code", dict(change=(False, "log: 0x8007051B may not be assigned as the owner; Access is denied")), "gave no result"),
    ("the code stands in other output", dict(change=(True, "warning 1307\n" + NO)), "gave no result"),
    ("another code, with the right one in the text", dict(change=(True, "owner-change=0x80070005 (0x8007051B)")), "gave no result"),
    ("the change hangs", dict(change=TimeoutError("pwsh timed out")), "pwsh timed out"),
    ("the change fails, yet Users own it", dict(change=(True, NO), during=(True, OWNED)), "the attempt failed"),
    ("the owner cannot be read", dict(during=(False, "Access is denied.")), "could not be read"),
    ("the read fails but prints a good owner", dict(during=(False, SEEN)), "could not be read"),
    ("the read is empty", dict(during=(True, "")), "could not be read"),
    ("the read is something else", dict(during=(True, "O:BAsomething")), "could not be read"),
    ("a third owner", dict(during=(True, SEEN.replace("O:BA", "O:S-1-5-21-1-2-3-500"))), "the attempt failed"),
    ("the restore fails", dict(restore=(False, "denied")), "could not be put back"),
    ("the read after the restore fails", dict(after=(False, "denied")), "could not be read"),
    ("the read after the restore is empty", dict(after=(True, "")), "could not be read"),
    ("Users still own it after the restore", dict(during=(True, OWNED), after=(True, OWNED)), "not protected as before"),
    ("the DACL lets Users in after the restore", dict(after=(True, GOOD + "(A;;FA;;;BU)")), "not protected as before"),
    ("SYSTEM has lost its access after the restore", dict(after=(True, "O:BAD:P(A;;FA;;;BA)")), "not protected as before"),
]:
    got, err, done = owner_attempt(**kwargs)
    check(got is None and want in (err or "") and "restore" in done, f"{label}: a failure, not 'unsupported', and the restore is tried ({err})")

# The attestation is in place before the log line is (#2747, job 161249331465: "logged 0").
EXPIRED = 1_767_225_600.0  # 2026-01-01T00:00:00Z


def log_line(second: int, action: str = "reapplied", why: str = "lease expired") -> str:
    return json.dumps({"action": action, "reason": why, "checked_at": f"2026-01-01T00:00:{second:02d}Z"}, separators=(",", ":"))


def read_log(*versions: object) -> tuple[list[dict], int]:
    """What logged_since returns when the log reads as `versions`, one after the other."""
    slept: list[float] = []

    def read() -> str:
        now = versions[min(len(slept), len(versions) - 1)]
        if isinstance(now, Exception):
            raise now
        return str(now)

    return q.logged_since(read, '"reapplied"', "lease expired", since=EXPIRED, sleep=slept.append, attempts=5), len(slept)


OLD = json.dumps({"action": "reapplied", "reason": "lease expired", "checked_at": "2025-12-31T23:59:00Z"}, separators=(",", ":"))
for label, versions, want, waits in [
    ("the line is there", (log_line(7),), 1, 0),
    ("checked in the very second it ran out", (log_line(0),), 1, 0),
    ("the line comes after the attestation", ("", "", log_line(7)), 1, 2),
    ("half a line first", (log_line(7)[:-3], log_line(7)), 1, 1),
    ("the log is busy or not there yet", (PermissionError("busy"), FileNotFoundError("no log"), log_line(7)), 1, 2),
    ("only an earlier expiry", (OLD,), 0, 4),
    ("another action", (log_line(7, action="none"),), 0, 4),
    ("another reason", (log_line(7, why="rules missing"),), 0, 4),
    ("a line without a time", ('{"action":"reapplied","reason":"lease expired"}',), 0, 4),
]:
    entries, slept = read_log(*versions)
    check(len(entries) == want and slept == waits, f"log: {label} ({len(entries)} found, {slept} waits)")

source_text = contract_path.read_text(encoding="utf-8")
outside = changes_outside_a_pause(source_text)
check(outside == [], f"the task's owner, DACL and arguments are changed only while it is paused ({outside})")
for label, old, new in (
    ("the owner is changed before the pause", "            gone, how = one_pass_refused(users_own_the_task)\n",
     "            set_task_sddl(users_own_it)\n            gone, how = one_pass_refused(lambda: None)\n"),
    ("the change is made by a direct call", "            gone, how = one_pass_refused(users_own_the_task)\n",
     "            users_own_the_task()\n            gone, how = one_pass_refused(users_own_the_task)\n"),
    ("the owner is tried outside a pause", "    if quiesced(try_the_owner) is not None:", "    try_the_owner()\n    if True:"),
    ("the arguments are changed outside a pause", "    gone, how = one_pass_refused(other_arguments)\n",
     "    ps(change_group)\n    gone, how = one_pass_refused(lambda: None)\n"),
):
    check(source_text.count(old) == 1 and changes_outside_a_pause(source_text.replace(old, new)) != [], f"caught: {label}")
check("quiesced(try_the_owner) is not None" in contract and "lease_quiesce.try_users_as_owner(" in contract
      and "change=change_the_owner" in contract and "$e.HResult" in contract and "\'owner-change=0x{0:X8}\' -f" in contract
      and contract.count("until_state_after(protect_the_task, ") == 2 and "lease_quiesce.protected(read_task_sddl())" in contract,
      "the contract decides on that answer, and reads the task as protected after both restores")
chain_cases = contract[contract.find('print("\\n-- #2584'):contract.find('print("\\n-- #2555')]
check(contract.count("gone, how = one_pass_refused(") == 5 == chain_cases.count("gone, how = ")
      and "refused()" not in contract and "Start-ScheduledTask" not in chain_cases,
      "all five failed chains are read from one identified pass, and none from the scheduled task")

for name in ("task_state", "quiesced", "run_task_past", "until_state_after", "isolated_pass", "one_pass_after", "one_pass_refused"):
    defined = contract.find(f"def {name}(")
    uses = [i for i in range(len(contract)) if contract.startswith(f"{name}(", i) and not contract.startswith("def ", i - 4)]
    check(defined >= 0 and uses and min(uses) > defined,
          f"{name} is defined before its first use (the contract runs top to bottom; a49315a8 hit NameError)")

print(f"\n===== EGRESS LEASE QUIESCE: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
