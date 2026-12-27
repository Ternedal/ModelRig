"""The packed worker, cold: what startup asks of others, the first health calls, and a stop.

Windows only, on the exe that the package job built (#2749). A VoiceRig stand-in counts what
it is asked. The speech libraries are the real ones, so their first import in the packed
worker happens beside four health calls in the first run, and beside a stop in the others.

Run: python tests/support/frozen_worker_cold_start.py <worker exe>
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

EXE = Path(sys.argv[1]).resolve()
BASE = "http://127.0.0.1:8099"
STOP_LIMIT_S = 30.0
FAILED: list[str] = []
asked: list[str] = []


def check(condition: object, label: str) -> None:
    print(f"  {'PASS' if condition else 'FAIL'}: {label}", flush=True)
    if not condition:
        FAILED.append(label)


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
STAND_IN = f"http://127.0.0.1:{server.server_port}"


def get(path: str, timeout: float) -> dict[str, Any]:
    with urllib.request.urlopen(BASE + path, timeout=timeout) as answer:
        return json.loads(answer.read())


def boot(log: Path) -> subprocess.Popen[bytes]:
    """Start the exe and return at its first answer; the warm-up has then only just begun."""
    env = {**os.environ, "PYTHONPATH": "", "MODELRIG_WORKER_HOST": "127.0.0.1", "MODELRIG_WORKER_PORT": "8099",
           "MODELRIG_OLLAMA_URL": STAND_IN, "TTS_PROVIDER": "voicerig", "VOICERIG_TTS_URL": STAND_IN}
    worker = subprocess.Popen([str(EXE)], cwd=tempfile.mkdtemp(), env=env, stdout=log.open("wb"), stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)  # type: ignore[attr-defined]
    until = time.monotonic() + 120
    while time.monotonic() < until and worker.poll() is None:
        try:
            get("/healthz", 1.0)
            return worker
        except OSError:
            time.sleep(0.02)
    raise SystemExit(f"the packed worker did not answer (exit {worker.poll()})\n{log.read_text(errors='replace')[-3000:]}")


def stop(worker: subprocess.Popen[bytes]) -> float | None:
    """Ctrl+Break, as from a window. How long it took to end, or None when it had to be killed."""
    began = time.monotonic()
    worker.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
    try:
        worker.wait(STOP_LIMIT_S)
        return time.monotonic() - began
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(worker.pid), "/T", "/F"], capture_output=True, check=False)
        worker.wait(30)
        return None


def ended_well(took: float | None, said: str) -> bool:
    return took is not None and "Fatal Python error" not in said and "access violation" not in said.lower()


folder = Path(tempfile.mkdtemp())
print("\n-- four health calls beside the warm-up")
log = folder / "first.log"
worker = boot(log)
at_start = list(asked)
answers: list[dict[str, Any]] = []


def ask() -> None:
    answers.append(get("/health/full", 60))


callers = [threading.Thread(target=ask) for _ in range(4)]
began_all = time.monotonic()
for caller in callers:
    caller.start()
slowest = 0.0
while any(caller.is_alive() for caller in callers):
    began = time.monotonic()
    get("/healthz", 30)
    slowest = max(slowest, time.monotonic() - began)
    time.sleep(0.02)
took_all = time.monotonic() - began_all
expected = hashlib.sha256(EXE.read_bytes()).hexdigest()
check(len(answers) == 4 and all(body["ok"] and body["build"]["artifact_sha256"] == expected and body["capabilities"]["asr"]
                                and body["checks"]["tts"]["provider"] == "voicerig" for body in answers),
      f"all four are whole and name the exe's own hash ({took_all:.2f} s)")
print(f"        slowest /healthz meanwhile: {slowest:.2f} s")
again = time.monotonic()
get("/health/full", 30)
print(f"        the next /health/full: {time.monotonic() - again:.2f} s")
check(worker.poll() is None, "the worker still runs")
took = stop(worker)
said = log.read_text(errors="replace")
check(ended_well(took, said), f"a stop when warm (took {took and round(took, 1)} s, exit {worker.returncode})")
print("        " + next((line.strip() for line in said.splitlines() if "health_warmup=" in line), "no warm-up line"))

print("\n-- startup alone asks nobody")
check(at_start == [], f"before the first health call ({at_start})")
asked.clear()
worker = boot(folder / "alone.log")
until = time.monotonic() + 60
while time.monotonic() < until and "health_warmup=done" not in (folder / "alone.log").read_text(errors="replace"):
    time.sleep(0.2)
check("health_warmup=done" in (folder / "alone.log").read_text(errors="replace") and asked == [], f"the whole warm-up ({asked})")
cold = time.monotonic()
body = get("/health/full", 30)
check(body["ok"] and "/api/tts/status" in asked and "/api/tags" in asked, f"the health call does ask ({time.monotonic() - cold:.2f} s after the warm-up)")
stop(worker)

print("\n-- a stop in the middle of the warm-up")
for number, wait in enumerate((0.0, 0.8, 1.4)):
    log = folder / f"stop-{number}.log"
    worker = boot(log)
    time.sleep(wait)
    inside = "health_warmup=done" not in log.read_text(errors="replace")
    took = stop(worker)
    check(ended_well(took, log.read_text(errors="replace")),
          f"{wait} s after the first answer ({'during' if inside else 'after'} the warm-up; took {took and round(took, 1)} s, exit {worker.returncode})")

print(f"\n===== FROZEN WORKER COLD START: {'passed' if not FAILED else str(len(FAILED)) + ' failed'} =====")
raise SystemExit(1 if FAILED else 0)
