"""While personal memory is on, backups that hold it do not outlive their 30 days (U2-M1i, activation stop 3).

Making a backup deletes the old ones beside it, but if backups are no longer made, nobody would. So the
worker looks in every folder one has been made in, when it starts and four times a day.
"""
from __future__ import annotations

import logging
import threading

from .. import backup

EVERY_SECONDS = 6 * 3600.0
log = logging.getLogger(__name__)


def look_once() -> None:
    for folder in backup.folders():
        try:
            gone, left, unknown = backup.prune(folder)
        except FileNotFoundError:
            continue  # a disk that is not there now: looked for again
        except Exception as error:  # one folder must not keep the others
            log.warning("backups with personal memory: a folder could not be looked through (%s)", type(error).__name__)
            continue
        if gone:
            log.info("backups with personal memory: %d older than %d days deleted", len(gone), backup.PERSONAL_MEMORY_DAYS)
        if left:
            log.warning("backups with personal memory: %d older than %d days could NOT be deleted", len(left), backup.PERSONAL_MEMORY_DAYS)
        if unknown:
            log.warning("backups: %d older than %d days cannot be read, and may hold personal memory; they are kept", len(unknown), backup.PERSONAL_MEMORY_DAYS)


class BackupExpiry:
    def __init__(self, *, every: float | None = None):
        self._every = EVERY_SECONDS if every is None else every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="backup-expiry", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                look_once()
            except Exception as error:
                log.warning("backups with personal memory could not be looked through (%s)", type(error).__name__)
            if self._stop.wait(self._every):
                return

    def close(self) -> None:
        self._stop.set()
