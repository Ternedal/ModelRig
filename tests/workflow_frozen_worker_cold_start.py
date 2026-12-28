#!/usr/bin/env python3
"""The packed worker's cold-start step cannot be green for a crash, or for nothing tried.

Review 6525105348 on #2749: a crash without a text passed, and so did three stops that all
came after the warm-up, or in a worker whose warm-up never began. The boots need Windows and
the packed exe; the functions that judge them run here.

Run: python3 tests/workflow_frozen_worker_cold_start.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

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


BEGAN, DONE, UNFINISHED = (f"2026-12-28 level=info {word}" for word in (cold.STARTED, cold.DONE + " identity_ms=1", cold.UNFINISHED))
INSIDE = cold.Stop(exit_code=3, forced=False, left=0, seen=2, said=log(BEGAN, UNFINISHED))
WARM = replace(INSIDE, said=log(BEGAN, DONE))

print("\n-- one stop")
check(cold.stop_problems(INSIDE) == [] and cold.stop_problems(WARM) == [], "ended by itself: good")
for label, stop, why in (
    ("a native crash that says nothing (0xC0000005)", replace(INSIDE, exit_code=0xC0000005), "exit code"),
    ("ended before uvicorn had the signal (0xC000013A)", replace(INSIDE, exit_code=0xC000013A), "exit code"),
    ("exit 0", replace(INSIDE, exit_code=0), "exit code"),
    ("no exit code", replace(INSIDE, exit_code=None), "exit code"),
    ("killed after the limit, though with the right code", replace(INSIDE, forced=True), "was killed"),
    ("a child is left", replace(INSIDE, left=1), "still ran"),
    ("the worker's own process was not watched", replace(INSIDE, seen=1), "was watched"),
    ("abort(): exit 3 without a shutdown", replace(INSIDE, said=log(BEGAN, UNFINISHED, end=None, shut=False)), "did not complete"),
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
    ("unfinished, but never began", [replace(INSIDE, said=log(UNFINISHED))], NOT_TRIED),
    ("never started, beside a hit", [replace(INSIDE, said=log("level=warn health_warmup=not_started")), INSIDE], "stop 1: health_warmup=not_started"),
    ("a crash beside a hit", [replace(WARM, exit_code=0xC0000005), INSIDE], "stop 1: exit code"),
    ("the hit itself crashed", [replace(INSIDE, exit_code=0xC0000005)], "stop 1: exit code"),
):
    found = cold.cold_stop_problems(stops)
    check(any(why in problem for problem in found), f"{label}: refused")

print("\n-- the words are the worker's own")
sys.path.insert(0, str(ROOT / "tests"))
from support.source_code import code_of  # noqa: E402

worker = code_of(ROOT / "worker" / "app" / "health_warmup.py")
check(all(word in worker for word in (cold.STARTED, cold.DONE, cold.UNFINISHED, *cold.NEVER_RAN)), "each is logged by app/health_warmup.py")

print(f"\n===== FROZEN WORKER COLD START, THE JUDGE: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
