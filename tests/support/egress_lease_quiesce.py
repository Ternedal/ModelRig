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
    """A precondition did not hold. `changed`: True made, False not made, None unknown
    (change() raised part-way)."""

    def __init__(self, message: str, *, changed: bool | None):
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

    No change without all three: Disable succeeded, the state reached Disabled, and a
    checked_at was read after that (retried while paused). Enable runs on every exit once
    Disable has been attempted, since a Disable that failed or raised may still have taken
    effect, and its result is always checked. Errors: QuiesceError (says whether the change
    was made); any other exception propagates as is, or as the cause of a QuiesceError if
    Enable also failed."""
    changed: bool | None = False
    try:
        if not disable():
            raise QuiesceError("Disable reported failure (it may still have taken effect); nothing was changed",
                               changed=False)
        for _ in range(pause_attempts):
            if state() == "Disabled":
                break
            sleep(0.5)
        else:
            raise QuiesceError("a watchdog pass was still running at the deadline; nothing was changed",
                               changed=False)

        # Only now, with no pass running: a pass that was in flight has attested by now,
        # and its checked_at must be the baseline, not an older one.
        baseline = None
        for _ in range(read_attempts):
            baseline = read_checked_at()
            if baseline:
                break
            sleep(0.5)
        if not baseline:
            raise QuiesceError("the attestation's checked_at could not be read while paused; nothing was changed",
                               changed=False)

        changed = None  # from here until change() returns, a partial change is possible
        change()
        changed = True
    except BaseException as exc:
        try:
            enabled = enable()
        except Exception as enable_exc:  # noqa: BLE001 - reported with the original
            enabled = False
            exc.add_note(f"enabling the watchdog task again raised: {enable_exc!r}")
        if not enabled:
            if isinstance(exc, QuiesceError):
                raise QuiesceError(f"{exc}; enabling the task again also failed", changed=exc.changed) from exc
            raise QuiesceError(f"{type(exc).__name__}: {exc}; enabling the task again also failed",
                               changed=changed) from exc
        raise
    if not enable():
        raise QuiesceError("the change was made, but the watchdog task could not be enabled again", changed=True)
    return baseline


def wait_past(
    baseline: str,
    *,
    read: Callable[[], dict],
    sleep: Callable[[float], object],
    attempts: int = 120,
) -> dict | None:
    """The first attestation whose checked_at differs from `baseline`, as it was read: the
    caller must use this dict, not read the file again (a second read can fail). None if
    none came. Refuses an empty baseline: with None, any existing attestation would count
    as new. A failed read ({} or no checked_at) never counts."""
    if not baseline:
        raise ValueError("wait_past needs a non-empty baseline")
    for _ in range(attempts):
        now = read()
        checked_at = now.get("checked_at") if isinstance(now, dict) else None
        if checked_at and checked_at != baseline:
            return now
        sleep(1)
    return None
