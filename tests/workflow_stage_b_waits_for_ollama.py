#!/usr/bin/env python3
"""Stage B holds its supervisor trials until the soak's probe would be green.

After the reboot Stage B called the rig ready from /healthz, which does not ask Ollama. The
soak probe asks /health/full, which does, and a red probe is excused only until the last
supervisor stamp (#2275, 8047517488). These cases run the real functions against a real
HTTP server; only the clock and the other trials are replaced.

Run: python3 tests/workflow_stage_b_waits_for_ollama.py
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("stage_b_ollama_under_test", ROOT / "scripts" / "stage_b_one_click.py")
assert SPEC and SPEC.loader
sb = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = sb
SPEC.loader.exec_module(sb)

CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


class Worker:
    """Answers /health/full with each given body in turn, and the last one from then on."""

    def __init__(self, *bodies: bytes) -> None:
        self.asked: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = bodies[min(len(outer.asked), len(bodies) - 1)]
                outer.asked.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/health/full"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Clock:
    """time.sleep moves it; nothing waits."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def answer(ok: bool, *faults: str) -> bytes:
    return json.dumps({"ok": ok, "faults": list(faults), "checks": {}}).encode()


def wait(*bodies: bytes, state: dict[str, Any] | None = None, down: bool = False) -> tuple[str | None, int, float]:
    worker, clock = Worker(*bodies), Clock()
    sb.RIG_HEALTH, sb.time = worker.url, clock
    sb.note = sb.ok = sb.heading = lambda *_a, **_k: None
    if down:
        worker.close()
    try:
        sb.wait_for_whole_rig({} if state is None else state)
        error = None
    except sb.StageBError as exc:
        error = str(exc)
    finally:
        if not down:
            worker.close()
    return error, len(worker.asked), clock.now - 1000.0


print("\n-- the wait")
check(sb.RIG_HEALTH == "http://127.0.0.1:8099/health/full", "the question goes to the worker, on loopback")
error, asked, _ = wait(answer(True))
check(error is None and asked == 1, "a healthy rig is asked once and goes on")
error, asked, waited = wait(answer(False, "ollama"), answer(False, "ollama"), answer(True))
check(error is None and asked == 3 and waited > 0, "Ollama comes up late: it waits, and goes on when all is ok")
error, asked, waited = wait(answer(False, "ollama"))
check(error is not None and "ollama" in error and "Reboot-beviset er gemt" in error,
      f"Ollama never comes: a safe stop that names it ({error})")
check(600 <= waited < 900, f"it stops after ten minutes, inside the soak's 15-minute gap ({waited:.0f} s)")
error, _, _ = wait(answer(False, "disk", "tools"))
check(error is not None and "disk, tools" in error, "other faults are named too")

print("\n-- an answer that is no answer never counts as ready")
for label, body in (("not JSON", b"<html>"), ("a list", b"[]"), ("no verdict", b"{}"), ("ok as text", b'{"ok": "true"}'),
                    ("ok as a number", b'{"ok": 1}')):
    error, _, _ = wait(body)
    check(error is not None, f"{label}: {error and error[:90]}")
error, _, _ = wait(answer(True), down=True)
check(error is not None and "svarer ikke" in error, "the worker is down")

print("\n-- a resumed run")
done = {"supervisor_backend_done": True, "supervisor_worker_done": True}
error, asked, _ = wait(answer(False, "ollama"), state=dict(done))
check(error is None and asked == 0, "both supervisor trials done: nothing is left to hold back")
for key in done:
    error, asked, _ = wait(answer(False, "ollama"), state={key: True})
    check(error is not None and asked > 0, f"only {key}: it still waits")

print("\n-- its place in the real main()")
order: list[str] = []


def step(name: str, *, stop: bool = False):
    def run(*args: Any) -> None:
        order.append(name if name != "supervisor" else f"supervisor-{args[2]}")
        if stop:
            raise sb.StageBError("not ready")
    return run


def run_main(*, stop: bool) -> str | None:
    order.clear()
    sb.os = type("os", (), {"chdir": staticmethod(lambda _p: None), "environ": {}})
    sb.preflight = lambda: {"git_sha": "a" * 40}
    sb.load_state = lambda _sha: {}
    sb.build_observations = lambda _candidate: {}
    sb.EVIDENCE = type("dir", (), {"mkdir": staticmethod(lambda **_k: None)})
    sb.save_observations = lambda _obs: None
    sb.print = lambda *_a, **_k: None
    sb.trial_good_update, sb.trial_reboot = step("update"), step("reboot")
    sb.wait_for_whole_rig = step("whole rig", stop=stop)
    sb.trial_supervisor, sb.trial_bad_update = step("supervisor"), step("bad update")
    try:
        sb.main([])
    except sb.StageBError as exc:
        return str(exc)
    return None


check(run_main(stop=False) is None and order == ["update", "reboot", "whole rig", "supervisor-backend", "supervisor-worker", "bad update"],
      f"after the reboot and before both supervisor trials ({order})")
check(run_main(stop=True) == "not ready" and order[-1] == "whole rig", "a rig that is not ready stops before the last stamps")

print("\n-- the soak asks the same question")
collector = (ROOT / "scripts" / "kaliv_recovery_soak_collector.py").read_text(encoding="utf-8")
check(re.search(r'worker_url \+ "/health/full"', collector) is not None, "the soak probe reads /health/full on the worker")

print(f"\n===== STAGE B WAITS FOR OLLAMA: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
