"""Whose the memory store is (U2-M1e).

Personal memory and Agent 3's own memory have the same format and, unless told otherwise, the same
file. Personal memory is given to one device at a time, and Agent 3 knows nothing of that: every
paired device can ask it to list, change and delete what is there, or to plan with it. So a store has
one owner. The owner is written in the file's own header before the store is opened, in one step that
only one process can win, and it is never changed. That is why nobody who has the store open can have
it become somebody else's.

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
_SWITCHES = ("KALIV_MEMORY4_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_PERSONAL_MEMORY_API")


class NotAMemoryStore(RuntimeError):
    """A database of something else. It has not been changed."""


def personal_memory_is_on() -> bool:
    return any(os.getenv(name, "").strip() == "1" for name in _SWITCHES)


def _read(store: sqlite3.Connection) -> str:
    [mark] = store.execute("PRAGMA application_id").fetchone()
    for owner, known in _MARKS.items():
        if mark == known:
            return owner
    names = {name for [name] in store.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    if mark or (names and "agent_memories" not in names):
        raise NotAMemoryStore("the file set for memory is another program's database")
    if names and store.execute("SELECT 1 FROM agent_memories LIMIT 1").fetchone():
        return UNKNOWN
    return NEW


def owner_of(path: Path | str) -> str:
    """Changes nothing and makes no file. One that is no database raises: that is no answer."""
    file = Path(path)
    if not file.exists():
        return NEW
    with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as store:
        return _read(store)


def claim(path: Path | str, owner: str, *, said_by_operator: bool = False) -> str:
    """Makes the store [owner]'s if it is nobody's, and says whose it is then."""
    now = owner_of(path)  # first without being able to change it: it can be another program's
    if now in _MARKS:
        return now
    file = Path(path)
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
        now = owner_of(file) if want == "show" else claim(file, want, said_by_operator=True)
    except (NotAMemoryStore, sqlite3.Error) as why:
        print(f"{file}: {why}", file=sys.stderr)
        return 1
    print(f"{file}: {now}")
    return 0 if want in ("show", now) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
