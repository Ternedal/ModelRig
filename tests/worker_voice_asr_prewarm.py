#!/usr/bin/env python3
"""#2165: opt-in ASR startup prewarm. CPU-only; faster-whisper is faked.

Covers: off by default; the model is built once even when a request races the
prewarm; a request during the warm-up -- even one that arrives before the
prewarm thread has run -- never runs a second inference beside it; the wait is
bounded and fails closed;
a failed load reports failed, publishes no partial model and keeps the
configured device; the documented production entrypoint (app.entrypoint)
starts it without blocking startup and keeps the scheduler as inner owner; status and logs never carry audio or text.

Run: PYTHONPATH=worker python3 tests/worker_voice_asr_prewarm.py
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_tmp = tempfile.mkdtemp(prefix="kaliv-prewarm-")
os.environ["KALIV_WORKER_ALLOW_LAN"] = "1"  # the TestClient is not loopback
os.environ.setdefault("KALIV_TOOLS_DIR", os.path.join(_tmp, "notes"))
os.environ.setdefault("KALIV_AUDIT_DB", os.path.join(_tmp, "audit.db"))
os.makedirs(os.environ["KALIV_TOOLS_DIR"], exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

# numpy comes with faster-whisper in production but is not installed in CI. The
# warm-up only needs np.zeros, which the fake model ignores, so a stub stands in
# when it is missing. Either way it is in sys.modules before any
# patch.dict(sys.modules) snapshot, so a snapshot restore never unloads it.
try:
    import numpy  # noqa: E402,F401
except ModuleNotFoundError:
    sys.modules["numpy"] = types.SimpleNamespace(zeros=lambda n, dtype=None: [0.0] * n)
from app import voice_asr  # noqa: E402
from app import main as _main  # noqa: E402,F401  (same reason: loaded outside the per-test module snapshot)
from app import entrypoint as _entrypoint  # noqa: E402,F401  (same reason; module identity of scheduler_lifespan)

SECRET = "PRIVAT TALE MÅ ALDRIG LOGGES"


class FakeSegment:
    def __init__(self, text):
        self.start, self.end, self.text = 0.0, 1.0, text


class FakeModel:
    """Counts constructions and concurrent inferences."""
    constructed = 0
    ctor_delay = 0.0
    ctor_error: Exception | None = None
    active = 0
    max_active = 0
    calls: list[str] = []
    lock = threading.Lock()
    infer_delay = 0.0

    def __init__(self, *args, **kwargs):
        time.sleep(FakeModel.ctor_delay)
        if FakeModel.ctor_error is not None:
            raise FakeModel.ctor_error
        with FakeModel.lock:
            FakeModel.constructed += 1
        self.device = kwargs.get("device")

    def transcribe(self, audio, language="da", beam_size=5, vad_filter=True):
        with FakeModel.lock:
            FakeModel.active += 1
            FakeModel.max_active = max(FakeModel.max_active, FakeModel.active)
            FakeModel.calls.append("warmup" if not vad_filter else "request")
        time.sleep(FakeModel.infer_delay)
        with FakeModel.lock:
            FakeModel.active -= 1
        info = types.SimpleNamespace(language=language, duration=0.5)
        return iter([FakeSegment(SECRET)]), info


def reset(*, ctor_delay=0.0, infer_delay=0.0, ctor_error=None):
    FakeModel.constructed = 0
    FakeModel.ctor_delay = ctor_delay
    FakeModel.infer_delay = infer_delay
    FakeModel.ctor_error = ctor_error
    FakeModel.active = FakeModel.max_active = 0
    FakeModel.calls = []
    voice_asr._model = None
    voice_asr._load_error = None
    voice_asr._prewarm.update(state="off", load_seconds=None, warmup_seconds=None, error_type=None)
    voice_asr._prewarm_done.set()


def wait_for(state_set, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if voice_asr.prewarm_status()["state"] in state_set:
            return voice_asr.prewarm_status()["state"]
        time.sleep(0.01)
    return voice_asr.prewarm_status()["state"]


class PrewarmTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.dict(sys.modules, {"faster_whisper": types.SimpleNamespace(WhisperModel=FakeModel)}),
            patch.object(voice_asr, "is_available", return_value=True),
            patch.object(voice_asr, "_device", return_value="cuda"),
            patch.object(voice_asr, "_model_name", return_value="large-v3"),
            patch.object(voice_asr, "_compute_type", return_value="int8"),
            patch.object(voice_asr, "_add_cuda_dll_dirs", return_value=[]),
        ]
        for p in self.patches:
            p.start()
        os.environ.pop("KALIV_ASR_PREWARM", None)
        os.environ.pop("KALIV_ASR_PREWARM_WAIT_S", None)
        reset()

    def tearDown(self):
        wait_for({"ready", "failed", "off", "unavailable"})
        voice_asr._prewarm_done.wait(5)
        for p in self.patches:
            p.stop()
        os.environ.pop("KALIV_ASR_PREWARM", None)
        os.environ.pop("KALIV_ASR_PREWARM_WAIT_S", None)
        reset()

    def test_off_by_default(self):
        self.assertFalse(voice_asr.start_prewarm())
        self.assertEqual(voice_asr.prewarm_status()["state"], "off")
        self.assertEqual(FakeModel.constructed, 0)

    def test_loads_and_warms_once_then_ready(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        self.assertTrue(voice_asr.start_prewarm())
        self.assertFalse(voice_asr.start_prewarm(), "idempotent while running")
        self.assertEqual(wait_for({"ready", "failed"}), "ready")
        s = voice_asr.prewarm_status()
        self.assertIsInstance(s["load_seconds"], float)
        self.assertIsInstance(s["warmup_seconds"], float)
        self.assertEqual(FakeModel.constructed, 1)
        self.assertEqual(FakeModel.calls, ["warmup"])
        self.assertFalse(voice_asr.start_prewarm(), "not again once ready")

    def test_request_racing_the_load_builds_the_model_once(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(ctor_delay=0.3)
        voice_asr.start_prewarm()
        time.sleep(0.05)  # the prewarm holds the model lock now
        out = voice_asr.transcribe_wav(object())  # not a str: passed straight through
        self.assertEqual(wait_for({"ready", "failed"}), "ready")
        self.assertEqual(FakeModel.constructed, 1, "one model, whoever loads it")
        self.assertEqual(out["text"], SECRET)

    def test_request_during_warmup_waits_instead_of_running_beside_it(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(infer_delay=0.2)
        voice_asr.start_prewarm()
        self.assertEqual(wait_for({"warming", "ready"}), "warming")
        voice_asr.transcribe_wav(object())
        wait_for({"ready", "failed"})
        self.assertEqual(FakeModel.max_active, 1, "never two inferences at once during the warm-up")
        self.assertEqual(FakeModel.calls, ["warmup", "request"])

    def test_failed_load_reports_failed_keeps_device_and_publishes_nothing(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(ctor_error=RuntimeError("simulated cublas missing"))
        voice_asr.start_prewarm()
        self.assertEqual(wait_for({"ready", "failed"}), "failed")
        s = voice_asr.prewarm_status()
        self.assertEqual(s["error_type"], "RuntimeError")
        self.assertIsNone(voice_asr._model)
        self.assertEqual(voice_asr._device(), "cuda", "no silent CPU fallback")
        with self.assertRaisesRegex(RuntimeError, "CUDA"):
            voice_asr.transcribe_wav(object())  # the request path reports its own clean error
        self.assertNotIn("cublas", str(s), "status carries the error type, not the message")

    def test_unavailable_asr_does_not_start(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        with patch.object(voice_asr, "is_available", return_value=False):
            self.assertFalse(voice_asr.start_prewarm())
        self.assertEqual(voice_asr.prewarm_status()["state"], "unavailable")
        self.assertEqual(FakeModel.constructed, 0)

    def test_status_and_logs_never_carry_audio_or_text(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        with self.assertLogs("app.voice_asr", level=logging.INFO) as logs:
            voice_asr.start_prewarm()
            wait_for({"ready", "failed"})
            voice_asr.transcribe_wav(object())
        joined = "\n".join(logs.output) + str(voice_asr.prewarm_status())
        self.assertNotIn(SECRET, joined)
        self.assertIn("asr prewarm ready", joined)

    def test_request_before_the_thread_runs_still_waits(self):
        """P2 regression: the request arrives before the prewarm thread has run a
        single line. Without the pre-cleared gate it would build the model and run
        its inference first, beside the warm-up."""
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(infer_delay=0.2)
        real = voice_asr._run_prewarm

        def late_start():
            time.sleep(0.3)  # the request below is already inside transcribe_wav
            real()

        with patch.object(voice_asr, "_run_prewarm", late_start):
            self.assertTrue(voice_asr.start_prewarm())
            voice_asr.transcribe_wav(object())
        self.assertEqual(FakeModel.calls, ["warmup", "request"])
        self.assertEqual(FakeModel.max_active, 1)
        self.assertEqual(FakeModel.constructed, 1)

    def test_many_concurrent_requests_never_overlap_the_warmup(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(infer_delay=0.15)
        voice_asr.start_prewarm()
        seen = []
        threads = [threading.Thread(target=lambda: seen.append(voice_asr.transcribe_wav(object())))
                   for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(len(seen), 4)
        self.assertEqual(FakeModel.calls[0], "warmup", "no request inference before the warm-up")
        self.assertEqual(FakeModel.calls.count("warmup"), 1)

    def test_wait_is_bounded_and_fails_closed(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        os.environ["KALIV_ASR_PREWARM_WAIT_S"] = "0.1"
        reset(infer_delay=0.6)
        voice_asr.start_prewarm()
        self.assertEqual(wait_for({"warming"}), "warming")
        with self.assertRaisesRegex(RuntimeError, "warm-up still running"):
            voice_asr.transcribe_wav(object())
        self.assertEqual(FakeModel.calls, ["warmup"], "a timed-out request never runs beside it")
        self.assertEqual(wait_for({"ready", "failed"}), "ready")
        self.assertEqual(voice_asr.transcribe_wav(object())["text"], SECRET)

    def test_failed_thread_start_never_leaves_requests_gated(self):
        os.environ["KALIV_ASR_PREWARM"] = "1"
        with patch.object(voice_asr.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            self.assertFalse(voice_asr.start_prewarm())
        self.assertEqual(voice_asr.prewarm_status()["state"], "failed")
        self.assertTrue(voice_asr._prewarm_done.is_set())

    def test_production_entrypoint_starts_prewarm_without_blocking(self):
        """P1 regression: drive the documented production lifespan (app.entrypoint)."""
        import asyncio
        from fastapi.testclient import TestClient
        from app import entrypoint
        from app.schedule_runtime import scheduler_lifespan

        lifespan = entrypoint.fastapi_app.router.lifespan_context
        self.assertIs(getattr(lifespan, "__wrapped__", None), scheduler_lifespan,
                      "scheduler remains the inner lifespan owner")
        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(ctor_delay=1.0)
        old_sched = os.environ.pop("KALIV_SCHEDULER", None)
        try:
            async def run():
                t0 = time.perf_counter()
                async with lifespan(entrypoint.fastapi_app):
                    started = time.perf_counter() - t0
                    self.assertLess(started, 0.8, f"startup waited for the model ({started:.2f}s)")
                    self.assertIn(voice_asr.prewarm_status()["state"], {"pending", "loading"})
                    await asyncio.to_thread(wait_for, {"ready", "failed"})
            asyncio.run(run())
            self.assertEqual(voice_asr.prewarm_status()["state"], "ready")
            self.assertEqual(FakeModel.calls, ["warmup"])

            reset(ctor_delay=1.0)
            with TestClient(entrypoint.app) as client:
                r = client.get("/voice/asr/status")
                self.assertEqual(r.status_code, 200)
                self.assertIn(r.json()["prewarm"]["state"], {"pending", "loading"})
                self.assertEqual(wait_for({"ready", "failed"}), "ready")
        finally:
            if old_sched is not None:
                os.environ["KALIV_SCHEDULER"] = old_sched

    def test_prewarm_off_production_lifespan_starts_nothing(self):
        import asyncio
        from app import entrypoint

        async def run():
            async with entrypoint.fastapi_app.router.lifespan_context(entrypoint.fastapi_app):
                pass
        asyncio.run(run())
        self.assertEqual(voice_asr.prewarm_status()["state"], "off")
        self.assertEqual(FakeModel.constructed, 0)


if __name__ == "__main__":
    unittest.main()
