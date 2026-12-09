#!/usr/bin/env python3
"""#2475 end to end over HTTP: the turn's ``conversation_id`` reaches the media job.

Follow-up to the #2527 review (non-blocking): the propagation tests call the gate
directly; this drives the real worker routes with a scripted model.

1. ``/tools/chat`` with a UUID ``conversation_id`` -> ``image_generate`` -> the job
   stores that ref; ``/tools/chat/stream`` the same.
2. ``/tools/chat`` parks a write (``note_append``) -> ``/tools/confirm/chat`` approves
   it -> the continuation calls ``image_generate`` -> the job stores the ref the
   write was parked with (the confirm request carries no conversation at all).
3. A local row number (``"5"``) or no ``conversation_id`` stores no ref.

Run: PYTHONPATH=worker python3 tests/worker_media_conversation_ref_http.py
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["KALIV_TOOLS_ENABLED"] = "1"
os.environ["KALIV_WORKER_ALLOW_LAN"] = "1"
os.environ.pop("KALIV_ALLOW_RAG_CLOUD", None)
os.environ.pop("KALIV_IMAGE_TOOL_ENABLED", None)  # registered by hand below
_tmp = tempfile.mkdtemp(prefix="kaliv-convref-http-")
os.environ["KALIV_TOOLS_DIR"] = os.path.join(_tmp, "notes")
os.environ["KALIV_AUDIT_DB"] = os.path.join(_tmp, "audit.db")
os.makedirs(os.environ["KALIV_TOOLS_DIR"], exist_ok=True)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app import tools  # noqa: E402
from app import image_generate_tool as igt  # noqa: E402
from app.image_job_store import ImageJobStore  # noqa: E402
from app.media_generation_profiles import parse_profile  # noqa: E402
from app.media_job_api import OWNER, MediaJobService  # noqa: E402
from worker_media_generation_profiles import image_profile  # noqa: E402

client = TestClient(main.app)
passed = failed = 0
REF = "3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b"


def check(cond, name):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


def call(name, args=None):
    return {"tool_calls": [{"function": {"name": name, "arguments": args or {}}}], "content": ""}


def answer(text):
    return {"tool_calls": [], "content": text}


def script(responses):
    seq = list(responses)

    async def _mock(messages, *a, **k):
        return seq.pop(0) if seq else answer("done")

    main.oc.chat_tools = _mock


def fresh_service():
    store = ImageJobStore(os.path.join(tempfile.mkdtemp(prefix="kaliv-convref-http-jobs-"), "jobs.sqlite3"))
    return MediaJobService(store, {"sdxl-a": parse_profile(image_profile(profile_id="sdxl-a"))}, "s" * 40)


def register(service):
    tools.REGISTRY[igt.TOOL_NAME] = dataclasses.replace(
        igt.IMAGE_GENERATE_CAPABILITY,
        run=lambda args: igt._run_image_generate(args, service_getter=lambda: service, env={}))


def stored_refs(service):
    return [j["conversation_ref"] for j in service.store.recent_for(OWNER, 20)]


saved = tools.REGISTRY.get(igt.TOOL_NAME)
try:
    print("== 1. /tools/chat and /tools/chat/stream ==")
    service = fresh_service()
    register(service)
    script([call("image_generate", {"prompt": "en rød cykel"}), answer("Billedet er på vej.")])
    d = client.post("/tools/chat", json={"message": "lav et billede", "model": "qwen3:14b",
                                         "conversation_id": REF}).json()
    check(d.get("status") == "answered" and len(d.get("media_jobs") or []) == 1, f"turn answered with one job ({d.get('status')})")
    check(stored_refs(service) == [REF], f"job stored with the turn's ref (got {stored_refs(service)})")

    service = fresh_service()
    register(service)
    script([call("image_generate", {"prompt": "en rød cykel"}), answer("Billedet er på vej.")])
    with client.stream("POST", "/tools/chat/stream", json={"message": "lav et billede", "model": "qwen3:14b",
                                                           "conversation_id": REF}) as r:
        lines = [json.loads(line) for line in r.iter_lines() if line]
    final = lines[-1].get("result") if lines else None
    check(isinstance(final, dict) and final.get("status") == "answered",
          f"stream ends with the result line, answered (got {lines[-1] if lines else None!r})")
    stream_jobs = (final or {}).get("media_jobs") or []
    check(len(stream_jobs) == 1, f"the result line carries exactly one media job (got {stream_jobs!r})")
    check(stored_refs(service) == [REF], f"stream: job stored with the turn's ref (got {stored_refs(service)})")
    stored_id = (service.store.recent_for(OWNER, 1) or [{}])[0].get("id")
    check(bool(stream_jobs) and stream_jobs[0].get("job_id") == stored_id,
          "the result line's job is the stored job that carries the ref")

    print("== 2. parked write -> /tools/confirm/chat -> continuation ==")
    service = fresh_service()
    register(service)
    script([call("note_append", {"name": "kaliv", "text": "en linje"})])
    parked = client.post("/tools/chat", json={"message": "skriv en note og lav så et billede", "model": "qwen3:14b",
                                              "conversation_id": REF}).json()
    check(parked.get("status") == "confirmation_required", f"write parked ({parked.get('status')})")
    check(stored_refs(service) == [], "nothing queued before the approval")
    script([call("image_generate", {"prompt": "en rød cykel"}), answer("Noten er skrevet, billedet er på vej.")])
    done = client.post("/tools/confirm/chat", json={"confirmation_id": parked.get("confirmation_id", ""),
                                                    "decision": "approve"}).json()
    check(done.get("status") == "executed" and done.get("executed_write") == "note_append",
          f"approved write executed and the turn continued ({done.get('status')})")
    check(stored_refs(service) == [REF],
          f"the continuation's job carries the ref the write was parked with (got {stored_refs(service)})")

    print("== 3. no usable ref ==")
    for label, body in (("a local row number", {"conversation_id": "5"}), ("no conversation_id", {})):
        service = fresh_service()
        register(service)
        script([call("image_generate", {"prompt": "en rød cykel"}), answer("ok")])
        client.post("/tools/chat", json={"message": "lav et billede", "model": "qwen3:14b", **body})
        check(stored_refs(service) == [None], f"{label}: job stored without a ref")
finally:
    if saved is None:
        tools.REGISTRY.pop(igt.TOOL_NAME, None)
    else:
        tools.REGISTRY[igt.TOOL_NAME] = saved

print(f"===== MEDIA CONVERSATION REF HTTP: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
