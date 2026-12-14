#!/usr/bin/env python3
"""#2573: the egress lock's refusal is a decision (403 + reason), not an upstream failure (502).

The Ollama egress lock (#2554) refuses before anything is sent to Ollama. On
the backend's chat path that answers 403 with a machine-readable ``reason``.
The worker mapped the same refusal to 502, like a daemon that is down, so a
client on the worker path could not tell "refused, do not send this anywhere"
from "the rig is unavailable" (measured on the rig 2026-12-13, #2545 comment
7670448672, rows 9a-9c).

These tests drive the worker's own HTTP surface with the model layer stubbed to
raise the real error classes, and assert:

1. ``/tools/chat``: 403 with the body the backend writes -- ``error``,
   ``reason`` and ``detail``.
2. Everything else is as it was: an ordinary Ollama failure is 502 with
   ``detail``, and so is a refusal by the local-model proof (#2545). On this path
   that proof also refuses when the daemon is simply down, and an outage is 502
   by contract (``tests/worker_unit.py``), so it is deliberately not moved here.
3. ``/tools/chat/stream`` and ``/rag/chat`` have sent their headers, so the
   refusal travels in-band: the line carries ``reason`` and ``status`` 403.
4. ``/rag/query`` and ``/voice/converse``: 403 with the reason. The voice
   handlers catch RuntimeError first, and an OllamaError is one; the lock's
   refusal is caught ahead of that.
5. Parity with the backend: the sentence and the reason code are read from
   ``local_model_guard.go`` as code, not copied by hand.

One case is tested where its scaffolding lives, not here: a tools turn that has
already queued a job or a client action when a later model call is refused. The
queued work stands, the turn ends answered, and the refusal is on the turn as
``answer_fallback`` and ``refusal`` (#2579 review). See section 7b of
``tests/worker_image_generate_turn.py`` (``/tools/chat``, ``/tools/chat/stream``,
and the closing answer after the step budget) and section 5b of
``tests/worker_timer_tool.py`` (``/tools/confirm/chat``).

Run: PYTHONPATH=worker python3 tests/worker_guard_refusal_status.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["KALIV_TOOLS_ENABLED"] = "1"
os.environ["KALIV_WORKER_ALLOW_LAN"] = "1"
os.environ.pop("KALIV_ALLOW_RAG_CLOUD", None)
_tmp = tempfile.mkdtemp(prefix="kaliv-refusal-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi.testclient import TestClient  # noqa: E402

from app import local_model as LM  # noqa: E402
from app import main  # noqa: E402
from app import ollama_client as oc  # noqa: E402
from app import ollama_egress_lock as lock  # noqa: E402
from support.source_code import code_of  # noqa: E402

FAILS = PASSES = 0


def check(cond: bool, label: str) -> None:
    global FAILS, PASSES
    PASSES += bool(cond)
    FAILS += not cond
    print(("  ok   " if cond else "  FAIL ") + label)


EGRESS_ERROR = "the Ollama egress lock is not verified; nothing was sent"
STALE = "attestation is stale (159 s old, 150 s allowed)"


def egress_refusal() -> oc.EgressLockUnverifiedError:
    return oc.EgressLockUnverifiedError(lock.EgressLockUnverified(STALE), "qwen3:14b")


def model_refusal() -> oc.ModelNotLocalError:
    return oc.ModelNotLocalError(LM.ModelNotLocal(LM.CLOUD_TAGGED, "glm-5:cloud"))


def raising(exc_factory):
    async def _raise(*_args, **_kwargs):
        raise exc_factory()
    return _raise


client = TestClient(main.app)
real = {name: getattr(oc, name) for name in ("chat_tools", "chat", "chat_stream", "embed", "embed_many")}


def stub_model_layer(exc_factory) -> None:
    for name in real:
        setattr(main.oc, name, raising(exc_factory))


def restore() -> None:
    for name, fn in real.items():
        setattr(main.oc, name, fn)


def lines(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


print("== 1. /tools/chat: a refusal is 403 with the backend's body ==")
stub_model_layer(egress_refusal)
r = client.post("/tools/chat", json={"message": "hej", "model": "qwen3:14b"})
check(r.status_code == 403, f"egress refusal answers 403, not 502 (got {r.status_code})")
check(r.json() == {"error": EGRESS_ERROR, "reason": "egress_lock_unverified", "detail": STALE},
      f"the body is error + reason + detail, nothing else (got {r.json()!r})")

print("== 2. everything else is as it was ==")
stub_model_layer(lambda: oc.OllamaError("cannot reach Ollama at http://127.0.0.1:11434: refused"))
r = client.post("/tools/chat", json={"message": "hej", "model": "qwen3:14b"})
check(r.status_code == 502, f"a daemon that is down is still 502 (got {r.status_code})")
check(set(r.json()) == {"detail"} and "cannot reach Ollama" in r.json()["detail"],
      f"and keeps its detail text, with no reason (got {r.json()!r})")

stub_model_layer(model_refusal)
r = client.post("/tools/chat", json={"message": "hej", "model": "glm-5:cloud"})
check(r.status_code == 502 and set(r.json()) == {"detail"} and r.json()["detail"].startswith("model_cloud_tagged: "),
      f"a refusal by the local-model proof is not moved by this change (got {r.status_code} {r.json()!r})")

print("== 3. responses whose headers are sent carry the reason in-band ==")
stub_model_layer(egress_refusal)
r = client.post("/tools/chat/stream", json={"message": "hej", "model": "qwen3:14b"})
last = lines(r)[-1] if lines(r) else {}
check(r.status_code == 200, f"the stream itself opened (got {r.status_code})")
check(last == {"error": EGRESS_ERROR, "reason": "egress_lock_unverified", "detail": STALE, "status": 403},
      f"the last line is the refusal with reason and status 403 (got {last!r})")
check(not any("result" in line for line in lines(r)), "no result line follows a refusal")

stub_model_layer(lambda: oc.OllamaError("model failed"))
r = client.post("/tools/chat/stream", json={"message": "hej", "model": "qwen3:14b"})
last = lines(r)[-1] if lines(r) else {}
check(last.get("status") == 502 and "reason" not in last,
      f"an ordinary failure keeps status 502 and gains no reason (got {last!r})")

stub_model_layer(egress_refusal)
r = client.post("/rag/chat", json={"query": "hvad står der?", "model": "qwen3:14b"})
rag_lines = lines(r)
check(rag_lines[-1] == {"error": EGRESS_ERROR, "reason": "egress_lock_unverified", "detail": STALE, "status": 403},
      f"/rag/chat: the last line is the refusal (got {rag_lines!r})")
check(all(set(line) == {"phase"} for line in rag_lines[:-1]), "/rag/chat: only phase lines precede it")

stub_model_layer(lambda: oc.OllamaError("embeddings failed (500): boom"))
r = client.post("/rag/chat", json={"query": "hvad står der?", "model": "qwen3:14b"})
rag_lines = lines(r)
check(set(rag_lines[-1]) == {"error"} and "embeddings failed" in rag_lines[-1]["error"],
      f"/rag/chat: an ordinary failure keeps its one-key line (got {rag_lines!r})")

print("== 4. /rag/query and /voice/converse ==")
stub_model_layer(egress_refusal)
r = client.post("/rag/query", json={"query": "hvad står der?"})
check(r.status_code == 403 and r.json().get("reason") == "egress_lock_unverified",
      f"/rag/query: 403 with the reason (got {r.status_code} {r.text[:120]!r})")

from app import voice_pipeline  # noqa: E402

real_converse = voice_pipeline.converse
wav = os.path.join(_tmp, "utterance.wav")
Path(wav).write_bytes(b"RIFF")
voice_pipeline.converse = raising(egress_refusal)
try:
    r = client.post("/voice/converse", json={"path": wav})
    check(r.status_code == 403
          and r.json() == {"error": EGRESS_ERROR, "reason": "egress_lock_unverified", "detail": STALE},
          f"/voice/converse: 403 with the reason (got {r.status_code} {r.text[:160]!r})")
    # Not changed here, pinned so that it is not changed by accident: any other
    # OllamaError is a RuntimeError, and the voice handlers answer those with 503.
    voice_pipeline.converse = raising(lambda: oc.OllamaError("model not pulled"))
    r = client.post("/voice/converse", json={"path": wav})
    check(r.status_code == 503 and r.json() == {"detail": "model not pulled"},
          f"/voice/converse: an ordinary Ollama failure answers as before (got {r.status_code} {r.text[:160]!r})")
    voice_pipeline.converse = raising(model_refusal)
    r = client.post("/voice/converse", json={"path": wav})
    check(r.status_code == 503 and set(r.json()) == {"detail"},
          f"/voice/converse: so does the local-model proof's refusal (got {r.status_code} {r.text[:160]!r})")
finally:
    voice_pipeline.converse = real_converse
restore()

print("== 5. parity with the backend's chat path, read as code ==")
go = code_of(ROOT / "backend" / "internal" / "httpapi" / "local_model_guard.go")
check(f'"{EGRESS_ERROR}"' in go, "the sentence is the one local_model_guard.go writes")
check('"reason": "egress_lock_unverified"' in go and lock.UNVERIFIED == "egress_lock_unverified",
      "the reason code is the backend's and the worker's own constant")
check("writeJSON(w, http.StatusForbidden" in go, "the backend answers these with 403")
py = code_of(ROOT / "worker" / "app" / "main_impl.py")
check(py.count("status_code=502, detail=str(e)") == 1,
      "one place maps an OllamaError to 502, and it asks first whether it is a refusal")
check(py.count("except oc.EgressLockUnverifiedError as e:") == 3,
      "the three voice handlers catch the lock's refusal before RuntimeError")

print(f"\n===== GUARD REFUSAL STATUS: {PASSES} passed, {FAILS} failed =====")
sys.exit(1 if FAILS else 0)
