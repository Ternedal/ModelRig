"""Whose the memory store is (U2-M1e).

Personal memory and Agent 3's own memory have the same format and, unless told otherwise, the same
file. Personal memory is given to one device at a time, and Agent 3 knows nothing of that: every
paired device can ask it to list, change and delete what is there, or to plan with it. So a store has
one owner. The owner is written in the file's own header before the store is opened, in one step that
only one process can win, and it is never changed. That is why nobody who has the store open can have
it become somebody else's.

It rests on all meaning the same file by the same name. So whoever opens a store gets its path from
[the_store], and what was opened is asked once more ([must_be]).

A store from before this, with something in it, has no owner written. It can hold what a person said
or what Agent 3 noted, and the file does not say which. Agent 3 does not get it until the operator has
said that it is Agent 3's:

    python -m app.memory.ownership agent3 <file>       (from the worker's folder)

Personal memory may take it, because that only makes it harder to reach.
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
from contextlib import closing
from functools import cache
from pathlib import Path

PERSONAL, AGENT3 = "personal", "agent3"
UNKNOWN = "unknown"  # something in it, and nobody has said whose
NEW = "new"  # not there, or nothing in it
_MARKS = {PERSONAL: 0x4B504D31, AGENT3: 0x4B414731}  # SQLite's application_id: "KPM1", "KAG1"
# What we have ever made: the plain store, and what encrypting it adds. A store has nothing else, and
# what it has is just this, or it is not taken for one: opening it for use erases rows in some of them.
_PLAIN = """
CREATE TABLE agent_memories (
  id TEXT PRIMARY KEY, subject TEXT NOT NULL, predicate TEXT NOT NULL, value TEXT NOT NULL, kind TEXT NOT NULL,
  sensitivity TEXT NOT NULL, source_type TEXT NOT NULL, source_ref TEXT, confidence REAL NOT NULL,
  review_status TEXT NOT NULL, lifecycle_status TEXT NOT NULL, supersedes_id TEXT, created_at REAL NOT NULL,
  updated_at REAL NOT NULL, expires_at REAL, deleted_at REAL, schema_version INTEGER NOT NULL DEFAULT 1,
  FOREIGN KEY(supersedes_id) REFERENCES agent_memories(id));
CREATE INDEX idx_agent_memories_lookup ON agent_memories(subject,predicate,lifecycle_status,review_status);
CREATE INDEX idx_agent_memories_updated ON agent_memories(updated_at DESC);
"""
_ENCRYPTED = _PLAIN + """
ALTER TABLE agent_memories ADD COLUMN value_protected TEXT;
ALTER TABLE agent_memories ADD COLUMN source_ref_protected TEXT;
ALTER TABLE agent_memories ADD COLUMN protection_schema TEXT;
ALTER TABLE agent_memories ADD COLUMN protection_provider TEXT;
ALTER TABLE agent_memories ADD COLUMN protection_key_scope TEXT;
ALTER TABLE agent_memories ADD COLUMN protection_state TEXT NOT NULL DEFAULT 'plaintext';
ALTER TABLE agent_memories ADD COLUMN protection_fields TEXT NOT NULL DEFAULT '';
ALTER TABLE agent_memories ADD COLUMN protection_revision INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agent_memories ADD COLUMN protection_updated_at REAL;
CREATE TABLE agent_memory_protection_migrations (
  id TEXT PRIMARY KEY, schema TEXT NOT NULL, provider TEXT NOT NULL, key_scope TEXT NOT NULL, state TEXT NOT NULL,
  started_at REAL NOT NULL, updated_at REAL NOT NULL, completed_at REAL, protected_total INTEGER NOT NULL DEFAULT 0,
  rows_protected INTEGER NOT NULL DEFAULT 0, rows_redacted INTEGER NOT NULL DEFAULT 0,
  rows_remaining_plaintext INTEGER NOT NULL DEFAULT 0, source_refs_protected INTEGER NOT NULL DEFAULT 0,
  batch_commits INTEGER NOT NULL DEFAULT 0, scrub_completed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE agent_memory_protected_lookup_migrations (
  id TEXT PRIMARY KEY, schema TEXT NOT NULL, provider TEXT NOT NULL, key_scope TEXT NOT NULL, state TEXT NOT NULL,
  key_ciphertext_b64 TEXT NOT NULL, key_ciphertext_sha256 TEXT NOT NULL, started_at REAL NOT NULL,
  updated_at REAL NOT NULL, completed_at REAL, indexed_rows INTEGER NOT NULL DEFAULT 0,
  batch_commits INTEGER NOT NULL DEFAULT 0);
CREATE TABLE agent_memory_protected_verbatim_lookup (
  memory_id TEXT PRIMARY KEY, schema TEXT NOT NULL, value_hmac TEXT NOT NULL, indexed_at REAL NOT NULL,
  FOREIGN KEY(memory_id) REFERENCES agent_memories(id));
CREATE INDEX idx_agent_memory_protected_verbatim_hmac ON agent_memory_protected_verbatim_lookup(value_hmac,memory_id);
"""
_NEVER_OURS = re.compile(r"\b(check|collate|strict|without|autoincrement|unique|generated|virtual|conflict|deferrable)\b", re.IGNORECASE)
_SWITCHES = ("KALIV_MEMORY4_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_PERSONAL_MEMORY_API")


class NotAMemoryStore(RuntimeError):
    """A database of something else. It has not been changed."""


def personal_memory_is_on() -> bool:
    return any(os.getenv(name, "").strip() == "1" for name in _SWITCHES)


def the_store(path: Path | str) -> Path:
    """The one name to open it by. SQLite keeps its log beside the name it was given, so two names for
    one file are two logs, and then neither sees what the other does."""
    file = Path(path).resolve()
    if file.exists() and (not file.is_file() or file.stat().st_nlink > 1):
        raise NotAMemoryStore("the file set for memory has more than one name, or is no file")
    return file


def _shape(store: sqlite3.Connection) -> dict[str, object]:
    """What each table and index is, as SQLite itself understands it."""
    shape: dict[str, object] = {}
    for kind, name, table, sql in store.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchall():
        if name.lower().startswith("sqlite_"):  # SQLite's own; nobody else may use the name
            continue
        if kind == "table" and not _NEVER_OURS.search(sql):
            columns = store.execute('SELECT name,type,"notnull",dflt_value,pk,hidden FROM pragma_table_xinfo(?)', (name,))
            keys = store.execute('SELECT "table","from","to",on_update,on_delete FROM pragma_foreign_key_list(?)', (name,))
            shape[name] = (sorted(map(repr, columns)), sorted(map(repr, keys)))
        elif kind == "index":
            how = store.execute('SELECT "unique",partial FROM pragma_index_list(?) WHERE name=?', (table, name)).fetchall()
            shape[name] = (table, how, store.execute('SELECT name,"desc",coll,key FROM pragma_index_xinfo(?)', (name,)).fetchall())
        else:
            shape[name] = kind
    return shape


@cache
def _ours() -> tuple[dict[str, object], ...]:
    shapes = []
    for script in (_PLAIN, _ENCRYPTED):
        with closing(sqlite3.connect(":memory:")) as store:
            store.executescript(script)
            shapes.append(_shape(store))
    return tuple(shapes)


def _is_ours(store: sqlite3.Connection) -> bool:
    """Whether there is anything in it. Raises if that is not just what we make. An index, or a table
    beside the memories, can be missing: a start or an encryption that was cut off leaves it so."""
    there = _shape(store)
    if not there:
        return False
    if "agent_memories" not in there or not any(all(ours.get(name) == what for name, what in there.items()) for ours in _ours()):
        raise NotAMemoryStore("the file set for memory is not a memory store")
    return True


def _mark(store: sqlite3.Connection) -> str | None:
    [mark] = store.execute("PRAGMA application_id").fetchone()
    if mark == 0:
        return None
    for owner, known in _MARKS.items():
        if mark == known:
            return owner
    raise NotAMemoryStore("the file set for memory is another program's database")


def mark_in_header(header: bytes) -> str | None:
    """The owner that the first 100 bytes of a store say, for one that is not open and may be damaged."""
    mark = int.from_bytes(header[68:72], "big")
    return next((owner for owner, known in _MARKS.items() if known == mark), None)


def opened(content: bytes) -> sqlite3.Connection:
    """A database that is not a file here, such as one in a backup. Raises if it is none, or damaged."""
    store = sqlite3.connect(":memory:")
    try:
        # Its log is not there, and in memory SQLite does not open one that says it has one.
        store.deserialize(content[:18] + b"\1\1" + content[20:])
        [state] = store.execute("PRAGMA quick_check(1)").fetchone()
        if state != "ok":
            raise sqlite3.DatabaseError(state)
        return store
    except BaseException:
        store.close()
        raise


def owner_in(content: bytes) -> str:
    """Whose the store is that is not a file here. Raises if it is damaged, or no memory store."""
    if not content:
        return NEW
    with closing(opened(content)) as store:
        return _read(store)


def _read(store: sqlite3.Connection) -> str:
    owner, something = _mark(store), _is_ours(store)
    if owner:
        return owner
    if something and store.execute("SELECT 1 FROM agent_memories LIMIT 1").fetchone():
        return UNKNOWN
    return NEW


def must_be(owner: str, *opened: object) -> None:
    """Of what has been opened, before anybody can ask it: not only of what was looked at before."""
    for store in opened:
        if _mark(store._conn) != owner:  # type: ignore[attr-defined]
            raise NotAMemoryStore(f"the store that was opened is not {owner}'s")


def owner_of(path: Path | str) -> str:
    """Changes nothing and makes no file. One that is no database raises: that is no answer."""
    file = the_store(path)
    if not file.exists():
        return NEW
    with closing(sqlite3.connect(f"{file.as_uri()}?mode=ro", uri=True, timeout=5)) as store:
        return _read(store)


def claim(path: Path | str, owner: str, *, said_by_operator: bool = False) -> str:
    """Makes the store [owner]'s if it is nobody's, and says whose it is then."""
    now = owner_of(path)  # first without being able to change it: it can be another program's
    if now in _MARKS:
        return now
    file = the_store(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(file), timeout=5, isolation_level=None)) as store:
        store.execute("BEGIN IMMEDIATE")  # from here on nobody else can write to it
        try:
            now = _read(store)
            if now == NEW or (now == UNKNOWN and (owner == PERSONAL or said_by_operator)):
                store.execute(f"PRAGMA application_id={_MARKS[owner]}")
                now = _read(store)
            store.execute("COMMIT")
        except BaseException:
            store.execute("ROLLBACK")
            raise
    return now


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("show", *_MARKS):
        print("python -m app.memory.ownership show|agent3|personal <file>", file=sys.stderr)
        return 2
    want, file = argv
    if not Path(file).is_file():
        print(f"{file} is not there", file=sys.stderr)
        return 1
    try:
        file = the_store(file)
        before = owner_of(file)
        now = before if want == "show" else claim(file, want, said_by_operator=True)
    except (NotAMemoryStore, sqlite3.Error) as why:
        print(f"{file}: {why}", file=sys.stderr)
        return 1
    print(f"{file}: {now}" if now == before else f"{file}: {now}, was {before}")
    return 0 if want in ("show", now) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
