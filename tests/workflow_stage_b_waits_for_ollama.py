#!/usr/bin/env python3
"""No supervisor stamp in Stage B while the soak's own probe is red.

A red soak probe is excused only until the last supervisor stamp (#2275, 8047517488), and
/healthz does not ask Ollama. These cases run the real trial_supervisor and the real soak
probe against a real HTTP server and a heartbeat file. Only Windows itself is replaced:
the process list and Stop-Process. On Windows the process list is also asked for real.

Run: python3 tests/workflow_stage_b_waits_for_ollama.py
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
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
        self.version, self.backend, self.worker = "2.0.23", "100|1", "100|1"
        self.stops = 0
        self.home = Path(tempfile.mkdtemp(prefix="Rig-øvelse-"))
        (self.home / "logs").mkdir()
        (self.home / "worker").mkdir()
        self.exe = self.home / "worker" / sb.WORKER_ASSET
        self.exe.write_bytes(b"the worker")
        (self.home / sb.SERVER_ASSET).write_bytes(b"the server")
        self.root = self.home
        self.backend_path, self.worker_path = str(self.home / sb.SERVER_ASSET), str(self.exe)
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

    def powershell(self, script: str, **_kw: Any) -> str:
        """The two questions a trial asks Windows, answered from this object."""
        if "$p.Kill()" in script:
            self.stops += 1
            setattr(self, self.trial, self.next)
            return ""
        name = "backend" if "-LocalPort 8080 " in script else "worker"
        process = getattr(self, name)
        if process.startswith("COUNT"):
            return process
        # Written in the console's code page, read in Python's: only ASCII survives that.
        path = base64.b64encode(getattr(self, name + "_path").encode()).decode()
        return f"{process}|{path}".encode("cp850").decode("cp1252")

    def close(self) -> None:
        self.stopped = True
        self.server.shutdown()
        self.server.server_close()


REAL_HASH, REAL_TAKE, REAL_POWERSHELL = sb.bound_exe_sha256, sb.take_soak_probe, sb.powershell
REAL_ROOT = sb.appliance_root


def always(value: Any, status: int = 200) -> Callable[[int], tuple[int, bytes]]:
    return lambda _n: (status, value if isinstance(value, bytes) else json.dumps(value).encode())


def trial(full: Callable[[int], tuple[int, bytes]], *, which: str = "worker", timeout: float = 20.0, beating: bool = True,
          comes_back: bool = True, state: dict[str, Any] | None = None, journal: bytes | None = None,
          comes_back_as: str = "200|2", before_hash: Callable[[Rig], None] = lambda _rig: None,
          hashed: Callable[[Rig], None] = lambda _rig: None, probed: Callable[[Rig], None] = lambda _rig: None,
          start: Callable[[Rig], None] = lambda _rig: None) -> dict[str, Any]:
    """The real trial_supervisor, live_versions, hash and probe.

    `before_hash` and `hashed` run right before and after the worker's exe is hashed, `probed` right after each green
    probe. Returns the error, what was recorded and what was saved.
    """
    rig, saved = Rig(full), {"observations": 0, "state": 0}
    rig.beating = beating
    if journal is not None:
        (rig.home / "validation").mkdir()
        (rig.home / "validation" / "recovery-soak-journal.jsonl").write_bytes(journal)
    if not beating:
        (rig.home / "logs" / "supervisor-heartbeat").write_text("1", encoding="ascii")
    rig.trial, rig.next = which, comes_back_as if comes_back else "COUNT|0"
    start(rig)

    def count(name: str) -> Callable[[Any], None]:
        return lambda _value: saved.__setitem__(name, saved[name] + 1)

    sb.BACKEND_HEALTH = sb.WORKER_HEALTH = rig.url + "/healthz"
    sb.ROOT, sb.EVIDENCE = rig.home, rig.home / "evidence"
    sb.appliance_root, sb.powershell = lambda: rig.root, rig.powershell
    sb.worker_fingerprint = lambda: before_hash(rig) or ""

    def hash_exe(identity: Any) -> str:
        digest = REAL_HASH(identity)
        hashed(rig)
        return digest

    def probe(root: Path) -> Any:
        answer = REAL_TAKE(root)
        if answer[0]:
            probed(rig)
        return answer

    sb.bound_exe_sha256, sb.take_soak_probe = hash_exe, probe
    sb.save_observations, sb.save_state = count("observations"), count("state")
    sb.GREEN_PROBE_TIMEOUT_S, sb.READY_TIMEOUT_S = timeout, 1.5
    key, state = f"supervisor_{which}", {} if state is None else state
    observations: dict[str, Any] = {"trials": {key: {"performed": False}}}
    said, error, began = io.StringIO(), None, datetime.now(timezone.utc)
    with contextlib.redirect_stdout(said):
        try:
            sb.trial_supervisor(observations, state, which, 8080 if which == "backend" else 8099)
        except sb.StageBError as exc:
            error = str(exc)
    sb.take_soak_probe = REAL_TAKE
    rig.close()
    return {"error": error, "trial": observations["trials"][key], "state": state, "saved": saved, "asked": rig.asked, "stops": rig.stops,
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
    # The time covers the whole check. On a slow runner five seconds can be used up before the
    # second probe has answered (#2275, 8250840169), and then the reason is another one.
    ollama = {"up": True}
    r = trial(lambda _n: (200, json.dumps(OK_FULL if ollama["up"] else NO_OLLAMA).encode()), which=which, timeout=15.0,
              hashed=lambda _rig: ollama.update(up=False))
    check(nothing_recorded(r) and "fejl i ollama" in r["error"],
          f"{which}: Ollama goes down while the versions are read: no stamp ({r['error']})")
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
        for name in {"version", "backend", "worker", "backend_path", "worker_path"} & changes.keys():
            setattr(rig, name, changes[name])
    return apply


OTHER = Rig(always(OK_FULL))
OTHER.close()
OTHER.exe.write_bytes(b"another build, same version")
ELSEWHERE = OTHER.worker_path

for which in ("backend", "worker"):
    r = trial(always(OK_FULL), which=which)
    check(r["trial"]["active_version"] == "2.0.23" and r["trial"]["active_exe_sha256"] == hashlib.sha256(b"the worker").hexdigest(),
          f"{which}: a stable rig is recorded with its version and hash")
    for label, change, reason in (
        ("replaced by another version (review 6513452951)", {"version": "2.0.20", "backend": "300|3", "worker": "300|3", "exe": "another"}, "skiftet"),
        ("restarted with the same version", {which: "300|3"}, "skiftet"),
        ("the pid is reused by a new process", {which: "200|3"}, "skiftet"),
        ("only the worker's exe is replaced", {"exe": "THE WORKER"}, "skiftet"),
        ("the version changes, the process does not", {"version": "2.0.20"}, "passer ikke"),
    ):
        r = trial(always(OK_FULL), which=which, hashed=swap(**change))
        check(nothing_recorded(r) and reason in r["error"], f"{which}: {label}")
    for label, process in (("another process", "300|3"), ("a new process with the same pid (review 6513945383)", "200|3")):
        first: list[int] = []
        r = trial(always(OK_FULL), which=which, probed=lambda rig: first.append(1) or (len(first) == 1 and swap(**{which: process})(rig)))
        check(nothing_recorded(r) and "genstartet igen" in r["error"], f"{which}: before the first look it is already {label}")
    r = trial(always(OK_FULL), which=which, comes_back_as="100|2")
    check(r["error"] is None, f"{which}: Windows gives the restarted process the old pid: still a restart")

    # Review 6513945383: a process from another installation, with the same version.
    r = trial(always(OK_FULL), which=which, start=swap(**{f"{which}_path": ELSEWHERE}))
    check(nothing_recorded(r) and r["stops"] == 0 and "ikke" in r["error"], f"{which}: it runs from another folder: refused, and not stopped")
    r = trial(always(OK_FULL), which=which, probed=swap(worker_path=ELSEWHERE))
    check(nothing_recorded(r) and ELSEWHERE in r["error"], f"{which}: the worker comes back from another folder")
    r = trial(always(OK_FULL), which=which, start=swap(**{which: "COUNT|2"}))
    check(nothing_recorded(r) and r["stops"] == 0 and "Flere processer" in r["error"], f"{which}: two processes on the port: refused, and nobody is stopped")
    r = trial(always(OK_FULL), which=which, comes_back_as="COUNT|2")
    check(nothing_recorded(r) and "Flere processer" in r["error"], f"{which}: two processes on the port after the restart")
other = trial(always(OK_FULL), which="backend", hashed=swap(worker="300|3"))
check(nothing_recorded(other), "backend: the worker, whose hash is recorded too, is restarted")
seen: list[Rig] = []
r = trial(always(OK_FULL), probed=lambda rig: seen.append(rig) or (len(seen) == 2 and swap(worker="300|3")(rig)))
check(nothing_recorded(r), "restarted between the green probe and the last look")
GOOD = hashlib.sha256(b"the worker").hexdigest()
r = trial(always(OK_FULL), before_hash=lambda rig: setattr(rig, "root", OTHER.home), hashed=lambda rig: setattr(rig, "root", rig.home))
check(r["error"] is None and r["trial"]["active_exe_sha256"] == GOOD, "another folder is found only during the hash: the hash is still the bound file's")
r = trial(always(OK_FULL), before_hash=lambda rig: setattr(rig, "root", OTHER.home))
check(nothing_recorded(r) and "ikke længere" in r["error"], "another folder is found from the hash on")


def lend(rig: Rig) -> None:
    rig.exe.rename(rig.exe.with_suffix(".mine"))
    rig.exe.write_bytes(b"NOT worker")


r = trial(always(OK_FULL), before_hash=lend, hashed=lambda rig: rig.exe.with_suffix(".mine").replace(rig.exe))
check(nothing_recorded(r) and "skiftet, mens den blev læst" in r["error"], "another file lies there only while it is hashed")
r = trial(always(OK_FULL), start=lambda rig: rig.exe.unlink())
check(nothing_recorded(r) and r["stops"] == 0 and "exe kan ikke læses" in r["error"], "no worker exe: refused, and nothing is stopped")
r = trial(always(OK_FULL), start=swap(version=""))
check(nothing_recorded(r) and "intet" in r["error"], "no version to bind: nothing is recorded")

def refuse_stop(rig: Rig) -> None:
    ask = rig.powershell

    def answer(script: str, **kw: Any) -> str:
        if "$p.Kill()" in script:
            raise sb.StageBError("processen er allerede ude")
        return ask(script, **kw)

    rig.powershell = answer  # type: ignore[method-assign]


r = trial(always(OK_FULL), start=refuse_stop)
check(nothing_recorded(r) and "Kunne ikke stoppe" in r["error"], "the stop fails: nothing is recorded")
for label, text in (("not base64", "C:\\x.exe"), ("not UTF-8", "/////w=="), ("empty", "")):
    sb.powershell = lambda _script, text=text, **_kw: f"1|2|{text}"
    try:
        sb.listener(8099)
        said = "nothing was raised"
    except sb.StageBError as exc:
        said = str(exc)
    check("sti" in said, f"the exe's path is {label}: refused")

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
green, why, _at = sb.take_soak_probe(rig.home)
check(not green and why == "supervisor_looping", f"a supervisor that does not beat ({why})")
rig.close()
collector.probe = real_probe

print("\n-- the deadline covers the probe itself")
real_take = sb.take_soak_probe
for label, slow, limit in (("green, but after the deadline", 1.0, 0.5), ("never answers", 30.0, 0.5)):
    sb.take_soak_probe = lambda _root, slow=slow: (time.sleep(slow), (True, "", {}))[1]
    began, stopped = time.monotonic(), False
    try:
        sb.wait_for_green_probe(time.monotonic() + limit, ROOT)
    except sb.StageBError:
        stopped = True
    check(stopped and time.monotonic() - began < limit + 0.4, f"{label}: a stop, on time ({time.monotonic() - began:.2f} s of {limit})")


def breaks(_root: Path) -> Any:
    raise sb.StageBError("appliancen blev ikke fundet")


sb.take_soak_probe = breaks
try:
    sb.wait_for_green_probe(time.monotonic() + 0.5, ROOT)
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
    sb.powershell = REAL_POWERSHELL
    DISK = Path(tempfile.mkdtemp())
    CHILD = "import socket,sys,time; s=socket.create_server((sys.argv[1],int(sys.argv[2]))); print('up',flush=True); time.sleep(120)"

    def child(address: str, port: int) -> subprocess.Popen[str]:
        process = subprocess.Popen([sys.executable, "-c", CHILD, address, str(port)], text=True, stdout=subprocess.PIPE)
        assert process.stdout is not None
        check(process.stdout.readline().strip() == "up", f"a child listens on {address}")
        return process

    for label, make in (
        ("127.0.0.1", lambda: socket.create_server(("127.0.0.1", 0))),
        ("0.0.0.0", lambda: socket.create_server(("0.0.0.0", 0))),
        (":: for both, as the backend", lambda: socket.create_server(("::", 0), family=socket.AF_INET6, dualstack_ipv6=True)),
    ):
        with make() as mine:
            port = mine.getsockname()[1]
            first, again = sb.listener(port), sb.listener(port)
        print(f"        {first}")
        check(first is not None and first.pid == os.getpid() and first == again, f"{label}: this process, the same both times")
        check(first is not None and os.path.samefile(first.exe, sys.executable), f"{label}: its exe")
    started = datetime(1, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=first.started // 10)
    check(timedelta(0) < datetime.now(timezone.utc) - started < timedelta(minutes=30), f"its start time ({started})")
    check(sb.listener(port) is None, "nobody listens: None")
    with socket.create_server(("::1", 0), family=socket.AF_INET6) as mine:
        check(sb.listener(mine.getsockname()[1]) is None, "only on ::1, which the health calls never reach: None")
    with socket.create_server(("127.0.0.1", 0)) as mine:
        port = mine.getsockname()[1]
        second = child("0.0.0.0", port)
        try:
            sb.listener(port)
            said = "nothing was raised"
        except sb.StageBError as exc:
            said = str(exc)
        check("Flere processer" in said, "two processes can answer: refused")
        second.kill()
        second.wait()
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    victim = child("127.0.0.1", port)
    target = sb.listener(port)
    try:
        sb.stop_process(target._replace(started=target.started - 1))
        said = "nothing was raised"
    except sb.StageBError as exc:
        said = str(exc)
    check("en anden proces" in said and victim.poll() is None, "the pid belongs to another process now: not stopped")
    sb.stop_process(target)
    check(victim.wait(30) != 0, "the right process is stopped")

    print("\n-- the stop holds one handle from the check to the kill")
    # The process ends right between the two. A grandchild, so that no handle of this test
    # keeps its pid taken; OpenProcess then tells whether the wizard's own handle does.
    SPAWN = "import subprocess,sys; print(subprocess.Popen([sys.executable,'-c',sys.argv[1],'127.0.0.1',sys.argv[2]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).pid,flush=True)"
    LOOK = DISK / "look.py"
    LOOK.write_text("import ctypes,sys; k=ctypes.windll.kernel32; k.OpenProcess.restype=ctypes.c_void_p; "
                    "h=k.OpenProcess(0x1000,False,int(sys.argv[1])); open(sys.argv[2],'w').write('taken' if h else 'free')", encoding="utf-8")

    def ends_in_between(edit: Callable[[str], str]) -> tuple[str, str]:
        subprocess.run([sys.executable, "-c", SPAWN, CHILD, str(port)], check=True, capture_output=True, timeout=30)
        found, until = None, time.monotonic() + 30
        while found is None and time.monotonic() < until:
            found = sb.listener(port)
        assert found is not None
        seen = DISK / "seen.txt"
        between = (f"taskkill /F /PID {found.pid} | Out-Null; Start-Sleep -Seconds 2; "
                   f"& '{sys.executable}' '{LOOK}' {found.pid} '{seen}'; $p.Kill()")
        sb.powershell = lambda script, **kw: REAL_POWERSHELL(edit(script).replace("$p.Kill()", between), **kw)
        try:
            sb.stop_process(found)
            told = "nothing was raised"
        except sb.StageBError as exc:
            told = str(exc)
        sb.powershell = REAL_POWERSHELL
        return seen.read_text(encoding="utf-8"), told

    pid_is, told = ends_in_between(lambda script: script)
    check(pid_is == "taken", "it ended after the check: its pid cannot be given to another process")
    check("fejlede" in told, "and the stop says that it failed")
    print(f"        for comparison, without the handle the pid is: {ends_in_between(lambda s: s.replace('$h=$p.Handle; if($null -eq $h){throw ' + chr(39) + 'intet handle' + chr(39) + '}; ', ''))[0]}")

    print("\n-- a whole installation in a folder that no code page can write")
    HOUSE = DISK / "Rig-øvelse ł"
    PYTHON = Path(sys.base_prefix)

    def install(folder: Path, name: str) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        for file in [*PYTHON.glob("python3*.dll"), *PYTHON.glob("vcruntime*.dll")]:
            if not (folder / file.name).exists():  # in use by a service that already runs
                shutil.copy2(file, folder)
        return str(shutil.copy2(PYTHON / "python.exe", folder / name))

    def run(exe: str, port: int) -> subprocess.Popen[str]:
        process = subprocess.Popen([exe, "-c", CHILD, "127.0.0.1", str(port)], text=True, stdout=subprocess.PIPE,
                                   env={**os.environ, "PYTHONHOME": str(PYTHON)})
        assert process.stdout is not None
        check(process.stdout.readline().strip() == "up", f"{Path(exe).name} runs")
        return process

    server = run(install(HOUSE, sb.SERVER_ASSET), 8080)
    worker = run(install(HOUSE / "worker", sb.WORKER_ASSET), 8099)
    supervisor = run(install(HOUSE, "modelrig-supervisor-windows-x64.exe"), 0)
    found_root = REAL_ROOT()
    check(os.path.samefile(found_root, HOUSE), f"the supervisor's folder is found ({found_root})")
    sb.appliance_root = REAL_ROOT
    identity = sb.rig_identity(found_root)
    check(identity.backend.pid == server.pid and identity.worker.pid == worker.pid, "both services are identified in it")
    check(REAL_HASH(identity) == hashlib.sha256((HOUSE / "worker" / sb.WORKER_ASSET).read_bytes()).hexdigest(), "the worker's hash")
    sb.stop_process(identity.worker)
    check(worker.wait(30) != 0 and server.poll() is None, "the worker is stopped, the backend is not")
    stranger = run(install(DISK / "En anden mappe æ", sb.WORKER_ASSET), 8099)
    try:
        sb.rig_identity(found_root)
        said = "nothing was raised"
    except sb.StageBError as exc:
        said = str(exc)
    check("En anden mappe æ" in said, "a worker from another folder is refused")
    for process in (server, supervisor, stranger):
        process.kill()
        process.wait()

print(f"\n===== STAGE B WAITS FOR OLLAMA: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
