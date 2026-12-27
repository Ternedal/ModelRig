"""Whose the memory store is (U2-M1e).

Personal memory and Agent 3's own memory use one file. Personal memory is given to one device at a
time, and Agent 3 knows nothing of that: every paired device can ask it to list, change and delete
what is there, or to plan with it. So it is one or the other. A store that personal memory has ever
been switched on for says so itself, in the file's header, and Agent 3 stays out of it, also when
personal memory is switched off again: what was remembered is still there.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

PERSONAL = 0x4B504D31  # "KPM1", SQLite's application_id. It follows a copy and a backup of the file.
_SWITCHES = ("KALIV_MEMORY4_WRITE_ENABLED", "KALIV_MEMORY4_CONTEXT_ENABLED", "KALIV_PERSONAL_MEMORY_API")


def personal_memory_is_on() -> bool:
    return any(os.getenv(name, "").strip() == "1" for name in _SWITCHES)


def is_personal(path: Path | str) -> bool:
    """Opens nothing that is not there. A file that cannot be read raises: that is no "no"."""
    file = Path(path)
    if not file.exists():
        return False
    with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as store:
        return store.execute("PRAGMA application_id").fetchone()[0] == PERSONAL


def make_personal(path: Path | str) -> None:
    """Before the first memory is stored. In the same log as what comes after it, so it is not lost alone."""
    with closing(sqlite3.connect(str(path), timeout=5)) as store:
        [now] = store.execute("PRAGMA application_id").fetchone()
        if now == PERSONAL:
            return
        if now != 0:
            raise RuntimeError("the memory store belongs to something else")
        store.execute(f"PRAGMA application_id={PERSONAL}")
        store.commit()
    if not is_personal(path):
        raise RuntimeError("the memory store could not be marked as personal")
