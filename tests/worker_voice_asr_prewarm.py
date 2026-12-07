#!/usr/bin/env python3
"""#2165: opt-in ASR startup prewarm. CPU-only; faster-whisper is faked.

Covers: off by default; the model is built once even when a request races the
prewarm; a request during the warm-up never runs a second inference beside it;
a failed load reports failed, publishes no partial model and keeps the
configured device; the worker's startup is not blocked and /health answers
while the model loads; status and logs never carry audio or text.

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

import numpy  # noqa: E402,F401  (imported before patch.dict(sys.modules) snapshots, or its restore unloads numpy)
from app import voice_asr  # noqa: E402
from app import main as _main  # noqa: E402,F401  (same reason: loaded outside the per-test module snapshot)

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
        reset()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop("KALIV_ASR_PREWARM", None)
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

    def test_worker_startup_is_not_blocked_and_health_answers_while_loading(self):
        from fastapi.testclient import TestClient
        from app import main

        os.environ["KALIV_ASR_PREWARM"] = "1"
        reset(ctor_delay=1.0)
        t0 = time.perf_counter()
        with TestClient(main.app) as client:  # runs the startup handlers
            started = time.perf_counter() - t0
            self.assertLess(started, 0.8, f"startup waited for the model ({started:.2f}s)")
            self.assertIn(voice_asr.prewarm_status()["state"], {"pending", "loading"})
            r = client.get("/voice/asr/status")
            self.assertEqual(r.status_code, 200)
            self.assertIn(r.json()["prewarm"]["state"], {"pending", "loading"})
            self.assertEqual(wait_for({"ready", "failed"}), "ready")
            self.assertEqual(client.get("/voice/asr/status").json()["prewarm"]["state"], "ready")


if __name__ == "__main__":
    unittest.main()
