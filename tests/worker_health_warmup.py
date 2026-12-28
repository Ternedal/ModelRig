"""The slow part of /health/full is done at worker startup, and never on the event loop.

Rig days 26-27/12: the first call after every worker start took 5.5 to 5.9 s, and the soak
probe's 5 s limit turned a healthy rig red (#2275, 8101138727).

Run: PYTHONPATH=worker python3 tests/worker_health_warmup.py
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
os.environ.setdefault("MODELRIG_DATA_DIR", tempfile.mkdtemp())
os.environ["OLLAMA_URL"] = "http://127.0.0.1:9"  # nobody there: refused at once

import httpx  # noqa: E402

from app import build_identity, entrypoint, health_warmup, main_impl, voice_asr, voice_tts  # noqa: E402

passed = failed = 0


def check(condition: object, message: str) -> None:
    global passed, failed
    passed, failed = passed + bool(condition), failed + (not condition)
    print(f"  {'PASS' if condition else 'FAIL'}: {message}")


class Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.said: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.said.append(record.getMessage())


lines = Lines()
logging.getLogger("modelrig.worker").addHandler(lines)
logging.getLogger("modelrig.worker").setLevel(logging.INFO)


@contextlib.contextmanager
def packed(size: int = 3 * 1024 * 1024):
    """This process as a packed worker, with a small file as its exe. Yields its bytes."""
    exe = Path(tempfile.mkdtemp()) / "worker.exe"
    exe.write_bytes(os.urandom(size))
    build_identity._artifact_cached = build_identity._UNSET
    with (patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(exe)),
          patch.object(build_identity, "code_fingerprint", lambda: "a" * 64),
          patch.object(build_identity, "commit_identity", lambda: "b" * 40)):
        yield exe.read_bytes()
    build_identity._artifact_cached = build_identity._UNSET


async def get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=main_impl.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return await client.get(path, timeout=30)


print("\n-- the event loop is free while the slow part runs")


async def beside(slow: str) -> tuple[float, dict]:
    """How long /healthz took while /health/full was held up in `slow`."""
    module, name = {"asr": (voice_asr, "status"), "tts": (voice_tts, "status"),
                    "capabilities": (main_impl, "_capabilities"), "identity": (main_impl, "_build_identity")}[slow]
    real, held = getattr(module, name), []

    def stuck() -> object:
        held.append(time.perf_counter())  # the clock starts here, also if the loop is what is held
        time.sleep(1.0)
        return real()

    with patch.object(module, name, stuck):
        full = asyncio.create_task(get("/health/full"))
        while not held:
            await asyncio.sleep(0.01)
        await get("/healthz")
        took = time.perf_counter() - held[0]
        return took, (await full).json()


for slow in ("asr", "tts", "capabilities", "identity"):
    took, body = asyncio.run(beside(slow))
    check(took < 0.5 and set(body) == {"ok", "faults", "capabilities", "build", "checks"},
          f"{slow} is slow: /healthz still answers ({took * 1000:.0f} ms), and the full answer is whole")

print("\n-- the exe is hashed once, however many ask")
with packed() as content:
    reads, real_sha = [], hashlib.sha256

    def counting(*args: bytes) -> object:
        reads.append(threading.current_thread().name)
        time.sleep(0.2)
        return real_sha(*args)

    got: list[str | None] = []
    with patch.object(build_identity.hashlib, "sha256", counting):
        askers = [threading.Thread(target=lambda: got.append(build_identity.artifact_fingerprint())) for _ in range(4)]
        for asker in askers:
            asker.start()
        for asker in askers:
            asker.join()
    check(len(reads) == 1 and got == [real_sha(content).hexdigest()] * 4, f"four at once: hashed {len(reads)} time, the same right answer")

print("\n-- startup does it, and does not wait for it")
release, steps = threading.Event(), []
real_run = health_warmup.run


@contextlib.asynccontextmanager
async def inner(_app: object):
    steps.append("inner started")
    yield "state"
    steps.append("inner stopped")


def held_run() -> None:
    steps.append("warm-up started")
    release.wait(10)


async def start_and_stop() -> tuple[object, float]:
    began = time.perf_counter()
    async with health_warmup.compose_health_warmup_lifespan(inner)(None) as state:
        took = time.perf_counter() - began
        while "warm-up started" not in steps:
            await asyncio.sleep(0.01)
    return state, took


with patch.object(health_warmup, "run", held_run):
    lines.said.clear()
    state, took = asyncio.run(start_and_stop())
    at_stop = list(lines.said)
    release.set()
check(state == "state" and took < 1.0 and steps == ["inner started", "warm-up started", "inner stopped"],
      f"after the inner startup, without holding it or the shutdown ({steps})")
check(sum("health_warmup=unfinished_at_stop" in x for x in at_stop) == 1, "stopped while it runs: the worker says so")
ended = threading.Event()


async def stop_when_done() -> None:
    async with health_warmup.compose_health_warmup_lifespan(inner)(None):
        await asyncio.to_thread(ended.wait, 10)
        while any(thread.name == "health-warmup" for thread in threading.enumerate()):
            await asyncio.sleep(0.01)


release.wait(1)
while any(thread.name == "health-warmup" for thread in threading.enumerate()):
    time.sleep(0.01)
with patch.object(health_warmup, "run", ended.set):
    lines.said.clear()
    asyncio.run(stop_when_done())
    check(not any("unfinished_at_stop" in x for x in lines.said), "stopped when it is done: it does not")
with patch.object(health_warmup.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
    steps.clear()

    async def no_thread() -> object:
        async with health_warmup.compose_health_warmup_lifespan(inner)(None) as state:
            return state

    check(asyncio.run(no_thread()) == "state" and any("not_started" in x for x in lines.said)
          and not any("unfinished_at_stop" in x for x in lines.said), "no thread to be had: the worker starts all the same")

with packed() as content:
    lines.said.clear()
    real_run()
    done = [x for x in lines.said if "health_warmup=done" in x]
    check(build_identity._artifact_cached == hashlib.sha256(content).hexdigest(), "afterwards the exe's hash is ready")
    check(len(done) == 1 and all(f"{x}_ms=" in done[0] for x in ("identity", "asr", "cuda", "piper", "documents")), f"and the log says what each part took ({done})")
with patch.object(build_identity, "describe", side_effect=RuntimeError("no stamp")), patch.object(voice_asr, "is_available", side_effect=OSError("dll")):
    lines.said.clear()
    real_run()
    done = [x for x in lines.said if "health_warmup=done" in x]
    check(len(done) == 1 and "(RuntimeError)" in done[0] and "(OSError)" in done[0] and "documents_ms=" in done[0], "a part that fails is named, and the rest is still done")

print("\n-- startup asks nobody; the health call does (review 6524010631)")
asked: list[str] = []


class VoiceRig(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        asked.append(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok": true, "voice": "stand-in"}')

    def log_message(self, *_args: object) -> None:
        pass


rig = ThreadingHTTPServer(("127.0.0.1", 0), VoiceRig)
threading.Thread(target=rig.serve_forever, daemon=True).start()
voices = tempfile.mkdtemp()
Path(voices, "kaliv.mrvoice").write_bytes(b"x")
for provider in ("voicerig", "auto"):
    with patch.dict(os.environ, {"TTS_PROVIDER": provider, "MODELRIG_VOICES_DIR": voices,
                                 "VOICERIG_TTS_URL": f"http://127.0.0.1:{rig.server_port}"}):
        asked.clear()
        with patch("socket.socket.connect", side_effect=AssertionError("startup opened a connection")) as opened:
            real_run()
        check(asked == [] and not opened.called, f"{provider}: the warm-up opens no connection ({asked})")
        body = asyncio.run(get("/health/full")).json()
        check(asked == ["/api/tts/status"] * 2 and body["checks"]["tts"]["provider"] == "voicerig", f"{provider}: the health call asks VoiceRig, as before ({len(asked)})")
        asyncio.run(get("/health/full"))
        check(len(asked) == 4, f"{provider}: and asks again the next time")
rig.shutdown()
with patch.object(health_warmup, "_steps", side_effect=ImportError("broken")):
    lines.said.clear()
    real_run()
    check(any("health_warmup=not_loaded" in x for x in lines.said), "a module that cannot be loaded is said in the log")

print("\n-- the production entrypoint starts it")
ran = threading.Event()


async def production() -> bool:
    lifespan = entrypoint.fastapi_app.router.lifespan_context
    async with lifespan(entrypoint.fastapi_app):
        return await asyncio.to_thread(ran.wait, 10)


with patch.object(health_warmup, "run", ran.set):
    check(asyncio.run(production()), "the worker's own lifespan runs the warm-up")

print(f"\n===== HEALTH WARM-UP: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
