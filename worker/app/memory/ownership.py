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
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

PERSONAL, AGENT3 = "personal", "agent3"
UNKNOWN = "unknown"  # something in it, and nobody has said whose
NEW = "new"  # not there, or nothing in it
_MARKS = {PERSONAL: 0x4B504D31, AGENT3: 0x4B414731}  # SQLite's application_id: "KPM1", "KAG1"
# What we have ever made. A store has these and nothing else, or it is not taken for one.
_PLAIN = set(
    "id subject predicate value kind sensitivity source_type source_ref confidence review_status lifecycle_status "
    "supersedes_id created_at updated_at expires_at deleted_at schema_version".split()
)
_ENCRYPTED = _PLAIN | set(
    "value_protected source_ref_protected protection_schema protection_provider protection_key_scope protection_state "
    "protection_fields protection_revision protection_updated_at".split()
)
_TABLES = {
    "agent_memories",
    "agent_memory_protection_migrations",
    "agent_memory_protected_lookup_migrations",
    "agent_memory_protected_verbatim_lookup",
}
_INDEXES = {"idx_agent_memories_lookup", "idx_agent_memories_updated", "idx_agent_memory_protected_verbatim_hmac"}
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


def _is_ours(store: sqlite3.Connection) -> bool:
    """Whether there is anything in it. Raises if that is not exactly what we make."""
    made = [(kind, name) for kind, name in store.execute("SELECT type,name FROM sqlite_master") if not name.lower().startswith("sqlite_")]
    if not made:
        return False
    tables = {name for kind, name in made if kind == "table"}
    others = {name for kind, name in made if kind != "table"}
    columns = {row[1]: row[5] for row in store.execute("PRAGMA table_info(agent_memories)")}
    if (
        "agent_memories" not in tables
        or not tables <= _TABLES
        or any(kind not in ("table", "index") for kind, _ in made)
        or not others <= _INDEXES
        or set(columns) not in (_PLAIN, _ENCRYPTED)
        or [name for name, key in columns.items() if key] != ["id"]
    ):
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
