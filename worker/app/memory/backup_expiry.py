"""While personal memory or conversations are on, backups that hold them do not outlive their 30 days (U2-M1i, activation stop 3).

Making a backup deletes the old ones beside it, but if backups are no longer made, nobody would. So the
worker looks in every folder one has been made in, when it starts and four times a day.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from functools import wraps
from typing import Any, Callable

from .. import backup

EVERY_SECONDS = 6 * 3600.0
END_SECONDS = 10.0
log = logging.getLogger(__name__)


def look_once(may: backup.MayDelete | None = None) -> None:
    may = may or backup.MayDelete()
    for folder in backup.folders():
        if may.over:
            return
        try:
            gone, left, not_ours = backup.prune(folder, may=may)
        except FileNotFoundError:
            continue  # a disk that is not there now: looked for again
        except Exception as error:  # one folder must not keep the others
            log.warning("backups with personal memory: a folder could not be looked through (%s)", type(error).__name__)
            continue
        if gone:
            log.info("backups with personal memory: %d older than %d days deleted", len(gone), backup.PERSONAL_MEMORY_DAYS)
        if left:
            log.warning("backups with personal memory: %d older than %d days could NOT be deleted", len(left), backup.PERSONAL_MEMORY_DAYS)
        if not_ours:
            log.info("backups: %d files are called as one, but are not known to be made here; let be", len(not_ours))


_turn = threading.Lock()  # one looks at a time in this process, also if one before it has not come to its end


class BackupExpiry:
    def __init__(self, *, every: float | None = None):
        self._every = EVERY_SECONDS if every is None else every
        self._stop, self._may = threading.Event(), backup.MayDelete()
        self._thread = threading.Thread(target=self._run, name="backup-expiry", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not _turn.acquire(timeout=0.1):
            if self._stop.is_set():
                return
        try:
            while not self._stop.is_set():
                try:
                    look_once(self._may)
                except Exception as error:
                    log.warning("backups with personal memory could not be looked through (%s)", type(error).__name__)
                self._stop.wait(self._every)
        finally:
            _turn.release()

    def close(self) -> None:
        """From here on no deletion begins. A big archive that is being read, or a disk that does not answer,
        is not waited for without end: that thread ends by itself, and until then no other begins to look."""
        self._may.take_back(END_SECONDS)
        self._stop.set()
        self._thread.join(END_SECONDS)
        if self._thread.is_alive():
            log.warning("backups with personal memory: one is still being read; it will not be deleted now")


def compose_backup_expiry_lifespan(inner_lifespan: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """One for the process, while any part of personal memory is on, also if it is only read, or conversations are. Outermost: it
    begins when the whole worker has started, so a start that fails deletes nothing, and it ends first.

    ``__wrapped__`` keeps pointing at the innermost owner, as in compose_health_warmup_lifespan.
    """
    owner = getattr(inner_lifespan, "__wrapped__", inner_lifespan)

    @wraps(inner_lifespan)
    @asynccontextmanager
    async def composed(app: Any):
        async with inner_lifespan(app) as state:
            on = any(getattr(app.state, f"memory4_{part}_mounted", False) for part in ("write", "context"))
            on = on or os.getenv("KALIV_CONVERSATIONS_API", "0") == "1"  # as the backend reads it: those are in the backups too
            expiry = BackupExpiry() if on else None
            try:
                yield state
            finally:
                if expiry is not None:
                    await asyncio.to_thread(expiry.close)

    composed.__wrapped__ = owner  # type: ignore[attr-defined]
    return composed
