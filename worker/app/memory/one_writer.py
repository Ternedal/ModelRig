"""Only one process at a time may write to a store of personal memory (U2-M1g, activation stop 5).

The backend asks a restarted worker whether an earlier write is over, and it answers from what it
knows itself: a ticket it has never seen is not going to be stored. That is only true if the worker
before it has ended. The supervisor stops the process it started, and in the packaged worker the one
that does the work is a child of that. So the new one takes a lock that the system gives back when
the old one is gone, and has no route before it has it.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import IO

WAIT_SECONDS = 10.0


class StoreInUse(RuntimeError):
    """Another process writes to the store."""


def _try(file: IO[bytes]) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        import errno

        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


def hold(store: Path, *, wait: float | None = None) -> IO[bytes]:
    """The lock beside the store, held until it is closed or the process ends, however it ends.

    The file is never removed: that would let two in.
    """
    file = open(store.with_name(store.name + ".writer.lock"), "ab")
    try:
        deadline = time.monotonic() + (WAIT_SECONDS if wait is None else wait)
        while not _try(file):
            if time.monotonic() >= deadline:
                raise StoreInUse("another process writes to this store of personal memory; it must end first")
            time.sleep(0.05)
        return file
    except BaseException:
        file.close()
        raise
