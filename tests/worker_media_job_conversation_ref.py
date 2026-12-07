#!/usr/bin/env python3
"""#2475: a media job records the client conversation whose turn queued it.

The conversation id rides on the tool call (GATE._execute sets it for the one
call); the media tools store it as ``conversation_ref`` only when it is a
canonical lowercase UUID the client generated. ``/recent`` and status show it,
so a client that died before its own save can put the job back in the right
conversation.

Run: PYTHONPATH=worker python3 tests/worker_media_job_conversation_ref.py
"""
from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="kaliv-convref-")
os.environ.setdefault("KALIV_TOOLS_DIR", os.path.join(_tmp, "notes"))
os.environ.setdefault("KALIV_AUDIT_DB", os.path.join(_tmp, "audit.db"))
os.makedirs(os.environ["KALIV_TOOLS_DIR"], exist_ok=True)

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "worker", ROOT / "tests"):
    sys.path.insert(0, str(extra))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import tools  # noqa: E402
from app.image_generate_tool import IMAGE_GENERATE_CAPABILITY, _run_image_generate  # noqa: E402
from app.toolhost import ProcessExecutor  # noqa: E402
from app.video_generate_tool import VIDEO_GENERATE_CAPABILITY, _run_video_generate  # noqa: E402
from app.image_job_store import ImageJobError, ImageJobStore, conversation_ref_of  # noqa: E402
from app.media_generation_profiles import parse_profile  # noqa: E402
from app.media_job_api import OWNER, MediaJobService, build_media_job_router  # noqa: E402
from worker_media_generation_profiles import image_profile, video_profile  # noqa: E402

SECRET = "s" * 40
HEADERS = {"X-Internal-Media-Secret": SECRET}
REF = "3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b"
PROFILE = parse_profile(image_profile(profile_id="sdxl-a"))
VIDEO = parse_profile(video_profile(profile_id="wan-t2v"))


def fresh_service() -> MediaJobService:
    tmp = Path(tempfile.mkdtemp(prefix="kaliv-convref-svc-"))
    return MediaJobService(ImageJobStore(str(tmp / "jobs.sqlite3")), {PROFILE.profile_id: PROFILE}, SECRET)


def job_id_of(result: str) -> str:
    return json.loads(result.split("\n", 1)[0])["job_id"]


class ConversationRefTests(unittest.TestCase):
    def setUp(self):
        self.service = fresh_service()
        self.gate = tools.ToolGate(audit=tools.AuditLog(os.path.join(tempfile.mkdtemp(), "audit.db")))
        self.tool = dataclasses.replace(
            IMAGE_GENERATE_CAPABILITY,
            run=lambda args: _run_image_generate(args, service_getter=lambda: self.service, env={}),
        )

    def run_tool(self, conversation_id):
        out = self.gate._execute(self.tool, {"prompt": "en rød cykel"}, conversation_id, None)
        return job_id_of(out["result"].split("\n", 1)[1])

    def ref_of(self, job_id):
        return self.service.store.get(job_id, OWNER)["conversation_ref"]

    def test_valid_ref_is_recorded(self):
        self.assertEqual(self.ref_of(self.run_tool(REF)), REF)

    def test_anything_but_a_canonical_uuid_is_not_recorded(self):
        # "5" is a local row number two devices both have; it must never place a job.
        for raw in ("5", "", None, REF.upper(), REF + " ", "{" + REF + "}", REF.replace("-", ""), "x" * 36):
            with self.subTest(raw=raw):
                self.service = fresh_service()  # the owner may hold only three active jobs
                self.assertIsNone(self.ref_of(self.run_tool(raw)))

    def test_context_is_scoped_to_the_one_call(self):
        self.assertIsNone(tools.current_conversation_id())
        self.run_tool(REF)
        self.assertIsNone(tools.current_conversation_id(), "does not outlive the call")
        failing = dataclasses.replace(IMAGE_GENERATE_CAPABILITY, run=lambda args: 1 / 0)
        with self.assertRaises(tools.ToolError):
            self.gate._execute(failing, {}, REF, None)
        self.assertIsNone(tools.current_conversation_id(), "reset after a failing call too")

    def test_seen_inside_the_call(self):
        seen = []
        probe = dataclasses.replace(IMAGE_GENERATE_CAPABILITY,
                                    run=lambda args: seen.append(tools.current_conversation_id()) or "ok")
        self.gate._execute(probe, {}, REF, None)
        self.assertEqual(seen, [REF])

    def test_tool_outside_a_call_records_nothing(self):
        out = _run_image_generate({"prompt": "en rød cykel"}, service_getter=lambda: self.service, env={})
        self.assertIsNone(self.ref_of(job_id_of(out)))

    def test_store_refuses_an_invalid_ref(self):
        for bad in ("5", REF.upper(), 7):
            with self.subTest(bad=bad), self.assertRaises(ImageJobError):
                self.service.store.submit(OWNER, "p", profile_id=PROFILE.profile_id, conversation_ref=bad)

    def test_conversation_ref_of(self):
        self.assertEqual(conversation_ref_of(REF), REF)
        for raw in ("5", None, 5, REF.upper(), REF + "\n"):
            self.assertIsNone(conversation_ref_of(raw))

    def test_recent_and_status_show_the_ref(self):
        app = FastAPI()
        app.include_router(build_media_job_router(lambda: self.service, loopback=lambda host: True))
        client = TestClient(app)
        placed, unplaced = self.run_tool(REF), self.run_tool("5")
        jobs = {j["id"]: j for j in client.get("/internal/media/jobs/recent", headers=HEADERS).json()["jobs"]}
        self.assertEqual(jobs[placed]["conversation_ref"], REF)
        self.assertIsNone(jobs[unplaced]["conversation_ref"])
        self.assertEqual(client.get(f"/internal/media/jobs/{placed}", headers=HEADERS).json()["conversation_ref"], REF)


class PropagationTests(unittest.TestCase):
    """#2527 review: the ref reaches the tool on every production path, not only a direct _execute."""

    def setUp(self):
        self.gate = tools.ToolGate(audit=tools.AuditLog(os.path.join(tempfile.mkdtemp(), "audit.db")))
        self.gate.enabled = True
        self.saved_registry = dict(tools.REGISTRY)
        self.saved_executor = tools.EXECUTOR

    def tearDown(self):
        tools.REGISTRY.clear()
        tools.REGISTRY.update(self.saved_registry)
        tools.EXECUTOR = self.saved_executor

    def register(self, tool):
        tools.REGISTRY[tool.name] = tool
        return tool

    def image_tool(self, service):
        return self.register(dataclasses.replace(
            IMAGE_GENERATE_CAPABILITY, run=lambda a: _run_image_generate(a, service_getter=lambda: service, env={})))

    def test_media_tools_run_in_process(self):
        # A ContextVar does not cross a process. ProcessExecutor delegates every tool that does
        # not set isolate=True; if a media tool ever does, the ref must travel another way and
        # this test is the reminder.
        self.assertFalse(IMAGE_GENERATE_CAPABILITY.isolate)
        self.assertFalse(VIDEO_GENERATE_CAPABILITY.isolate)

    def test_both_production_executors_carry_the_ref(self):
        for executor in (tools.InProcessExecutor(), ProcessExecutor(tools.InProcessExecutor())):
            with self.subTest(executor=type(executor).__name__):
                tools.EXECUTOR = executor
                service = fresh_service()
                self.image_tool(service)
                out = self.gate.propose(IMAGE_GENERATE_CAPABILITY.name, {"prompt": "en rød cykel"}, REF)
                job = job_id_of(out["result"].split("\n", 1)[1])
                self.assertEqual(service.store.get(job, OWNER)["conversation_ref"], REF)

    def test_video_goes_through_the_same_submit_path(self):
        service = MediaJobService(ImageJobStore(str(Path(tempfile.mkdtemp()) / "jobs.sqlite3")),
                                  {VIDEO.profile_id: VIDEO}, SECRET, video_enabled=True)
        self.register(dataclasses.replace(
            VIDEO_GENERATE_CAPABILITY, run=lambda a: _run_video_generate(a, service_getter=lambda: service, env={})))
        out = self.gate.propose(VIDEO_GENERATE_CAPABILITY.name, {"prompt": "en rød cykel", "frames": 33}, REF)
        job = job_id_of(out["result"].split("\n", 1)[1])
        self.assertEqual(service.store.get(job, OWNER)["conversation_ref"], REF)

    def test_confirmed_write_in_another_thread_then_continuation_carries_the_ref(self):
        """The /tools/confirm path: propose parks a write; confirm runs later on a worker thread
        (asyncio.to_thread in production); the continuation's media call uses the conversation
        the confirm returns."""
        import asyncio
        seen = []
        write = self.register(tools.Tool(
            name="ref_probe_write", description="probe", risk="write",
            run=lambda a: seen.append(tools.current_conversation_id()) or "ok"))
        parked = self.gate.propose(write.name, {}, REF)
        self.assertEqual(parked["status"], "confirmation_required")
        self.assertIsNone(tools.current_conversation_id())
        service = fresh_service()
        self.image_tool(service)

        async def confirm_then_continue():
            res = await asyncio.to_thread(self.gate.confirm, parked["confirmation_id"], "approve")
            # main_impl.tools_confirm_chat passes res["conversation_id"] to _run_tool_loop, which
            # proposes the next call with it -- also on a worker thread.
            nxt = await asyncio.to_thread(self.gate.propose, IMAGE_GENERATE_CAPABILITY.name,
                                          {"prompt": "en rød cykel"}, res["conversation_id"])
            return res, nxt

        res, nxt = asyncio.run(confirm_then_continue())
        self.assertEqual(seen, [REF], "the approved write ran with the parked conversation")
        self.assertEqual(res["conversation_id"], REF)
        job = job_id_of(nxt["result"].split("\n", 1)[1])
        self.assertEqual(service.store.get(job, OWNER)["conversation_ref"], REF)

    def test_concurrent_calls_keep_their_own_ref(self):
        import random
        import threading
        import time as _time
        import uuid
        from concurrent.futures import ThreadPoolExecutor
        seen: dict[str, list] = {}
        lock = threading.Lock()

        def probe(args):
            mine = tools.current_conversation_id()
            _time.sleep(random.random() / 200)  # interleave
            after = tools.current_conversation_id()
            with lock:
                seen.setdefault(args["ref"], []).append((mine, after))
            return "ok"

        self.register(tools.Tool(name="ref_probe_read", description="probe", risk="read", run=probe))
        refs = [str(uuid.uuid4()) for _ in range(32)]
        with ThreadPoolExecutor(max_workers=16) as pool:
            list(pool.map(lambda r: self.gate.propose("ref_probe_read", {"ref": r}, r), refs * 3))
        self.assertEqual(set(seen), set(refs))
        for ref, observed in seen.items():
            self.assertEqual(observed, [(ref, ref)] * 3, "each call sees its own ref, before and after a switch")
        # And real jobs: one store per thread (the owner may hold three active jobs).
        def submit(ref):
            service = fresh_service()
            self.gate._execute(dataclasses.replace(IMAGE_GENERATE_CAPABILITY,
                               run=lambda a: _run_image_generate(a, service_getter=lambda: service, env={})),
                               {"prompt": "p"}, ref, None)
            jobs = service.store.recent_for(OWNER, 20)
            return ref, [j["conversation_ref"] for j in jobs]
        with ThreadPoolExecutor(max_workers=8) as pool:
            for ref, stored in pool.map(submit, refs[:16]):
                self.assertEqual(stored, [ref])


class MigrationTests(unittest.TestCase):
    def test_existing_database_gains_the_column_and_keeps_its_rows(self):
        tmp = Path(tempfile.mkdtemp(prefix="kaliv-convref-mig-"))
        path = tmp / "jobs.sqlite3"
        db = sqlite3.connect(str(path))
        db.execute("""CREATE TABLE image_jobs (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, prompt TEXT NOT NULL,
            profile_id TEXT NOT NULL, params TEXT NOT NULL,
            state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
            asset_id TEXT, error TEXT)""")
        db.execute("INSERT INTO image_jobs VALUES ('a'||hex(randomblob(15)),?,?,?,?,?,?,?,NULL,NULL)",
                   (OWNER, "old", PROFILE.profile_id, "{}", "completed", 1.0, 1.0))
        db.commit(); db.close()
        store = ImageJobStore(str(path))
        rows = store.recent_for(OWNER, 20)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["conversation_ref"])


if __name__ == "__main__":
    unittest.main()
