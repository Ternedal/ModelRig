#!/usr/bin/env python3
"""No supervisor stamp in Stage B while the soak's own probe is red.

A red soak probe is excused only until the last supervisor stamp (#2275, 8047517488), and
/healthz does not ask Ollama. These cases run the real trial_supervisor and the real soak
probe against a real HTTP server and a heartbeat file. Only Windows itself is replaced:
the process list and Stop-Process. On Windows the process list is also asked for real.

Run: python3 tests/workflow_stage_b_waits_for_ollama.py
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("stage_b_ollama_under_test", ROOT / "scripts" / "stage_b_one_click.py")
assert SPEC and SPEC.loader
sb = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sb
SPEC.loader.exec_module(sb)
collector = sb._soak_collector()

CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


OK_FULL = {"ok": True, "faults": [], "checks": {"tools": {"ok": True}}}
NO_OLLAMA = {"ok": False, "faults": ["ollama"], "checks": {"tools": {"ok": True}}}


class Rig:
    """Backend and worker on one port, and a supervisor that beats until told not to."""

    def __init__(self, full: Callable[[int], tuple[int, bytes]]) -> None:
        self.asked, self.beating, self.stopped, self.drip = 0, True, False, False
        self.version, self.backend, self.worker = "2.0.23", "100|1|b.exe", "100|1|w.exe"
        self.home = Path(tempfile.mkdtemp())
        (self.home / "logs").mkdir()
        (self.home / "worker").mkdir()
        self.exe = self.home / "worker" / sb.WORKER_ASSET
        self.exe.write_bytes(b"the worker")
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                status, body = 200, json.dumps({"status": "ok", "version": outer.version}).encode()
                if self.path == "/health/full":
                    outer.asked += 1
                    status, body = full(outer.asked)
                if outer.drip and self.path == "/healthz":
                    self.send_response(200)
                    self.end_headers()
                    with contextlib.suppress(OSError):
                        while outer.drip and not outer.stopped:
                            self.wfile.write(b" ")
                            time.sleep(0.05)
                        self.wfile.write(body)
                    return
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        threading.Thread(target=self._beat, daemon=True).start()

    def _beat(self) -> None:
        while not self.stopped:
            if self.beating:
                (self.home / "logs" / "supervisor-heartbeat").write_text(str(int(time.time() * 1000)), encoding="ascii")
            time.sleep(0.05)

    def close(self) -> None:
        self.stopped = True
        self.server.shutdown()
        self.server.server_close()


REAL_HASH, REAL_TAKE, REAL_IDENTITY, REAL_POWERSHELL = (
    sb.installed_worker_exe_sha256, sb.take_soak_probe, sb.process_identity, sb.powershell)


def always(value: Any, status: int = 200) -> Callable[[int], tuple[int, bytes]]:
    return lambda _n: (status, value if isinstance(value, bytes) else json.dumps(value).encode())


def trial(full: Callable[[int], tuple[int, bytes]], *, which: str = "worker", timeout: float = 20.0, beating: bool = True,
          comes_back: bool = True, state: dict[str, Any] | None = None, journal: bytes | None = None,
          hashed: Callable[[Rig], None] = lambda _rig: None, probed: Callable[[Rig], None] = lambda _rig: None,
          start: Callable[[Rig], None] = lambda _rig: None) -> dict[str, Any]:
    """The real trial_supervisor, live_versions, hash and probe.

    `hashed` runs right after the worker's exe was hashed, `probed` right after each green
    probe. Returns the error, what was recorded and what was saved.
    """
    rig, saved = Rig(full), {"observations": 0, "state": 0}
    rig.beating = beating
    if journal is not None:
        (rig.home / "validation").mkdir()
        (rig.home / "validation" / "recovery-soak-journal.jsonl").write_bytes(journal)
    if not beating:
        (rig.home / "logs" / "supervisor-heartbeat").write_text("1", encoding="ascii")
    pids = iter([100, 200 if comes_back else None])
    last = [None]
    setattr(rig, which, f"200|2|{which}.exe")
    start(rig)

    def listener(_port: int) -> int | None:
        last[0] = next(pids, last[0])
        return last[0]

    def count(name: str) -> Callable[[Any], None]:
        return lambda _value: saved.__setitem__(name, saved[name] + 1)

    sb.BACKEND_HEALTH = sb.WORKER_HEALTH = rig.url + "/healthz"
    sb.ROOT, sb.EVIDENCE = rig.home, rig.home / "evidence"
    sb.appliance_root = lambda: rig.home
    sb.listener_pid, sb.powershell = listener, lambda *_a, **_k: ""
    sb.process_identity = lambda port: rig.backend if port == 8080 else rig.worker

    def hash_exe() -> str:
        digest = REAL_HASH()
        hashed(rig)
        return digest

    def probe() -> Any:
        answer = REAL_TAKE()
        if answer[0]:
            probed(rig)
        return answer

    sb.installed_worker_exe_sha256, sb.take_soak_probe = hash_exe, probe
    sb.save_observations, sb.save_state = count("observations"), count("state")
    sb.GREEN_PROBE_TIMEOUT_S, sb.READY_TIMEOUT_S = timeout, 1.5
    key, state = f"supervisor_{which}", {} if state is None else state
    observations: dict[str, Any] = {"trials": {key: {"performed": False}}}
    said, error, began = io.StringIO(), None, datetime.now(timezone.utc)
    with contextlib.redirect_stdout(said):
        try:
            sb.trial_supervisor(observations, state, which, 1)
        except sb.StageBError as exc:
            error = str(exc)
    sb.take_soak_probe = REAL_TAKE
    rig.close()
    return {"error": error, "trial": observations["trials"][key], "state": state, "saved": saved, "asked": rig.asked,
            "said": said.getvalue(), "began": began, "log": (rig.home / "evidence" / f"{key}.log").exists()}


def nothing_recorded(result: dict[str, Any]) -> bool:
    return (result["error"] is not None and result["trial"] == {"performed": False} and result["state"] == {}
            and result["saved"] == {"observations": 0, "state": 0} and not result["log"])


print("\n-- the stamp waits for green, in both trials")
for which in ("backend", "worker"):
    r = trial(always(OK_FULL), which=which)
    check(r["error"] is None and r["state"] == {f"supervisor_{which}_done": True} and r["trial"]["ready"] is True, f"{which}: a green rig is recorded")
answers: list[datetime] = []


def late(n: int) -> tuple[int, bytes]:
    answers.append(datetime.now(timezone.utc))
    return 200, json.dumps(NO_OLLAMA if n < 3 else OK_FULL).encode()


r = trial(late)
check(r["error"] is None and r["asked"] == 4 and datetime.fromisoformat(r["trial"]["observed_at"]) > answers[-1],
      "Ollama is late: the stamp is set after the green answer, not after the new process number")
for which in ("backend", "worker"):
    # Review 6513227072: green when asked first, red while the 1 GiB exe is hashed.
    ollama = {"up": True}
    r = trial(lambda _n: (200, json.dumps(OK_FULL if ollama["up"] else NO_OLLAMA).encode()), which=which, timeout=5.0,
              hashed=lambda _rig: ollama.update(up=False))
    check(nothing_recorded(r) and "fejl i ollama" in r["error"], f"{which}: Ollama goes down while the versions are read: no stamp")
records: list[dict[str, Any]] = []
plain_probe = collector.probe
collector.probe = lambda **kw: records.append(plain_probe(**kw)) or records[-1]
r = trial(always(OK_FULL))
collector.probe = plain_probe
check(len(records) == 2 and r["trial"]["observed_at"] == records[1]["observed_at"], "the stamp is the last accepted probe's own observed_at")
r = trial(lambda _n: (time.sleep(2.0), (200, json.dumps(OK_FULL).encode()))[1], timeout=1.0)
time.sleep(2.0)
check(nothing_recorded(r), "a green answer that arrives after the stop leaves no stamp behind")
r = trial(always(NO_OLLAMA), timeout=4.0)
check(nothing_recorded(r) and "fejl i ollama" in r["error"], f"Ollama is down after the last restart: no stamp, no log, nothing done ({r['error']})")
again = trial(always(OK_FULL), state=r["state"])
check(again["error"] is None and again["state"] == {"supervisor_worker_done": True}, "a new run takes that trial again and records it")
r = trial(always(NO_OLLAMA), state={"supervisor_worker_done": True})
check(r["error"] is None and r["asked"] == 0, "a trial that is already recorded is not repeated")
r = trial(always(OK_FULL), comes_back=False)
check(nothing_recorded(r) and "bragte ikke worker tilbage" in r["error"], "the supervisor did not bring it back: nothing is recorded as done")

print("\n-- the versions, the hash and the green probe are about the same processes")


def swap(**changes: str) -> Callable[[Rig], None]:
    def apply(rig: Rig) -> None:
        if "exe" in changes:
            rig.exe.write_bytes(changes["exe"].encode())
        for name in {"version", "backend", "worker"} & changes.keys():
            setattr(rig, name, changes[name])
    return apply


for which in ("backend", "worker"):
    r = trial(always(OK_FULL), which=which)
    check(r["trial"]["active_version"] == "2.0.23" and r["trial"]["active_exe_sha256"] == hashlib.sha256(b"the worker").hexdigest(),
          f"{which}: a stable rig is recorded with its version and hash")
    for label, change, reason in (
        ("replaced by another version (review 6513452951)", {"version": "2.0.20", "backend": "300|3|b", "worker": "300|3|w", "exe": "another"}, "skiftet"),
        ("restarted with the same version", {which: "300|3|x"}, "skiftet"),
        ("the pid is reused by a new process", {which: f"200|3|{which}.exe"}, "skiftet"),
        ("only the worker's exe is replaced", {"exe": "THE WORKER"}, "skiftet"),
        ("the version changes, the process does not", {"version": "2.0.20"}, "passer ikke"),
    ):
        r = trial(always(OK_FULL), which=which, hashed=swap(**change))
        check(nothing_recorded(r) and reason in r["error"], f"{which}: {label}")
    r = trial(always(OK_FULL), which=which, start=swap(**{which: "250|2|x"}))
    check(nothing_recorded(r) and "genstartet igen" in r["error"], f"{which}: not the process that the trial brought back")
other = trial(always(OK_FULL), which="backend", hashed=swap(worker="300|3|w"))
check(nothing_recorded(other), "backend: the worker, whose hash is recorded too, is restarted")
seen: list[Rig] = []
r = trial(always(OK_FULL), probed=lambda rig: seen.append(rig) or (len(seen) == 2 and swap(worker="300|3|w")(rig)))
check(nothing_recorded(r), "restarted between the green probe and the last look")
r = trial(always(OK_FULL), start=lambda rig: rig.exe.unlink())
check(nothing_recorded(r) and "exe kan ikke læses" in r["error"], "no worker exe to hash: nothing is recorded")
r = trial(always(OK_FULL), start=swap(version=""))
check(nothing_recorded(r) and "intet" in r["error"], "no version to bind: nothing is recorded")

print("\n-- one deadline for everything after the restart")
for label, when in (("before the first probe", "start"), ("while the versions are read", "probed")):
    began, dripping = time.monotonic(), []
    r = trial(always(OK_FULL), timeout=3.0, **{when: lambda rig: dripping.append(rig) or setattr(rig, "drip", True)})
    took = time.monotonic() - began
    time.sleep(0.5)
    check(nothing_recorded(r) and took < 5.0, f"/healthz trickles without end, {label}: a stop after {took:.1f} s of 3")

print("\n-- a journal that cannot be read changes nothing")
for label, journal, says in (
    ("a number of 5000 digits", b'{"schema": ' + b"9" * 5000 + b"}\n", "kan ikke læses"),
    ("empty", b"", "kan ikke læses"),
    ("not text", b"\xff\xfe\n", "ingen grønne"),
):
    r = trial(always(OK_FULL), journal=journal)
    check(r["error"] is None and r["state"] == {"supervisor_worker_done": True} and says in r["said"], f"{label}: a green trial is recorded")
    r = trial(always(NO_OLLAMA), journal=journal, timeout=1.5)
    check(nothing_recorded(r) and "Riggen blev ikke grøn" in r["error"] and says in r["error"], f"{label}: a red one gives its own reason")

print("\n-- green means what it means in the soak")
for label, full, beating in (
    ("201 with ok true", always(OK_FULL, 201), True),
    ("a redirect", always(b"", 302), True),
    ("no JSON", always(b"<html>"), True),
    ("ok as text", always({**OK_FULL, "ok": "true"}), True),
    ("a body over 1 MiB", always(b" " * (1024 * 1024 + 1) + json.dumps(OK_FULL).encode()), True),
    ("the tool-gate check is red", always({**OK_FULL, "checks": {"tools": {"ok": False}}}), True),
):
    check(nothing_recorded(trial(full, timeout=3.0, beating=beating)), label)
rig = Rig(always(OK_FULL))
rig.beating = False
time.sleep(0.2)
sb.BACKEND_HEALTH = sb.WORKER_HEALTH = rig.url + "/healthz"
sb.appliance_root = lambda: rig.home
real_probe = collector.probe
sb._soak_collector = lambda: collector
collector.probe = lambda **kw: real_probe(**kw, heartbeat_settle_seconds=1.5)
green, why, _at = sb.take_soak_probe()
check(not green and why == "supervisor_looping", f"a supervisor that does not beat ({why})")
rig.close()
collector.probe = real_probe

print("\n-- the deadline covers the probe itself")
real_take = sb.take_soak_probe
for label, slow, limit in (("green, but after the deadline", 1.0, 0.5), ("never answers", 30.0, 0.5)):
    sb.take_soak_probe = lambda slow=slow: (time.sleep(slow), (True, "", {}))[1]
    began, stopped = time.monotonic(), False
    try:
        sb.wait_for_green_probe(time.monotonic() + limit)
    except sb.StageBError:
        stopped = True
    check(stopped and time.monotonic() - began < limit + 0.4, f"{label}: a stop, on time ({time.monotonic() - began:.2f} s of {limit})")


def breaks() -> Any:
    raise sb.StageBError("appliancen blev ikke fundet")


sb.take_soak_probe = breaks
try:
    sb.wait_for_green_probe(time.monotonic() + 0.5)
    why = "nothing was raised"
except sb.StageBError as exc:
    why = str(exc)
check("appliancen blev ikke fundet" in why, "a probe that breaks gives its own reason")
sb.take_soak_probe = real_take
real_gap = sb._soak_gap
sb._soak_gap = lambda _now: time.sleep(30)
began = time.monotonic()
check("i tide" in sb.soak_report(limit=0.3) and time.monotonic() - began < 1.0, "a journal that hangs does not hold the trial")
sb._soak_gap = real_gap

print("\n-- what it says about the soak itself")
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


def report(*minutes_ago: float, red: tuple[float, ...] = ()) -> str:
    root = Path(tempfile.mkdtemp())
    (root / "validation").mkdir()
    rows = []
    for ago in sorted([*minutes_ago, *red], reverse=True):
        at = NOW - timedelta(minutes=ago)
        fields = {name: ago not in red for name in collector.HEALTH_FIELDS}
        rows.append(json.dumps({"schema": collector.PROBE_SCHEMA, "probe_started_at": (at - timedelta(seconds=2)).isoformat(),
                                "observed_at": at.isoformat(), **fields, "detail": {}}))
    if rows:
        (root / "validation" / "recovery-soak-journal.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    sb.ROOT = root
    return sb.soak_report(NOW)


check("inden 11.0 min" in report(14, 9, 4), f"4 of 15 minutes are used ({report(14, 9, 4)})")
check("FOR LANGT: 15.5 min" in report(20.5, 15.5), "the review's case: over 15 minutes since the last green one")
check("inden" in report(20, 15) and "inden" in report(20, 900.5 / 60), "15 minutes and half a second is allowed, as the qualifier counts")
check("FOR LANGT" in report(20, 901 / 60), "15 minutes and one second is not")
check("FOR LANGT" in report(14, 9, 4, 40), "an old gap still counts on a resumed run, though the last sample is fresh")
check("FOR LANGT" in report(16, red=(11, 6, 1)), "red samples do not fill a gap")
check("fremtiden" in report(5, -5) and "fremtiden" in report(5, red=(-2,)), "a time in the future, green or red: no promise")
check("ingen journal" in report(), "no soak is running")
sb.ROOT = Path(tempfile.mkdtemp())
(sb.ROOT / "validation").mkdir()
(sb.ROOT / "validation" / "recovery-soak-journal.jsonl").write_text("x\n", encoding="utf-8")
check("ingen grønne" in sb.soak_report(NOW), "a journal that cannot be read as samples claims nothing")

if os.name == "nt":
    print("\n-- the real process list")
    sb.powershell, sb.process_identity = REAL_POWERSHELL, REAL_IDENTITY
    with socket.create_server(("127.0.0.1", 0)) as mine:
        port = mine.getsockname()[1]
        first, again = sb.process_identity(port), sb.process_identity(port)
    print(f"        {first}")
    pid, ticks, exe = first.split("|")
    check(pid == str(os.getpid()) and first == again, "this process's own pid, the same both times")
    started = datetime(1, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=int(ticks) // 10)
    check(timedelta(0) < datetime.now(timezone.utc) - started < timedelta(minutes=30), f"its start time ({started})")
    check(Path(exe).name.lower().startswith("python"), "its exe")
    try:
        sb.process_identity(port)
        gone = False
    except sb.StageBError:
        gone = True
    check(gone, "nobody listens: refused")

print(f"\n===== STAGE B WAITS FOR OLLAMA: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
