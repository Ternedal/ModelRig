"""U2-M1c (#2655): forgetting a memory forgets every version it replaced, in both stores."""
from __future__ import annotations

import hashlib
import hmac
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from app.agent3.memory import MemoryNotFound, MemoryStore, MemoryStoreError  # noqa: E402
from app.agent3.memory_protected_reader import MemoryReadAccess, ProtectedMemoryReader, ProtectedMemoryReadError  # noqa: E402
from app.agent3.memory_protected_writer import MemoryWriteAccess, ProtectedMemoryWriteError, ProtectedMemoryWriter  # noqa: E402
from app.agent3.memory_protection import KEY_SCOPE_CURRENT_USER, MemoryProtectionCodec  # noqa: E402
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402

passed = failed = 0


def check(condition, name, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name} {detail}")


class Provider:
    """Test-only reversible provider; its ciphertext is recognisable by the value it hides."""
    provider_id = "test-forget-aead-v1"
    key_scope = KEY_SCOPE_CURRENT_USER
    key = b"forget-chain-test-key"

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


LOCAL = MemoryWriteAccess.LOCAL_MANAGEMENT


class Legacy:
    name = "legacy"

    def __init__(self, path):
        self.s = MemoryStore(str(path))

    def create(self, value, subject="user", predicate="p"):
        return self.s.create(subject=subject, predicate=predicate, value=value, source_ref="ref:" + value)

    def correct(self, old, value):
        return self.s.correct(old.id, value=value, source_ref="ref:" + value)

    def delete(self, record):
        return self.s.delete(record.id)

    @classmethod
    def reopen(cls, path):
        made = cls.__new__(cls)
        made.s = MemoryStore(str(path)) if cls is Legacy else ProtectedMemoryWriter(path, MemoryProtectionCodec(Provider()))
        return made

    def close(self):
        self.s.close()


class Protected(Legacy):
    name = "protected"

    def __init__(self, path):
        MemoryStore(str(path)).close()
        MemoryProtectionMigrator(path, MemoryProtectionCodec(Provider())).migrate()
        self.s = ProtectedMemoryWriter(path, MemoryProtectionCodec(Provider()))

    def create(self, value, subject="user", predicate="p"):
        return self.s.create(access=LOCAL, subject=subject, predicate=predicate, value=value, source_ref="ref:" + value)

    def correct(self, old, value):
        return self.s.correct(old.id, access=LOCAL, expected_updated_at=old.updated_at, value=value,
                              source_ref="ref:" + value)

    def delete(self, record):
        now = self.s._conn.execute("SELECT updated_at FROM agent_memories WHERE id=?", (record.id,)).fetchone()[0]
        return self.s.delete(record.id, access=LOCAL, expected_updated_at=now)


def rows(path, protected):
    conn = sqlite3.connect(path)
    extra = ",value_protected,source_ref_protected" if protected else ""
    found = {r[0]: r[1:] for r in conn.execute(
        f"SELECT id,lifecycle_status,value,source_ref{extra},subject,predicate FROM agent_memories")}
    conn.close()
    return found


def before_update(path, memory_id):
    conn = sqlite3.connect(path)
    found = conn.execute("SELECT updated_at FROM agent_memories WHERE id=?", (memory_id,)).fetchone()[0]
    conn.close()
    return found


def empty(row):
    return row[0] == "deleted" and row[1] == "" and row[-2:] == ("", "") and all(v is None for v in row[2:-2])


def files(path):
    return b"".join(p.read_bytes() for p in path.parent.glob(path.name + "*"))


for kind in (Legacy, Protected):
    protected = kind is Protected
    print(kind.name)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "m.db"
        store = kind(path)
        first = store.create("AAA-first")
        second = store.correct(first, "BBB-second")
        third = store.correct(second, "CCC-third")
        other = store.create("DDD-other")
        kept = store.correct(other, "EEE-kept")
        chain = [r.id for r in (first, second, third)]
        before = rows(path, protected)
        # What identifies the text on disk: the text itself, or its ciphertext.
        marks = [before[i][3] if protected else before[i][1].encode() for i in chain]
        marks = [m if isinstance(m, bytes) else str(m).encode() for m in marks]
        check(all(m and m in files(path) for m in marks), "control: all three versions are on disk")

        # All or nothing: a version that cannot be erased leaves everything as it was.
        conn = sqlite3.connect(path)
        conn.execute(f"CREATE TRIGGER stuck BEFORE UPDATE ON agent_memories WHEN OLD.id='{first.id}' "
                     "BEGIN SELECT RAISE(ABORT,'stuck'); END")
        conn.commit()
        try:
            store.delete(third)
            check(False, "a version that cannot be erased is an error")
        except Exception:
            check(rows(path, protected) == before, "a version that cannot be erased: nothing is forgotten")
        conn.execute("DROP TRIGGER stuck")
        conn.commit()
        conn.close()

        store.delete(third)
        after = rows(path, protected)
        check(all(empty(after[i]) for i in chain), "all three versions are empty tombstones", after)
        check(after[other.id] == before[other.id] and after[kept.id] == before[kept.id],
              "another memory and its history are untouched")
        check(not any(m in files(path) for m in marks), "none of the three is left in the database files")
        try:
            store.delete(third)
            check(False, "forgetting twice is not found")
        except MemoryNotFound:
            check(True, "forgetting twice is not found")

        # A model chooses subject and predicate, and may put the memory itself in them.
        labelled = store.create("GGG-labelled", subject="LLL-subject", predicate="LLL-predicate")
        check(b"LLL-subject" in files(path), "control: the labels are on disk")
        forgotten = store.delete(labelled)
        check((forgotten.subject, forgotten.predicate) == ("", "") and b"LLL-" not in files(path),
              "subject and predicate are forgotten too, also in the table's index")

        # An old version alone: it and what it replaced, never the one that replaced it.
        store.delete(other)
        now = rows(path, protected)
        check(empty(now[other.id]) and now[kept.id] == before[kept.id], "erasing an old version keeps the current one")

        # Someone is reading: the erasure still commits, and the files are clean once they are done,
        # with the store open all along, as it is in the worker (P2.2 on f1cabceb).
        reader = sqlite3.connect(path)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM agent_memories").fetchone()
        last = store.create("FFF-read")
        mark = rows(path, protected)[last.id][3 if protected else 1]
        mark = mark if isinstance(mark, bytes) else str(mark).encode()
        store.delete(last)
        check(empty(rows(path, protected)[last.id]), "an open reader does not stop a forget")
        check(store.s.erasure_pending and mark in files(path), "control: the log still holds the text, and the store knows")
        reader.close()
        until = time.monotonic() + 20
        while store.s.erasure_pending and time.monotonic() < until:
            time.sleep(0.05)
        check(not store.s.erasure_pending and mark not in files(path), "the text goes when the reader is done, with the store still open")
        store.close()

        # The process ended before the log was emptied: the next open does it.
        ended = sqlite3.connect(path)
        ended.execute("PRAGMA wal_autocheckpoint=0")
        ended.execute("CREATE TABLE t(x)")
        ended.execute("INSERT INTO t VALUES('HHH-left')")
        ended.commit()
        copy = Path(tmp) / "copy.db"
        for suffix in ("", "-wal"):
            Path(str(copy) + suffix).write_bytes(Path(str(path) + suffix).read_bytes())
        ended.close()
        check(b"HHH-left" in Path(str(copy) + "-wal").read_bytes(), "control: a log left behind")
        again = kind.reopen(copy)
        check(not again.s.erasure_pending and Path(str(copy) + "-wal").stat().st_size == 0, "opening the store empties a log left behind")
        again.close()


# What an earlier version left (P2.1 on f1cabceb): labels on what was forgotten, and the text of the
# versions a forgotten one replaced. The rows are made as that version made them.
def earlier_version(path):
    store = MemoryStore(str(path))
    def chain(tag):
        a = store.create(subject=tag + "-subject", predicate="p", value=tag + "-old", source_ref=tag + "-ref")
        b = store.correct(a.id, value=tag + "-new", source_ref=tag + "-ref")
        return a.id, b.id
    ids = {tag: chain(tag) for tag in ("PPP", "QQQ", "RRR")}
    store.close()
    conn = sqlite3.connect(path)
    # PPP: only the old version was forgotten. QQQ: the current one was. RRR: nothing was.
    for gone in (ids["PPP"][0], ids["QQQ"][1]):
        conn.execute("UPDATE agent_memories SET value='',source_ref=NULL,review_status='rejected',"
                     "lifecycle_status='deleted',updated_at=5,deleted_at=5 WHERE id=?", (gone,))
    conn.commit()
    conn.close()
    return ids


for kind in (Legacy, Protected):
    protected = kind is Protected
    print("a store from an earlier version,", kind.name)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "m.db"
        ids = earlier_version(path)
        if protected:
            MemoryProtectionMigrator(path, MemoryProtectionCodec(Provider())).migrate()
        before = rows(path, protected)
        check(before[ids["PPP"][0]][-2] == "PPP-subject" and before[ids["QQQ"][0]][0] == "superseded", "control: what it left")

        # P2.1a on 770f9ebf: someone else is writing, so the erasure cannot be done. Then the store is
        # not opened at all, and once they are done, opening it does it.
        if protected:
            with ProtectedMemoryReader(path, MemoryProtectionCodec(Provider())) as reader:
                for what, ask in {
                    "get": lambda: reader.get(ids["PPP"][0], access=MemoryReadAccess.LOCAL_MANAGEMENT, include_deleted=True),
                    "list": lambda: reader.list(access=MemoryReadAccess.LOCAL_MANAGEMENT, lifecycle_status=None),
                    "history": lambda: reader.history("QQQ-subject", "p", access=MemoryReadAccess.LOCAL_MANAGEMENT),
                }.items():
                    try:
                        ask()
                        check(False, f"a reader alone does not show it ({what})")
                    except ProtectedMemoryReadError as exc:
                        check("not erased yet" in str(exc), f"a reader alone does not show it ({what})", exc)
        blocker = sqlite3.connect(path, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        real, sqlite3.connect = sqlite3.connect, lambda *a, **k: real(*a, **{**k, "timeout": 0.05})
        try:
            if protected:
                opened = ProtectedMemoryWriter(path, MemoryProtectionCodec(Provider()), busy_timeout_ms=50)
            else:
                opened = MemoryStore(str(path))
            check(False, "a store that cannot finish the erasure is not opened", opened)
        except sqlite3.OperationalError as exc:
            check("locked" in str(exc), "a store that cannot finish the erasure is not opened")
        finally:
            sqlite3.connect = real
        check(rows(path, protected) == before, "and nothing was changed")
        blocker.execute("ROLLBACK")
        blocker.close()

        store = kind.reopen(path)
        gone = [ids["PPP"][0], *ids["QQQ"]]
        after = rows(path, protected)
        check(all(empty(after[i]) for i in gone), "nothing is left of what was forgotten", after)
        check(all(after[i] == before[i] for i in before if i not in gone), "the rest is untouched")
        check(b"QQQ-" not in files(path), "nor in the files")
        if protected:
            with ProtectedMemoryReader(path, MemoryProtectionCodec(Provider())) as reader:
                seen = reader.list(access=MemoryReadAccess.LOCAL_MANAGEMENT, lifecycle_status=None)
                check(len(seen) == 6 and sum(r.subject == "" for r in seen) == 3, "now a reader shows the empty tombstones")
        conn = sqlite3.connect(path)
        when = conn.execute("SELECT updated_at,deleted_at FROM agent_memories WHERE id=?", (ids["PPP"][0],)).fetchone()
        check(when == (5, 5), "when it was forgotten is not rewritten", when)

        # Nothing left to finish: someone writing does not keep the store from being opened.
        conn.execute("BEGIN IMMEDIATE")
        kind.reopen(path).close()
        check(True, "a finished store opens while someone is writing")
        conn.execute("ROLLBACK")
        conn.close()
        store.close()


class Failing:
    """A connection on which each of [statements] fails once, as SQLite's own would."""

    def __init__(self, conn, *statements):
        self.conn, self.statements = conn, list(statements)

    def execute(self, sql, *args):
        if sql in self.statements:
            self.statements.remove(sql)
            raise sqlite3.OperationalError(f"disk I/O error in {sql}")
        return self.conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.conn, name)


def elsewhere(work):
    """Runs [work] on another thread; False if it is still waiting after 10 seconds."""
    done = []
    thread = threading.Thread(target=lambda: done.append(work()), daemon=True)
    thread.start()
    thread.join(10)
    return bool(done)


# P2.2a on 770f9ebf: a transaction that cannot begin or commit must not keep the store's lock.
for kind in (Legacy, Protected):
    print("a transaction that fails,", kind.name)
    for statement in ("BEGIN IMMEDIATE", "COMMIT"):
        with tempfile.TemporaryDirectory() as tmp:
            store = kind(Path(tmp) / "m.db")
            keep = store.create("SSS-keep")
            real = store.s._conn
            store.s._conn = Failing(real, statement)
            try:
                store.create("TTT-failed")
                check(False, f"{statement}: the error is passed on")
            except sqlite3.OperationalError:
                check(True, f"{statement}: the error is passed on")
            check(not real.in_transaction, f"{statement}: no transaction is left open")
            check(elsewhere(lambda: store.create("UUU-next")), f"{statement}: another thread can write afterwards")
            check(elsewhere(lambda: store.delete(keep) or True), f"{statement}: and forget")
            check(elsewhere(lambda: store.close() or True), f"{statement}: and close")
            check(len(rows(Path(tmp) / "m.db", kind is Protected)) == 2, f"{statement}: the failed one was not stored")

# P2.2a on 3dc8ab82: a transaction that cannot be ended either. The store is then closed for good, so
# nobody writes into it or reads what was never stored.
for kind in (Legacy, Protected):
    print("a transaction that cannot be ended,", kind.name)
    for what, statements in {"commit": ("COMMIT", "ROLLBACK"), "the work in it": ("BODY", "ROLLBACK"), "refused by SQLite": ()}.items():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.db"
            store = kind(path)
            store.create("SSS-keep")
            real = store.s._conn
            if statements:
                store.s._conn = Failing(real, *statements)
            else:  # SQLite itself, not a stand-in
                real.set_authorizer(lambda action, arg, *_: sqlite3.SQLITE_DENY
                                    if action == sqlite3.SQLITE_TRANSACTION and arg != "BEGIN" else sqlite3.SQLITE_OK)
            try:
                if "BODY" in statements:
                    with store.s._transaction():
                        real.execute("UPDATE agent_memories SET subject='VVV-never'")
                        store.s._conn.execute("BODY")
                else:
                    store.create("VVV-never")
                check(False, f"{what}: the error is passed on")
            except sqlite3.DatabaseError as exc:
                check("ROLLBACK" not in str(exc), f"{what}: the error is passed on, the first one", exc)

            def refused(work):
                try:
                    work()
                except MemoryStoreError as exc:
                    return "closed" in str(exc)
                return False
            asked = {"write": lambda: store.create("WWW-next"), "forget": lambda: store.s.delete("x") if kind is Legacy else
                     store.s.delete("x", access=LOCAL, expected_updated_at=1)}
            if kind is Legacy:
                asked |= {"context": store.s.context_records, "list": store.s.list, "get": lambda: store.s.get("x"),
                          "history": lambda: store.s.history("user", "p")}
            for name, work in asked.items():
                answer = []
                check(elsewhere(lambda: answer.append(refused(work)) or True) and answer == [True], f"{what}: {name} is refused at once")
            check(elsewhere(lambda: store.close() or True), f"{what}: and it can be closed")
            again = kind.reopen(path)
            again.create("WWW-next")
            again.close()
            found = rows(path, kind is Protected)
            check(len(found) == 2 and b"VVV-" not in repr(found).encode(), f"{what}: a new store works, without what failed", found)

# P2.2b on 3dc8ab82: closed between the check of the access and the transaction.
for kind in (Legacy, Protected):
    print("closed while a write is on its way,", kind.name)
    with tempfile.TemporaryDirectory() as tmp:
        store = kind(Path(tmp) / "m.db")
        on_its_way, go_on, answered, leave, outcome = *(threading.Event() for _ in range(4)), []
        begin = store.s._transaction

        def held():
            on_its_way.set()
            go_on.wait(10)
            return begin()
        store.s._transaction = held

        def write():
            try:
                store.create("XXX-late")
                outcome.append("stored")
            except MemoryStoreError as exc:
                outcome.append(str(exc))
            answered.set()
            leave.wait(30)  # a new thread can get an ended one's id, and with it a lock it left behind
        writing = threading.Thread(target=write, daemon=True)
        writing.start()
        check(on_its_way.wait(10), "control: the write is on its way")
        store.close()
        go_on.set()
        answered.wait(10)
        check(len(outcome) == 1 and "closed" in outcome[0], "it is refused", outcome)
        check(elsewhere(lambda: store.close() or True), "and does not keep the lock")
        check(rows(Path(tmp) / "m.db", kind is Protected) == {}, "nothing was stored")
        leave.set()

# P2.3 on f1cabceb: the plain store lets a correction change the sensitivity, and a migrated chain keeps
# its public versions as plain rows.
print("a chain of mixed sensitivity, migrated")
for sensitivities in (("public", "private"), ("private", "public", "secret"), ("operational", "private", "private"),
                      ("private", "public"), ("secret", "private", "operational")):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "m.db"
        store = MemoryStore(str(path))
        versions = [store.create(subject="MMM-s", predicate="p", value="MMM-0", source_ref="MMM-r", sensitivity=sensitivities[0])]
        for n, s in enumerate(sensitivities[1:], 1):
            versions.append(store.correct(versions[-1].id, value=f"MMM-{n}", source_ref="MMM-r", sensitivity=s))
        public = store.create(subject="NNN-s", predicate="p", value="NNN", sensitivity="public")
        store.close()
        MemoryProtectionMigrator(path, MemoryProtectionCodec(Provider())).migrate()
        writer = Protected.reopen(path)
        try:
            writer.s.correct(public.id, access=LOCAL, expected_updated_at=before_update(path, public.id), value="NNN-2")
            check(False, "a public memory is not corrected here: it would be written as plain text")
        except ProtectedMemoryWriteError:
            check(rows(path, True)[public.id][0] == "active", "a public memory is not corrected here: it would be written as plain text")
        head = versions[-1]
        writer.s.delete(head.id, access=LOCAL, expected_updated_at=before_update(path, head.id))
        after = rows(path, True)
        check(all(empty(after[v.id]) for v in versions) and b"MMM-" not in files(path), f"{' -> '.join(sensitivities)}: all of it is forgotten", after)
        check(after[public.id][0] == "active", "the public memory beside it is untouched")
        writer.s.delete(public.id, access=LOCAL, expected_updated_at=before_update(path, public.id))
        check(empty(rows(path, True)[public.id]) and b"NNN" not in files(path), "and can be forgotten by itself (U2-M1h)", rows(path, True)[public.id])
        odd = sqlite3.connect(path)
        odd.execute("INSERT INTO agent_memories(id,subject,predicate,value,kind,sensitivity,source_type,confidence,review_status,"
                    "lifecycle_status,created_at,updated_at) VALUES('odd','s','p','v','note','unheard','user_explicit',1,'confirmed','active',1,1)")
        odd.commit()
        try:
            writer.s.delete("odd", access=LOCAL, expected_updated_at=1.0)
            check(False, "one of a sensitivity nobody knows is refused")
        except ProtectedMemoryWriteError:
            check(rows(path, True)["odd"][0] == "active", "one of a sensitivity nobody knows is refused")
        odd.execute("DELETE FROM agent_memories WHERE id='odd'")
        odd.commit()
        odd.close()
        writer.close()
        writer = Protected.reopen(path)  # the store still passes its own checks
        with ProtectedMemoryReader(path, MemoryProtectionCodec(Provider())) as reader:
            got = [reader.get(v.id, access=MemoryReadAccess.LOCAL_MANAGEMENT, include_deleted=True) for v in versions]
        check(all((g.subject, g.value, g.source_ref) == ("", "", None) for g in got), "and reads as empty tombstones")
        writer.close()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
