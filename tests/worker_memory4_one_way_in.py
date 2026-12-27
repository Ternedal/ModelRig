#!/usr/bin/env python3
"""Personal memory has one way in (U2-M1e): Agent 3 neither shows, changes nor plans with it.

Mounted as app/entrypoint.py does it: the writer, the reader, Agent 3. The model is not asked; what
the planner would have been told is written down instead.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.agent3.planner as planner  # noqa: E402
from app.agent3.memory import MemoryStore  # noqa: E402
from app.agent3.production_mount import close_agent3, mount_agent3  # noqa: E402
from app.agent3.memory_protection import KEY_SCOPE_CURRENT_USER, MemoryProtectionCodec  # noqa: E402
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402
from app.memory.context_mount import close_memory4_context, mount_memory4_context  # noqa: E402
from app.memory.ownership import PERSONAL, is_personal, make_personal  # noqa: E402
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


class Worker:
    def __init__(self, folder, *switches, store="legacy"):
        self.db = Path(folder) / "memory.db"
        for name in list(os.environ):
            if name.startswith(("KALIV_", "MODELRIG_")):
                del os.environ[name]
        os.environ.update({"KALIV_DATA_DIR": str(folder), "KALIV_AGENT3_MEMORY_DB": str(self.db), "KALIV_AGENT3_ENABLED": "1",
                           "KALIV_AGENT3_MEMORY_STORE": store, "KALIV_AGENT3_MEMORY_API_SECRET": "s" * 48,
                           **dict.fromkeys(switches, "1")})

    def __enter__(self):
        self.app = FastAPI()
        mount_memory4_write(self.app, loopback_allowed=lambda _r: True, protected_provider_factory=Provider)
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
        remember(own / "memory.db", "ordet er Solsikke")
        with Worker(own) as worker:
            status, _, heard = worker.plan()
            check(worker.routes() and status == 422 and "Solsikke" in "".join(heard), "it lists it, and the planner is told", (status, heard))
            status, _, heard = worker.plan(mode="cloud", cloud_ready=True, allow_private_cloud=True)
            check("Solsikke" in "".join(heard), "in the plain store also for a plan that may use the cloud", (status, heard))
        check(not is_personal(own / "memory.db"), "and its store is not marked")

        for name, switches in (("write", (WRITE,)), ("read", (READ,)), ("all", (WRITE, READ, MANAGE)), ("the admin route alone", (MANAGE,))):
            folder = base / name.replace(" ", "-")
            folder.mkdir()
            remember(folder / "memory.db", "ordet er Solsikke")
            with Worker(folder, *switches) as worker:
                worker.closed(f"switched on ({name})")
            check(is_personal(folder / "memory.db") == (WRITE in switches), f"{name}: the store is marked by the writer alone")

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
        check(is_personal(marked / "memory.db"), "a vacuum keeps the mark")
        with closing(sqlite3.connect(marked / "memory.db")) as store:
            check(store.execute("SELECT count(*) FROM agent_memories").fetchone()[0] == 1, "and nothing was lost by it")

        print("the same for the encrypted store")
        sealed = base / "sealed"
        sealed.mkdir()
        remember(sealed / "memory.db", "ordet er Solsikke")
        assert MemoryProtectionMigrator(sealed / "memory.db", MemoryProtectionCodec(Provider())).migrate().complete
        with Worker(sealed, store="protected") as worker:
            status, _, heard = worker.plan()
            check(worker.routes() and "Solsikke" in "".join(heard), "before: it has routes, and the planner is told", (status, heard))
        with Worker(sealed, WRITE, READ, MANAGE, store="protected") as worker:
            worker.closed("encrypted, switched on")
        for store in ("protected", "legacy"):
            with Worker(sealed, store=store) as worker:
                worker.closed(f"encrypted, switched off, opened as {store}")

        print("a store that nobody has made, and one that is something else")
        new = base / "new"
        new.mkdir()
        with Worker(new, WRITE) as worker:
            check(is_personal(worker.db), "a new store is personal before anything is stored")
            worker.closed("new")
        check(not is_personal(base / "none.db") and not (base / "none.db").exists(), "asking makes no file")
        with closing(sqlite3.connect(base / "other.db")) as store:
            store.execute("PRAGMA application_id=77")
        for wrong, ask in (("another program's file is not taken over", make_personal), ("a file that is no database is no 'no'", is_personal)):
            file = base / "other.db" if ask is make_personal else base / "broken.db"
            if ask is is_personal:
                file.write_bytes(b"not a database, but long enough to be looked at" * 40)
            try:
                ask(file)
                check(False, wrong)
            except (RuntimeError, sqlite3.DatabaseError):
                check(True, wrong)
        check(PERSONAL < 2**31, "the mark fits the field")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print(f"\n{passed} passed, {failed} failed")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
