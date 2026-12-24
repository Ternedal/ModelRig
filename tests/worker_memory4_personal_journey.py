"""U2-M1 (#2655): remember -> new chat -> restart -> correct -> forget, on the real store.

Every step goes through the mounted worker routes the backend calls, and every "restart" closes
the app and opens a new one on the same file. What is asserted is the context the model would
get, never a model's words. The extractor is scripted; the fact is synthetic.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agent3.memory import MemoryStore  # noqa: E402
from app.memory import MemoryCandidateExtractor  # noqa: E402
from app.memory.context_mount import close_memory4_context, mount_memory4_context  # noqa: E402
from app.memory.write_mount import close_memory4_write, mount_memory4_write  # noqa: E402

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

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
