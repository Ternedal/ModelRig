"""The packed worker, cold: what startup asks of others, the first health calls, and a stop.

Windows only, on the exe that the package job built (#2749). A VoiceRig stand-in counts what
it is asked. The speech libraries are the real ones, so their first import in the packed
worker happens beside four health calls in the first boot, and beside a stop in the last.

What counts as a good stop is decided by stop_problems() and cold_stop_problems(). They are
plain functions, and tests/workflow_frozen_worker_cold_start.py gives them the bad ones.

Run: python tests/support/frozen_worker_cold_start.py <worker exe>
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

STOP_LIMIT_S = 30.0
COLD_STOP_TRIES = 5
# uvicorn shuts the application down, and then raises the same signal again with its default
# action. The C runtime ends the process with 3 for that. abort() gives 3 as well, so the
# number only counts together with uvicorn's own last lines.
STOPPED_BY_SIGNAL = 3
STARTED = "health_warmup=started"
DONE = "health_warmup=done"
UNFINISHED = "health_warmup=unfinished_at_stop"
NEVER_RAN = ("health_warmup=not_started", "health_warmup=not_loaded")


@dataclass(frozen=True)
class Stop:
    """How one boot ended, and everything it wrote."""

    exit_code: int | None
    forced: bool  # it did not end in time and was killed
    left: int  # processes of this boot that still ran afterwards
    seen: int  # processes this boot had in all: the unpacker and the worker itself
    said: str


def stop_problems(stop: Stop) -> list[str]:
    """Why this was not a stop that the worker carried out itself; empty when it was."""
    found = []
    if stop.forced:
        found.append(f"it did not end within {STOP_LIMIT_S:.0f} s and was killed")
    if stop.exit_code != STOPPED_BY_SIGNAL:
        found.append(f"exit code {stop.exit_code}, not {STOPPED_BY_SIGNAL}")
    if stop.left:
        found.append(f"{stop.left} of its processes still ran")
    if stop.seen < 2:
        found.append(f"only {stop.seen} process was watched, not both the unpacker and the worker")
    started = re.findall(r"Started server process \[(\d+)\]", stop.said)
    finished = re.findall(r"Finished server process \[(\d+)\]", stop.said)
    if len(started) != 1 or finished != started:
        found.append(f"server process started {started}, finished {finished}")
    if "Application shutdown complete." not in stop.said:
        found.append("the application's own shutdown did not complete")
    if "Fatal Python error" in stop.said or "Traceback (most recent call last)" in stop.said:
        found.append("an error in its log")
    return found


def stopped_inside_the_warmup(said: str) -> bool:
    """The worker itself said that the warm-up began, and that it still ran at the stop."""
    return said.count(STARTED) == 1 and said.count(UNFINISHED) == 1 and said.index(STARTED) < said.index(UNFINISHED)


def warmup_problems(said: str) -> list[str]:
    """Why the warm-up of this boot does not count at all."""
    found = [word for word in NEVER_RAN if word in said]
    if said.count(STARTED) != 1:
        found.append(f"the warm-up began {said.count(STARTED)} times")
    if DONE not in said and UNFINISHED not in said:
        found.append("the warm-up was neither done nor unfinished at the stop")
    return found


def cold_stop_problems(stops: list[Stop]) -> list[str]:
    """All stops must be good, and at least one must have hit the warm-up while it ran."""
    found = []
    for number, stop in enumerate(stops, 1):
        found += [f"stop {number}: {why}" for why in [*stop_problems(stop), *warmup_problems(stop.said)]]
    if not any(stopped_inside_the_warmup(stop.said) for stop in stops):
        found.append(f"none of {len(stops)} stops came while the warm-up ran, so that was not tried")
    return found


class Job:
    """A Windows job object: holds every process a boot starts, however it was started."""

    class _Accounting(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 4), ("faults", ctypes.c_uint32), ("total", ctypes.c_uint32),
                    ("active", ctypes.c_uint32), ("terminated", ctypes.c_uint32)]

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self.kernel.CreateJobObjectW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(self.kernel.CreateJobObjectW(None, None))
        owned = ctypes.c_void_p(int(process._handle))  # type: ignore[attr-defined]
        if not self.handle or not self.kernel.AssignProcessToJobObject(self.handle, owned):
            raise SystemExit(f"job object: error {ctypes.get_last_error()}")  # type: ignore[attr-defined]

    def count(self) -> tuple[int, int]:
        """(processes that run now, processes there have been)"""
        info = self._Accounting()
        if not self.kernel.QueryInformationJobObject(self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
            raise SystemExit(f"job object: error {ctypes.get_last_error()}")  # type: ignore[attr-defined]
        return info.active, info.total

    def end(self) -> None:
        self.kernel.TerminateJobObject(self.handle, 1)


class Boot:
    """One start of the exe on a port and a log file that no other start uses."""

    def __init__(self, exe: Path, stand_in: str) -> None:
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        folder = Path(tempfile.mkdtemp())
        self.log = folder / "worker.log"
        env = {**os.environ, "PYTHONPATH": "", "MODELRIG_WORKER_HOST": "127.0.0.1", "MODELRIG_WORKER_PORT": str(port),
               "MODELRIG_OLLAMA_URL": stand_in, "TTS_PROVIDER": "voicerig", "VOICERIG_TTS_URL": stand_in}
        with self.log.open("wb") as out:
            self.process = subprocess.Popen([str(exe)], cwd=folder, env=env, stdout=out, stderr=subprocess.STDOUT,
                                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)  # type: ignore[attr-defined]
        self.job = Job(self.process)
        until = time.monotonic() + 120
        while time.monotonic() < until and self.process.poll() is None:
            try:
                self.get("/healthz", 1.0)
            except OSError:
                time.sleep(0.02)
                continue
            if f"Uvicorn running on {self.base}" in self.said():
                return
        self.job.end()
        raise SystemExit(f"the packed worker did not answer (exit {self.process.poll()})\n{self.said()[-3000:]}")

    def said(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def get(self, path: str, timeout: float) -> dict[str, Any]:
        with urllib.request.urlopen(self.base + path, timeout=timeout) as answer:
            return json.loads(answer.read())

    def stop(self) -> tuple[Stop, float]:
        """Ctrl+Break, as from a window, and how long it took until nothing of it was left."""
        began = time.monotonic()
        self.process.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        while self.job.count()[0] and time.monotonic() - began < STOP_LIMIT_S:
            time.sleep(0.05)
        took = time.monotonic() - began
        left, seen = self.job.count()
        if left:
            self.job.end()
        code = self.process.wait(30)
        return Stop(code, bool(left), left, seen, self.said()), took


def main(exe: Path) -> int:
    failed: list[str] = []
    asked: list[str] = []

    def check(problems: list[str], label: str) -> None:
        print(f"  {'FAIL' if problems else 'PASS'}: {label}{' -- ' + '; '.join(problems) if problems else ''}", flush=True)
        failed.extend(problems)

    def unless(good: object, label: str) -> None:
        check([] if good else ["no"], label)

    class StandIn(BaseHTTPRequestHandler):
        """VoiceRig (/api/tts/status) and Ollama (/api/tags): both answer, and are counted."""

        def do_GET(self) -> None:  # noqa: N802
            asked.append(self.path)
            body = b'{"ok": true, "voice": "stand-in", "models": []}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stand_in = f"http://127.0.0.1:{server.server_port}"

    print("\n-- four health calls beside the warm-up")
    boot = Boot(exe, stand_in)
    at_start = list(asked)
    answers: list[dict[str, Any]] = []
    callers = [threading.Thread(target=lambda: answers.append(boot.get("/health/full", 60))) for _ in range(4)]
    began = time.monotonic()
    for caller in callers:
        caller.start()
    slowest = 0.0
    while any(caller.is_alive() for caller in callers):
        one = time.monotonic()
        boot.get("/healthz", 30)
        slowest = max(slowest, time.monotonic() - one)
        time.sleep(0.02)
    took = time.monotonic() - began
    expected = hashlib.sha256(exe.read_bytes()).hexdigest()
    unless(len(answers) == 4 and all(body["ok"] and body["build"]["artifact_sha256"] == expected and body["capabilities"]["asr"]
                                     and body["checks"]["tts"]["provider"] == "voicerig" for body in answers),
           f"all four are whole and name the exe's own hash ({took:.2f} s; slowest /healthz meanwhile {slowest:.2f} s)")
    until = time.monotonic() + 60
    while time.monotonic() < until and DONE not in boot.said():
        time.sleep(0.1)
    ended, took = boot.stop()
    check([*stop_problems(ended), *warmup_problems(ended.said)], f"a stop when warm ({took:.1f} s, exit {ended.exit_code}, {ended.seen} processes)")
    print("        " + next((line.strip() for line in ended.said.splitlines() if DONE in line), "no line about the warm-up"))

    print("\n-- startup alone asks nobody")
    unless(at_start == [], f"before the first health call ({at_start})")
    asked.clear()
    boot = Boot(exe, stand_in)
    until = time.monotonic() + 60
    while time.monotonic() < until and DONE not in boot.said():
        time.sleep(0.1)
    unless(DONE in boot.said() and asked == [], f"the whole warm-up ({asked})")
    began = time.monotonic()
    body = boot.get("/health/full", 30)
    took = time.monotonic() - began
    unless(body["ok"] and "/api/tts/status" in asked and "/api/tags" in asked, f"the health call does ask ({took:.2f} s after the warm-up)")
    ended, took = boot.stop()
    check([*stop_problems(ended), *warmup_problems(ended.said)], f"and it stops ({took:.1f} s, exit {ended.exit_code})")

    print("\n-- a stop in the middle of the warm-up")
    stops: list[Stop] = []
    while len(stops) < COLD_STOP_TRIES and not any(stopped_inside_the_warmup(stop.said) for stop in stops):
        ended, took = Boot(exe, stand_in).stop()
        stops.append(ended)
        print(f"        at the first answer: {'during' if stopped_inside_the_warmup(ended.said) else 'not during'} the warm-up; "
              f"{took:.1f} s, exit {ended.exit_code}, {ended.seen} processes")
    check(cold_stop_problems(stops), f"{len(stops)} stopped by themselves, and the last while the warm-up ran")

    print(f"\n===== FROZEN WORKER COLD START: {'passed' if not failed else str(len(failed)) + ' failed'} =====")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
