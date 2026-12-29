#!/usr/bin/env python3
"""A store from before is cleaned once, before personal memory uses it (U2-M1h, activation stop 6).

An earlier version erased as SQLite was built to, which can leave the text in unused parts of the file.
That is made here by hand, and looked for in the bytes of every file.
"""
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
import own_rig  # noqa: E402,F401  before the worker: it must not find the files of a real rig

from fastapi import FastAPI  # noqa: E402

from app.agent3.memory import MemoryStore  # noqa: E402
from app.agent3.memory_protection import KEY_SCOPE_CURRENT_USER, MemoryProtectionCodec  # noqa: E402
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402
from app.agent3.memory_protected_reader import MemoryReadAccess, ProtectedMemoryReader  # noqa: E402
from app.memory import clean_store, write_mount  # noqa: E402
from app.memory.ownership import PERSONAL, owner_of  # noqa: E402

LEFT = "Klokkeblomst"
passed = failed = 0


def check(ok, what, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {what}{'' if ok else f'  <- {seen}'}")


class Provider:
    provider_id, key_scope = "test-provider", KEY_SCOPE_CURRENT_USER

    def protect(self, plaintext, *, entropy):
        return b"P" + bytes(b ^ 0x5A for b in plaintext)

    def unprotect(self, ciphertext, *, entropy):
        return bytes(b ^ 0x5A for b in ciphertext[1:])


def used_before(folder, kind):
    """One memory in force, and 200 erased by a SQLite that does not overwrite."""
    path = folder / "memory.db"
    store = MemoryStore(str(path))
    store.create(subject="user", predicate="siger", value="ordet er Solsikke", source_ref="turn:1", sensitivity="private")
    store.close()
    if kind != "legacy":
        MemoryProtectionMigrator(path, MemoryProtectionCodec(Provider())).migrate()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA secure_delete=OFF")
        conn.executemany("INSERT INTO agent_memories(id,subject,predicate,value,kind,sensitivity,source_type,confidence,review_status,"
                         "lifecycle_status,created_at,updated_at) VALUES(?,'user','p',?,'note','public','user_explicit',1,'confirmed','active',1,1)",
                         [(f"old-{n}", f"{LEFT} {n} " + "x" * 6000) for n in range(200)])
        conn.commit()
        conn.execute("DELETE FROM agent_memories WHERE id LIKE 'old-%'")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path


def holds(folder, text=LEFT):
    # Not the lock, which Windows lets nobody read while it is held, and nothing is ever written in it.
    return [f.name for f in folder.iterdir() if not f.name.endswith(".lock") and text.encode() in f.read_bytes()]


def mount(path, kind):
    os.environ.update({"KALIV_DATA_DIR": str(path.parent), "KALIV_AUDIT_DB": str(path.parent.parent / "audit.db"), "KALIV_AGENT3_MEMORY_DB": str(path), "KALIV_AGENT3_MEMORY_STORE": kind,
                       write_mount.MEMORY4_WRITE_FLAG: "1"})
    app = FastAPI()
    write_mount.mount_memory4_write(app, extract_candidates=lambda turn: (), protected_provider_factory=Provider)
    return app


def cleaned(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def in_force(path, kind):
    if kind == "legacy":
        store = MemoryStore(str(path))
        try:
            return [m.value for m in store.list(limit=10)]
        finally:
            store.close()
    with ProtectedMemoryReader(path, MemoryProtectionCodec(Provider())) as reader:
        return [m.value for m in reader.list(access=MemoryReadAccess.LOCAL_MANAGEMENT, limit=10)]


for kind in ("legacy", "protected"):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as base:
        print(kind)
        folder = Path(base) / "store"
        folder.mkdir()
        path = used_before(folder, kind)
        check(holds(folder) == ["memory.db"], "erased text is still in the file", holds(folder))

        # Another like it, and somebody is in the middle of a read: the old pages cannot go, so the store is not used.
        (Path(base) / "read").mkdir()
        mine, path = path, used_before(Path(base) / "read", kind)
        with closing(sqlite3.connect(path, isolation_level=None)) as reads:
            reads.execute("BEGIN")
            reads.execute("SELECT count(*) FROM agent_memories").fetchone()
            real = sqlite3.connect
            with mock.patch.object(clean_store.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.1})):
                try:
                    write_mount.close_memory4_write(mount(path, kind))
                    check(False, "a store that cannot be cleaned is not used")
                except clean_store.NotCleaned as refused:
                    check(cleaned(path) == 0 and "Solsikke" not in str(refused), "a store that cannot be cleaned is not used, nor said to be clean", refused)
            reads.execute("COMMIT")
        write_mount.close_memory4_write(mount(path, kind))
        check(cleaned(path) == 1 and holds(path.parent) == [], "and is, when the reading is over")

        path = mine
        size = path.stat().st_size
        app = mount(path, kind)
        check(holds(folder) == [], "personal memory uses it, and the text is gone from every file", holds(folder))
        write_mount.close_memory4_write(app)
        check(cleaned(path) == 1 and path.stat().st_size < size / 10, "the file is only as large as what is in force")
        check(owner_of(path) == PERSONAL and in_force(path, kind) == ["ordet er Solsikke"], "the owner and the memories are as before", in_force(path, kind))
        with closing(sqlite3.connect(path)) as conn:
            check(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "and the store is whole")

        check(clean_store.clean(path) is False, "it is done once")

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as base:
    path = Path(base) / "memory.db"
    write_mount.close_memory4_write(mount(path, "legacy"))
    check(cleaned(path) == 1 and in_force(path, "legacy") == [], "a new store is clean from the start")
    # Nothing passes through a file of its own on the way.
    folder = Path(base) / "watched"
    folder.mkdir()
    path = used_before(folder, "legacy")
    asked = []
    with closing(sqlite3.connect(path)) as conn:
        conn.set_trace_callback(asked.append)

        class Same:
            def __getattr__(self, name):
                return getattr(conn, name)

            def close(self):
                pass

        with mock.patch.object(clean_store.sqlite3, "connect", lambda *a, **k: Same()):
            conn.isolation_level = None
            clean_store.clean(path)
    order = [next((i for i, sql in enumerate(asked) if want in sql), -1) for want in ("temp_store=MEMORY", "secure_delete=ON", "VACUUM", "wal_checkpoint", "user_version=1")]
    check(-1 not in order and order == sorted(order), "in memory, overwritten, built anew, out of the log, and only then said to be clean", asked)

print(f"\n===== MEMORY 4 CLEAN STORE: {passed} passed, {failed} failed =====")
sys.exit(bool(failed))
