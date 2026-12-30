"""The rig's conversations as the backend keeps them (backend/internal/conversations), for backup and restore (U1/U2, Anders 29/12).

The folder has one log for each conversation, `<id>.jsonl`, which is only ever added to, and a list of those that are
deleted, `tombstones.jsonl`. An id is never used again. So two things hold here, whichever is the older, the rig or the
backup: what is on the list of either stays deleted, and of two logs where one goes on from the other the longer is kept.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from typing import IO

DELETED = "tombstones.jsonl"
_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_LOG = re.compile(rf"({_ID})\.jsonl")
# As the backend reads a last line that was cut off: the id is written first.
_BEGINS = re.compile(rf'\{{"id":"({_ID})"'.encode())
_OWNER = ".owner.lock"


class ListUnreadable(ValueError):
    """Which conversations are deleted cannot be told, so none may be put back."""


def folder(devices: str) -> str:
    """As ConversationsDir() in the backend: beside its device list, unless it is set."""
    return (os.getenv("MODELRIG_CONVERSATIONS_DIR") or "").strip() or os.path.join(os.path.dirname(devices), "conversations")


def id_of(name: str) -> str:
    """Which conversation a file is the log of, or none."""
    log = _LOG.fullmatch(name)
    return log[1] if log else ""


def is_one_of_its(name: str) -> bool:
    return name == DELETED or bool(id_of(name))


def is_the_backends(name: str) -> bool:
    """Also what it only has while it works: its lock, which nobody else can read on Windows, and a list in the making."""
    return is_one_of_its(name) or name in (_OWNER, DELETED + ".tmp")


def deleted(content: bytes) -> dict[str, bytes]:
    """The ids on the list, each with its line. What cannot be read is not guessed at, since any could be the one."""
    lines = content.split(b"\n")
    last, found = lines.pop(), {}
    for number, line in enumerate(lines, 1):
        try:
            one = json.loads(line)
            ident, at = one["id"], one["at"]
        except (ValueError, TypeError, LookupError):
            ident = at = None
        if not isinstance(ident, str) or not re.fullmatch(_ID, ident) or not isinstance(at, str) or not line.startswith(b"{"):
            raise ListUnreadable(f"line {number} of the list of deleted conversations cannot be read")
        found.setdefault(ident, line)
    if last:
        named = _BEGINS.match(last)
        if named is None:
            raise ListUnreadable("the list of deleted conversations ends in something that names none")
        ident = named[1].decode()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        found.setdefault(ident, json.dumps({"id": ident, "at": now, "device": "recovered"}, separators=(",", ":")).encode())
    return found


def both(here: bytes, backup: bytes) -> bytes:
    """What is on either list, those that are here first and as they are."""
    lines = {**deleted(backup), **deleted(here)}
    order = [*deleted(here), *(ident for ident in deleted(backup) if ident not in deleted(here))]
    return b"".join(lines[ident] + b"\n" for ident in order)


def goes_on_from(here: bytes, backup: bytes) -> bool:
    """Whether the log that is here has all that the other has. A last line that was cut off counts for nothing."""
    return here.startswith(backup[:backup.rfind(b"\n") + 1])


def read(path: str) -> bytes:
    """A log or the list, or nothing if it is not there. A line that is being written is given time to end."""
    content = b""
    for _ in range(20):
        try:
            with open(path, "rb") as file:
                content = file.read()
        except FileNotFoundError:
            return b""
        if not content or content.endswith(b"\n"):
            break
        time.sleep(0.05)
    return content


class InUse(RuntimeError):
    """The backend has the folder open."""


def hold(path: str) -> IO[bytes] | "_Folder":
    """What the backend holds while it has the folder open (owner.go): on Windows a file in it that nobody else can
    open, elsewhere a lock on the folder itself. Held here meanwhile, so that it cannot begin."""
    if os.name == "nt":
        try:
            return open(os.path.join(path, _OWNER), "ab")
        except PermissionError as error:
            raise InUse(f"{path} is in use by the backend, or out of reach") from error
    return _Folder(path)


class _Folder:
    def __init__(self, path: str) -> None:
        import fcntl

        self._it = os.open(path, os.O_RDONLY)
        try:
            fcntl.flock(self._it, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            os.close(self._it)
            raise InUse(f"{path} is in use by the backend") from error
        except BaseException:
            os.close(self._it)
            raise

    def close(self) -> None:
        os.close(self._it)
