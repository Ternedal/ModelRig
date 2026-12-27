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

import calendar
import json
import re
import time
from typing import Callable, TypeVar

T = TypeVar("T")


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


# Task Scheduler's LastTaskResult while a run has not ended: running, never run, queued.
NOT_ENDED = (0x41301, 0x41303, 0x41325)


def _exit_code(
    *, start: Callable[[], bool], status: Callable[[], tuple[str, int]], sleep: Callable[[float], object], attempts: int,
) -> int:
    """Start the one pass and wait until THAT run has ended. 0 or 1; anything else raises."""
    if not start():
        raise RuntimeError("the single pass could not be started")
    for _ in range(attempts):
        state, code = status()
        if state == "Ready" and code not in NOT_ENDED:
            break
        sleep(0.5)
    else:
        raise RuntimeError("the single pass did not end")
    if code not in (0, 1):
        raise RuntimeError(f"the single pass ended with {code}, not a verdict")
    return code


def refuse_one_pass(
    *,
    snapshot: Callable[[], object],
    start: Callable[[], bool],
    status: Callable[[], tuple[str, int]],
    sleep: Callable[[float], object],
    attempts: int = 300,
) -> tuple[bool, str]:
    """Start one pass and say whether it refused its own chain: exit 1, and the attestation
    neither renewed, changed nor removed. `snapshot` is the file's content and time, or None
    when it cannot be read; without one before the start nothing is started, because "untouched"
    could not be told. The caller guarantees that no other pass can run, as for run_one_pass."""
    before = snapshot()
    if before is None:
        raise RuntimeError("no attestation to compare with could be read; the single pass was not started")
    code = _exit_code(start=start, status=status, sleep=sleep, attempts=attempts)
    untouched = snapshot() == before
    return code == 1 and untouched, f"exit {code}, attestation untouched: {untouched}"


def run_one_pass(
    *,
    stamp: Callable[[], object],
    start: Callable[[], bool],
    status: Callable[[], tuple[str, int]],
    read: Callable[[], dict],
    sleep: Callable[[float], object],
    attempts: int = 300,
) -> dict:
    """Start one pass, wait until THAT run has ended, and return what it attested.

    The caller guarantees that no other pass can run meanwhile (the scheduled task is
    disabled, and the task behind `start` is new and has no trigger). `status` is that
    task's (State, LastTaskResult); `stamp` changes when the attestation is written.

    Raises RuntimeError when no stamp could be read before the start (nothing is started then:
    the old file would pass for a new one), the start failed, the run did not end or was killed, nothing was
    written, the result is unreadable, or it does not fit the exit code (0 only for 'locked').
    It never starts a second pass, and it does not judge the state: a wrong answer is returned
    as it is, for the caller's check to fail on."""
    def read_stamp() -> object:
        for _ in range(20):
            now = stamp()
            if now is not None:
                return now
            sleep(0.5)
        return None

    before = read_stamp()
    if before is None:
        raise RuntimeError("no attestation to compare with could be read; the single pass was not started")
    code = _exit_code(start=start, status=status, sleep=sleep, attempts=attempts)
    if read_stamp() in (None, before):
        raise RuntimeError("the single pass wrote no attestation")
    got = read()
    if not isinstance(got, dict) or not got.get("checked_at"):
        raise RuntimeError("the single pass's attestation could not be read")
    if (code == 0) != (got.get("state") == "locked"):
        raise RuntimeError(f"exit code {code} does not fit the attested state {got.get('state')!r}")
    return got


def logged_since(
    read: Callable[[], str],
    *words: str,
    since: float,
    sleep: Callable[[float], object],
    attempts: int = 60,
) -> list[dict]:
    """The log entries that hold all `words` and were checked at `since` or later; [] when none came.

    A pass moves its attestation into place first and adds its log line second. Whoever has
    just read the attestation must therefore wait for the line, and may see half of it."""
    for left in range(attempts - 1, -1, -1):
        found = []
        try:
            lines = read().splitlines()
        except OSError:
            lines = []
        for line in lines:
            if all(word in line for word in words):
                try:
                    entry = json.loads(line)
                    if utc(entry["checked_at"]) >= since:
                        found.append(entry)
                except (ValueError, KeyError, TypeError):
                    continue
        if found or not left:
            return found
        sleep(0.5)
    return []


def run_isolated_pass(
    *,
    register: Callable[[], bool],
    run: Callable[[], T],
    registered: Callable[[], bool],
    stop: Callable[[], object],
    ended: Callable[[], bool],
    remove: Callable[[], object],
    sleep: Callable[[float], object],
    attempts: int = 120,
) -> T:
    """Register a one-off task, `run` it, and return the result only when the task is known to
    have ended and to be gone. The caller enables the real task afterwards, so a copy that may
    still write would bring back the race.

    Whatever fails, also a registration that raised, the task is stopped, confirmed ended,
    removed and confirmed absent, in that order. What stop() and remove() answer proves
    nothing; ended() and registered() do, and one that raises is 'not known'. A task that is
    not known to have ended is left registered, so that the caller's cleanup can find it."""

    def retire() -> str | None:
        """None when the task is gone, otherwise what is not known."""
        try:
            if not registered():
                return None
        except Exception:  # noqa: BLE001 - unknown: treat it as there
            pass
        for _ in range(attempts):
            try:
                stop()
                if ended():
                    break
            except Exception:  # noqa: BLE001 - unknown is not 'ended'; ask again
                pass
            sleep(0.5)
        else:
            return "the one-off task is not known to have ended"
        try:
            remove()
        except Exception:  # noqa: BLE001 - registered() decides
            pass
        try:
            return "the one-off task is still registered" if registered() else None
        except Exception as exc:  # noqa: BLE001
            return f"the one-off task is not known to be removed ({exc!r})"

    try:
        if not register():
            raise RuntimeError("the one-off task could not be registered")
        got = run()
    except BaseException as exc:
        problem = retire()
        if problem:
            raise RuntimeError(f"{exc!r}; and {problem}") from exc
        raise
    problem = retire()
    if problem:
        raise RuntimeError(problem)
    return got


ADMINS = {"BA", "SY", "S-1-5-32-544", "S-1-5-18"}  # Administrators and SYSTEM
USERS = {"BU", "S-1-5-32-545"}
INVALID_OWNER = 0x8007051B  # HRESULT of ERROR_INVALID_OWNER: this SID may not be the owner of an object


def change_code(answer: tuple[bool, str]) -> int | None:
    """What the owner change ended with: None for success, otherwise the HRESULT of the exception
    itself. The command must have run and its WHOLE output be the one line it prints for this;
    numbers in an error text are never read as the code (#2717 review 6501770191)."""
    ok, text = answer
    found = re.fullmatch(r"owner-change=(ok|0x[0-9A-F]{8})", text.strip()) if ok else None
    if not found:
        raise RuntimeError(f"the owner change gave no result ({text.strip()[-200:]!r}, command ok: {ok})")
    return None if found.group(1) == "ok" else int(found.group(1), 16)


def read_sddl(answer: tuple[bool, str]) -> tuple[str, list[tuple[str, str]]]:
    """(owner, [(rights, trustee)]) from a task's owner and DACL. Raises when the command failed
    or the text is anything but an owner and a DACL of plain allow entries: an answer that
    cannot be read says nothing about the owner."""
    ok, text = answer
    found = re.fullmatch(r"O:([A-Z]{2}|S-1(?:-\d+)+)D:[A-Z]*((?:\(A;;\w+;;;[\w-]+\))+)", text.strip()) if ok else None
    if not found:
        raise RuntimeError(f"the task's owner and DACL could not be read ({text.strip()[-200:]!r}, command ok: {ok})")
    return found.group(1), re.findall(r"\(A;;(\w+);;;([\w-]+)\)", found.group(2))


def protected(answer: tuple[bool, str]) -> None:
    """Raises unless the task belongs to Administrators or SYSTEM, both have full access, and
    nobody else has any."""
    owner, entries = read_sddl(answer)
    full = {trustee for rights, trustee in entries if rights == "FA"}
    if owner not in ADMINS or {t for _, t in entries} - ADMINS or not (full & {"BA", "S-1-5-32-544"} and full & {"SY", "S-1-5-18"}):
        raise RuntimeError(f"the task is not protected as before ({answer[1].strip()[-200:]})")


def try_users_as_owner(
    *, change: Callable[[], tuple[bool, str]], read: Callable[[], tuple[bool, str]], restore: Callable[[], tuple[bool, str]],
) -> tuple[bool, str]:
    """Whether this Windows lets Users own the task, and what it answered. Always put back.

    False only when Windows is KNOWN to say no: it reported success and kept Administrators or
    SYSTEM, or it refused with exactly INVALID_OWNER and kept them. Everything else is a failure and
    raises, so that a broken attempt is never reported as "not supported" (#2717 review
    6501638297, P2.1b): another error, an owner that cannot be read, a third owner, or a task
    that is not seen protected again afterwards."""
    try:
        code = change_code(change())
        said = "reported success" if code is None else f"ended with 0x{code:08X}"
        owner, _ = read_sddl(read())
        if owner in USERS and code is None:
            answer = True, "Users own it"
        elif owner in ADMINS and code in (None, INVALID_OWNER):
            answer = False, f"the change {said}, and the owner is still {owner}"
        else:
            raise RuntimeError(f"the attempt failed: the change {said}, and the owner is {owner}")
    finally:
        back, why = restore()
        if not back:
            raise RuntimeError(f"the task's owner and DACL could not be put back: {why.strip()[-200:]}")
        protected(read())
    return answer


def utc(stamp: object) -> float:
    """Seconds since 1970 for a stamp like 2026-12-25T03:00:00Z. Raises on anything else."""
    return calendar.timegm(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ"))


def saw_the_live_lease(attested: dict, lease: dict, since: float) -> str | None:
    """None when a pass begun after `since` (seconds) saw exactly this lease while it was valid;
    otherwise what is wrong. 'maintenance' alone does not say which lease was seen, or that it
    had not run out (#2723 review 6503319057, P2.1)."""
    try:
        seen, expires = utc((attested.get("maintenance") or {}).get("expires_at")), utc(lease.get("expires_at"))
        checked = utc(attested.get("checked_at"))
    except ValueError as exc:
        return f"a time could not be read ({exc})"
    if attested.get("state") != "maintenance":
        return f"the pass attested {attested.get('state')!r}"
    if seen != expires:
        return f"the pass saw a lease until {attested['maintenance']['expires_at']}, not until {lease['expires_at']}"
    if checked < int(since):  # stamps have whole seconds
        return f"the attestation of {attested['checked_at']} is from before the crash"
    if checked >= expires:
        return f"the pass came too late: {attested['checked_at']}, and the lease ran out {lease['expires_at']}"
    return None
