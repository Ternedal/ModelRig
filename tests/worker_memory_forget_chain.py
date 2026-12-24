"""U2-M1c (#2655): forgetting a memory forgets every version it replaced, in both stores."""
from __future__ import annotations

import hashlib
import hmac
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from app.agent3.memory import MemoryNotFound, MemoryStore  # noqa: E402
from app.agent3.memory_protected_reader import MemoryReadAccess, ProtectedMemoryReader  # noqa: E402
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
    def reopen(cls, path, before_erase=None):
        """An existing file. [before_erase] runs when the store is open and about to erase."""
        made, kind = cls.__new__(cls), MemoryStore if cls is Legacy else ProtectedMemoryWriter
        finish = kind._finish_earlier_forgetting

        def hooked(store):
            if before_erase:
                store._conn.execute("PRAGMA busy_timeout=20")
                before_erase()
            finish(store)
        kind._finish_earlier_forgetting = hooked
        try:
            made.s = MemoryStore(str(path)) if cls is Legacy else ProtectedMemoryWriter(path, MemoryProtectionCodec(Provider()))
        finally:
            kind._finish_earlier_forgetting = finish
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
    for forget_first in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.db"
            ids = earlier_version(path)
            if protected:
                MemoryProtectionMigrator(path, MemoryProtectionCodec(Provider())).migrate()
            before = rows(path, protected)
            check(before[ids["PPP"][0]][-2] == "PPP-subject" and before[ids["QQQ"][0]][0] == "superseded", "control: what it left")
            if forget_first:  # the store was busy when it was opened, so the forget itself must do it
                blocker = sqlite3.connect(path, isolation_level=None)
                store = kind.reopen(path, before_erase=lambda: blocker.execute("BEGIN IMMEDIATE"))
                check(rows(path, protected) == before, "control: opened while busy, nothing was erased yet")
                blocker.execute("ROLLBACK")
                blocker.close()
                store.s.delete(ids["PPP"][1]) if not protected else store.s.delete(
                    ids["PPP"][1], access=LOCAL, expected_updated_at=before_update(path, ids["PPP"][1]))
                gone = [*ids["PPP"], *ids["QQQ"]]
            else:
                store = kind.reopen(path)
                gone = [ids["PPP"][0], *ids["QQQ"]]
            after = rows(path, protected)
            check(all(empty(after[i]) for i in gone), "nothing is left of what was forgotten", after)
            check(all(after[i] == before[i] for i in before if i not in gone), "the rest is untouched")
            check(b"QQQ-" not in files(path), "nor in the files")
            store.close()
            with sqlite3.connect(path) as conn:
                when = conn.execute("SELECT updated_at,deleted_at FROM agent_memories WHERE id=?", (ids["PPP"][0],)).fetchone()
            conn.close()
            check(when == (5, 5), "when it was forgotten is not rewritten", when)

# P2.3 on f1cabceb: the plain store lets a correction change the sensitivity, and a migrated chain keeps
# its public versions as plain rows.
print("a chain of mixed sensitivity, migrated")
for sensitivities in (("public", "private"), ("private", "public", "secret"), ("operational", "private", "private")):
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
            writer.s.delete(public.id, access=LOCAL, expected_updated_at=before_update(path, public.id))
            check(False, "a public memory named by itself is still refused")
        except ProtectedMemoryWriteError:
            check(rows(path, True)[public.id][0] == "active", "a public memory named by itself is still refused")
        head = versions[-1]
        writer.s.delete(head.id, access=LOCAL, expected_updated_at=before_update(path, head.id))
        after = rows(path, True)
        check(all(empty(after[v.id]) for v in versions) and b"MMM-" not in files(path), f"{' -> '.join(sensitivities)}: all of it is forgotten", after)
        check(after[public.id][0] == "active", "the public memory beside it is untouched")
        writer.close()
        writer = Protected.reopen(path)  # the store still passes its own checks
        with ProtectedMemoryReader(path, MemoryProtectionCodec(Provider())) as reader:
            got = [reader.get(v.id, access=MemoryReadAccess.LOCAL_MANAGEMENT, include_deleted=True) for v in versions]
        check(all((g.subject, g.value, g.source_ref) == ("", "", None) for g in got), "and reads as empty tombstones")
        writer.close()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
