"""Kaliv backup & restore.

Bundles the persistent rig state that cannot be rebuilt from the repo into one
timestamped archive, and restores it. The archive deliberately contains data,
not installation artifacts or operator secrets.

The backup inventory follows the current 2.x persistent stores:

  rag.db                       embedding index
  data.json                    Go backend pairing/device-token state
  audit.db                     append-only tool audit log
  tools-state.json             persisted tool kill-switch state
  jobs.db                      async job state
  schedules.db                 schedules + scheduler approval-use state
  agent3-*.db                  Agent 3 runs/reviews/replans/memory/plans/approvals
  home-rig-*.db/data-sharing   home-rig pilot authorization/audit state
  notes/                       what note_append wrote
  conversations/               the backend's logs of the conversations on the rig, and which are deleted

WHAT IS NOT INCLUDED: model weights (re-pullable via Ollama), Piper voices,
repository files, modelrig.env, API keys, approval secrets or other credentials.
Those are installation/configuration inputs, not portable data archives.

Schema 1 is the original V7 inventory. Schema 2 is the 2.x inventory up to v2.0.23.
Schema 3 has the conversations too, and says whose the memory store in it is, so that
one without that cannot pass for one from before there was personal memory.
New code accepts all so old backups remain restorable; new archives use the newest
so old code fails closed instead of accepting an archive whose newer keys it
would silently skip.

The manifest records a schema version and every stored file's sha256, so a
restore can refuse a corrupt or truncated archive instead of writing half of one
over live data. For a cross-machine migration, stop the appliance first; the
Windows migration wrapper in scripts/migrate-new-rig-state.ps1 does that and
fails closed if ModelRig processes remain alive.

A database in use has its newest content in a log beside it, so it is copied through SQLite
and not as a file: what was stored when the backup began is in it, also while Kaliv runs.

A backup that holds personal memory or conversations is deleted after 30 days (U2, Anders 29/12), so what is
forgotten or deleted goes from the backups too. It is a cleaning that comes by, not a clock: when a new one is made, by `prune`, and by the
worker while personal memory or conversations are on, in every folder a backup has been made in.

Usage:
    python -m worker.app.backup create  [--out DIR]
    python -m worker.app.backup prune   [--out DIR]
    python -m worker.app.backup restore ARCHIVE.tar.gz [--force] [--skip-damaged]
    python -m worker.app.backup verify  ARCHIVE.tar.gz
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO, Callable, NamedTuple, Optional

BACKUP_SCHEMA = 3
SUPPORTED_BACKUP_SCHEMAS = frozenset({1, 2, BACKUP_SCHEMA})
CONVERSATIONS_KEY = "conversations"
_WITH_OWNER = 3  # from here on a backup says whose the memory store in it is
_NOT_KNOWN = "not known"
_MADE_BY = "kaliv-backup"
MEMORY_KEY = "agent3-memory.db"
PERSONAL_MEMORY_DAYS = 30
ANOTHER_SECONDS = 600.0
SNAPSHOT_SECONDS = 30.0
_ARCHIVE = re.compile(r"kaliv-backup-(\d{8}-\d{6})(-\d+)?\.tar\.gz")
_WORK = ".kaliv-backup-"
_AWAY = ".before-restore"
_WORK_MARK = "kaliv-backup-in-the-making"
_WORK_ARCHIVE = "archive.tar.gz"
_WORK_NOTE = "note"
PERSONS_KEY = "persons-registry.json"
_LOCKS = {"data.json": ".lock", MEMORY_KEY: ".writer.lock", PERSONS_KEY: ".writer.lock"}  # what Kaliv holds beside them while it runs
_BESIDE = ("-wal", "-shm", "-journal")  # what SQLite keeps beside a database

# Resolve paths exactly like the worker. Relative defaults are anchored under
# the stable Kaliv data root; explicit env overrides continue to win.
from . import conversation_logs  # noqa: E402
from . import paths as _paths  # noqa: E402
from . import person_registry  # noqa: E402
from .person_registry import registry_path, unmoved  # noqa: E402


@dataclass
class Item:
    key: str          # stable name inside the archive
    path: str         # absolute source path on the rig
    kind: str         # "file" or "dir"
    required: bool    # a missing required item aborts restore; optional is fine

    @property
    def database(self) -> bool:
        return self.kind == "file" and self.key.endswith(".db")


def _resolved(default: str, env: str) -> str:
    return _paths.resolve(default, env=env)


def _backend_data() -> str:
    # The Go server reads its device-token file from MODELRIG_DATA. Honour an
    # explicit value verbatim; otherwise use the conventional stable data root.
    value = os.getenv("MODELRIG_DATA")
    if value:
        return value
    return _paths.resolve("./modelrig-data.json")


def _notes_dir() -> str:
    """As tools.tools_dir(). Not asked there: importing tools opens the audit database, so a restore
    would find one on a new machine and refuse, and Windows would not let it be replaced."""
    return os.getenv("KALIV_TOOLS_DIR") or os.path.join(os.path.expanduser("~"), "Documents", "Kaliv")


def items() -> list[Item]:
    """Return the authoritative portable-state inventory.

    Keep create and restore on one list so they cannot disagree. All stores are
    optional because a feature that has never been used legitimately has no file
    yet. Once present, however, it is part of the migration archive.
    """
    files = [
        ("rag.db", "./modelrig-rag.db", "MODELRIG_DB"),
        ("audit.db", "./kaliv-audit.db", "KALIV_AUDIT_DB"),
        ("tools-state.json", "./kaliv-tools-state.json", "KALIV_TOOLS_STATE"),
        ("jobs.db", "./modelrig-jobs.db", "MODELRIG_JOBS_DB"),
        ("schedules.db", "./kaliv-schedules.db", "KALIV_SCHEDULES_DB"),
        ("agent3-runs.db", "./kaliv-agent3.db", "KALIV_AGENT3_DB"),
        (
            "agent3-read-reviews.db",
            "./kaliv-agent3-read-reviews.db",
            "KALIV_AGENT3_REVIEW_DB",
        ),
        ("agent3-replans.db", "./kaliv-agent3-replans.db", "KALIV_AGENT3_REPLAN_DB"),
        (
            "agent3-replan-previews.db",
            "./kaliv-agent3-replan-previews.db",
            "KALIV_AGENT3_REPLAN_PREVIEW_DB",
        ),
        ("agent3-memory.db", "./kaliv-agent3-memory.db", "KALIV_AGENT3_MEMORY_DB"),
        (
            "agent3-memory-grants.db",
            "./kaliv-agent3-memory-grants.db",
            "KALIV_AGENT3_MEMORY_GRANT_DB",
        ),
        ("agent3-plans.db", "./kaliv-agent3-plans.db", "KALIV_AGENT3_PLAN_DB"),
        (
            "agent3-task-plans.db",
            "./kaliv-agent3-task-plans.db",
            "KALIV_AGENT3_TASK_PLAN_DB",
        ),
        (
            "agent3-approvals.db",
            "./kaliv-agent3-approvals.db",
            "KALIV_AGENT3_APPROVAL_DB",
        ),
        (
            "home-rig-grants.db",
            "./kaliv-home-rig-grants.db",
            "KALIV_HOME_RIG_GRANTS_DB",
        ),
        (
            "home-rig-audit.db",
            "./kaliv-home-rig-audit.db",
            "KALIV_HOME_RIG_AUDIT_DB",
        ),
        (
            "data-sharing.db",
            "./kaliv-data-sharing.db",
            "KALIV_DATA_SHARING_DB",
        ),
    ]
    out = [Item(key, _resolved(default, env), "file", required=False) for key, default, env in files]
    out.insert(1, Item("data.json", _backend_data(), "file", required=False))
    out.append(Item(PERSONS_KEY, registry_path(), "file", required=False))
    out.append(Item("notes", _notes_dir(), "dir", required=False))
    out.append(Item(CONVERSATIONS_KEY, conversation_logs.folder(_backend_data()), "dir", required=False))
    return out


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _walk(path: str) -> tuple[list[str], list[str]]:
    """The files in a folder and in those in it, and the folders that are links, which are not gone into. A
    folder that cannot be read raises: what is in it would be missing, and nobody would know."""
    def cannot(error: OSError) -> None:
        raise error

    files, links = [], []
    for root, folders, names in os.walk(path, onerror=cannot):
        files += [os.path.join(root, name) for name in names]
        links += [folder for folder in (os.path.join(root, name) for name in folders) if _leads_elsewhere(folder)]
        folders[:] = [name for name in folders if os.path.join(root, name) not in links]
    return sorted(files), sorted(links)


def _unfolded(path: str) -> str:
    """From the root. What `..` leads back from can be a link, and then only the disk knows where that is. Windows
    takes it out of the name before it looks."""
    return os.path.abspath(path) if os.name == "nt" else os.path.join(os.getcwd(), path)


def _dead_end(item: Item) -> str:
    """The first link on the way that leads to nothing, or none. A database may itself be a link to one that is not made yet."""
    path, seen = _unfolded(item.path), set()
    while path not in seen:
        seen.add(path)
        for step in (*reversed(Path(path).parents), Path(path)):
            if os.path.lexists(step) and not os.path.exists(step):
                if item.kind == "dir" or step != Path(path):
                    return str(step)
                path = os.path.join(os.path.dirname(path), os.readlink(step))
                break
    return ""


def _is_there(item: Item) -> bool:
    """False if there is nothing yet. What is out of reach, or set to a place that cannot be, is not nothing, and raises."""
    try:
        os.stat(item.path)
        return True
    except FileNotFoundError:
        dead = _dead_end(item)
        if dead:
            raise FileNotFoundError(f"{item.path} is set for {item.key}, and {dead} is a link to nothing") from None
        above = next((str(folder) for folder in Path(os.path.realpath(item.path)).parents if os.path.lexists(folder)), "")
        if not above:
            raise FileNotFoundError(f"{item.path} is set for {item.key}, and its drive is not there") from None
        if not os.path.isdir(above):
            raise NotADirectoryError(f"{item.path} is set for {item.key}, and {above} is a file") from None
        _paths.itself(item.path, folder=item.kind == "dir")
        return False


def _only_in_a_log(item: Item) -> bool:
    """The database is missing or empty, and there is something in a log of it. SQLite would throw that away, or
    not see it, and it can be all there is left."""
    path = os.path.realpath(item.path)
    if not item.database or (os.path.exists(path) and os.path.getsize(path)):
        return False
    return any(os.path.isfile(path + end) and os.path.getsize(path + end) for end in _LOG_NAMES)


_SQLITE = b"SQLite format 3\0"
_SQLITE_LOGS = (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83", b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7")
_LOG_NAMES = ("-wal", "-journal")


def _is_log(name: str, begins: bytes) -> bool:
    """A log of a SQLite database: by how it begins, or by its name if it is no text, since one that has been
    used up can have lost its beginning and still hold pages. A text that is only called so is a note."""
    return begins.startswith(_SQLITE_LOGS) or (name.casefold().endswith(_LOG_NAMES) and b"\0" in begins[:4096])


def _of_sqlite(path: str) -> bool:
    """Whether a file that is there is a database or a log of one."""
    with open(path, "rb") as f:
        begins = f.read(4096)
    return begins.startswith(_SQLITE) or _is_log(path, begins)


def _families(path: str) -> set[str]:
    """The names a file can belong with: a database has its own, and a log also that of its database. Whether
    case counts depends on the disk, so it does not here."""
    return {name.casefold() for name in _spelled(path)}


def _spelled(path: str) -> dict[str, str]:
    """What a file belongs with, and in which letters. SQLite's own endings are in small ones: a log with another is
    one only where case does not count, and is no log of the database where it does."""
    name = os.path.basename(path)
    return {name: name, **{name[:-len(end)]: name[:-len(end)] if name.endswith(end) else name for end in _LOG_NAMES if name.casefold().endswith(end)}}


def _as_its_database(path: str) -> str:
    """What a log is called in the backup. Where case does not count it can be in other letters than its database,
    and would be lost to it where case does. All that belong together there get the same letters, and SQLite's own
    endings, so that in a backup only the same letters belong together. If the database is not there, its logs agree
    among themselves. They are one if the disk finds it by that name and has none that is called so: two names of the
    same file, by a link, are two notes."""
    folder, name = os.path.split(path)
    for end in _LOG_NAMES:
        if not name.casefold().endswith(end):
            continue
        its = name[:-len(end)]
        names = sorted(os.listdir(folder))
        databases = [other for other in names if other.casefold() == its.casefold()]
        logs = [other[:-len(ending)] for other in names for ending in _LOG_NAMES if other.casefold() == its.casefold() + ending]
        for stem in [its] if its in databases else databases or sorted(logs):
            if stem in databases:  # that can be a log too, of another, and be called otherwise in the backup
                stem = os.path.basename(_as_its_database(os.path.join(folder, stem)))
            its_log = os.path.join(folder, stem + end)
            if its_log == path:
                return path
            if stem + end not in names and os.path.lexists(its_log) and os.path.samefile(its_log, path):
                return its_log
    return path


def _mixed(put: list[tuple[str, str, bool]]) -> list[str]:
    """[put]: what a note is called in the archive, where it goes, and whether it is of SQLite. Two folders can be
    one here, by a link, and two spellings can. SQLite would play the log of one database into another."""
    from_where: dict[tuple[str, str], set[tuple[str, str]]] = {}
    of_sqlite: set[tuple[str, str]] = set()
    goes: dict[tuple[str, str], list[str]] = {}
    for member, dest, sqlite in put:
        for family, letters in _spelled(member).items():
            if letters != family and os.path.normcase(letters) == letters:
                continue  # its ending is not SQLite's, and case counts here
            here = (os.path.normcase(os.path.dirname(dest)), os.path.normcase(family))
            from_where.setdefault(here, set()).add((os.path.dirname(member), letters))
            goes.setdefault(here, []).append(member.removeprefix("data/"))
            if sqlite:
                of_sqlite.add(here)
    return sorted({name for here in of_sqlite if len(from_where[here]) > 1 for name in goes[here]})


def _torn_apart(put: dict[str, bool]) -> list[str]:
    """[put]: where notes go, and whether each is of SQLite. SQLite plays a log into the database it lies beside,
    so what is there of a database and its logs must all be replaced, or none of it. Here is what would be left."""
    there: dict[str, list[str]] = {}
    for folder in {os.path.dirname(dest) for dest in put}:
        there[folder] = [os.path.join(folder, name) for name in os.listdir(folder)] if os.path.isdir(folder) else []
    replaced: set[str] = set()
    left: set[str] = set()
    for dest in put:
        # Which file that is there is replaced is for the disk to say: case can count in one folder and not in the next.
        entries = there[os.path.dirname(dest)]
        if dest in entries:
            replaced.add(dest)
        elif os.path.lexists(dest):
            alike = [path for path in entries if path.casefold() == dest.casefold()]
            replaced |= set(alike[:1])
            left |= set(alike[1:]) if alike else {dest}  # it is there by a name that is not its own, as Windows' short ones
    for dest, of_sqlite in put.items():
        for family in _families(dest):
            kin = [path for path in there[os.path.dirname(dest)] if family in _families(path)]
            stay = [path for path in kin if path not in replaced]
            if stay and (of_sqlite or any(_of_sqlite(path) for path in kin if os.path.isfile(path))):
                left |= set(stay)
    return sorted(left)


def _owner(store: bytes) -> str:
    from .memory.ownership import NotAMemoryStore, owner_in

    try:
        return owner_in(store)
    except (sqlite3.Error, NotAMemoryStore):
        return _NOT_KNOWN


def _snapshot(source: str, copy: str) -> None:
    """The database as it is now, whole, with what is still in its log, and nothing that waits there to go."""
    until = time.monotonic() + SNAPSHOT_SECONDS

    def not_for_ever(status: int, _left: int, _all: int) -> None:
        # Python tries again for as long as somebody has it locked. The other limit is for each time.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > until:
            raise sqlite3.OperationalError(f"{os.path.basename(source)} has been locked by somebody for more than {SNAPSHOT_SECONDS:g} seconds")

    with closing(sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True, timeout=min(5, SNAPSHOT_SECONDS))) as live:
        with closing(sqlite3.connect(copy)) as whole:
            live.backup(whole, progress=not_for_ever)
            [state] = whole.execute("PRAGMA quick_check(1)").fetchone()
            if state != "ok":
                raise ValueError(f"{os.path.basename(source)} is damaged: {state}")


def _alone_file() -> str:
    return _paths.resolve("./kaliv-backup")


def _alone(*, wait: float):
    """One backup or restore of this rig at a time: a backup made during a restore would be half of each."""
    from .memory.one_writer import hold

    file = Path(_alone_file()).absolute()
    file.parent.mkdir(parents=True, exist_ok=True)
    return closing(hold(file, wait=wait))


def create(out_dir: str = ".") -> str:
    """Write a timestamped archive. Returns its path. Waits for another one that is being made."""
    with _alone(wait=ANOTHER_SECONDS):
        return _make(out_dir)


def _make(out_dir: str) -> str:
    from .memory.one_writer import hold

    os.makedirs(out_dir, exist_ok=True)
    try:
        _remember(out_dir)
    except FoldersUnknown:
        pass  # a backup is worth more than the list; the command says it, and ends with an error
    work = tempfile.mkdtemp(prefix=_WORK, dir=out_dir)
    try:
        with closing(hold(Path(work, _WORK_MARK))):  # so that nobody takes it for one that was cut off
            return _create(out_dir, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _conversations_folder() -> str:
    [there] = [os.path.realpath(it.path) for it in items() if it.key == CONVERSATIONS_KEY]
    return there


def _is_conversation(path: str) -> bool:
    """Whether a name is one of the backend's, in its folder, also if the folder is come to by another way."""
    if os.path.normcase(os.path.realpath(os.path.dirname(path))) != os.path.normcase(_conversations_folder()):
        return False
    # Windows has short names too, and those are its own. What a link leads to is another file, wherever it is.
    return any(conversation_logs.is_the_backends(os.path.basename(name)) for name in ((path,) if os.path.islink(path) else (path, os.path.realpath(path))))


def _backends_files() -> list[str]:
    """What the backend has in its folder now, also a log that is deleted and not yet gone."""
    folder = _conversations_folder()
    try:
        return [os.path.join(folder, name) for name in os.listdir(folder) if conversation_logs.is_the_backends(name)]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _on_the_disk(paths: list[str]) -> tuple[set[tuple[int, int]], bool]:
    """Which files they are, by whatever names and links, and whether that is told of all of them."""
    found, all_told = set(), True
    for path in paths:
        try:
            there = os.stat(path)
        except OSError:  # taken away since it was listed, or out of reach
            all_told = False
            continue
        if there.st_ino:
            found.add((there.st_dev, there.st_ino))
        else:
            all_told = False
    return found, all_told


def _add_conversations(tar: tarfile.TarFile, folder: str) -> dict:
    """Each log as it is now, also while the backend adds to it. The list of the deleted is read last, so one that
    is deleted meanwhile is on it."""
    filed: dict[str, str] = {}

    def add(name: str) -> bytes:
        content = conversation_logs.read(os.path.join(folder, name))
        if content:
            info = tarfile.TarInfo(f"data/{CONVERSATIONS_KEY}/{name}")
            info.size, info.mode = len(content), 0o600
            tar.addfile(info, io.BytesIO(content))
            filed[name] = _sha256_bytes(content)
        return content

    damaged = ""
    for last in (False, True):
        try:
            gone = conversation_logs.deleted(add(conversation_logs.DELETED) if last else conversation_logs.read(os.path.join(folder, conversation_logs.DELETED)))
            damaged = ""
        except conversation_logs.ListUnreadable as why:
            gone, damaged = {}, str(why)
        if not last:
            for name in sorted(os.listdir(folder)):
                ident = conversation_logs.id_of(name)
                if ident and ident not in gone and os.path.isfile(os.path.join(folder, name)):
                    add(name)
    return {"kind": "dir", "files": filed, **({"damaged": damaged} if damaged else {})}


def _take_name(out_dir: str, stamp: str) -> str:
    """A name nobody has: two backups can be made in the same second. Taken by making the file."""
    for number in range(1, 1000):
        archive = os.path.join(out_dir, f"kaliv-backup-{stamp}{'' if number == 1 else f'-{number}'}.tar.gz")
        try:
            os.close(os.open(archive, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            return archive
        except FileExistsError:
            continue
    raise FileExistsError(f"no free name for a backup made at {stamp}")


def _copy_of_the_persons(path: str, work: str) -> tuple[str, str]:
    """A copy, and what is wrong with it. Taken with the lock, so that nobody is kept from writing because it is read."""
    from .memory.one_writer import hold

    home = Path(_paths.itself(path))
    with hold(home, wait=5):
        content = home.read_bytes()
    copy = os.path.join(work, PERSONS_KEY)
    Path(copy).write_bytes(content)
    return copy, person_registry.damage(content)


def _take_the_persons(it: Item, work: str) -> tuple[str | None, str, bool]:
    """The copy if there is one, what is wrong with it, and whether there can be more persons than in it. All of it while
    nobody moves any: else they could be in the old folder when it is looked for here, and here when it is looked for there."""
    def look(busy: bool) -> tuple[str | None, str, bool]:
        if not _is_there(it):
            return None, "", busy or bool(unmoved() or person_registry.not_done())
        copy, damaged = _copy_of_the_persons(it.path, work)
        # Asked after it is read: an older version can have saved meanwhile, and waits for nobody.
        return copy, damaged, busy or bool(person_registry.not_done())
    try:
        with person_registry.no_move_meanwhile(wait=5):
            return look(False)
    except person_registry.NotMoved:
        return look(True)  # somebody is at it, and does not get done


def _create(out_dir: str, work: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())

    manifest: dict = {"schema": BACKUP_SCHEMA, "made_by": _MADE_BY, "left_out": [], "created": stamp, "files": {}}

    cut_off = [path for it in items() if it.database for path in (os.path.realpath(it.path) + beside + _AWAY for beside in _BESIDE) if os.path.lexists(path)]
    if cut_off:
        raise FileExistsError("a restore was cut off, so what is here is of two times. Run it again, or see to what it moved aside: " + ", ".join(cut_off))
    left_out: list[str] = manifest["left_out"]
    # Build the archive in the work folder, then atomically rename: a reader must
    # never see a half-written backup and mistake it for a whole one. A link is
    # followed: what it leads to is what is backed up.
    tmp = os.path.join(work, _WORK_ARCHIVE)
    with tarfile.open(tmp, "w:gz", dereference=True) as tar:
        for it in items():
            if it.kind == "file":
                source, damaged = it.path, ""
                if it.key == PERSONS_KEY:  # one copy: what is looked at, and what is said of it, is what is put in
                    copy, damaged, more = _take_the_persons(it, work)
                    there, source = copy is not None, copy or it.path
                    if more:
                        left_out.append(it.key)  # what is there is in the backup, and may not be all there is
                else:
                    there = _is_there(it)
                if _only_in_a_log(it):
                    left_out.append(it.key)  # not the empty one either: put back, it would take the place of the log
                    continue
                if not there:
                    continue
                if it.database and os.path.getsize(it.path):  # what it is to be, not what it looks like: that can be what is damaged
                    source = os.path.join(work, it.key)
                    try:
                        _snapshot(it.path, source)
                    except sqlite3.OperationalError:
                        raise  # in use or out of reach: nothing is known about it
                    except (ValueError, sqlite3.DatabaseError) as error:
                        # The rest must still get its backup. This one goes as it is, and it is said.
                        source, damaged = it.path, str(error) or type(error).__name__
                digest = _sha256_file(source)
                manifest["files"][it.key] = {"sha256": digest, "kind": "file"}
                if damaged:
                    manifest["files"][it.key]["damaged"] = damaged
                if it.key == MEMORY_KEY:
                    manifest["files"][it.key]["owner"] = _owner(Path(source).read_bytes())
                tar.add(source, arcname=f"data/{it.key}")
                if source != it.path:
                    os.remove(source)
            else:  # dir
                if not _is_there(it):
                    continue
                if not os.path.isdir(it.path):
                    raise NotADirectoryError(f"{it.path} is set as the folder of {it.key}, and is a file")
                filed: dict = {}
                if it.key == CONVERSATIONS_KEY:
                    manifest["files"][it.key] = _add_conversations(tar, it.path)
                    continue
                files, links = _walk(it.path)
                # The lock holds nothing, and nobody can look at it on Windows. If one of the others went before it was
                # known which file it is, it can be here by another name: then this backup has 30 days too.
                conversations, all_told = _on_the_disk([path for path in _backends_files() if conversation_logs.is_one_of_its(os.path.basename(path))])
                if not all_told:
                    manifest["unsure"] = [CONVERSATIONS_KEY]
                left_out += [f"{it.key}/{os.path.relpath(link, it.path)}".replace(os.sep, "/") for link in links]
                for f in files:
                    if _is_conversation(f):
                        continue  # it is in the backup as what it is, and must not come back as a note
                    if _on_the_disk([f])[0] & conversations:
                        left_out.append(f"{it.key}/{os.path.relpath(f, it.path)}".replace(os.sep, "/"))  # another name of one
                        continue
                    # A note is copied as the file it is, whatever is in it, and so is what lies beside it. Copied
                    # first, so that what is written down about it is about the same bytes, also if it is in use.
                    rel, note = os.path.relpath(_as_its_database(f), it.path).replace(os.sep, "/"), os.path.join(work, _WORK_NOTE)
                    if rel in filed:
                        raise FileExistsError(f"two notes would have the same name in the backup: {rel}")
                    shutil.copyfile(f, note)
                    filed[rel] = _sha256_file(note)
                    tar.add(note, arcname=f"data/{it.key}/{rel}")
                    os.remove(note)
                manifest["files"][it.key] = {"kind": "dir", "files": filed}

        payload = json.dumps(manifest, indent=2, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    archive = _take_name(out_dir, stamp)
    try:
        try:
            _remember(out_dir, made={os.path.basename(archive): _which(os.stat(tmp))})
        except FoldersUnknown:
            pass  # as above
        os.replace(tmp, archive)
    except BaseException:
        os.remove(archive)
        raise
    return archive


# ---- What a backup that holds personal memory lasts ----


def _folders_file() -> str:
    return _paths.resolve("./kaliv-backup-folders.json")


def _folders_held():
    """One at a time reads or writes the list: a backup by hand can meet the daily one."""
    from .memory.one_writer import hold

    file = Path(_folders_file()).absolute()
    file.parent.mkdir(parents=True, exist_ok=True)
    return closing(hold(file))


class FoldersUnknown(OSError):
    """The list is there, and cannot be read. That is not an empty one: it is not written over."""


def _which(file: os.stat_result) -> list[int]:
    """Which file it is on the disk, and when it was last written to. A copy, and one that has got the
    name since, is another. A file that was damaged where it lies is not."""
    return [file.st_dev, file.st_ino, file.st_mtime_ns]


def _made() -> dict[str, dict[str, list[int]]]:
    """The folders backups have been made in, and in each the names of those made there, and which files they are."""
    try:
        with open(_folders_file(), encoding="utf-8") as f:
            made = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise FoldersUnknown(f"{_folders_file()} cannot be read ({type(error).__name__})") from error
    if not isinstance(made, dict) or not all(isinstance(names, dict) and all(isinstance(which, list) and [type(part) for part in which] == [int] * 3 for which in names.values()) for names in made.values()):
        raise FoldersUnknown(f"{_folders_file()} is not a list of folders")
    return made


def folders() -> list[str]:
    """Every folder a backup has been made in."""
    with _folders_held():
        return list(_made())


def _remember(out_dir: str, *, made: Optional[dict[str, list[int]]] = None, gone: tuple[str, ...] = ()) -> None:
    folder, file = os.path.abspath(out_dir), _folders_file()
    with _folders_held():
        before = _made()
        after = {**before, folder: {**{name: which for name, which in before.get(folder, {}).items() if name not in gone}, **(made or {})}}
        if after == before:
            return
        with open(file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(after, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(file + ".tmp", file)


_UNREADABLE = (EOFError, tarfile.TarError, gzip.BadGzipFile, zlib.error, ValueError, LookupError, TypeError, AttributeError)


def _is_ours(manifest: dict) -> bool:
    """Whether Kaliv made the archive, as far as that can be seen: the name of the file does not say it, and
    others can have a manifest too. This is to know our own by, not a proof: nothing in it is signed."""
    if manifest["schema"] not in SUPPORTED_BACKUP_SCHEMAS or not isinstance(manifest["files"], dict):
        return False
    if manifest["schema"] >= _WITH_OWNER:
        return manifest["made_by"] == _MADE_BY
    return re.fullmatch(r"\d{8}-\d{6}", manifest["created"]) is not None and manifest["files"].keys() <= {item.key for item in items()} - {CONVERSATIONS_KEY}


def _tar(archive: BinaryIO) -> tarfile.TarFile:
    archive.seek(0)
    return tarfile.open(fileobj=archive, mode="r:gz")


def _read_to_the_end(archive: BinaryIO) -> None:
    """tarfile stops when it has found the last file. What the archive ends with says whether it is all there."""
    archive.seek(0)
    if not archive.read(1):
        raise EOFError("the file is empty")  # to gzip that is an archive of nothing
    archive.seek(0)
    with gzip.open(archive, "rb") as content:
        while content.read(1 << 20):
            pass


_NOT_OURS = "not ours"      # it can be read, and is somebody else's
_UNREADABLE_FILE = "unreadable"  # whose it is cannot be seen


def holds_personal_memory(archive: str) -> Optional[bool]:
    """False only if it is certain that it does not. True also if it is one of Kaliv's and it cannot be
    told (Anders, 29/12: those go too). None if it is not Kaliv's, whatever is in it, or if it cannot even
    be read whose it is. A file that is out of reach is no answer, and raises."""
    with open(archive, "rb") as file:
        may = _may_hold(file)
    return may if isinstance(may, bool) else None


def _memories(content: bytes) -> Optional[str]:
    """Whose memories a file has, if there is a store of memories in it, wherever it lies and whatever it is
    called: the store itself, also if it is damaged, or one of its logs, which holds pages of it."""
    from .memory.ownership import PERSONAL, mark_in_header

    if b"\0" not in content:
        return None  # text, also if it is about this
    if mark_in_header(content) == PERSONAL:
        return PERSONAL  # whatever else is damaged
    at = content.find(_SQLITE)
    while at >= 0:  # in a log the first page of the database comes after something else
        if mark_in_header(content[at:at + 100]) == PERSONAL:
            return PERSONAL
        at = content.find(_SQLITE, at + 1)
    return _owner(content) if b"agent_memories" in content else None


def _another_kind(archive: BinaryIO) -> bool:
    """A whole archive of a kind we do not make. It cannot be read as ours, but it is not ours damaged."""
    archive.seek(0)
    return zipfile.is_zipfile(archive)


def _may_hold(archive: BinaryIO) -> bool | str:
    from .memory.ownership import AGENT3, NEW

    try:
        with _tar(archive) as tar:
            manifest = _content(tar, "manifest.json")
        if manifest is None:
            _read_to_the_end(archive)
            return _NOT_OURS
        manifest = json.loads(manifest)
    except _UNREADABLE:
        if _another_kind(archive):
            return _NOT_OURS
        try:
            _read_to_the_end(archive)
            return _NOT_OURS  # all of it is as it was written, and we write no such thing
        except _UNREADABLE:
            return _UNREADABLE_FILE
    try:
        if not _is_ours(manifest):
            return _NOT_OURS
    except _UNREADABLE:
        return _NOT_OURS
    try:
        _read_to_the_end(archive)
        seen = _check(archive)
    except _UNREADABLE:
        return True
    if any(conversation_logs.id_of(name) for name in manifest["files"].get(CONVERSATIONS_KEY, {}).get("files", ())):
        return True  # Anders, 29/12: conversations too, and an answer in one can be built on a memory
    if seen.conversations or manifest.get("unsure"):
        return True  # a copy of one among the notes, or what may be one
    main = f"data/{MEMORY_KEY}"
    if any(whose not in (AGENT3, NEW) for member, whose in seen.memories.items() if member != main):
        return True  # among the notes, also in the old format: a log need not say whose it is
    about, owner = manifest["files"].get(MEMORY_KEY), seen.memories.get(main)
    if about is not None and (about.get("damaged") or owner not in (AGENT3, NEW, _nobodys())):
        return True
    if seen.problems:
        return True  # what does not fit its list, or is not there, could be anything, also in the old format
    if manifest["schema"] < _WITH_OWNER:
        return False  # the store itself has nobody's mark, or Agent 3's: from before there was personal memory
    return owner == _nobodys() or (about is not None and about.get("owner") != owner)


def _nobodys() -> str:
    from .memory.ownership import UNKNOWN

    return UNKNOWN


def _leads_elsewhere(path: str) -> bool:
    from .memory.one_writer import leads_elsewhere

    return leads_elsewhere(path)


class MayDelete:
    """Leave to delete, that can be taken back: once it has been, nothing more is, by whoever still has it.
    delete() says whether it was done."""

    def __init__(self) -> None:
        self._one, self.over = threading.Lock(), False

    def delete(self, how: Callable[[str], None], path: str) -> bool:
        with self._one:
            if self.over:
                return False
            how(path)
            return True  # it is done, also if leave was taken back meanwhile

    def take_back(self, wait: float) -> None:
        """Waits for a deletion that is under way, but not without end for a disk that does not answer."""
        self.over = True
        if self._one.acquire(timeout=wait):
            self._one.release()


def _delete_work(folder: str, may: MayDelete) -> bool:
    """What a backup that was cut off left behind. Only files we have made there ourselves, and never
    what is in a folder of it. False if it is not ours, which the name alone does not say, or if the
    backup is still being made, however long it takes."""
    from .memory.one_writer import StoreInUse, hold

    mark = Path(folder, _WORK_MARK + ".writer.lock")
    if _leads_elsewhere(folder) or not mark.is_file():
        return False
    try:
        held = hold(Path(folder, _WORK_MARK), wait=0)
    except StoreInUse:
        return False
    with closing(held):
        ours = {_WORK_ARCHIVE, *(name + beside for name in (_WORK_NOTE, *(item.key for item in items())) for beside in ("", *_BESIDE))}
        there = [entry for entry in os.scandir(folder) if entry.name != mark.name]
        if not all(entry.name in ours and entry.is_file(follow_symlinks=False) for entry in there):
            raise OSError("something else is in it")
        for entry in there:
            if not may.delete(os.remove, entry.path):
                return False
    return may.delete(os.remove, str(mark)) and may.delete(os.rmdir, folder)


class Pruned(NamedTuple):
    gone: list[str]
    left: list[str]      # to go, and could not be deleted
    not_ours: list[str]  # called as a backup, and not known to be one that Kaliv made: let be


def prune(out_dir: str, *, now: float | None = None, days: int = PERSONAL_MEMORY_DAYS, may: Optional[MayDelete] = None) -> Pruned:
    """Deletes what holds, or may hold, personal memory and is older than [days].

    The age is the one in the name: a copied file has another time. What a backup that was cut off
    left behind goes after a day. A name is not enough to delete by: a file that cannot be read must
    be one of those made here, and not another that has got the name. When [may] is taken
    back, nothing more is deleted, also not the one that is being looked at.
    """
    now, may = time.time() if now is None else now, may or MayDelete()
    pruned = Pruned([], [], [])
    try:
        with _folders_held():
            made = _made().get(os.path.abspath(out_dir), {})
    except FoldersUnknown:
        made = {}
    for name in sorted(os.listdir(out_dir)):
        path, archive = os.path.join(out_dir, name), _ARCHIVE.fullmatch(name)
        if may.over:
            break
        try:
            if archive:
                if now - time.mktime(time.strptime(archive[1], "%Y%m%d-%H%M%S")) <= days * 86400 or not os.path.isfile(path):
                    continue
                if _leads_elsewhere(path):
                    pruned.not_ours.append(path)
                    continue
                with open(path, "rb") as file:
                    looked_at = _which(os.fstat(file.fileno()))
                    personal = _may_hold(file)
                if personal == _NOT_OURS or personal == _UNREADABLE_FILE and looked_at != made.get(name):
                    pruned.not_ours.append(path)
                    continue
                if personal is False:
                    continue
                if _which(os.stat(path)) != looked_at:
                    continue  # another one has got the name meanwhile: looked at next time
                if not may.delete(os.remove, path):
                    break
            elif not name.startswith(_WORK) or not os.path.isdir(path) or now - os.path.getmtime(path) <= 86400:
                continue
            elif not _delete_work(path, may):
                continue
            pruned.gone.append(path)
        except ValueError:
            continue  # no such date: not one of ours
        except FileNotFoundError:
            continue  # another one deletes here too, and was first
        except OSError:
            pruned.left.append(path)
    went = tuple(os.path.basename(path) for path in pruned.gone if os.path.basename(path) in made)
    if went:
        _remember(out_dir, gone=went)
    return pruned


def _read_manifest(archive: BinaryIO | str) -> dict:
    if isinstance(archive, str):
        with open(archive, "rb") as file:
            return _read_manifest(file)
    with _tar(archive) as tar:
        content = _content(tar, "manifest.json")
    if content is None:
        raise ValueError("not a Kaliv backup: no manifest.json")
    return json.loads(content)


@dataclass
class Checked:
    """What has been looked at. What is restored is this, and not what another look would find."""
    manifest: dict
    checked: int
    problems: list[str]   # the archive is not what was written
    damaged: list[str]    # databases, or the registry of persons, that were damaged when they were written, or are none
    misplaced: list[str]  # what has no place on this machine, whatever is there
    memories: dict[str, str]  # the files in it that are stores of memories, and whose those are
    databases: set[str]  # the notes that are databases
    logs: set[str]  # and those that are logs of one
    conversations: set[str]  # what begins as the log of a conversation, wherever it is
    unreadable: list[str]  # the conversations that the backend cannot read, and could not where the backup was made


def verify(archive: str) -> dict:
    """Check every stored file against its recorded hash WITHOUT extracting, and that the databases are whole.

    ok: the archive is what was written. restorable: and all of it has a place, and can be put there. It
    does not say what a restore finds there: a file that exists, a link, or Kaliv running."""
    with open(archive, "rb") as file:
        seen = _check(file, thorough=True)
    return {
        "ok": not seen.problems, "checked": seen.checked, "problems": seen.problems, "damaged": seen.damaged,
        "misplaced": seen.misplaced, "left_out": seen.manifest.get("left_out", []), "unreadable": seen.unreadable, "restorable": not (seen.problems or seen.damaged or seen.misplaced),
    }


def _can_be_left_out(what: str) -> bool:
    """One of our databases, or something in a folder of ours."""
    key, folder, _rest = what.partition("/")
    if folder:
        return any(it.key == key and it.kind == "dir" for it in items()) and bool(_parts(f"data/{what}", windows=False))
    return any(it.key == key and (it.database or it.key == PERSONS_KEY) for it in items())


def _why_left_out(what: str) -> str:
    if "/" in what:
        return "it is a link to another folder, which is not gone into, or another name of a file that belongs to the conversations"
    if what == PERSONS_KEY:
        now = [place for place in (*unmoved(), person_registry.not_done()) if place]
        return ("when it was made, there were or could be more persons than in the data root: a move of them was begun and not done to the end, or there was a registry, "
                "or a place that could not be looked at, where an older version was started from, and none in the data root" + (f" (now: {', '.join(now)})" if now else "")
                + ". Stop any older version, start this one once or run app.migrate_data --apply, and make a new backup")
    return "the database is missing or empty, and there is a log of it with something in it. That can be all there is left: copy both before you do anything else"


def _files_of(manifest: dict) -> dict:
    """Raises unless the manifest is formed as ours are."""
    if manifest.get("schema") not in SUPPORTED_BACKUP_SCHEMAS:
        raise ValueError(f"unsupported backup schema: {manifest.get('schema')}")
    files = manifest.get("files")
    for meta in files.values() if isinstance(files, dict) else [None]:
        one = isinstance(meta, dict) and meta.get("kind") == "file" and isinstance(meta.get("sha256"), str)
        if not one and not (isinstance(meta, dict) and meta.get("kind") == "dir" and isinstance(meta.get("files"), dict)):
            raise ValueError("the list in the archive is not one that Kaliv writes")
    left_out = manifest.get("left_out", [])
    if not isinstance(left_out, list) or not all(isinstance(what, str) and _can_be_left_out(what) for what in left_out):
        raise ValueError("the archive does not say in a way that can be read what was left out of it")
    return files


def _check(archive: BinaryIO, *, thorough: bool = False) -> Checked:
    manifest = _read_manifest(archive)
    seen = Checked(manifest, 0, [], [], [], {}, set(), set(), set(), [])
    files = _files_of(manifest)
    kinds = {it.key: it.kind for it in items()}
    with _tar(archive) as tar:
        members = tar.getmembers()
        names = frozenset(member.name for member in members)
        listed = {"manifest.json"}
        for key, meta in files.items():
            listed |= {f"data/{key}"} if meta["kind"] == "file" else {_member(names, key, rel) for rel in meta["files"]}
        seen.problems += [f"twice in the archive: {name}" for name, times in Counter(member.name for member in members).items() if times > 1]
        seen.problems += [f"in the archive, and not on its list: {name}" for name in sorted(names - listed)]
        # Before schema 3 a note with two names, or one that was a link, was put in as such.
        seen.problems += [f"not a file: {m.name}" for m in members if not m.isreg() and not (manifest["schema"] < _WITH_OWNER and (m.islnk() or m.issym()))]

        filled: set[str] = set()

        def same(member: str, want: str, what: str) -> Optional[bytes]:
            content = _content(tar, member)
            if content is None:
                seen.problems.append(f"missing from archive: {what}")
            elif _sha256_bytes(content) != want:
                seen.problems.append(f"hash mismatch: {what}")
            else:
                seen.checked += 1
                whose = _owner(content) if member == f"data/{MEMORY_KEY}" else _memories(content)
                if whose is not None:
                    seen.memories[member] = whose
                if content.startswith(_SQLITE):
                    seen.databases.add(member)
                if _is_log(member, content):
                    seen.logs.add(member)
                if conversation_logs.looks_like_one(content):
                    seen.conversations.add(member)
                if content:
                    filled.add(member)
                return content
            return None

        for key, meta in files.items():
            if key not in kinds:
                seen.misplaced.append(f"{key} is not known here")
            elif kinds[key] != meta["kind"]:
                seen.misplaced.append(f"{key} is a {meta['kind']} in the archive, and is to be a {kinds[key]}")
            if meta["kind"] == "file":
                content = same(f"data/{key}", meta["sha256"], key)
                if content is not None and (meta.get("damaged") or (thorough and key.endswith(".db") and _damage(content)) or (key == PERSONS_KEY and person_registry.damage(content))):
                    seen.damaged.append(key)
                continue
            places: set[str] = set()
            if meta.get("damaged"):
                seen.damaged.append(key)
            for rel, want in meta["files"].items():
                member = _member(names, key, rel)
                content = same(member, want, f"{key}/{rel}")
                if key == CONVERSATIONS_KEY and not conversation_logs.is_one_of_its(rel):
                    seen.misplaced.append(f"{key}/{rel} is not a conversation")
                elif key == CONVERSATIONS_KEY and content is not None and rel != conversation_logs.DELETED:
                    if thorough and not conversation_logs.is_sound(conversation_logs.id_of(rel), content):
                        seen.unreadable.append(rel)
                elif key == CONVERSATIONS_KEY and content is not None and key not in seen.damaged:
                    try:  # looked at here too: what the archive says of itself is no proof
                        conversation_logs.deleted(content)
                    except conversation_logs.ListUnreadable:
                        seen.damaged.append(key)
                place = "/".join(os.path.normcase(part) for part in _parts(member))  # by part: on Windows it turns the slashes too
                if not _parts(member) or place in places:
                    seen.misplaced.append(f"{key}/{rel} can not be called that here, or is there twice")
                places.add(place)
            for place in sorted(places):
                parts = place.split("/")
                if any("/".join(parts[:n]) in places for n in range(1, len(parts))):
                    seen.misplaced.append(f"{key}/{place} would need a folder where there is a file")
    stores = {store.casefold() for store in seen.memories}
    for name in filled:
        # A log need not say of what it is, and that it lies beside another database proves nothing. Beside a store
        # of memories it counts also if it is damaged: what is in it is not in the store yet, or was taken out of it.
        if name in seen.logs or any(name.casefold() == store + end for store in stores for end in _LOG_NAMES):
            seen.memories.setdefault(name, _NOT_KNOWN)
    try:
        _read_to_the_end(archive)
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        seen.problems.append(f"the archive is cut off or damaged at its end ({error})")
    seen.damaged.sort()
    return seen


def _damage(database: bytes) -> bool:
    """Whether it is no whole database. An empty file is one that nothing has been put in."""
    from .memory.ownership import opened

    if not database:
        return False
    try:
        with closing(opened(database)):
            return False
    except sqlite3.Error:
        return True


def _member(names: frozenset[str], key: str, rel: str) -> str:
    """Where a file of a folder is in the archive. A backup made on Windows before U2-M1i names it with
    a backslash in the manifest, and with a slash in the archive."""
    name = f"data/{key}/{rel}"
    return name if name in names else name.replace("\\", "/")


def _content(tar: tarfile.TarFile, name: str) -> Optional[bytes]:
    try:
        f = tar.extractfile(name)
    except KeyError:
        return None
    return None if f is None else f.read()


# What no file can be called there: some signs, a dot or a space at the end, and the names of devices, also with an ending.
_NOT_ON_WINDOWS = re.compile(r'[\x00-\x1f<>:"/\\|?*]|[. ]$|^(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3]) *(\.|$)', re.IGNORECASE)


def _parts(member: str, *, windows: bool = os.name == "nt") -> list[str]:
    """The folders and the name of a file of a folder, or nothing if one of them leads out of it. The
    names are the archive's, and nobody knows who made it."""
    parts = member.split("/")[2:]
    for part in parts:
        if part in ("", ".", "..") or "\0" in part or (windows and _NOT_ON_WINDOWS.search(part)):
            return []
    return parts


def _inside(root: str, member: str) -> str:
    """Where a file of the folder [root] goes. A folder in it that is a link may lead elsewhere in it, and
    not out of it. If the file itself is a link, the link is replaced, and not what it leads to."""
    parts = _parts(member)
    if not parts:
        raise ValueError(f"the archive has a file that does not belong in {root}: {member}")
    dest = os.path.join(root, *parts)
    real, folder = _paths.itself(root, folder=True), _paths.itself(os.path.dirname(dest), folder=True)
    if folder != real and not folder.startswith(os.path.join(real, "")):
        raise ValueError(f"a link leads out of {root}: {dest}")
    return os.path.join(folder, parts[-1])


def _stopped(targets: dict[str, Item], *, conversations: bool):
    """The locks that Kaliv has while it runs, held here meanwhile: what is put back under a process that
    has it open is overwritten by it, or is not seen. The backend always has the one beside the device
    list, and the worker the one beside the memories while it writes any."""
    from .memory.one_writer import StoreInUse, hold

    held = ExitStack()
    try:
        for key, lock in _LOCKS.items():
            store = Path(targets[key].path)
            store.parent.mkdir(parents=True, exist_ok=True)
            try:
                held.enter_context(closing(hold(store, wait=5, lock=lock)))
            except (StoreInUse, PermissionError) as error:
                raise StoreInUse(f"Kaliv is running, or {store.name}{lock} is out of reach: stop Kaliv before a restore") from error
        # The folder of the conversations can be shared with a backend that has another device list. If any are to
        # be put back it is made here, as the backend does: the lock comes before anything in it is read.
        if conversations:
            os.makedirs(targets[CONVERSATIONS_KEY].path, exist_ok=True)
        if os.path.isdir(targets[CONVERSATIONS_KEY].path):
            try:
                held.enter_context(closing(conversation_logs.hold(targets[CONVERSATIONS_KEY].path)))
            except conversation_logs.InUse as error:
                raise StoreInUse(f"{error}: stop Kaliv before a restore") from error
        return held
    except BaseException:
        held.close()
        raise


def _by_its_one_name(item: Item) -> Item:
    """What is locked, looked at and replaced must be the same file: a link is followed to what it leads to,
    also when that is not there yet. One that cannot be opened by the name it is set to is refused: it would be put back
    where nobody finds it."""
    return replace(item, path=_paths.itself(item.path, folder=item.kind == "dir"))


def _names_beside(item: Item) -> tuple[str, ...]:
    """What is added to the name of a file for those that belong to it."""
    if not item.database:
        return ("",)
    return ("", *_BESIDE, *(beside + _AWAY for beside in _BESIDE))


def _way_to(path: str) -> dict[str, bool]:
    """Every name on the way to a file that is a link, and the file it ends with: if one of them became
    something else, the path would no longer lead there. A name is given by the real folder it is in. With each
    whether it stands for the file itself, or for a folder on the way: by where it is in the path, since what it leads
    to need not be made yet."""
    on_the_way: dict[str, bool] = {}
    todo = [(_unfolded(path), True)]
    while todo:
        name, the_file = todo.pop()
        part = Path(name)
        for step in (*reversed(part.parents), part):
            here = os.path.join(os.path.realpath(step.parent), step.name)
            if step.name not in ("", "..") and os.path.lexists(step) and _leads_elsewhere(str(step)) and here not in on_the_way:
                on_the_way[here] = the_file and step == part
                todo.append((os.path.join(os.path.dirname(here), os.readlink(step)), on_the_way[here]))
    return {**on_the_way, os.path.realpath(path): True}


def _reserved(targets: dict[str, Item]) -> dict[str, set[str]]:
    """Each place that belongs to a file of Kaliv's, and to which: by the names it is set to as well as by where
    they lead, with its logs and locks, whether it is in the archive or not. Nothing else may be put there."""
    places: dict[str, set[str]] = {}

    def reserve(path: str, what: str) -> None:
        places.setdefault(os.path.normcase(path), set()).add(what)

    for item in items():
        for way, the_file in _way_to(item.path).items():
            if item.kind == "file":
                # A folder on the way is only itself: nothing of ours is written beside it. ".tmp" is what each of those that are no database is written as, before it takes its name.
                for beside in (*_names_beside(item), *_LOCKS.values(), *(() if item.database else (".tmp", person_registry.MOVED_FROM, person_registry.MOVED_FROM + ".writer.lock") if item.key == PERSONS_KEY else (".tmp",))) if the_file else ("",):
                    reserve(way + beside, item.key)
            elif way != targets[item.key].path:
                reserve(way, item.key)
    for path in _backends_files():
        for way in _way_to(path):  # it can be a link itself, and what it leads to is what the backend reads
            reserve(way, f"{CONVERSATIONS_KEY}/{os.path.basename(path)}")
    for own in (_folders_file(), _alone_file()):
        for way, the_file in _way_to(own).items():
            for beside in ("", ".tmp", *_LOCKS.values()) if the_file else ("",):
                reserve(way + beside, "Kaliv's own list or lock")
    return places


def restore(archive: str, force: bool = False, skip_damaged: bool = False) -> dict:
    """Restore an archive over the live locations.

    Verifies the whole archive FIRST and refuses if anything fails. Without
    --force, refuses to overwrite existing files, so a restore cannot silently
    clobber a rig that already has data. Everything is on the disk beside its
    place before the first thing that is there is touched. One at a time, not
    while a backup is made, and not while Kaliv runs.

    A database, or the registry of persons, that is damaged in the archive is not put in the place of one that
    may work: it is refused, or with --skip-damaged left out, and what is there stays.
    """
    with _alone(wait=10):
        targets = {it.key: _by_its_one_name(it) for it in items()}
        with open(archive, "rb") as file:  # one and the same from the check to the last file, whatever gets its name
            with _stopped(targets, conversations=CONVERSATIONS_KEY in _files_of(_read_manifest(file))):
                return _restore(file, targets, force, skip_damaged)


def would_restore(archive: str, force: bool = False, skip_damaged: bool = False) -> dict:
    """What [restore] would say it did, or the error it would give, for the sake of what is in the archive and what is
    here now. Changes nothing, and can be asked while Kaliv runs: so that it is not stopped for a restore that cannot be.
    It is no promise. What only shows when Kaliv is stopped, or when something is written, is not seen."""
    targets = {it.key: _by_its_one_name(it) for it in items()}
    with open(archive, "rb") as file:
        return _plan(file, targets, force, skip_damaged).done


class _Plan(NamedTuple):
    manifest: dict
    put: list[tuple[str, str, str]]  # the file in the archive, where it goes, its hash
    databases: set[str]  # which of those places are databases, that can have a log beside them
    list_of_deleted: Optional[tuple[str, bytes]]  # where the list of deleted conversations goes, and what it is to be
    done: dict


def _plan(archive: BinaryIO, targets: dict[str, Item], force: bool, skip_damaged: bool) -> _Plan:
    """All that is decided before the first thing is written. It writes nothing, and it is the one place a restore is refused from
    for what is in the archive or what is here."""
    from .memory.one_writer import may_be_a_lock

    seen = _check(archive, thorough=True)
    if seen.problems or seen.misplaced:
        raise ValueError(f"archive failed verification, refusing to restore: {[*seen.problems, *seen.misplaced]}")

    skipped = seen.damaged
    if skipped and not skip_damaged:
        raise ValueError(
            f"damaged in the backup itself: {', '.join(skipped)}. Nothing has been changed. Use another backup, or --skip-damaged "
            "to restore the rest and leave what is there of these"
        )

    for name in [targets[key].path + lock for key, lock in _LOCKS.items()] + [_alone_file() + ".writer.lock"] + conversation_logs.locks(targets[CONVERSATIONS_KEY].path):
        may_be_a_lock(name)  # seen here too: a restore takes them before it comes to this
    manifest = seen.manifest
    put: list[tuple[str, str, str]] = []
    clashes: list[str] = []
    cut_off: list[str] = []
    notes: dict[str, bool] = {}
    folders_there: list[str] = []
    databases: set[str] = set()
    places = _reserved(targets)

    def take(path: str, what: str) -> None:
        others = places.setdefault(os.path.normcase(path), {what}) - {what}
        if others:
            raise ValueError(f"{what} would be put over what belongs to {', '.join(sorted(others))} ({path})")
        for folder in map(str, Path(path).parents):  # it would be made, and then the file, or the lock, could not be
            if theirs := places.get(os.path.normcase(folder)):
                raise ValueError(f"{what} would need a folder where there is to be a file that belongs to {', '.join(sorted(theirs))} ({folder})")

    with _tar(archive) as tar:
        names = frozenset(tar.getnames())
    stays_deleted = newer_here = 0
    deleted_here: list[str] = []
    unreadable: list[str] = []
    replaced: list[str] = []
    list_of_deleted: Optional[tuple[str, bytes]] = None
    for key, meta in manifest["files"].items():
        it = targets[key]
        if key in skipped:
            continue
        if it.kind == "file":
            for beside in _names_beside(it):
                take(it.path + beside, key)
        if it.kind == "file":
            if os.path.isfile(it.path) and os.stat(it.path).st_nlink > 1:
                # Only one of them would get the new file, and nothing says which is the right one.
                raise FileExistsError(f"{it.path} has more than one name (a hard link): it must have one before it can be replaced")
            put.append((f"data/{key}", it.path, meta["sha256"]))
            clashes += [it.path] if os.path.lexists(it.path) else []
            if it.database:
                databases.add(it.path)
                # A log without its database can be all that is left of it after a crash.
                clashes += [it.path + beside for beside in _BESIDE if os.path.lexists(it.path + beside)]
                folders_there += [it.path + beside for beside in _BESIDE if os.path.isdir(it.path + beside) and not os.path.islink(it.path + beside)]
                cut_off += [it.path + beside + _AWAY for beside in _BESIDE if os.path.lexists(it.path + beside + _AWAY)]
        elif key == CONVERSATIONS_KEY:
            # What is deleted, here or in the backup, stays deleted. A log here that goes on from the backup's is kept.
            its_list, here = os.path.join(it.path, conversation_logs.DELETED), b""
            with _tar(archive) as tar:
                here, backup = conversation_logs.read(its_list), _content(tar, f"data/{key}/{conversation_logs.DELETED}") or b""
                try:
                    merged = conversation_logs.both(here, backup)
                    gone = conversation_logs.deleted(merged)
                except conversation_logs.ListUnreadable as why:
                    raise ValueError(f"{why}. Nothing has been changed: a conversation that was deleted could come back") from why
                known = conversation_logs.deleted(here)
                in_folder = {conversation_logs.id_of(os.path.basename(path)): path for path in _backends_files()}
                deleted_here = sorted(ident for ident in in_folder if ident in gone and ident not in known)
                clashes += [in_folder[ident] for ident in deleted_here]  # these go when the backend starts: not without --force
                total = sum(os.path.getsize(path) for ident, path in in_folder.items() if ident and os.path.isfile(path))
                for rel, digest in meta["files"].items():
                    dest = _inside(it.path, f"data/{key}/{rel}")
                    take(dest, f"{key}/{rel}")
                    if rel == conversation_logs.DELETED:
                        continue
                    ident = conversation_logs.id_of(rel)
                    if ident in gone:
                        stays_deleted += 1
                        continue
                    its_own, there = _content(tar, f"data/{key}/{rel}") or b"", os.path.isfile(dest)
                    if there:
                        now = conversation_logs.read(dest)
                        if rel in seen.unreadable:  # it takes the place of nothing
                            unreadable.append(ident)
                            continue
                        if conversation_logs.is_sound(ident, now) and conversation_logs.goes_on_from(now, its_own):
                            newer_here += 1
                            continue
                        total -= len(now)
                        replaced.append(ident)
                    elif rel in seen.unreadable:
                        unreadable.append(ident)
                    total += len(its_own)
                    in_folder.setdefault(ident, dest)
                    put.append((f"data/{key}/{rel}", dest, digest))
                    clashes += [dest] if os.path.lexists(dest) else []
            if merged != here:
                list_of_deleted = its_list, merged
            if total > conversation_logs.MAX_ALL or len(gone.keys() | (in_folder.keys() - {""})) > conversation_logs.MAX_IDS:
                raise ValueError("the conversations here and those in the backup are together more than Kaliv reads. Nothing has been changed")
        else:
            for rel, digest in meta["files"].items():
                member = _member(names, key, rel)
                dest = _inside(it.path, member)
                if _is_conversation(dest):
                    raise ValueError(f"{key}/{rel} would be put in as a conversation ({dest})")
                take(dest, f"{key}/{rel}")
                notes[dest] = member in seen.databases or member in seen.logs
                put.append((member, dest, digest))
            # A folder with nothing in it is what a restore that was refused or cut off can leave.
            files, links = _walk(it.path) if os.path.isdir(it.path) else ([], [])
            if links or any(not _is_conversation(file) for file in files) or (os.path.lexists(it.path) and not os.path.isdir(it.path)):
                clashes.append(it.path)
    if folders_there:
        raise IsADirectoryError("a folder lies where the log of a database would be. Move it away: " + ", ".join(folders_there))
    mixed = _mixed([(member, dest, notes[dest]) for member, dest, _digest in put if dest in notes])
    if mixed:
        raise ValueError(
            "these are of different databases in the backup, and would be taken for one and its log here, because two folders are "
            "one by a link, or because case does not count. Nothing has been changed: " + ", ".join(mixed)
        )
    left = _torn_apart(notes)
    if left:
        raise FileExistsError("a database among the notes and its log belong together, and only one of them is in the backup. Move away what is there: " + ", ".join(left))
    if cut_off:
        raise FileExistsError(
            "a restore was cut off, and what lay beside the database before it is still here. Move it away, or delete it if the "
            "restore is to be made anew: " + ", ".join(cut_off)
        )
    if clashes and not force:
        raise FileExistsError("these already exist (use --force to overwrite): " + ", ".join(clashes))

    _room_for([dest for _from, dest, _digest in put] + ([list_of_deleted[0]] if list_of_deleted else []),
              [targets[key].path for key in manifest["files"] if targets[key].kind == "dir"] + [os.path.dirname(targets[key].path) for key in _LOCKS])

    from .memory.ownership import AGENT3, NEW

    put_back = {member for member, _dest, _digest in put}
    done = {  # worked out before anything is replaced: after that nothing may go wrong for the sake of what is said
        "restored": [dest for _from, dest, _digest in put], "skipped": skipped, "left_out": manifest.get("left_out", []),
        "memories": any(member in put_back and whose not in (AGENT3, NEW) for member, whose in seen.memories.items()),
        "stays_deleted": stays_deleted, "newer_here": newer_here, "deleted_here": deleted_here, "unreadable": unreadable, "replaced": replaced,
    }
    return _Plan(manifest, put, databases, list_of_deleted, done)


def _room_for(files: list[str], folders: list[str]) -> None:
    """A folder where a file is to be, or a file where a folder is, is in the way, also if it is to be made: for a file, or
    for a lock, whether what it is the lock of is in the archive or not."""
    made = {os.path.normcase(step) for folder in [*folders, *(os.path.dirname(os.path.abspath(path)) for path in files)] for step in (os.path.abspath(folder), *map(str, Path(os.path.abspath(folder)).parents))}
    in_the_way = [path for path in files if (os.path.isdir(path) and not os.path.islink(path)) or os.path.normcase(os.path.abspath(path)) in made]
    if in_the_way:
        raise IsADirectoryError("a folder lies where a file is to be: " + ", ".join(in_the_way))
    blocked: dict[str, None] = {}
    for folder in dict.fromkeys([*folders, *(os.path.dirname(os.path.abspath(path)) for path in files)]):
        there = os.path.abspath(folder)
        while not os.path.lexists(there) and os.path.dirname(there) != there:
            there = os.path.dirname(there)
        if os.path.lexists(there) and not os.path.isdir(there):
            blocked[there] = None
    if blocked:
        raise NotADirectoryError("a file lies where a folder is to be: " + ", ".join(blocked))


def _restore(archive: BinaryIO, targets: dict[str, Item], force: bool, skip_damaged: bool) -> dict:
    manifest, put, databases, list_of_deleted, done = _plan(archive, targets, force, skip_damaged)
    ready: list[tuple[str, str]] = []
    try:
        for key in manifest["files"]:
            if targets[key].kind == "dir":
                os.makedirs(targets[key].path, exist_ok=True)
        if list_of_deleted is not None:  # first, so that a restore that is cut off brings nothing back
            ready.append((_written_beside(*list_of_deleted), list_of_deleted[0]))
        with _tar(archive) as tar:
            for member, dest, digest in put:
                ready.append((_beside(tar, member, dest, digest), dest))
        _room_for([dest for _new, dest in ready], [])  # once more: writing them beside took its time
        for there in (dest + beside for _new, dest in ready for beside in (("", *_BESIDE) if dest in databases else ("",))):
            if os.path.lexists(there):
                try:
                    os.replace(there, there)  # changes nothing, but Windows says no if somebody has it open
                except PermissionError as error:
                    raise PermissionError(f"{there} is in use, or may not be replaced: stop Kaliv before a restore. Nothing has been changed") from error
        for new, dest in ready:
            _put(new, dest, with_log=dest in databases)
    finally:
        for new, _dest in ready:
            if os.path.exists(new):
                os.remove(new)
    return done


def _written_beside(dest: str, content: bytes) -> str:
    handle, new = tempfile.mkstemp(prefix=".kaliv-restore-", dir=os.path.dirname(dest))
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        return new
    except BaseException:
        os.remove(new)
        raise


def _beside(tar: tarfile.TarFile, member: str, dest: str, digest: str) -> str:
    """The file, whole and on the disk, in the folder where it is to be."""
    f = tar.extractfile(member)
    if f is None:
        raise ValueError(f"cannot read {member} from archive")
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    handle, new = tempfile.mkstemp(prefix=".kaliv-restore-", dir=os.path.dirname(os.path.abspath(dest)))
    try:
        with os.fdopen(handle, "wb") as out:
            shutil.copyfileobj(f, out)
            out.flush()
            os.fsync(out.fileno())
        if _sha256_file(new) != digest:
            raise ValueError(f"{member} is not what was verified")
        return new
    except BaseException:
        os.remove(new)
        raise


def _put(new: str, dest: str, *, with_log: bool) -> None:
    """Takes the place of what is there. A log left beside a database would be played into the one
    that is put back, so it is moved away first, and is only deleted when the new one is in place."""
    away: list[tuple[str, str]] = []
    try:
        for beside in _BESIDE if with_log else ():
            if os.path.lexists(dest + beside):
                os.replace(dest + beside, dest + beside + _AWAY)
                away.append((dest + beside + _AWAY, dest + beside))
        os.replace(new, dest)  # atomic per file: never a half-written restore
    except BaseException:
        for moved, back in away:
            os.replace(moved, back)
        raise
    for moved, _back in away:
        os.remove(moved)


def _say_pruned(out_dir: str) -> int:
    gone, left, not_ours = prune(out_dir)
    try:
        folders()
        known = True
    except FoldersUnknown as why:
        known = False
        print(f"BACKUP FOLDERS NOT KNOWN: {why}. Backups in other folders, and those that cannot be read, are not deleted after {PERSONAL_MEMORY_DAYS} days until it is put right, or deleted so that a new one begins", file=sys.stderr)
    for path in not_ours:
        print(f"LET BE {path}: it is called as a backup, but is not known to be one that Kaliv made", file=sys.stderr)
    for path in gone:
        why = "a backup that was cut off left it" if os.path.basename(path).startswith(_WORK) else f"more than {PERSONAL_MEMORY_DAYS} days old, and it held personal memory or conversations, or could not be told not to"
        print(f"deleted {path}: {why}")
    for path in left:
        print(f"COULD NOT DELETE {path}: it is to go, and is still there", file=sys.stderr)
    return 1 if left or not known else 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="kaliv-backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create"); c.add_argument("--out", default=".")
    p = sub.add_parser("prune"); p.add_argument("--out", default=".")
    r = sub.add_parser("restore"); r.add_argument("archive"); r.add_argument("--force", action="store_true"); r.add_argument("--skip-damaged", action="store_true")
    v = sub.add_parser("verify"); v.add_argument("archive")
    args = ap.parse_args(argv)
    from .memory.one_writer import StoreInUse

    if args.cmd == "create":
        try:
            path = create(args.out)
        except (sqlite3.OperationalError, OSError, StoreInUse) as why:
            print(f"NOT MADE: {why}", file=sys.stderr)
            return 1
        res = verify(path)  # never hand back a backup without checking it
        if res["problems"] or res["misplaced"]:
            print(f"NOT VERIFIED {path}: {'; '.join([*res['problems'], *res['misplaced']])}", file=sys.stderr)
            return 1
        damaged = res["damaged"]
        print(f"created {path} ({res['checked']} files, {'NOT all of them whole' if damaged else 'verified, but NOT everything' if res['left_out'] else 'verified'})")
        for key in damaged:
            what = "the list of those that are deleted cannot be read" if key == CONVERSATIONS_KEY else "the registry cannot be read as one" if key == PERSONS_KEY else "the database itself is damaged"
            print(f"DAMAGED {key}: {what}, and is in the backup as it is", file=sys.stderr)
        for folder in res["left_out"]:
            print(f"NOT IN THE BACKUP {folder}: {_why_left_out(folder)}", file=sys.stderr)
        if res["unreadable"]:
            print(f"NOTE: {len(res['unreadable'])} conversations cannot be read by Kaliv, and are in the backup as they are: {', '.join(res['unreadable'])}")
        return max(_say_pruned(args.out), 1 if damaged or res["left_out"] else 0)
    if args.cmd == "prune":
        return _say_pruned(args.out)
    if args.cmd == "verify":
        try:
            res = verify(args.archive)
        except (*_UNREADABLE, OSError) as why:
            print(f"NOT A BACKUP THAT CAN BE READ: {why}", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=2))
        return 0 if res["restorable"] else 1
    if args.cmd == "restore":
        try:
            res = restore(args.archive, force=args.force, skip_damaged=args.skip_damaged)
        except (*_UNREADABLE, OSError, StoreInUse) as why:
            print(f"NOT RESTORED: {why}", file=sys.stderr)
            return 1
        print(f"restored {len(res['restored'])} files")
        for key in res["skipped"]:
            print(f"NOT RESTORED {key}: it is damaged in the backup", file=sys.stderr)
        for folder in res["left_out"]:
            print(f"NOT IN THE BACKUP {folder}: when it was made, {_why_left_out(folder)}", file=sys.stderr)
        if res["stays_deleted"]:
            print(f"NOTE: {res['stays_deleted']} conversations in the backup are deleted since, and stay so")
        if res["deleted_here"]:
            print(f"DELETED HERE: {len(res['deleted_here'])} conversations that were here are deleted in the backup, and go when Kaliv starts: {', '.join(res['deleted_here'])}")
        if res["replaced"]:
            print(f"REPLACED: {len(res['replaced'])} conversations here did not go on from the backup's, or could not be read, and are now as in the backup: {', '.join(res['replaced'])}")
        if res["unreadable"]:
            print(f"NOTE: {len(res['unreadable'])} conversations in the backup cannot be read by Kaliv, and take the place of nothing: {', '.join(res['unreadable'])}")
        if res["newer_here"]:
            print(f"NOTE: {res['newer_here']} conversations here have all that is in the backup, and are kept as they are")
        if res["memories"]:
            print("NOTE: memories forgotten since this backup was made are back; forget them again")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())