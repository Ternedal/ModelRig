"""U2-M1c-2 (#2655): see, correct and forget what is remembered, through the mounted worker routes.

The same steps on the plain store, the encrypted one and the encrypted one with its exact-match
index. The extractor is scripted; every fact is synthetic.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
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
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agent3.memory import MemoryStore  # noqa: E402
from app.agent3.memory_protected_lookup import ProtectedMemoryVerbatimLookupMigrator  # noqa: E402
from app.agent3.memory_protected_writer import MemoryWriteAccess, ProtectedMemoryWriter  # noqa: E402
from app.agent3.memory_protection import KEY_SCOPE_CURRENT_USER, MemoryProtectionCodec  # noqa: E402
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402
from app.memory import MemoryCandidateExtractor  # noqa: E402
from app.memory.context_mount import close_memory4_context, mount_memory4_context  # noqa: E402
from app.memory.manage import MemoryChange, MemoryManager, plain_substrate, protected_substrate  # noqa: E402
from app.memory.write_mount import close_memory4_write, mount_memory4_write  # noqa: E402

passed = failed = 0
BASE = "/experimental/memory4/"


def check(condition, name, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name} {detail}")


class Provider:
    """Test-only reversible provider."""
    provider_id = "test-manage-aead-v1"
    key_scope = KEY_SCOPE_CURRENT_USER
    key = b"manage-test-key"

    def _pad(self, entropy, size):
        out, n = b"", 0
        while len(out) < size:
            out += hmac.new(self.key, entropy + n.to_bytes(4, "big"), hashlib.sha256).digest()
            n += 1
        return out[:size]

    def protect(self, plaintext, *, entropy):
        body = bytes(a ^ b for a, b in zip(plaintext, self._pad(entropy, len(plaintext))))
        return hmac.new(self.key, entropy + body, hashlib.sha256).digest() + body

    def unprotect(self, ciphertext, *, entropy):
        body = ciphertext[32:]
        assert hmac.compare_digest(ciphertext[:32], hmac.new(self.key, entropy + body, hashlib.sha256).digest())
        return bytes(a ^ b for a, b in zip(body, self._pad(entropy, len(body))))


async def _propose(turn):
    return json.dumps({"schema": "kaliv-memory-candidates/v1", "candidates": [{
        "subject": "user", "predicate": "statement", "value": turn.user_text, "kind": "note",
        "sensitivity": "private", "source_type": "user_explicit", "confidence": 1.0,
        "evidence": turn.user_text}]})


scripted = MemoryCandidateExtractor(extract=_propose).extract


class Rig:
    loopback = True

    def __enter__(self):
        self.app = FastAPI()
        assert mount_memory4_write(self.app, extract_candidates=scripted, protected_provider_factory=Provider,
                                   loopback_allowed=lambda _r: self.loopback)
        assert mount_memory4_context(self.app, protected_provider_factory=Provider, loopback_allowed=lambda _r: True)
        self.http = TestClient(self.app)
        return self

    def __exit__(self, *_exc):
        self.http.close()
        close_memory4_context(self.app)
        close_memory4_write(self.app)

    def post(self, step, **body):
        return self.http.post(BASE + step, json=body)

    def say(self, text, ref):
        ticket = self.post("prepare-completed-turn", user_text=text, assistant_text="Okay.", source_ref=ref).json()["ticket"]
        return self.post("commit-prepared-turn", ticket=ticket)

    def page(self, limit=50, cursor=""):
        r = self.post("list-memories", limit=limit, cursor=cursor)
        assert r.status_code == 200, r.text
        assert set(r.json()) == {"schema", "memories", "next_cursor"} and r.json()["schema"] == "kaliv-memory-page/v1"
        return r.json()

    def seen(self):
        return self.page()["memories"]

    def change(self, memory, value):
        r = self.post("prepare-memory-change", memory_id=memory["id"], version=memory["version"], value=value)
        assert r.status_code == 200, r.text
        r = self.post("commit-memory-change", ticket=r.json()["ticket"])
        assert r.status_code == 200, r.text
        assert set(r.json()) == {"schema", "outcome", "memory"} and r.json()["schema"] == "kaliv-memory-change/v1"
        return r.json()

    def ask(self, query):
        return self.post("context-for-turn", query=query, target="local", subjects=[], max_results=12,
                         max_context_chars=12000).json()["context"]


def codec():
    return MemoryProtectionCodec(Provider())


def prepare_store(path, kind):
    MemoryStore(str(path)).close()
    if kind != "legacy":
        MemoryProtectionMigrator(path, codec()).migrate()
    if kind == "indexed":
        assert ProtectedMemoryVerbatimLookupMigrator(path, codec()).migrate().complete
    os.environ["KALIV_AGENT3_MEMORY_DB"] = str(path)
    os.environ["KALIV_AGENT3_MEMORY_STORE"] = "legacy" if kind == "legacy" else "protected"
    os.environ["KALIV_MEMORY4_WRITE_INDEXED_PROTECTED"] = "1" if kind == "indexed" else "0"


def add(path, kind, **fields):
    fields = {"subject": "user", "predicate": "p", "source_ref": None, **fields}
    if kind == "legacy":
        store = MemoryStore(str(path))
        made = store.create(**fields)
    else:
        store = ProtectedMemoryWriter(path, codec())
        made = store.create(access=MemoryWriteAccess.LOCAL_MANAGEMENT, **fields)
    store.close()
    return made


os.environ.update({"KALIV_MEMORY4_WRITE_ENABLED": "1", "KALIV_MEMORY4_CONTEXT_ENABLED": "1"})
os.environ.pop("KALIV_MEMORY4_SEMANTIC_ENABLED", None)
SOL, KORN, ROSE = ("Husk, at mit testprojekt hedder " + n for n in ("Solsikke", "Kornblomst", "Rosenbusk"))
ASK = "Hvad hedder mit testprojekt?"

with tempfile.TemporaryDirectory() as tmp:
    print("off")
    prepare_store(Path(tmp) / "off.db", "legacy")
    for value in (None, "", "0", "true", " 1", "1 "):
        os.environ.pop("KALIV_PERSONAL_MEMORY_API", None)
        if value is not None:
            os.environ["KALIV_PERSONAL_MEMORY_API"] = value
        with Rig() as rig:
            codes = [rig.post(step).status_code for step in ("list-memories", "prepare-memory-change", "commit-memory-change")]
            check(codes == [404] * 3 and rig.say(SOL, "chat:off").status_code == 200, f"not there with {value!r}", codes)
    os.environ["KALIV_PERSONAL_MEMORY_API"] = "1"

    for kind in ("legacy", "protected", "indexed"):
        print(kind)
        path = Path(tmp) / f"{kind}.db"
        prepare_store(path, kind)
        with Rig() as rig:
            check(rig.page() == {"schema": "kaliv-memory-page/v1", "memories": [], "next_cursor": ""}, "nothing yet")
            assert rig.say(SOL, "chat:1").status_code == 200
            [sol] = rig.seen()
            check(sol["value"] == SOL and sol["can_correct"] and sol["can_forget"] and sol["source_type"] == "user_explicit"
                  and set(sol) == {"id", "version", "subject", "predicate", "value", "kind", "review_status", "source_type",
                                   "created_at", "updated_at", "expires_at", "can_correct", "can_forget"},
                  "what was said is shown, without where it came from", sol)

            done = rig.change(sol, "  " + KORN + " ")
            [korn] = rig.seen()
            check(done == {"schema": "kaliv-memory-change/v1", "outcome": "done", "memory": korn} and korn["value"] == KORN
                  and korn["id"] != sol["id"], "corrected, and the answer is the memory as it is now", done)
            check("Kornblomst" in rig.ask(ASK) and "Solsikke" not in rig.ask(ASK), "the model gets the correction only")
            # The index used to go stale here, and every later turn was then refused.
            again = rig.say(KORN, "chat:2")
            check(again.status_code == 200 and again.json()["deduped_count"] == 1, "said again, the corrected one is known", again.text)
            other = rig.say("Husk, at min testkat hedder Misser", "chat:3")
            check(other.status_code == 200 and other.json()["created_count"] == 1, "later turns are still remembered", other.text)
            cat = next(m for m in rig.seen() if "Misser" in m["value"])

            conn = sqlite3.connect(path)  # as if both were stored within one tick of the clock
            conn.execute("UPDATE agent_memories SET updated_at=? WHERE id=?", (sol["updated_at"], sol["id"]))
            conn.commit()
            conn.close()
            check([rig.change(sol, v)["outcome"] for v in (ROSE, None)] == ["changed"] * 2 and len(rig.seen()) == 2,
                  "the version it replaced can be neither corrected nor forgotten by itself")
            stale = {**korn, "version": sol["version"]}
            check([rig.change(stale, v)["outcome"] for v in (ROSE, None)] == ["changed"] * 2 and korn in rig.seen(),
                  "a memory that has changed since it was seen is left alone")
            check(rig.change({**korn, "id": "nobody"}, None) == {"schema": "kaliv-memory-change/v1", "outcome": "gone", "memory": None},
                  "an unknown one is gone")

            check(rig.change(korn, None)["outcome"] == "done" and rig.seen() == [cat] and "Kornblomst" not in rig.ask(ASK)
                  and "Solsikke" not in rig.ask(ASK),
                  "forgotten: not shown, and not given to the model")
            check([rig.change(korn, v)["outcome"] for v in (None, ROSE)] == ["gone"] * 2, "asked again, it is gone")
            conn = sqlite3.connect(path)
            left = conn.execute("SELECT count(*) FROM agent_memories WHERE lifecycle_status='deleted' AND subject='' AND value=''").fetchone()[0]
            conn.close()
            check(left == 2, "the version it replaced is erased with it", left)
            back = rig.say(SOL, "chat:4")
            check(back.status_code == 200 and back.json()["created_count"] == 1, "and memory still works after a forget", back.text)

        print(kind + ": what is not shown or cannot be changed")
        secret = add(path, kind, value="hemmelig", sensitivity="secret")
        old = add(path, kind, value="udløbet", sensitivity="private", expires_at=time.time() - 5)
        until = time.time() + 5000
        kept = add(path, kind, value="til på torsdag", sensitivity="private", expires_at=until)
        with Rig() as rig:
            by_value = {m["value"]: m for m in rig.seen()}
            check("hemmelig" not in by_value, "a secret is not shown")
            as_seen = {"id": secret.id, "version": repr(secret.updated_at)}
            check([rig.change(as_seen, v)["outcome"] for v in (ROSE, None)] == ["gone"] * 2, "nor changed, even by its id")
            conn = sqlite3.connect(path)
            check(conn.execute("SELECT lifecycle_status FROM agent_memories WHERE id=?", (secret.id,)).fetchone()[0] == "active",
                  "it is still there")
            conn.close()
            expired = by_value["udløbet"]
            check(not expired["can_correct"] and expired["can_forget"] and rig.change(expired, ROSE)["outcome"] == "refused",
                  "an expired one is shown, but a correction does not bring it back")
            check(rig.change(expired, None)["outcome"] == "done", "and it can be forgotten")
            check(rig.change(by_value["til på torsdag"], "til på fredag")["memory"]["expires_at"] == until,
                  "a correction does not make a memory last longer")

        if kind != "legacy":
            # A public row from before the store was encrypted.
            conn = sqlite3.connect(path)
            conn.execute("INSERT INTO agent_memories(id,subject,predicate,value,kind,sensitivity,source_type,confidence,"
                         "review_status,lifecycle_status,created_at,updated_at,schema_version) "
                         "VALUES('open','user','p','offentlig','note','public','user_explicit',1.0,'confirmed','active',5.0,5.0,1)")
            conn.commit()
            conn.close()
            with Rig() as rig:
                public = next(m for m in rig.seen() if m["id"] == "open")
                check(not public["can_correct"] and not public["can_forget"]
                      and [rig.change(public, v)["outcome"] for v in (ROSE, None)] == ["refused"] * 2,
                      "a public one is shown, and says that it cannot be changed here", public)

        print(kind + ": corrected by someone else while it is being changed")
        for value in (None, ROSE):
            mine = add(path, kind, value="før")
            store = MemoryStore(str(path)) if kind == "legacy" else ProtectedMemoryWriter(path, codec())
            whole = plain_substrate(store) if kind == "legacy" else protected_substrate(store)

            def get_then_corrected(memory_id, first):
                """What was read is out of date before it is used, and the clock does not show it."""
                seen = whole.get(memory_id)
                if first[0]:
                    first[0] = False
                    whole.correct(memory_id, expected_updated_at=mine.updated_at, value="efter")
                    conn = sqlite3.connect(path)
                    conn.execute("UPDATE agent_memories SET updated_at=? WHERE id=?", (mine.updated_at, memory_id))
                    conn.commit()
                    conn.close()
                return seen

            raced = MemoryManager(dataclasses.replace(whole, get=lambda i, first=[True]: get_then_corrected(i, first)))
            result = raced.apply(MemoryChange(mine.id, mine.updated_at, value))
            conn = sqlite3.connect(path)
            states = dict(conn.execute("SELECT id,lifecycle_status FROM agent_memories WHERE id=? OR supersedes_id=?", (mine.id, mine.id)))
            conn.close()
            check(result == {"outcome": "changed", "memory": None} and states.pop(mine.id) == "superseded"
                  and list(states.values()) == ["active"], "said to be changed, and neither version is touched", (value, result))
            store.close()

        if kind == "indexed":
            print("indexed: a correction that fails in the index")
            with Rig() as rig:
                rig.say("Husk, at min testcykel er blå", "chat:bike")
                bike = next(m for m in rig.seen() if "testcykel" in m["value"])
                before = rig.seen()

                def index():
                    conn = sqlite3.connect(path)
                    try:
                        return sorted(conn.execute("SELECT memory_id,value_hmac FROM agent_memory_protected_verbatim_lookup"))
                    finally:
                        conn.close()

                def trigger(sql):
                    conn = sqlite3.connect(path)
                    conn.execute(sql)
                    conn.commit()
                    conn.close()

                fingerprints = index()
                trigger("CREATE TRIGGER no_index BEFORE INSERT ON agent_memory_protected_verbatim_lookup "
                        "BEGIN SELECT RAISE(ABORT,'no'); END")
                t = rig.post("prepare-memory-change", memory_id=bike["id"], version=bike["version"], value="grøn").json()["ticket"]
                check(rig.post("commit-memory-change", ticket=t).status_code == 503 and rig.seen() == before
                      and index() == fingerprints and any(i == bike["id"] for i, _ in fingerprints),
                      "neither the memory nor the index is changed")
                trigger("DROP TRIGGER no_index")
                again = rig.say("Husk, at min testcykel er blå", "chat:bike2")
                check(again.status_code == 200 and again.json()["deduped_count"] == 1, "and later turns are remembered", again.text)
                check(rig.change(bike, "grøn")["outcome"] == "done", "the same correction goes through afterwards")

        print(kind + ": pages")
        same = time.time()
        for n in range(5):
            made = add(path, kind, value=f"side {n}")
            conn = sqlite3.connect(path)  # the same moment: only the id tells them apart
            conn.execute("UPDATE agent_memories SET updated_at=? WHERE id=?", (same, made.id))
            conn.commit()
            conn.close()
        with Rig() as rig:
            everything, cursor, pages = [], "", 0
            while True:
                page = rig.page(2, cursor)
                everything += page["memories"]
                pages += 1
                if not (cursor := page["next_cursor"]):
                    break
            check(everything == rig.seen() and len({m["id"] for m in everything}) == len(everything) > 6
                  and pages == (len(everything) + 1) // 2, "every memory once, page by page", (pages, len(everything)))

    print("tickets")
    path = Path(tmp) / "tickets.db"
    prepare_store(path, "legacy")
    with Rig() as rig:
        rig.say(SOL, "chat:1")
        [sol] = rig.seen()

        def ticket(value):
            return rig.post("prepare-memory-change", memory_id=sol["id"], version=sol["version"], value=value).json()["ticket"]

        t = ticket(None)
        check(rig.seen() == [sol], "a prepared change changes nothing: this is where a revoked device stops")
        check(rig.post("settle-prepared-turn", ticket=t).json()["ticket"] == t
              and rig.post("commit-memory-change", ticket=t).status_code == 409 and rig.seen() == [sol],
              "once settled, a late commit changes nothing")
        check(rig.post("commit-prepared-turn", ticket=ticket(None)).status_code == 409 and rig.seen() == [sol],
              "a change is not stored as a turn")
        turn = rig.post("prepare-completed-turn", user_text=ROSE, assistant_text="Okay.", source_ref="chat:9").json()["ticket"]
        check(rig.post("commit-memory-change", ticket=turn).status_code == 409 and rig.seen() == [sol],
              "nor a turn carried out as a change")
        blocker = sqlite3.connect(path, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        t, answers = ticket(KORN), []
        commit = threading.Thread(target=lambda: answers.append(("commit", rig.post("commit-memory-change", ticket=t).json()["outcome"])))
        commit.start()
        time.sleep(0.3)
        def settling():
            answers.append(("settle", rig.post("settle-prepared-turn", ticket=t).status_code))
            answers.append(("then", [m["value"] for m in rig.seen()]))

        settle = threading.Thread(target=settling)
        settle.start()
        time.sleep(0.3)
        check(answers == [], "a change under way is not said to be over", answers)
        blocker.execute("ROLLBACK")
        blocker.close()
        commit.join(10)
        settle.join(10)
        check(dict(answers) == {"commit": "done", "settle": 200, "then": [KORN]}, "it is over when it is stored", answers)

        print("requests that are not one")
        good = {"memory_id": sol["id"], "version": sol["version"], "value": "x"}
        bad = [{**good, "value": ""}, {**good, "value": "  "}, {**good, "value": "x" * 4001}, {**good, "value": 5},
               {k: v for k, v in good.items() if k != "value"}, {**good, "version": "nan"}, {**good, "version": "01.5"},
               {**good, "version": "x"}, {**good, "memory_id": " a"}, {**good, "device": "d"}]
        codes = [rig.post("prepare-memory-change", **b).status_code for b in bad]
        check(codes == [422] * len(bad), "a change", codes)
        pages = [{"limit": 0, "cursor": ""}, {"limit": 51, "cursor": ""}, {"limit": True, "cursor": ""}, {"limit": 5},
                 {"limit": 5, "cursor": "x"}, {"limit": 5, "cursor": "1.0"}, {"limit": 5, "cursor": "1.0:"}, {"limit": 5, "cursor": "inf:a"}]
        codes = [rig.post("list-memories", **b).status_code for b in pages]
        check(codes == [422] * len(pages), "a page", codes)
        check(rig.post("prepare-memory-change", **{**good, "value": "x" * 4000}).status_code == 200, "the longest correction")
        rig.loopback = False
        t = "0" * 32
        codes = [rig.post("list-memories", limit=5, cursor="").status_code, rig.post("prepare-memory-change", **good).status_code,
                 rig.post("commit-memory-change", ticket=t).status_code]
        check(codes == [403] * 3, "only from this machine", codes)

    # A turn from before a correction or a forgetting, stored after it (U2-M1d). It holds for each
    # store, because it is decided before the store is asked.
    print("what was taken away does not come back by an earlier turn")
    for name in ("forget", "correct"):
        with Rig() as rig:
            said = f"Husk, at mit ord er {name}"
            check(rig.say(said, f"chat:{name}1").status_code == 200, f"{name}: something is remembered")
            old = next(m for m in rig.seen() if m["value"] == said)
            late = rig.post("prepare-completed-turn", user_text=said, assistant_text="Okay.", source_ref=f"chat:{name}2").json()["ticket"]
            check(rig.change(old, None if name == "forget" else "Husk noget andet")["outcome"] == "done", f"{name}: it is changed")
            code = rig.post("commit-prepared-turn", ticket=late).status_code
            check(code == 409 and said not in [m["value"] for m in rig.seen()], f"{name}: the turn from before it is refused", code)
            check(rig.post("settle-prepared-turn", ticket=late).status_code == 200, f"{name}: and is over")
            check(rig.say(said, f"chat:{name}3").status_code == 200 and said in [m["value"] for m in rig.seen()], f"{name}: said again, it is new")
            rig.change(next(m for m in rig.seen() if m["value"] == said), None)

    print("only so many turns are read at once, also for a caller that no longer waits")
    from app.memory import write_api

    async def together():
        begun, go = [], asyncio.Event()

        async def slow(turn):
            begun.append(turn.source_ref)
            await go.wait()
            return await scripted(turn)

        app = FastAPI()
        assert mount_memory4_write(app, extract_candidates=slow, protected_provider_factory=Provider, loopback_allowed=lambda _r: True)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://rig") as http:
                def turn(n):
                    return http.post(BASE + "prepare-completed-turn", json={"user_text": f"ord {n}", "assistant_text": "Okay.", "source_ref": f"chat:t{n}"})
                most = write_api.MAX_TURNS_BEING_READ
                held = [asyncio.create_task(turn(n)) for n in range(most)]
                while len(begun) < most:
                    await asyncio.sleep(0.01)
                refused = await turn(most)
                direct = await http.post(BASE + "commit-completed-turn", json={"user_text": "ord", "assistant_text": "Okay.", "source_ref": "chat:d"})
                go.set()
                done = [r.status_code for r in await asyncio.gather(*held)]
                return refused.status_code, direct.status_code, len(begun), done, (await turn(most + 1)).status_code
        finally:
            close_memory4_write(app)

    got = asyncio.run(asyncio.wait_for(together(), 30))
    check(got == (503, 503, write_api.MAX_TURNS_BEING_READ, [200] * write_api.MAX_TURNS_BEING_READ, 200), "one more is refused, and then there is room", got)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
