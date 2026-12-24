"""U2-M1c (#2655): forgetting a memory forgets every version it replaced, in both stores."""
from __future__ import annotations

import hashlib
import hmac
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from app.agent3.memory import MemoryNotFound, MemoryStore  # noqa: E402
from app.agent3.memory_protected_writer import MemoryWriteAccess, ProtectedMemoryWriter  # noqa: E402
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

        # Someone is reading: the erasure still commits, and the files are clean once they are done.
        reader = sqlite3.connect(path)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM agent_memories").fetchone()
        last = store.create("FFF-read")
        mark = rows(path, protected)[last.id][3 if protected else 1]
        mark = mark if isinstance(mark, bytes) else str(mark).encode()
        store.s._conn.execute("PRAGMA busy_timeout=50")
        store.delete(last)
        check(empty(rows(path, protected)[last.id]), "an open reader does not stop a forget")
        reader.close()
        store.close()
        check(mark not in files(path), "nor keep its text once everything is closed")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
