"""U2-M1 (#2655): remember -> new chat -> restart -> correct -> forget, on the real store.

Every step goes through the mounted worker routes the backend calls, and every "restart" closes
the app and opens a new one on the same file. What is asserted is the context the model would
get, never a model's words. The extractor is scripted; the fact is synthetic.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agent3.memory import MemoryStore  # noqa: E402
from app.memory import MemoryCandidateExtractor  # noqa: E402
from app.memory.context_mount import close_memory4_context, mount_memory4_context  # noqa: E402
from app.memory.write_api import PreparedTurns, build_memory4_write_router  # noqa: E402
from app.memory.write_mount import close_memory4_write, mount_memory4_write  # noqa: E402
from app.memory.write_service import DurableCandidateWrite, MemoryCompletedTurnWriteService  # noqa: E402

passed = failed = 0


def check(condition, name, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name} {detail}")


async def _propose(turn):
    """A model that proposes the whole user turn as a memory, whatever it is."""
    return json.dumps({
        "schema": "kaliv-memory-candidates/v1",
        "candidates": [{
            "subject": "user", "predicate": "statement", "value": turn.user_text, "kind": "note",
            "sensitivity": "private", "source_type": "user_explicit", "confidence": 1.0,
            "evidence": turn.user_text,
        }],
    })


scripted = MemoryCandidateExtractor(extract=_propose).extract


class Rig:
    """The worker's two memory routes on one database file; use as a context for one process life."""

    def __enter__(self):
        self.app = FastAPI()
        assert mount_memory4_write(self.app, extract_candidates=scripted, loopback_allowed=lambda _r: True)
        assert mount_memory4_context(self.app, loopback_allowed=lambda _r: True)
        self.http = TestClient(self.app)
        return self

    def __exit__(self, *_exc):
        self.http.close()
        close_memory4_context(self.app)
        close_memory4_write(self.app)

    def say(self, text, ref):
        """The two steps the backend takes; it checks the device's grant between them."""
        r = self.commit(self.prepare(text, ref))
        assert r.status_code == 200, r.text
        return r.json()

    def prepare(self, text, ref):
        r = self.http.post("/experimental/memory4/prepare-completed-turn",
                           json={"user_text": text, "assistant_text": "Okay.", "source_ref": ref})
        assert r.status_code == 200, r.text
        assert set(r.json()) == {"schema", "candidate_count", "ticket"}, r.text
        return r.json()["ticket"]

    def commit(self, ticket):
        return self.http.post("/experimental/memory4/commit-prepared-turn", json={"ticket": ticket})

    def ask(self, query, target="local"):
        r = self.http.post("/experimental/memory4/context-for-turn", json={
            "query": query, "target": target, "subjects": [], "max_results": 12, "max_context_chars": 12000})
        assert r.status_code == 200, r.text
        return r.json()


@contextlib.contextmanager
def serve(app):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until = time.monotonic() + 15
    while not server.started and time.monotonic() < until:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


FACT = "Husk, at mit testprojekt hedder Solsikke"
QUESTION = "Hvad hedder mit testprojekt?"

with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / "memory.db")
    os.environ.update({"KALIV_AGENT3_MEMORY_DB": path, "KALIV_AGENT3_MEMORY_STORE": "legacy",
                       "KALIV_MEMORY4_WRITE_ENABLED": "1", "KALIV_MEMORY4_CONTEXT_ENABLED": "1"})
    for name in ("KALIV_MEMORY4_WRITE_INDEXED_PROTECTED", "KALIV_MEMORY4_SEMANTIC_ENABLED"):
        os.environ.pop(name, None)

    print("remember, and recall in a new conversation")
    with Rig() as rig:
        ticket = rig.prepare(FACT, "chat:0")
        check(ticket and rig.ask(QUESTION)["context"] == "" and MemoryStore(path).list() == [],
              "a proposal stores nothing: this is where a revoked device stops")
        check(rig.commit("0" * 32).status_code == 409, "an unknown ticket stores nothing")
    with Rig() as rig:
        check(rig.commit(ticket).status_code == 409 and rig.ask(QUESTION)["context"] == "",
              "a proposal does not survive a restart")
        receipt = rig.say(FACT, "chat:1")
        check(receipt["created_count"] == 1, "the user's own statement is stored", receipt)
        first_id = receipt["created_ids"][0]
        got = rig.ask(QUESTION)
        check("Solsikke" in got["context"] and got["receipt"]["included_ids"] == [first_id],
              "a request without any history gets it back, by id", got)
        check(rig.ask("Hvad er hovedstaden i Peru?")["context"] == "", "an unrelated question does not")
        cloud = rig.ask(QUESTION, "cloud")
        check(cloud["context"] == "" and cloud["receipt"]["included_ids"] == [], "the cloud never gets it", cloud)

    print("restart")
    with Rig() as rig:
        check("Solsikke" in rig.ask(QUESTION)["context"], "recalled after a restart")
        again = rig.say(FACT, "chat:2")
        check(again["created_count"] == 0 and again["deduped_count"] == 1, "said again: still one record", again)

    print("correct")
    store = MemoryStore(path)
    corrected = store.correct(first_id, value="Mit testprojekt hedder Kornblomst")
    store.close()
    with Rig() as rig:
        got = rig.ask(QUESTION)
        check("Kornblomst" in got["context"] and "Solsikke" not in got["context"]
              and got["receipt"]["included_ids"] == [corrected.id], "only the current version is eligible", got)

    print("forget")
    store = MemoryStore(path)
    store.delete(corrected.id)
    store.close()
    with Rig() as rig:
        got = rig.ask(QUESTION)
        check(got["context"] == "" and got["receipt"]["included_ids"] == [], "nothing after a restart", got)

    # KNOWN GAPS, for U2-M1c (#2655). These assert what is true TODAY, so that closing one turns
    # this test red and the line is changed with it. None of them puts a forgotten value in a context
    # by itself, but "forgotten" must not be claimed while they stand.
    print("known gaps in forget (U2-M1c)")
    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT lifecycle_status, value FROM agent_memories ORDER BY created_at").fetchall()
    conn.close()
    check(rows == [("superseded", FACT), ("deleted", "")],
          "GAP: forgetting the current version keeps the text of the one it replaced", rows)
    raw = b"".join(p.read_bytes() for p in Path(tmp).glob("memory.db*"))
    # Whether SQLite overwrites erased text is a build option (on in Ubuntu's, off in others), and
    # the store does not ask for it. So the outcome is the build's, not the store's.
    conn = sqlite3.connect(":memory:")
    overwrites = conn.execute("PRAGMA secure_delete").fetchone()[0] != 0
    conn.close()
    check((b"Kornblomst" in raw) == (not overwrites),
          f"GAP: the erased value is left in the file unless SQLite's build overwrites it (here: {overwrites})")
    with Rig() as rig:
        rig.say(FACT, "chat:1")
        check("Solsikke" in rig.ask(QUESTION)["context"], "GAP: the same completed turn, sent again, remembers it again")

    # P2.1b on 9d65fa21: a caller that stopped waiting for a commit knows nothing about it. A real
    # server and a second connection that holds the real database's write lock.
    print("a commit whose answer never came")
    path = str(Path(tmp) / "settle.db")
    os.environ["KALIV_AGENT3_MEMORY_DB"] = path
    with Rig() as rig, serve(rig.app) as base:
        def post(step, ticket, wait):
            """The status, or None when no answer came in time."""
            try:
                r = httpx.post(f"{base}/experimental/memory4/{step}", json={"ticket": ticket}, timeout=wait)
                return r.status_code, r.json()
            except httpx.TimeoutException:
                return None

        def stored():
            store = MemoryStore(path)
            try:
                return len(store.list())
            finally:
                store.close()

        ticket = rig.prepare(FACT, "chat:late")
        blocker = sqlite3.connect(path, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        check(post("commit-prepared-turn", ticket, 0.3) is None, "the commit does not answer in time")
        check(post("settle-prepared-turn", ticket, 0.3) is None, "nor is it said to be over while it can still be stored")
        blocker.execute("ROLLBACK")
        blocker.close()
        said = post("settle-prepared-turn", ticket, 10)
        now = stored()
        check(said == (200, {"schema": "kaliv-memory-settled-turn/v1", "ticket": ticket}), "over, and said so", said)
        check(now == 1, "it WAS stored after the caller gave up: a timeout proves nothing", now)
        time.sleep(0.3)
        check(stored() == now, "nothing more after that answer")

        ticket = rig.prepare("Husk, at min testkat hedder Mis", "chat:never")
        check(post("settle-prepared-turn", ticket, 5)[0] == 200, "a proposal not yet taken is dropped")
        check(post("commit-prepared-turn", ticket, 5)[0] == 409 and stored() == now, "so a commit that arrives late stores nothing")
        ticket = rig.prepare(FACT, "chat:once")
        check([post("commit-prepared-turn", ticket, 5)[0] for _ in range(2)] == [200, 409], "a ticket works once")

    # The real store's commit blocks the whole worker, so above no route could have answered early
    # anyway. Here the store does not block, and only the route's own waiting holds the answer back.
    print("a store that does not block the worker")
    begun, let_go = threading.Event(), threading.Event()

    async def slow_commit(candidates):
        begun.set()
        while not let_go.is_set():
            await asyncio.sleep(0.01)
        return DurableCandidateWrite(considered_count=1, created_ids=("m1",), superseded_ids=(), superseding_ids=(),
                                     deduped_ids=(), skipped_count=0, replayed=False, sent_to_store=True)

    app = FastAPI()
    app.include_router(build_memory4_write_router(MemoryCompletedTurnWriteService(extract=scripted, commit=slow_commit)))
    with serve(app) as base, httpx.Client(base_url=f"{base}/experimental/memory4", timeout=10) as http:
        def ticket_for(ref):
            r = http.post("/prepare-completed-turn", json={"user_text": FACT, "assistant_text": "Okay.", "source_ref": ref})
            return r.json()["ticket"]

        ticket, other = ticket_for("chat:slow"), ticket_for("chat:other")
        committing = threading.Thread(target=lambda: httpx.post(
            f"{base}/experimental/memory4/commit-prepared-turn", json={"ticket": ticket}, timeout=10))
        committing.start()
        check(begun.wait(5), "the commit is under way")
        check(http.post("/settle-prepared-turn", json={"ticket": other}).status_code == 200,
              "the worker answers about another ticket meanwhile")
        try:
            http.post("/settle-prepared-turn", json={"ticket": ticket}, timeout=0.5)
            early = True
        except httpx.TimeoutException:
            early = False
        check(not early, "but not about the one being stored")
        let_go.set()
        committing.join(10)
        check(http.post("/settle-prepared-turn", json={"ticket": ticket}).status_code == 200, "until it is over")

    print("tickets")
    now = [0.0]
    turns = PreparedTurns(clock=lambda: now[0])
    old = turns.keep(("a",))
    now[0] = 60.0
    check(turns.take(old) is None, "not after 60 seconds")
    turns.keep(("b",))
    now[0] = 121.0
    turns.purge()
    check(not turns._waiting, "an expired proposal is not kept in memory")
    kept = [turns.keep((i,)) for i in range(33)]
    check(len(turns._waiting) == 32 and turns.take(kept[0]) is None and turns.take(kept[32]) == (32,), "at most 32; the oldest goes")

    async def waits_for_the_storing():
        asked = asyncio.create_task(turns.settle(kept[32]))
        await asyncio.sleep(0.1)
        early = asked.done()
        turns.stored(kept[32])
        await asyncio.wait_for(asked, 5)
        return early
    check(asyncio.run(waits_for_the_storing()) is False, "a ticket being stored is waited for, also by a store that does not block")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
