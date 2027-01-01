"""Only one process at a time may write to a store of personal memory (U2-M1g, activation stop 5).

The backend asks a restarted worker whether an earlier write is over, and it answers from what it
knows itself: a ticket it has never seen is not going to be stored. That is only true if the worker
before it has ended. The supervisor stops the process it started, and in the packaged worker the one
that does the work is a child of that. So the new one takes a lock that the system gives back when
the old one is gone, and has no route before it has it.
"""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import IO

WAIT_SECONDS = 10.0


class StoreInUse(RuntimeError):
    """Another process writes to the store."""


def leads_elsewhere(path: str | Path) -> bool:
    """A symbolic link, or what does the same on Windows without being called one: a junction, a mounted
    folder. The bit says that the name stands for another place, which a file in the cloud does not."""
    there = os.lstat(path)
    return stat.S_ISLNK(there.st_mode) or bool(getattr(there, "st_reparse_tag", 0) & 0x20000000)


def _no_link(name: str, flags: int) -> int:
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0), 0o666)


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


def may_be_a_lock(name: str | Path) -> None:
    """Raises if something is there that cannot be one. That is seen without taking it."""
    if not os.path.lexists(name):
        return
    if leads_elsewhere(name):
        # What it leads to can be replaced, and then the next one gets another file and another lock.
        raise OSError(f"{name} is a link; a lock must be a file of its own")
    if not stat.S_ISREG(os.lstat(name).st_mode):
        raise IsADirectoryError(f"{name} is to be a lock, and is no file")


def hold(store: Path, *, wait: float | None = None, lock: str = ".writer.lock") -> IO[bytes]:
    """The lock beside the store, held until it is closed or the process ends, however it ends.

    The file is never removed: that would let two in. For the same reason it may not be a link.
    """
    name = store.with_name(store.name + lock)
    may_be_a_lock(name)
    file = open(name, "ab", opener=_no_link)
    try:
        deadline = time.monotonic() + (WAIT_SECONDS if wait is None else wait)
        while not _try(file):
            if time.monotonic() >= deadline:
                raise StoreInUse(f"another process has {store.name}; it must end first")
            time.sleep(0.05)
        return file
    except BaseException:
        file.close()
        raise
