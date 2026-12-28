#!/usr/bin/env python3
"""The packed worker's cold-start step cannot be green for a crash, or for nothing tried.

Review 6525105348 on #2749: a crash without a text passed, and so did three stops that all
came after the warm-up, or in a worker whose warm-up never began. The boots need Windows and
the packed exe; the functions that judge them run here.

Run: python3 tests/workflow_frozen_worker_cold_start.py
"""
from __future__ import annotations

import ast
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
import frozen_worker_cold_start as cold  # noqa: E402

CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


def log(*middle: str, pid: int = 41, end: int | None = 41, shut: bool = True) -> str:
    """The lines of one boot, as uvicorn and the worker write them."""
    return "\n".join([
        f"INFO:     Started server process [{pid}]", "INFO:     Application startup complete.", *middle,
        *(["INFO:     Application shutdown complete."] if shut else []),
        *([f"INFO:     Finished server process [{end}]"] if end is not None else []),
    ])


BEGAN, DONE, UNFINISHED = (f"2026-12-28 level=info {word}" for word in (cold.STARTED, cold.DONE + " identity_ms=1", cold.UNFINISHED + " step=identity"))
OWN = cold.STOPPED_ON_REQUEST
INSIDE = cold.Stop(exit_code=OWN, worker_exit=OWN, took=1.0, forced=False, left=0, seen=2, said=log(BEGAN, UNFINISHED))
WARM = replace(INSIDE, said=log(BEGAN, DONE))

print("\n-- one stop")
check(cold.stop_problems(INSIDE) == [] and cold.stop_problems(WARM) == [], "ended by itself: good")
for label, stop, why in (
    ("a native crash that says nothing (0xC0000005)", replace(INSIDE, exit_code=0xC0000005, worker_exit=0xC0000005), "worker exit code"),
    ("a silent abort() after both of uvicorn's lines (review 6526985388)", replace(INSIDE, exit_code=3, worker_exit=3), "worker exit code 3"),
    ("the worker aborts, and its unpacker says all is well", replace(INSIDE, worker_exit=3), "worker exit code 3"),
    ("the worker ends well, and its unpacker does not", replace(INSIDE, exit_code=1), "exit code 1"),
    ("seen to be gone only after 31 s, though not killed (same review)", replace(INSIDE, took=31.0), "within 30 s"),
    ("a hair over the limit", replace(INSIDE, took=30.001), "within 30 s"),
    ("ended before uvicorn had the signal (0xC000013A)", replace(INSIDE, exit_code=0xC000013A), "exit code"),
    ("exit 0", replace(INSIDE, worker_exit=0), "exit code"),
    ("still running (259)", replace(INSIDE, worker_exit=259), "exit code"),
    ("killed, though with the right code", replace(INSIDE, forced=True), "was killed"),
    ("a child is left", replace(INSIDE, left=1), "still ran"),
    ("the worker's own process was not watched", replace(INSIDE, seen=1), "was watched"),
    ("ended without a shutdown", replace(INSIDE, said=log(BEGAN, UNFINISHED, end=None, shut=False)), "did not complete"),
    ("died after the shutdown, before the end", replace(INSIDE, said=log(BEGAN, UNFINISHED, end=None)), "finished []"),
    ("another process finished", replace(INSIDE, said=log(BEGAN, UNFINISHED, end=42)), "finished ['42']"),
    ("an empty log", replace(INSIDE, said=""), "started []"),
    ("a fatal error in the log", replace(INSIDE, said=log(BEGAN, UNFINISHED, "Fatal Python error: x")), "an error"),
    ("a traceback in the log", replace(INSIDE, said=log(BEGAN, "Traceback (most recent call last):", UNFINISHED)), "an error"),
):
    found = cold.stop_problems(stop)
    check(any(why in problem for problem in found), f"{label}: refused ({'; '.join(found)[:90]})")

print("\n-- was the warm-up hit at all")
check(cold.cold_stop_problems([INSIDE]) == [] and cold.cold_stop_problems([WARM, WARM, INSIDE]) == [], "one hit is enough, and the misses are fine")
NOT_TRIED = "was not tried"
for label, stops, why in (
    ("all of them warm", [WARM] * 3, NOT_TRIED),
    ("no stops", [], NOT_TRIED),
    ("the thread never started", [replace(INSIDE, said=log("level=warn health_warmup=not_started"))] * 3, NOT_TRIED),
    ("its modules did not load", [replace(INSIDE, said=log("level=warn health_warmup=not_loaded error=x"))] * 3, NOT_TRIED),
    ("nothing about a warm-up", [replace(INSIDE, said=log())] * 3, NOT_TRIED),
    ("began, and then silence", [replace(INSIDE, said=log(BEGAN))] * 3, NOT_TRIED),
    ("the work was over, only its thread was not (review 6526985388)", [replace(INSIDE, said=log(BEGAN, DONE, UNFINISHED))] * 3, NOT_TRIED),
    ("between two steps", [replace(INSIDE, said=log(BEGAN, UNFINISHED.replace("identity", "none")))] * 3, NOT_TRIED),
    ("a step that does not exist", [replace(INSIDE, said=log(BEGAN, UNFINISHED.replace("identity", "other")))] * 3, NOT_TRIED),
    ("said only after the shutdown", [replace(INSIDE, said=log(BEGAN) + "\n" + UNFINISHED)] * 3, NOT_TRIED),
    ("no step named", [replace(INSIDE, said=log(BEGAN, UNFINISHED.replace(" step=identity", "")))] * 3, NOT_TRIED),
    ("unfinished, but never began", [replace(INSIDE, said=log(UNFINISHED))], NOT_TRIED),
    ("never started, beside a hit", [replace(INSIDE, said=log("level=warn health_warmup=not_started")), INSIDE], "stop 1: health_warmup=not_started"),
    ("a crash beside a hit", [replace(WARM, exit_code=0xC0000005), INSIDE], "stop 1: exit code"),
    ("the hit itself crashed", [replace(INSIDE, exit_code=0xC0000005)], "stop 1: exit code"),
):
    found = cold.cold_stop_problems(stops)
    check(any(why in problem for problem in found), f"{label}: refused")

late = replace(INSIDE, said=log(BEGAN, UNFINISHED, DONE))
check(cold.cold_stop_problems([late]) == [], "the step ends during the rest of the shutdown: still a hit")

print("\n-- the last look is part of the time")


class FakeBoot(cold.Boot):
    """Boot.stop() itself, with a job that empties only after the limit, and a clock to match."""

    def __init__(self) -> None:
        self.counts = iter([(2, 2), (0, 2)])
        self.job = type("Job", (), {"count": lambda _self: next(self.counts)})()
        self.process = type("Process", (), {"send_signal": lambda _s, _n: None, "wait": lambda _s, _t: OWN})()

    def said(self) -> str:
        return INSIDE.said

    def worker_exit(self) -> int:
        return OWN


clock = iter([0.0, 31.0, 31.0])
with patch.object(cold.time, "monotonic", lambda: next(clock)), patch.object(cold.signal, "CTRL_BREAK_EVENT", 1, create=True):
    ended = FakeBoot().stop()
check(not ended.forced and ended.took == 31.0 and any("within 30 s" in x for x in cold.stop_problems(ended)), "gone between the last poll and the count, at 31 s: refused")

print("\n-- the worker's own exit code, in a real process")
sys.path.insert(0, str(ROOT / "worker"))
SERVE = """
import signal, sys, threading, time
sys.path.insert(0, {worker!r})
import run_worker, uvicorn
run_worker._end_with_own_code_on(signal.SIGTERM)
async def app(scope, receive, send):
    while scope["type"] == "lifespan":
        kind = (await receive())["type"]
        if kind == "lifespan.shutdown":
            at_shutdown()
        await send({{"type": kind + ".complete"}})
        if kind == "lifespan.shutdown":
            return
        threading.Timer(0.3, signal.raise_signal, [signal.SIGTERM]).start()
at_shutdown = lambda: None
{late}
uvicorn.run(app, host="127.0.0.1", port=0)
print("came back")
"""
# Another thread is stuck in a write that nobody reads, and holds stdout (review 6527387867).
STUCK = """
def fill():
    while True:
        sys.stdout.write("x" * 65536)
def at_shutdown():
    threading.Thread(target=fill, daemon=True).start()
    time.sleep(0.5)
"""
if os.name == "posix":
    # An unbuffered stdout has no lock to be held, and the case would prove nothing.
    BUFFERED = {name: value for name, value in os.environ.items() if name != "PYTHONUNBUFFERED"}
    with tempfile.TemporaryFile("w+") as said:
        blocked = subprocess.Popen([sys.executable, "-B", "-c", SERVE.format(worker=str(ROOT / "worker"), late=STUCK)],
                                   stdout=subprocess.PIPE, stderr=said, env=BUFFERED)
        try:
            code: int | None = blocked.wait(30)
        except subprocess.TimeoutExpired:
            code = None
            blocked.kill()
            blocked.wait()
        assert blocked.stdout is not None
        waiting = len(blocked.stdout.read())
        blocked.stdout.close()
        said.seek(0)
        text = said.read()
    check(code == OWN & 0xFF and "Finished server process" in text and waiting >= 4096,
          f"asked to stop while another thread is stuck in its output ({waiting} bytes unread): exit {code}")
    for label, late_code, want in (
        ("asked to stop", "", OWN & 0xFF),
        ("abort() after uvicorn is done", "run_worker.os._exit = lambda _code: run_worker.os.abort()", -signal.SIGABRT),
    ):
        done = subprocess.run([sys.executable, "-B", "-c", SERVE.format(worker=str(ROOT / "worker"), late=late_code)],
                              capture_output=True, text=True, timeout=120, check=False)
        lines_there = "Application shutdown complete." in done.stderr and "Finished server process" in done.stderr
        check(done.returncode == want and lines_there and "came back" not in done.stdout, f"{label}: exit {done.returncode}, with both of uvicorn's lines")

print("\n-- the words are the worker's own")
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402

worker = code_of(ROOT / "worker" / "app" / "health_warmup.py")
check(all(word in worker for word in (cold.STARTED, cold.DONE, cold.UNFINISHED, *cold.NEVER_RAN)), "each is logged by app/health_warmup.py")
sys.path.insert(0, str(ROOT / "worker"))
from app import health_warmup  # noqa: E402

check(tuple(name for name, _step in health_warmup._steps()) == cold.STEPS, "the steps are the warm-up's own")
handler = next(node for node in ast.walk(ast.parse((ROOT / "worker" / "run_worker.py").read_text(encoding="utf-8")))
               if isinstance(node, ast.FunctionDef) and node.name == "end")
check([ast.unparse(line) for line in handler.body] == ["os._exit(STOPPED_ON_REQUEST)"], "the handler only ends the process: nothing in it can wait")
launcher = code_of(ROOT / "worker" / "run_worker.py")
check(f"STOPPED_ON_REQUEST = {OWN}" in launcher and "_end_with_own_code_on(signal.SIGBREAK)" in launcher, "and the exit code is run_worker.py's")

print(f"\n===== FROZEN WORKER COLD START, THE JUDGE: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
