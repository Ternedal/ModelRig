#!/usr/bin/env python3
"""Personal memory has one way in (U2-M1e): Agent 3 neither shows, changes nor plans with it.

Mounted as app/entrypoint.py does it: the writer, the reader, Agent 3. The model is not asked; what
the planner would have been told is written down instead.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
import own_rig  # noqa: E402,F401  before the worker: it must not find the files of a real rig

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.agent3.planner as planner  # noqa: E402
from app.agent3.memory import MemoryStore  # noqa: E402
from app.agent3.production_mount import _AGENT3_FILES, close_agent3, mount_agent3  # noqa: E402
from app.agent3.memory_protection import KEY_SCOPE_CURRENT_USER, MemoryProtectionCodec  # noqa: E402
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402
from app.agent3.memory_protected_lookup import ProtectedMemoryVerbatimLookupMigrator  # noqa: E402
from app.memory.context_mount import close_memory4_context, mount_memory4_context  # noqa: E402
from app import backup  # noqa: E402
from app.memory import ownership  # noqa: E402
from app.memory.ownership import AGENT3, NEW, PERSONAL, UNKNOWN, NotAMemoryStore, claim, owner_of  # noqa: E402
from app.memory import MemoryCandidateExtractor  # noqa: E402
from app.memory.write_mount import close_memory4_write, mount_memory4_write  # noqa: E402

MEMORY = "/experimental/agent3/memory"
WRITE, READ, MANAGE = "KALIV_MEMORY4_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_PERSONAL_MEMORY_API"
passed = failed = 0
told = []


def check(ok, what, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {what}{'' if ok else f'  <- {seen}'}")


async def write_down(self, message, model=None, *, memory_context=""):
    told.append(memory_context)
    raise planner.PlannerError("not in this test")


planner.TypedPlanner.plan = write_down
planner.capability_probe.measure = lambda: {"rig_reachable": True, "worker_ready": True, "rag_ready": False}
WITHHELD = (409, "memory planning is not mounted", [])  # and not another 409: the reason is part of it


class Provider:
    """Not a cipher: it only makes the stored text another than the one that was written."""
    provider_id, key_scope = "test-one-way-in-v1", KEY_SCOPE_CURRENT_USER

    def protect(self, plaintext, *, entropy):
        return b"sealed" + bytes(b ^ 0x5A for b in plaintext)

    def unprotect(self, ciphertext, *, entropy):
        return bytes(b ^ 0x5A for b in ciphertext[6:])


def made(*more, encrypted=False):
    """The steps to a store by the code that makes them, not by the list that they are compared with."""
    folder = Path(tempfile.mkdtemp())
    MemoryStore(str(folder / "m.db")).close()
    if encrypted:
        codec = MemoryProtectionCodec(Provider())
        assert MemoryProtectionMigrator(folder / "m.db", codec).migrate().complete
        assert ProtectedMemoryVerbatimLookupMigrator(folder / "m.db", codec).migrate().complete
    with closing(sqlite3.connect(folder / "m.db")) as store:
        steps = [sql for [sql] in store.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type DESC")]
    shutil.rmtree(folder)
    return [*steps, *more]


def instead(steps, name, *new):
    """The same store with something else by the name of [name]."""
    kept = [step for step in steps if name not in step.split("(")[0] and f"ON {name}(" not in step]
    assert len(kept) < len(steps)
    return [*kept, *new]


LOOKUP, INDEXED, MIGRATED = "agent_memory_protected_verbatim_lookup", "agent_memory_protected_lookup_migrations", "agent_memory_protection_migrations"
TRIGGER = "CREATE TRIGGER t AFTER INSERT ON agent_memories BEGIN DELETE FROM agent_memories; END"


class Worker:
    def __init__(self, folder, *switches, store="legacy", name="memory.db"):
        self.db = Path(folder) / name
        for name in list(os.environ):
            if name.startswith(("KALIV_", "MODELRIG_")):
                del os.environ[name]
        os.environ.update({"KALIV_DATA_DIR": str(folder), "KALIV_AGENT3_MEMORY_DB": str(self.db), "KALIV_AGENT3_ENABLED": "1",
                           "KALIV_AGENT3_MEMORY_STORE": store, "KALIV_AGENT3_MEMORY_API_SECRET": "s" * 48,
                           **dict.fromkeys(switches, "1")})

    def __enter__(self):
        self.app = FastAPI()
        mount_memory4_write(self.app, extract_candidates=extract, loopback_allowed=lambda _r: True, protected_provider_factory=Provider)
        mount_memory4_context(self.app, loopback_allowed=lambda _r: True, protected_provider_factory=Provider)
        mount_agent3(self.app, protected_provider_factory=Provider)
        gate = self.app.state.agent3_orchestrator.executor.__self__.tools.GATE
        gate.enabled, gate.state_error = True, None  # or no plan gets as far as memory
        self.http = TestClient(self.app)
        return self

    def __exit__(self, *_exc):
        self.http.close()
        close_agent3(self.app)
        close_memory4_context(self.app)
        close_memory4_write(self.app)

    def routes(self):
        return [p for p in self.app.openapi()["paths"] if p.startswith(MEMORY)]

    def plan(self, use_memory=True, **more):
        told.clear()
        got = self.http.post("/experimental/agent3/plan", json={"message": "Hvad ved du om mig?", "use_memory": use_memory, **more})
        return got.status_code, got.json()["detail"], list(told)

    def closed(self, what):
        shown = self.http.get(MEMORY).status_code, self.http.post(MEMORY, json={}).status_code
        plans = self.plan(), self.plan(mode="cloud", cloud_ready=True, allow_private_cloud=True)
        check((self.routes(), shown, plans) == ([], (404, 404), (WITHHELD, WITHHELD)), f"{what}: Agent 3 has no way in", (self.routes(), shown, plans))
        check(self.plan(use_memory=False)[::2] == (422, [""]), f"{what}: and plans without memory as before", self.plan(use_memory=False))


    def recall(self, about):
        """What the model would be given for a question."""
        got = self.http.post("/experimental/memory4/context-for-turn", json={"query": about, "target": "local"})
        return got.json()["context"] if got.status_code == 200 else str(got.status_code) + got.text

    def says(self, text):
        """A person's own words, through the route the backend uses."""
        return self.http.post("/experimental/memory4/commit-completed-turn", json={"user_text": text, "assistant_text": "Okay.", "source_ref": "chat:1"}).status_code


async def _propose(turn):
    return json.dumps({"schema": "kaliv-memory-candidates/v1", "candidates": [{
        "subject": "user", "predicate": "statement", "value": turn.user_text, "kind": "note",
        "sensitivity": "private", "source_type": "user_explicit", "confidence": 1.0,
        "evidence": turn.user_text}]})


extract = MemoryCandidateExtractor(extract=_propose).extract


class Other:
    """The same worker in a process of its own."""

    def __init__(self, folder, *switches):
        self.process = subprocess.Popen([sys.executable, __file__, "worker", str(folder), *switches], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.started = self.read()

    def read(self):
        deadline = threading.Timer(60, self.process.kill)  # a worker that hangs ends the test, not CI
        deadline.start()
        try:
            while line := self.process.stdout.readline():
                if line.startswith("> "):
                    return json.loads(line[2:])
            return None
        finally:
            deadline.cancel()

    def ask(self, *what):
        self.process.stdin.write(json.dumps(what) + "\n")
        self.process.stdin.flush()
        return self.read()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.process.stdin.close()
        self.process.wait(20)


def as_worker(folder, *switches):
    def say(what):
        print("> " + json.dumps(what), flush=True)
    try:
        with Worker(folder, *switches) as worker:
            say({"routes": bool(worker.routes())})
            for line in sys.stdin:
                do, *more = json.loads(line)
                say(worker.plan() if do == "plan" else worker.says(*more))
    except RuntimeError as why:
        say({"refused": str(why)})


def old_personal(folder, text):
    """What the version before this left: written by the real writer, with no owner in the file."""
    folder.mkdir()
    with Worker(folder, WRITE) as worker:
        assert worker.says(text) == 200
    with closing(sqlite3.connect(folder / "memory.db")) as store:
        store.execute("PRAGMA application_id=0")
        store.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def remember(db, text):
    store = MemoryStore(str(db))
    store.create(subject="user", predicate="said", value=text, sensitivity="private")
    store.close()


def main():
    base = Path(tempfile.mkdtemp())
    try:
        print("what is closed: Agent 3 alone reads its own store")
        own = base / "own"
        own.mkdir()
        with Worker(own) as worker:
            check(worker.routes() and owner_of(worker.db) == AGENT3, "a new store becomes its own")
        remember(own / "memory.db", "ordet er Solsikke")
        with Worker(own) as worker:
            status, _, heard = worker.plan()
            check(worker.routes() and status == 422 and "Solsikke" in "".join(heard), "it lists it, and the planner is told", (status, heard))
            status, _, heard = worker.plan(mode="cloud", cloud_ready=True, allow_private_cloud=True)
            check("Solsikke" in "".join(heard), "in the plain store also for a plan that may use the cloud", (status, heard))
        before = (own / "memory.db").read_bytes()
        for switches in ((WRITE,), (READ,), (WRITE, READ, MANAGE)):
            try:
                with Worker(own, *switches):
                    check(False, f"personal memory does not start on it {switches}")
            except RuntimeError as why:
                check("agent3" in str(why), f"personal memory does not start on it {switches}", why)
        check((own / "memory.db").read_bytes() == before, "and leaves it as it was")

        for name, switches in (("write", (WRITE,)), ("read", (READ,)), ("all", (WRITE, READ, MANAGE)), ("the admin route alone", (MANAGE,))):
            folder = base / name.replace(" ", "-")
            folder.mkdir()
            remember(folder / "memory.db", "ordet er Solsikke")
            if name == "read":
                try:
                    with Worker(folder, READ):
                        check(False, "the reader alone does not start on a store that is nobody's")
                except RuntimeError as why:
                    check("unknown" in str(why) and owner_of(folder / "memory.db") == UNKNOWN, "the reader alone does not start on a store that is nobody's", why)
                claim(folder / "memory.db", PERSONAL, said_by_operator=True)
            with Worker(folder, *switches) as worker:
                worker.closed(f"switched on ({name})")
            check(owner_of(folder / "memory.db") == (UNKNOWN if switches == (MANAGE,) else PERSONAL), f"{name}: whose it is then")

        print("and when personal memory is switched off again, what was remembered is still there")
        marked = base / "all"
        for _ in range(2):  # also after another start
            with Worker(marked) as worker:
                worker.closed("switched off")
        copy = base / "copy"
        copy.mkdir()
        with closing(sqlite3.connect(marked / "memory.db")) as source, closing(sqlite3.connect(copy / "memory.db")) as target:
            source.backup(target)
        with Worker(copy) as worker:
            worker.closed("a backup")
        with closing(sqlite3.connect(marked / "memory.db")) as store:
            store.execute("VACUUM")
        check(owner_of(marked / "memory.db") == PERSONAL, "a vacuum keeps the mark")
        with closing(sqlite3.connect(marked / "memory.db")) as store:
            check(store.execute("SELECT count(*) FROM agent_memories").fetchone()[0] == 1, "and nothing was lost by it")

        print("a store from before this says nothing, and that is no yes")
        old = base / "old"
        old_personal(old, "Husk, at ordet er Solsikke")
        check(owner_of(old / "memory.db") == UNKNOWN, "it is known to be unknown")
        with Worker(old) as worker:
            worker.closed("what a person said before this, switched off")
        archive = backup.create(str(base / "archives"))
        with Worker(old, WRITE) as worker:
            check(owner_of(worker.db) == PERSONAL, "personal memory takes it over")
        backup.restore(archive, force=True)
        check(owner_of(old / "memory.db") == UNKNOWN, "a backup from before is put back over it")
        with Worker(old) as worker:
            worker.closed("a backup from before")

        print("the operator can say that an old one is Agent 3's, and nothing else")
        for file, want, code, owner in ((old / "memory.db", "show", 0, UNKNOWN), (old / "memory.db", "agent3", 0, AGENT3), (old / "memory.db", "personal", 1, AGENT3),
                                        (marked / "memory.db", "agent3", 1, PERSONAL), (base / "none.db", "agent3", 1, NEW), (old / "memory.db", "other", 2, AGENT3)):
            done = subprocess.run([sys.executable, "-m", "app.memory.ownership", want, str(file)], cwd=ROOT / "worker", capture_output=True, text=True)
            check((done.returncode, owner_of(file)) == (code, owner), f"{want} on {file.parent.name}: {code}", (done.returncode, owner_of(file), done.stderr[-200:]))
        with Worker(old) as worker:
            check(worker.routes() and "Solsikke" in "".join(worker.plan()[2]), "then Agent 3 has it as before")

        print("two workers at once, with different switches")
        for name, first, second in (("Agent 3 first", (), (WRITE, READ)), ("personal first", (WRITE, READ), ())):
            folder = base / name.replace(" ", "-")
            folder.mkdir()
            with Other(folder, *first) as one, Other(folder, *second) as two:
                agent, person = (one, two) if not first else (two, one)
                if not first:
                    check(agent.started == {"routes": True} and "refused" in person.started, f"{name}: personal memory does not start", (one.started, two.started))
                    check(owner_of(folder / "memory.db") == AGENT3, f"{name}: and it stays Agent 3's")
                else:
                    check(person.ask("say", "Husk, at ordet er Solsikke") == 200 and agent.started == {"routes": False}, f"{name}: Agent 3 starts without", agent.started)
                    check(agent.ask("plan") == [*WITHHELD[:2], []], f"{name}: and is told nothing")
        lost = base / "overlap"
        old_personal(lost, "Husk, at ordet er Rose")
        with Other(lost) as agent, Other(lost, WRITE, READ) as person:
            check((agent.started, person.ask("say", "Husk, at ordet er Solsikke")) == ({"routes": False}, 200), "an old store: Agent 3 is there first, and has nothing")
            check(agent.ask("plan") == [*WITHHELD[:2], []], "and nothing either when personal memory has taken it")
        for n in range(20):
            file, go = base / "race" / f"{n}.db", threading.Barrier(2)

            def take(owner):
                go.wait()
                return claim(file, owner)
            with ThreadPoolExecutor(2) as both:
                got = list(both.map(take, (PERSONAL, AGENT3)))
            if got[0] != got[1] or got[0] != owner_of(file):
                check(False, "both are told the same owner", got)
                break
        else:
            check(True, "of two at once one wins, and both are told who")

        print("the same for the encrypted store")
        sealed = base / "sealed"
        sealed.mkdir()
        remember(sealed / "memory.db", "ordet er Solsikke")
        assert MemoryProtectionMigrator(sealed / "memory.db", MemoryProtectionCodec(Provider())).migrate().complete
        with Worker(sealed, store="protected") as worker:
            worker.closed("encrypted, from before this")
        claim(sealed / "memory.db", AGENT3, said_by_operator=True)
        with Worker(sealed, store="protected") as worker:
            status, _, heard = worker.plan()
            check(worker.routes() and "Solsikke" in "".join(heard), "before: it has routes, and the planner is told", (status, heard))
        sealed = base / "sealed-personal"
        sealed.mkdir()
        remember(sealed / "memory.db", "ordet er Solsikke")
        assert MemoryProtectionMigrator(sealed / "memory.db", MemoryProtectionCodec(Provider())).migrate().complete
        with Worker(sealed, WRITE, READ, MANAGE, store="protected") as worker:
            worker.closed("encrypted, switched on")
        for store in ("protected", "legacy"):
            with Worker(sealed, store=store) as worker:
                worker.closed(f"encrypted, switched off, opened as {store}")

        print("a store that nobody has made, and one that is something else")
        new = base / "new"
        new.mkdir()
        with Worker(new, WRITE) as worker:
            check(owner_of(worker.db) == PERSONAL, "a new store is personal before anything is stored")
            worker.closed("new")
        check(owner_of(base / "none.db") == NEW and not (base / "none.db").exists(), "asking makes no file")
        for name, fill in (("marked as another program's", ["PRAGMA application_id=77"]), ("with other tables", ["CREATE TABLE photos (id)", "INSERT INTO photos VALUES (1)"]),
                           ("marked, with a table of our name", ["PRAGMA application_id=77", "CREATE TABLE agent_memories (id)"]),
                           ("with a name that looks like SQLite's", ["CREATE TABLE sqliteX (id)"]),
                           ("with an empty table of our name", ["CREATE TABLE agent_memories (id INTEGER PRIMARY KEY, note)"]),
                           ("with our table and another", made("CREATE TABLE photos (id)")), ("with our table and a trigger", made(TRIGGER)),
                           ("with our table and a view", made("CREATE VIEW v AS SELECT 1")), ("with our table and an index", made("CREATE INDEX mine ON agent_memories(kind)")),
                           ("with our columns and one more", made("ALTER TABLE agent_memories ADD COLUMN stars")),
                           ("with another table by the name of the lookup", instead(made(encrypted=True), LOOKUP, f"CREATE TABLE {LOOKUP} (memory_id TEXT PRIMARY KEY, note TEXT)",
                                                                                      f"INSERT INTO {LOOKUP} VALUES ('m1','not ours')")),
                           ("with the lookup beside a plain store", made(f"CREATE TABLE {LOOKUP} (memory_id TEXT PRIMARY KEY, note TEXT)", f"INSERT INTO {LOOKUP} VALUES ('m1','not ours')")),
                           ("with another table by the name of the migrations", instead(made(encrypted=True), MIGRATED, f"CREATE TABLE {MIGRATED} (id TEXT PRIMARY KEY)")),
                           ("with another table by the name of the lookup's migrations", instead(made(encrypted=True), INDEXED, f"CREATE TABLE {INDEXED} (id TEXT PRIMARY KEY)")),
                           ("with another index by our name", instead(made(), "idx_agent_memories_updated", "CREATE INDEX idx_agent_memories_updated ON agent_memories(created_at)")),
                           ("with a unique index by our name", instead(made(), "idx_agent_memories_updated", "CREATE UNIQUE INDEX idx_agent_memories_updated ON agent_memories(updated_at DESC)")),
                           ("with only our lookup", [step for step in made(encrypted=True) if LOOKUP in step]),
                           ("with a rule in our table", [step.replace("subject TEXT NOT NULL", "subject TEXT NOT NULL CHECK(subject<>'')") for step in made()]),
                           ("that replaces on a conflict", [step.replace("id TEXT PRIMARY KEY", "id TEXT PRIMARY KEY ON CONFLICT REPLACE", 1) for step in made()]),
                           ("that asks for its links late", [step.replace("REFERENCES agent_memories(id)", "REFERENCES agent_memories(id) DEFERRABLE INITIALLY DEFERRED") for step in made()]),
                           ("with another type in our table", [step.replace("confidence REAL", "confidence TEXT") for step in made()]),
                           ("with our mark and another's tables", [f"PRAGMA application_id={0x4B504D31}", "CREATE TABLE photos (id)"]),
                           ("with Agent 3's mark and another's tables", [f"PRAGMA application_id={0x4B414731}", "CREATE TABLE photos (id)"])):
            for how, switches in (("Agent 3", ()), ("the writer", (WRITE,)), ("the reader", (READ,))):
                folder = base / f"{name} {how}".replace(" ", "-").replace("'", "")
                folder.mkdir()
                with closing(sqlite3.connect(folder / "memory.db")) as store:
                    for step in fill:
                        store.execute(step)
                    store.commit()
                before = (folder / "memory.db").read_bytes()
                try:
                    with Worker(folder, *switches):
                        check(False, f"a database {name}: {how} does not start")
                except NotAMemoryStore:
                    check((folder / "memory.db").read_bytes() == before and [f.name for f in folder.glob("memory*")] == ["memory.db"],
                          f"a database {name}: {how} does not start, and leaves it as it was")
        print("and every store that we have made is known, also one that was cut off")
        for name, steps in (("plain", made()), ("encrypted, with its lookup", made(encrypted=True)), ("without its indexes yet", [s for s in made() if "INDEX" not in s]),
                            ("encrypted, without its lookup yet", [s for s in made(encrypted=True) if LOOKUP not in s and INDEXED not in s]),
                            ("encrypted, the receipt not made yet", [s for s in made(encrypted=True) if LOOKUP not in s and INDEXED not in s and MIGRATED not in s])):
            file = base / f"{name}.db"
            with closing(sqlite3.connect(file)) as store:
                for step in steps:
                    store.execute(step)
                store.commit()
            check(owner_of(file) == NEW, f"{name}")

        print("the reproduction: a row of somebody else's by the id of a memory that is forgotten")
        erased = base / "erased"
        erased.mkdir()
        store = MemoryStore(str(erased / "memory.db"))
        gone = store.create(subject="user", predicate="said", value="ordet er Solsikke", sensitivity="private")
        store.delete(gone.id, expected_updated_at=gone.updated_at)
        store.close()
        with closing(sqlite3.connect(erased / "memory.db")) as store:
            store.execute(f"CREATE TABLE {LOOKUP} (memory_id TEXT PRIMARY KEY, note TEXT)")
            store.execute(f"INSERT INTO {LOOKUP} VALUES (?,'not ours')", (gone.id,))
            store.commit()
        before = (erased / "memory.db").read_bytes()
        for how, switches in (("Agent 3", ()), ("the writer", (WRITE,)), ("the reader", (READ,))):
            try:
                with Worker(erased, *switches):
                    check(False, f"{how} does not start on it")
            except NotAMemoryStore:
                check((erased / "memory.db").read_bytes() == before, f"{how} does not start on it, and the row is still there")

        print("what was opened is asked, wherever it is opened")
        for store in ("legacy", "protected"):
            for how, switches, owner, places in (("Agent 3", (), AGENT3, ("app.agent3.memory_surface.MemoryStore", "app.agent3.memory_surface.ProtectedMemoryWriter")),
                                                 ("the writer", (WRITE,), PERSONAL, ("app.agent3.memory.MemoryStore", "app.agent3.memory_protected_writer.ProtectedMemoryWriter")),
                                                 ("the reader", (READ,), PERSONAL, ("app.agent3.memory_legacy_reader.LegacyMemoryReader", "app.agent3.memory_protected_reader.ProtectedMemoryReader"))):
                folder = base / f"asked {store} {how}"
                folder.mkdir()
                for name, whose in (("memory.db", owner), ("other.db", PERSONAL if owner == AGENT3 else AGENT3)):
                    remember(folder / name, "ordet er Solsikke")
                    if store == "protected":
                        assert MemoryProtectionMigrator(folder / name, MemoryProtectionCodec(Provider())).migrate().complete
                    claim(folder / name, whose, said_by_operator=True)
                place, name = places[store == "protected"].rsplit(".", 1)
                real, opened = getattr(sys.modules[place], name), []

                def another(_path, *args, **more):
                    opened.append(real(folder / "other.db", *args, **more))
                    return opened[-1]
                worker = Worker(folder, *switches, store=store)
                with mock.patch(f"{place}.{name}", another):
                    try:
                        with worker:
                            check(False, f"{store}: {how} does not use another store than it looked at")
                    except NotAMemoryStore:
                        paths = [p for p in worker.app.openapi()["paths"] if "memory" in p]
                        closed = []
                        for one_opened in opened:
                            try:
                                one_opened._conn.execute("SELECT 1")
                            except Exception:
                                closed.append(one_opened)
                        check(opened and paths == [] and closed == opened, f"{store}: {how} does not use another store than it looked at", (paths, len(opened), len(closed)))
        os.environ["KALIV_AGENT3_PLAN_DB"] = str(base / "shared" / "memory.db")
        (base / "shared").mkdir()
        try:
            worker = Worker(base / "shared")
            os.environ["KALIV_AGENT3_PLAN_DB"] = str(worker.db)
            with worker:
                check(False, "plans in the memory store are refused")
        except RuntimeError:
            check(not worker.db.exists(), "plans in the memory store are refused, before either is made")
        # With only the managing switched on nobody opens the store at the start, so nobody else would notice.
        agent3 = {name for file in (ROOT / "worker/app/agent3").rglob("*.py") for name in re.findall(r"KALIV_AGENT3_(?:[A-Z0-9_]+_)?DB\b", file.read_text(encoding="utf-8"))}
        named = {env for _default, env in _AGENT3_FILES}
        check(named == agent3 - {"KALIV_AGENT3_MEMORY_DB"} and len(named) == 8, "every file that Agent 3 can be given is asked about", named ^ agent3)
        for what in sorted(named):
            for how in ("the same name", "a hard link", "a symbolic link", "the same name, nothing there yet"):
                folder = base / f"{what}-{how}".replace(" ", "-").replace(",", "")
                folder.mkdir()
                there = "nothing" not in how
                if there:
                    remember(folder / "memory.db", "ordet er Solsikke")
                    claim(folder / "memory.db", PERSONAL, said_by_operator=True)
                second = folder / ("second.db" if "link" in how else "memory.db")
                try:
                    if "hard" in how:
                        os.link(folder / "memory.db", second)
                    elif "symbolic" in how:
                        os.symlink(folder / "memory.db", second)
                except OSError:
                    continue  # Windows without the right to make one
                before = {f.name: f.read_bytes() for f in folder.iterdir()}
                worker = Worker(folder, MANAGE)
                os.environ[what] = str(second)
                try:
                    with worker:
                        check(False, f"{what} as the memory store by {how} is refused")
                except RuntimeError as refused:
                    check(what in str(refused) and {f.name: f.read_bytes() for f in folder.iterdir()} == before,
                          f"{what} as the memory store by {how} is refused, and nothing is made or changed", refused)
                finally:
                    os.environ.pop(what, None)
        for name, switches in (("nothing switched on", ()), ("the managing", (MANAGE,))):
            folder = base / f"first start {name}".replace(" ", "-")
            folder.mkdir()
            with Worker(folder, *switches):
                check((folder / "kaliv-agent3.db").exists(), f"a first start with {name} is as before")

        # As a program that was cut off leaves it: opening it for writing would carry its log into the file.
        busy = base / "busy.db"
        with closing(sqlite3.connect(busy)) as store:
            store.execute("PRAGMA journal_mode=WAL")
            store.execute("CREATE TABLE photos (id)")
            store.commit()
            for how, switches in (("Agent 3", ()), ("the writer", (WRITE,)), ("the reader", (READ,))):
                folder = base / f"cut off {how}".replace(" ", "-")
                folder.mkdir()
                for end in ("", "-wal"):
                    shutil.copy(f"{busy}{end}", folder / f"memory.db{end}")
                before = [(folder / f"memory.db{end}").read_bytes() for end in ("", "-wal")]
                try:
                    with Worker(folder, *switches):
                        check(False, f"a cut off foreign database: {how} does not start")
                except NotAMemoryStore:
                    after = [f.read_bytes() if (f := folder / f"memory.db{end}").exists() else None for end in ("", "-wal")]
                    check(after == before and before[1], f"a cut off foreign database: {how} does not start, and leaves it as it was")
        empty = base / "empty"
        empty.mkdir()
        MemoryStore(str(empty / "memory.db")).close()
        with Other(empty, READ) as reader, Other(empty) as agent:
            check("refused" in reader.started and agent.started == {"routes": True}, "the reader alone does not open an empty store, that another may take", (reader.started, agent.started))
        with Worker(empty, MANAGE) as worker:
            worker.closed("Agent 3's own store while a switch is on")
        check(owner_of(empty / "memory.db") == AGENT3, "and it is still Agent 3's")

        print("one file, one name")
        for store in ("legacy", "protected"):
            # What SQLite would open by the second name, if it were put into an address as it is.
            for personal, agents in (("a", "a#b.db"), ("xA.db", "x%41.db"), ("q", "q%23r")):
                folder = base / f"names {store} {personal}"
                folder.mkdir()
                for name, text, owner in ((personal, "ordet er Solsikke", PERSONAL), (agents, "ordet er Rose", AGENT3)):
                    remember(folder / name, text)
                    if store == "protected":
                        assert MemoryProtectionMigrator(folder / name, MemoryProtectionCodec(Provider())).migrate().complete
                    claim(folder / name, owner, said_by_operator=True)
                with Worker(folder, store=store, name=agents) as worker:
                    heard = "".join(worker.plan()[2])
                    check("Rose" in heard and "Solsikke" not in heard, f"{store}, {agents}: Agent 3 reads the store it was given", heard)
                with Worker(folder, WRITE, READ, store=store, name=personal) as worker:
                    got = worker.recall("Hvad er ordet?")
                    check("Solsikke" in got and "Rose" not in got, f"{store}, {personal}: and so does personal memory", got)
                with Worker(folder, WRITE, READ, store=store, name="ny#1.db") if store == "legacy" else nullcontext() as worker:
                    if worker:
                        check(worker.says("Husk, at ordet er Lilje") == 200 and "Lilje" in worker.recall("ordet") and not (folder / "ny").exists(),
                              f"{store}: what is written is what is read")
        linked = base / "linked"
        linked.mkdir()
        (linked / "other").mkdir()
        MemoryStore(str(linked / "memory.db")).close()
        os.link(linked / "memory.db", linked / "other" / "memory.db")
        with Other(linked, WRITE) as person, Other(linked / "other") as agent:
            check("refused" in person.started and "refused" in agent.started, "a file with two names is opened by neither", (person.started, agent.started))
        (linked / "other" / "memory.db").unlink()
        try:
            (linked / "other" / "memory.db").symlink_to(linked / "memory.db")
        except OSError:
            print("  (no links here)")
        else:
            check(ownership.the_store(linked / "other" / "memory.db") == (linked / "memory.db").resolve(), "a link is opened by the name of the file itself")
            with Other(linked, WRITE, READ) as person, Other(linked / "other") as agent:
                check(person.ask("say", "Husk, at ordet er Solsikke") == 200 and agent.started == {"routes": False}, "by a link it is the same store", (person.started, agent.started))
                check(agent.ask("plan") == [*WITHHELD[:2], []], "and Agent 3 is told nothing")
        swapped = base / "swapped"
        swapped.mkdir()
        old_store = MemoryStore(str(swapped / "memory.db"))
        for owner in (PERSONAL, AGENT3):
            try:
                ownership.must_be(owner, old_store)
                check(False, f"what was opened must be {owner}'s")
            except NotAMemoryStore:
                check(True, f"what was opened must be {owner}'s")
        old_store.close()
        (base / "broken.db").write_bytes(b"not a database, but long enough to be looked at" * 40)
        try:
            check(False, "a file that is no database is no answer", owner_of(base / "broken.db"))
        except sqlite3.DatabaseError:
            check(True, "a file that is no database is no answer")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print(f"\n{passed} passed, {failed} failed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(as_worker(*sys.argv[2:]) if sys.argv[1:2] == ["worker"] else main())
