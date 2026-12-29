"""While personal memory is on, backups that hold it do not outlive their 30 days (U2-M1i, activation stop 3).

Making a backup deletes the old ones beside it, but if backups are no longer made, nobody would. So the
worker looks in every folder one has been made in, when it starts and four times a day.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from .. import backup

EVERY_SECONDS = 6 * 3600.0
END_SECONDS = 10.0
log = logging.getLogger(__name__)


def look_once(stop: Callable[[], bool] = lambda: False) -> None:
    for folder in backup.folders():
        if stop():
            return
        try:
            gone, left, not_ours = backup.prune(folder, stop=stop)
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
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="backup-expiry", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not _turn.acquire(timeout=0.1):
            if self._stop.is_set():
                return
        try:
            while not self._stop.is_set():
                try:
                    look_once(self._stop.is_set)
                except Exception as error:
                    log.warning("backups with personal memory could not be looked through (%s)", type(error).__name__)
                self._stop.wait(self._every)
        finally:
            _turn.release()

    def close(self) -> None:
        """From here on nothing is deleted. A big archive that is being read, or a disk that does not answer,
        is not waited for without end: that thread ends by itself, and until then no other begins to look."""
        self._stop.set()
        self._thread.join(END_SECONDS)
        if self._thread.is_alive():
            log.warning("backups with personal memory: one is still being read; it will not be deleted now")


_STATE, _WHO = "memory4_backup_expiry", "memory4_backup_expiry_for"


def begin(app: Any, who: str) -> None:
    """One for the process, as long as any part of personal memory is on: also if it is only read. Called by
    the lifespans when the worker has started, not when a part is mounted: a start that fails leaves nothing."""
    needed = getattr(app.state, _WHO, None) or set()
    if not needed:
        setattr(app.state, _STATE, BackupExpiry())
    setattr(app.state, _WHO, needed | {who})


def end(app: Any, who: str) -> None:
    needed = getattr(app.state, _WHO, None) or set()
    setattr(app.state, _WHO, needed - {who})
    if needed == {who}:
        getattr(app.state, _STATE).close()
        setattr(app.state, _STATE, None)
