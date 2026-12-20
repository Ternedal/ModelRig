"""Make a lease change with no watchdog pass in flight, and wait for a pass that saw it.

Pure logic, so it runs deterministically on any OS (tests/workflow_egress_lease_quiesce.py); the
Windows egress-lock contract supplies the real task and attestation operations.

The watchdog task also fires every minute (MultipleInstances IgnoreNew). A pass that
started before a change can attest after it, and scheduled passes attest between test
cases, so "the first attestation after the previous case" is not an answer (main
0f6b4f4c, 145/146). The rule here: no change without a confirmed pause and a readable
baseline, and the answer is the first attestation that differs from that baseline.
"""
from __future__ import annotations

from typing import Callable


class QuiesceError(RuntimeError):
    """A precondition did not hold. Says whether the change was made."""

    def __init__(self, message: str, *, changed: bool):
        super().__init__(message)
        self.changed = changed


def quiesce(
    *,
    disable: Callable[[], bool],
    state: Callable[[], str],
    read_checked_at: Callable[[], str | None],
    enable: Callable[[], bool],
    change: Callable[[], object],
    sleep: Callable[[float], object],
    pause_attempts: int = 300,
    read_attempts: int = 20,
) -> str:
    """Pause the task, read the baseline, change, resume. Returns the baseline checked_at.

    Raises QuiesceError, without calling `change`, if the task could not be disabled,
    a pass is still running at the deadline, or no checked_at could be read. Once paused,
    the task is enabled again on every exit; if that fails, QuiesceError is raised (or,
    when `change` itself raised, that exception propagates with the task re-enabled if
    possible)."""
    if not disable():
        raise QuiesceError("the watchdog task could not be disabled; nothing was changed", changed=False)

    def resume_or_raise(reason: str, *, changed: bool) -> None:
        if not enable():
            reason += "; enabling the task again also failed"
        raise QuiesceError(reason, changed=changed)

    for _ in range(pause_attempts):
        if state() == "Disabled":
            break
        sleep(0.5)
    else:
        resume_or_raise("a watchdog pass was still running at the deadline; nothing was changed", changed=False)

    baseline = None
    for _ in range(read_attempts):
        baseline = read_checked_at()
        if baseline:
            break
        sleep(0.5)
    if not baseline:
        resume_or_raise("the attestation's checked_at could not be read while paused; nothing was changed",
                        changed=False)

    try:
        change()
    except BaseException:
        enable()
        raise
    if not enable():
        raise QuiesceError("the change was made, but the watchdog task could not be enabled again", changed=True)
    return baseline


def wait_past(
    baseline: str,
    *,
    read_checked_at: Callable[[], str | None],
    sleep: Callable[[float], object],
    attempts: int = 120,
) -> bool:
    """True once an attestation newer than `baseline` exists. Refuses an empty baseline:
    with None, any existing attestation would count as new."""
    if not baseline:
        raise ValueError("wait_past needs a non-empty baseline")
    for _ in range(attempts):
        now = read_checked_at()
        if now and now != baseline:
            return True
        sleep(1)
    return False
