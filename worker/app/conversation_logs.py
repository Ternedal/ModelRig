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
import unicodedata
from datetime import datetime, timezone
from typing import IO

DELETED = "tombstones.jsonl"
_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_LOG = re.compile(rf"({_ID})\.jsonl")
# As the backend reads a last line that was cut off: the id is written first.
_BEGINS = re.compile(rf'\{{"id":"({_ID})"'.encode())
_TOMBSTONE = re.compile(rf'\{{"id":"({_ID})","at":"([0-9T:.Z-]*)","device":"[A-Za-z0-9_-]{{1,64}}"\}}'.encode())
_TIME = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(\.(\d{1,9}))?Z", re.ASCII)
_DEVICE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9._:/+@-]*")
_FIELDS = {"v": int, "rev": int, "type": str, "at": str, "device": str, "id": str, "title": str, "source": str, "model": str,
           "seq": int, "client_message_id": str, "role": str, "content": str, "media_jobs": list}
_IN_ALL = ("v", "rev", "type", "at", "device")
_ITS_OWN = {"created": ("id", "title", "source", "model"), "title": ("title",), "message": ("seq", "client_message_id", "role", "content", "media_jobs")}
_DIGITS, _HEX, _ESCAPED = ({bytes([one]) for one in signs} for signs in (b"0123456789", b"0123456789abcdefABCDEF", b'"\\/bfnrt'))
_OWNER = ".owner.lock"
# The backend's own limits (model.go). What is beyond them is on the disk, and is not read.
MAX_IDS, MAX_LOG, MAX_ALL = 200_000, 64 << 20, 1 << 30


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
    name = os.path.normcase(name)
    return is_one_of_its(name) or name in (_OWNER, DELETED + ".tmp")


def _when(at: object) -> bool:
    """A time as the backend writes it, and not its nothing."""
    parts = _TIME.fullmatch(at) if isinstance(at, str) else None
    if parts is None:
        return False
    try:
        return datetime(*map(int, parts.groups()[:6])) != datetime(1, 1, 1) or bool((parts[8] or "").strip("0"))
    except ValueError:
        return False


def _deletes(line: bytes) -> str:
    """Which one a whole line deletes. Only as the backend writes it: it would also read a field in other letters,
    or the last of two, and then another could be meant than is read here."""
    one = _TOMBSTONE.fullmatch(line)
    return one[1].decode() if one and _when(one[2].decode()) else ""


def deleted(content: bytes) -> dict[str, bytes]:
    """The ids on the list, each with its line. What cannot be read is not guessed at, since any could be the one."""
    if len(content) > MAX_IDS * 512:
        raise ListUnreadable("the list of deleted conversations is longer than the backend reads")
    lines = content.split(b"\n")
    last, found = lines.pop(), {}
    for number, line in enumerate(lines, 1):
        ident = _deletes(line)
        if not ident:
            raise ListUnreadable(f"line {number} of the list of deleted conversations cannot be read")
        found.setdefault(ident, line)
    if last:
        ident, named = _deletes(last), _BEGINS.match(last)
        if not ident:  # cut off: that counts if it says which, and nothing after it is whole
            if named is None or b"}" in last:
                raise ListUnreadable("the list of deleted conversations ends in something that cannot be read")
            ident = named[1].decode()
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            last = json.dumps({"id": ident, "at": now, "device": "recovered"}, separators=(",", ":")).encode()
        found.setdefault(ident, last)
    return found


def _strict(pairs: list) -> dict:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("a field is there twice")
    return dict(pairs)


def _no(what: str):
    raise ValueError(f"{what} is no JSON")


def _json(text: str):
    return json.loads(text, object_pairs_hook=_strict, parse_constant=_no)


def _follows(event: object, ident: str, rev: int, seq: int, said: set[str]) -> bool:
    """Whether the backend takes an event as the next one of the conversation (model.go, check). Only what it writes in
    one of that type is taken: it reads the other fields too, and refuses the log for them, or does not, by rules of its own."""
    if not isinstance(event, dict) or any(key not in _FIELDS or type(value) is not _FIELDS[key] for key, value in event.items()):
        return False  # first of all: what follows can then be asked of any of them
    kind = event.get("type")
    if kind not in _ITS_OWN or any(key not in (*_IN_ALL, *_ITS_OWN[kind]) for key in event):
        return False
    get = event.get
    if get("v") != 1 or get("rev") != rev + 1 or not _when(get("at")) or not _DEVICE.fullmatch(get("device", "")):
        return False
    if (kind == "created") != (rev == 0):
        return False
    if kind == "created":
        return get("id") == ident and _title(get("title", "")) and all(len(get(label, "")) <= 100 and _LABEL.fullmatch(get(label, "")) for label in ("source", "model"))
    if kind == "title":
        return "title" in event and _title(event["title"])
    if get("seq") != seq + 1 or "content" not in event or get("role") not in ("user", "assistant"):
        return False
    jobs = get("media_jobs", [])
    whole = all(isinstance(job, dict) and job.keys() == {"job_id", "kind"} and isinstance(job["job_id"], str) and re.fullmatch(r"[0-9a-f]{32}", job["job_id"]) and job["kind"] in ("image", "video") for job in jobs)
    if not whole or len(jobs) > 32 or len({job["job_id"] for job in jobs}) != len(jobs) or not (event["content"] or jobs):
        return False
    return len(event["content"].encode()) <= 256 << 10 and bool(re.fullmatch(_ID, get("client_message_id", ""))) and event["client_message_id"] not in said


def _title(title: str) -> bool:
    return len(title) <= 200 and len(title.encode()) <= 800 and not any(unicodedata.category(sign) == "Cc" for sign in title)


class _Ends(Exception):
    """The bytes end before the value does."""


def _value(raw: bytes, at: int) -> int:
    """Where the JSON value that begins at [at] ends. By bytes, as the backend's own reader goes: _Ends if there is too
    little, and ValueError at the first one that cannot be there."""

    def sign(where: int) -> bytes:
        if where >= len(raw):
            raise _Ends
        return raw[where:where + 1]

    def past(where: int) -> int:
        while sign(where) in b" \t\r\n":
            where += 1
        return where

    def text(where: int) -> int:
        if sign(where) != b'"':
            raise ValueError("no text")
        where += 1
        while (one := sign(where)) != b'"':
            if one < b" ":
                raise ValueError("a control character")
            if one == b"\\":
                where += 1
                if sign(where) == b"u":
                    for _ in range(4):
                        where += 1
                        if sign(where) not in _HEX:
                            raise ValueError("no such character")
                elif sign(where) not in _ESCAPED:
                    raise ValueError("no such escape")
            where += 1
        return where + 1

    at = past(at)
    first = sign(at)
    if first == b'"':
        return text(at)
    if first in (b"{", b"["):
        end = b"}" if first == b"{" else b"]"
        at = past(at + 1)
        if sign(at) == end:
            return at + 1
        while True:
            if first == b"{":
                at = past(text(past(at)))
                if sign(at) != b":":
                    raise ValueError("no colon")
                at += 1
            at = past(_value(raw, at))
            if sign(at) == end:
                return at + 1
            if sign(at) != b",":
                raise ValueError("no comma")
            at += 1
    for word in (b"true", b"false", b"null"):
        if first == word[:1]:
            for number in range(len(word)):
                if sign(at + number) != word[number:number + 1]:
                    raise ValueError("no such word")
            return at + len(word)
    if first == b"-":
        at += 1
    if sign(at) not in _DIGITS:
        raise ValueError("no value")
    at = at + 1 if sign(at) == b"0" else _digits(sign, at)
    if sign(at) == b".":
        at = _digits(sign, at + 1)
    if sign(at) in (b"e", b"E"):
        at = _digits(sign, at + 2 if sign(at + 1) in (b"+", b"-") else at + 1)
    return at


def _digits(sign, at: int) -> int:
    if sign(at) not in _DIGITS:
        raise ValueError("no digit")
    while sign(at) in _DIGITS:
        at += 1
    return at


def _cut_off(tail: bytes) -> bool:
    """Whether this is the beginning of one line, so a write that was cut off. A whole line without its end is not,
    nor is anything else: the backend does not guess at those, and calls the conversation unavailable."""
    if not tail.startswith(b"{"):
        return False
    try:
        _value(tail, 0)
    except _Ends:
        return True
    except (ValueError, RecursionError):
        return False
    return False


def is_sound(ident: str, content: bytes) -> bool:
    """Whether the backend can read a log, as it would when it starts (durable.go, loadConversation)."""
    if len(content) > MAX_LOG:
        return False
    lines = content.split(b"\n")
    tail, rev, seq, said = lines.pop(), 0, 0, set()
    try:
        for line in lines:
            event = _json(line.decode())
            if not _follows(event, ident, rev, seq, said):
                return False
            rev += 1
            if event["type"] == "message":
                seq += 1
                said.add(event["client_message_id"])
    except (ValueError, RecursionError):
        return False
    return rev > 0 and (not tail or _cut_off(tail))  # one that was never begun is taken away when it starts


def looks_like_one(content: bytes) -> bool:
    """Whether a file begins as the log of a conversation does, wherever it lies and whatever it is called."""
    return content.startswith(b'{"v":1,"rev":1,"type":"created",')


def both(here: bytes, backup: bytes) -> bytes:
    """What is on either list, those that are here first and as they are."""
    lines = deleted(here)
    for ident, line in deleted(backup).items():
        lines.setdefault(ident, line)
    return b"".join(line + b"\n" for line in lines.values())


def goes_on_from(here: bytes, backup: bytes) -> bool:
    """Whether the log that is here has all that the other has, if both are sound. A last line that was cut off counts for nothing."""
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


def locks(path: str) -> list[str]:
    """The files that [hold] opens."""
    return [os.path.join(path, _OWNER)] if os.name == "nt" else []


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
