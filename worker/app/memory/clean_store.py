"""A store from before is cleaned once, before personal memory uses it (U2-M1h, activation stop 6).

What is erased now is overwritten (`secure_delete`). An earlier version left that to how SQLite was
built, so text that was erased then can still lie in unused parts of the file. VACUUM builds the file
anew from what is in force. It is written in the file's header that it has been done.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

CLEANED = 1  # PRAGMA user_version, which nothing else in the store uses


class NotCleaned(RuntimeError):
    """Something may be left from before, so the store is not used."""


def clean(store: Path) -> bool:
    """Whether it had to be. The caller holds the store: nobody else writes to it."""
    with closing(sqlite3.connect(str(store), timeout=5, isolation_level=None)) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] >= CLEANED:
            return False
        try:
            conn.execute("PRAGMA temp_store=MEMORY")  # or the text would pass through a file of its own
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("VACUUM")
            # In WAL mode the new file is in the log until this has succeeded, and the old one in place.
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                raise NotCleaned("a store of personal memory from before could not be cleaned: something reads it")
        except sqlite3.Error as error:
            raise NotCleaned(f"a store of personal memory from before could not be cleaned: {error}") from error
        conn.execute(f"PRAGMA user_version={CLEANED}")
    return True
