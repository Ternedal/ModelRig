"""U2-M1c-2 (#2655): see, correct and forget what is remembered, through the mounted worker routes.

The same steps on the plain store, the encrypted one and the encrypted one with its exact-match
index. The extractor is scripted; every fact is synthetic.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import http.client
import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
import own_rig  # noqa: E402,F401  before the worker: it must not find the files of a real rig

import httpx  # noqa: E402
import uvicorn  # noqa: E402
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


class Served(Rig):
    """The routes behind a real server, with proposals that can be held back."""

    def __enter__(self):
        self.go, self.entered, self.begun = threading.Event(), threading.Event(), 0
        self.go.set()

        async def slow(turn):
            self.begun += 1
            while not self.go.is_set():
                await asyncio.sleep(0.005)
            return await scripted(turn)

        def entered(_request):  # the first thing a route does
            self.entered.set()
            return True

        self.app = FastAPI()
        assert mount_memory4_write(self.app, extract_candidates=slow, protected_provider_factory=Provider, loopback_allowed=entered)
        self.listening = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.listening.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="error", lifespan="off"))
        self.running = threading.Thread(target=self.server.run, kwargs={"sockets": [self.listening]}, daemon=True)
        self.running.start()
        self.http = httpx.Client(base_url=self.url, timeout=20, trust_env=False)
        return self

    def __exit__(self, *_exc):
        self.go.set()
        self.http.close()
        self.server.should_exit = True
        self.running.join(20)
        close_memory4_write(self.app)

    def send(self, route, body, hold):
        """Begins a turn, with its proposal or the end of its body held back; the result lets go and gives the answer."""
        raw, begun = json.dumps(body).encode(), self.begun
        self.entered.clear()
        connection = http.client.HTTPConnection("127.0.0.1", self.listening.getsockname()[1], timeout=20)
        connection.putrequest("POST", BASE + route)
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(len(raw)))
        if hold == "proposal":
            self.go.clear()
            connection.endheaders(raw)
            until = time.monotonic() + 10
            while self.begun == begun and time.monotonic() < until:
                time.sleep(0.005)
            assert self.begun == begun + 1
        else:
            connection.endheaders(raw[:-5])
            assert self.entered.wait(10)

        def answer():
            if hold == "proposal":
                self.go.set()
            else:
                assert self.begun == begun
                connection.send(raw[-5:])
            got = connection.getresponse()
            result = got.status, json.loads(got.read())
            connection.close()
            return result

        return answer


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
                check(not public["can_correct"] and public["can_forget"] and rig.change(public, ROSE)["outcome"] == "refused",
                      "a public one is shown, and says that it can be forgotten but not corrected", public)
                check(rig.change(public, None)["outcome"] == "done" and not [m for m in rig.seen() if m["id"] == "open"]
                      and rig.change(public, None)["outcome"] == "gone", "it is forgotten")
            check(all(b"offentlig" not in f.read_bytes() for f in path.parent.iterdir() if f.is_file()), "and gone from the files")
            conn = sqlite3.connect(path)
            left = conn.execute("SELECT subject,predicate,value,lifecycle_status,protection_state FROM agent_memories WHERE id='open'").fetchone()
            conn.close()
            check(left == ("", "", "", "deleted", "plaintext"), "a tombstone without content is left", left)
            check(add(path, kind, value="efter den offentlige") is not None, "and the store takes new memories after it")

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

    # The worker alone, over real connections: no backend in front of it that compares or counts.
    print("the same while the turn is still being read, by either route")
    TURN = {"assistant_text": "Okay.", "source_ref": "chat:held"}
    for route in ("prepare-completed-turn", "commit-completed-turn"):
        for what in ("proposal", "body"):
            for name in ("forget", "correct"):
                case = f"{route}, its {what} is late, {name}"
                with Served() as rig:
                    said = f"Husk, at mit ord er {name}"
                    check(rig.say(said, "chat:1").status_code == 200, f"{case}: something is remembered")
                    [old] = [m for m in rig.seen() if m["value"] == said]
                    sent = rig.send(route, {"user_text": said, **TURN}, hold=what)
                    changed = rig.change(old, None if name == "forget" else "Husk noget andet")["outcome"]
                    status, body = sent()
                    if route.startswith("prepare"):
                        assert status == 200, (status, body)
                        status = rig.post("commit-prepared-turn", ticket=body["ticket"]).status_code
                    check(changed == "done" and status == (409 if route.startswith("prepare") else 503) and said not in [m["value"] for m in rig.seen()],
                          f"{case}: it is refused, and does not come back", status)
                    later = rig.post(route, user_text=said, **{**TURN, "source_ref": "chat:later"})
                    if route.startswith("prepare"):
                        later = rig.post("commit-prepared-turn", ticket=later.json()["ticket"])
                    check(later.status_code == 200 and said in [m["value"] for m in rig.seen()], f"{case}: said again, it is new", later.text)
                    for m in rig.seen():
                        rig.change(m, None)

    print("four turns are read at once, also when their callers no longer wait")
    for route in ("prepare-completed-turn", "commit-completed-turn"):
        with Served() as rig:
            rig.go.clear()

            callers = []
            for n in range(4):
                raw = json.dumps({"user_text": f"ord {n}", **TURN}).encode()
                caller = http.client.HTTPConnection("127.0.0.1", rig.listening.getsockname()[1], timeout=20)
                caller.request("POST", BASE + route, raw, {"Content-Type": "application/json"})
                callers.append(caller)
            until = time.monotonic() + 10
            while rig.begun < 4 and time.monotonic() < until:
                time.sleep(0.01)
            for caller in callers:  # each is being read, and now its caller leaves
                caller.close()
            time.sleep(0.3)
            refused = [rig.post(r, user_text="ord", **TURN).status_code for r in ("prepare-completed-turn", "commit-completed-turn")]
            check((rig.begun, refused) == (4, [503, 503]), f"{route}: four are read, and no fifth", (rig.begun, refused))
            rig.go.set()
            until = time.monotonic() + 10
            while (code := rig.post(route, user_text="ord", **TURN).status_code) == 503 and time.monotonic() < until:
                time.sleep(0.02)
            check(code == 200, f"{route}: then there is room again", code)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
