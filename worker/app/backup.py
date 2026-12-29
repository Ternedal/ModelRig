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

WHAT IS NOT INCLUDED: model weights (re-pullable via Ollama), Piper voices,
repository files, modelrig.env, API keys, approval secrets or other credentials.
Those are installation/configuration inputs, not portable data archives.

Schema 1 is the original V7 inventory. Schema 2 is the current 2.x inventory.
New code accepts both so old backups remain restorable; new archives use schema
2 so old code fails closed instead of accepting an archive whose newer keys it
would silently skip.

The manifest records a schema version and every stored file's sha256, so a
restore can refuse a corrupt or truncated archive instead of writing half of one
over live data. For a cross-machine migration, stop the appliance first; the
Windows migration wrapper in scripts/migrate-new-rig-state.ps1 does that and
fails closed if ModelRig processes remain alive.

A database in use has its newest content in a log beside it, so it is copied through SQLite
and not as a file: what was stored when the backup began is in it, also while Kaliv runs.

A backup that holds personal memory is deleted after 30 days (U2, Anders 29/12), so what is
forgotten is gone from the backups by then: when a new one is made, by `prune`, and by the
worker while personal memory is on, in every folder a backup has been made in.

Usage:
    python -m worker.app.backup create  [--out DIR]
    python -m worker.app.backup prune   [--out DIR]
    python -m worker.app.backup restore ARCHIVE.tar.gz [--force]
    python -m worker.app.backup verify  ARCHIVE.tar.gz
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
import zlib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Optional

BACKUP_SCHEMA = 2
SUPPORTED_BACKUP_SCHEMAS = frozenset({1, BACKUP_SCHEMA})
MEMORY_KEY = "agent3-memory.db"
PERSONAL_MEMORY_DAYS = 30
_ARCHIVE = re.compile(r"kaliv-backup-(\d{8}-\d{6})(-\d+)?\.tar\.gz")
_WORK = ".kaliv-backup-"
_AWAY = ".before-restore"
_WORK_MARK = "kaliv-backup-in-the-making"
_WORK_ARCHIVE = "archive.tar.gz"
_BESIDE = ("-wal", "-shm", "-journal")  # what SQLite keeps beside a database

# Resolve paths exactly like the worker. Relative defaults are anchored under
# the stable Kaliv data root; explicit env overrides continue to win.
from . import paths as _paths  # noqa: E402


@dataclass
class Item:
    key: str          # stable name inside the archive
    path: str         # absolute source path on the rig
    kind: str         # "file" or "dir"
    required: bool    # a missing required item aborts restore; optional is fine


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
    out.append(Item("notes", _notes_dir(), "dir", required=False))
    return out


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _walk(path: str) -> list[str]:
    out = []
    for root, _dirs, files in os.walk(path):
        for fn in sorted(files):
            out.append(os.path.join(root, fn))
    return sorted(out)


_SQLITE = b"SQLite format 3\x00"


def _is_sqlite(path: str) -> bool:
    with open(path, "rb") as f:
        return f.read(16) == _SQLITE


def _snapshot(source: str, copy: str) -> None:
    """The database as it is now, whole, with what is still in its log, and nothing that waits there to go."""
    with closing(sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True, timeout=30)) as live:
        with closing(sqlite3.connect(copy)) as whole:
            live.backup(whole)
            [state] = whole.execute("PRAGMA quick_check(1)").fetchone()
            if state != "ok":
                raise ValueError(f"{os.path.basename(source)} is damaged: {state}")


def create(out_dir: str = ".") -> str:
    """Write a timestamped archive. Returns its path."""
    os.makedirs(out_dir, exist_ok=True)
    _remember_folder(out_dir)
    work = tempfile.mkdtemp(prefix=_WORK, dir=out_dir)
    try:
        with open(os.path.join(work, _WORK_MARK), "wb"):
            pass
        return _create(out_dir, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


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


def _create(out_dir: str, work: str) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())

    manifest: dict = {"schema": BACKUP_SCHEMA, "created": stamp, "files": {}}

    # Build the archive in the work folder, then atomically rename: a reader must
    # never see a half-written backup and mistake it for a whole one. A link is
    # followed: what it leads to is what is backed up.
    tmp = os.path.join(work, _WORK_ARCHIVE)
    with tarfile.open(tmp, "w:gz", dereference=True) as tar:
        for it in items():
            if it.kind == "file":
                if not os.path.exists(it.path):
                    continue
                source, damaged = it.path, ""
                if _is_sqlite(it.path):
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
                tar.add(source, arcname=f"data/{it.key}")
                if source != it.path:
                    os.remove(source)
            else:  # dir
                if not os.path.isdir(it.path):
                    continue
                filed: dict = {}
                for f in _walk(it.path):
                    rel = os.path.relpath(f, it.path).replace(os.sep, "/")
                    arc = f"data/{it.key}/{rel}"
                    filed[rel] = _sha256_file(f)
                    tar.add(f, arcname=arc)
                manifest["files"][it.key] = {"kind": "dir", "files": filed}

        payload = json.dumps(manifest, indent=2, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    archive = _take_name(out_dir, stamp)
    try:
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


def _known_folders() -> list[str]:
    try:
        with open(_folders_file(), encoding="utf-8") as f:
            known = json.load(f)
        return [folder for folder in known if isinstance(folder, str)]
    except (OSError, ValueError, TypeError):
        return []


def folders() -> list[str]:
    """Every folder a backup has been made in."""
    with _folders_held():
        return _known_folders()


def _remember_folder(out_dir: str) -> None:
    folder, file = os.path.abspath(out_dir), _folders_file()
    with _folders_held():
        known = _known_folders()
        if folder in known:
            return
        with open(file + ".tmp", "w", encoding="utf-8") as f:
            json.dump([*known, folder], f)
        os.replace(file + ".tmp", file)


def holds_personal_memory(archive: str) -> Optional[bool]:
    """Read from the store in it, whose header says whose it is. None: it cannot be told, because the
    archive cannot be read to the end, or because the store in it was damaged already."""
    from .memory.ownership import AGENT3, PERSONAL, mark_in_header

    header = None
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                if member.name == f"data/{MEMORY_KEY}":
                    content = tar.extractfile(member)
                    header = content.read(100) if content else b"?"
                    if mark_in_header(header) == PERSONAL and header.startswith(_SQLITE):
                        return True
                elif member.name == "manifest.json":
                    if json.load(tar.extractfile(member))["files"].get(MEMORY_KEY, {}).get("damaged"):
                        return None
    except (OSError, EOFError, tarfile.TarError, zlib.error, ValueError, LookupError, TypeError, AttributeError):
        return None
    if not header:
        return False  # no store, or an empty file
    if not header.startswith(_SQLITE):
        return None
    return False if mark_in_header(header) == AGENT3 or header[68:72] == bytes(4) else None


class Pruned(NamedTuple):
    gone: list[str]
    left: list[str]     # should be gone, and could not be deleted
    unknown: list[str]  # old, and it cannot be told whether personal memory is in it: kept


def _delete_work(folder: str) -> bool:
    """What a backup that was cut off left behind. Only files we have made there ourselves, and never
    what is in a folder of it. False if it is not ours: the name alone does not say that."""
    ours = {_WORK_ARCHIVE, *(item.key + beside for item in items() for beside in ("", *_BESIDE))}
    if os.path.islink(folder) or not os.path.isfile(os.path.join(folder, _WORK_MARK)):
        return False
    there = [entry for entry in os.scandir(folder) if entry.name != _WORK_MARK]
    if not all(entry.name in ours and entry.is_file(follow_symlinks=False) for entry in there):
        raise OSError("something else is in it")
    for entry in there:
        os.remove(entry.path)
    os.remove(os.path.join(folder, _WORK_MARK))
    os.rmdir(folder)
    return True


def prune(out_dir: str, *, now: float | None = None, days: int = PERSONAL_MEMORY_DAYS) -> Pruned:
    """Deletes what holds personal memory and is older than [days].

    The age is the one in the name: a copied file has another time. What a backup that was cut off
    left behind goes after a day. An old one that cannot be read is not deleted, since it may be of
    something else, but it is said, each time.
    """
    now = time.time() if now is None else now
    pruned = Pruned([], [], [])
    for name in sorted(os.listdir(out_dir)):
        path, archive = os.path.join(out_dir, name), _ARCHIVE.fullmatch(name)
        try:
            if archive:
                if now - time.mktime(time.strptime(archive[1], "%Y%m%d-%H%M%S")) <= days * 86400:
                    continue
                personal = holds_personal_memory(path)
                if personal is None:
                    pruned.unknown.append(path)
                if not personal:
                    continue
                os.remove(path)
            elif not name.startswith(_WORK) or not os.path.isdir(path) or now - os.path.getmtime(path) <= 86400:
                continue
            elif not _delete_work(path):
                continue
            pruned.gone.append(path)
        except ValueError:
            continue  # no such date: not one of ours
        except FileNotFoundError:
            continue  # another one deletes here too, and was first
        except OSError:
            pruned.left.append(path)
    return pruned


def _read_manifest(archive: str) -> dict:
    with tarfile.open(archive, "r:gz") as tar:
        try:
            f = tar.extractfile("manifest.json")
        except KeyError:
            raise ValueError("not a Kaliv backup: no manifest.json")
        if f is None:
            raise ValueError("manifest.json is not a file")
        return json.loads(f.read())


def verify(archive: str) -> dict:
    """Check every stored file against its recorded hash WITHOUT extracting."""
    manifest = _read_manifest(archive)
    if manifest.get("schema") not in SUPPORTED_BACKUP_SCHEMAS:
        raise ValueError(f"unsupported backup schema: {manifest.get('schema')}")

    problems: list[str] = []
    checked = 0
    with tarfile.open(archive, "r:gz") as tar:
        names = frozenset(tar.getnames())
        for key, meta in manifest["files"].items():
            if meta["kind"] == "file":
                member = f"data/{key}"
                got = _member_sha(tar, member)
                if got is None:
                    problems.append(f"missing from archive: {key}")
                elif got != meta["sha256"]:
                    problems.append(f"hash mismatch: {key}")
                else:
                    checked += 1
            else:
                for rel, want in meta["files"].items():
                    got = _member_sha(tar, _member(names, key, rel))
                    if got is None:
                        problems.append(f"missing from archive: {key}/{rel}")
                    elif got != want:
                        problems.append(f"hash mismatch: {key}/{rel}")
                    else:
                        checked += 1
    return {"ok": not problems, "checked": checked, "problems": problems}


def _member(names: frozenset[str], key: str, rel: str) -> str:
    """Where a file of a folder is in the archive. A backup made on Windows before U2-M1i names it with
    a backslash in the manifest, and with a slash in the archive."""
    name = f"data/{key}/{rel}"
    return name if name in names else name.replace("\\", "/")


def _member_sha(tar: tarfile.TarFile, name: str) -> Optional[str]:
    try:
        f = tar.extractfile(name)
    except KeyError:
        return None
    if f is None:
        return None
    return _sha256_bytes(f.read())


def _inside(root: str, member: str, *, windows: bool = os.name == "nt") -> str:
    """Where a file of the folder [root] goes. The names are the archive's, and nobody knows who made
    it: one that leads out of the folder is refused, also through a link that lies in it."""
    parts = member.split("/")[2:]
    for part in parts:
        if part in ("", ".", "..") or "\0" in part or (windows and (re.search(r'[\\:]', part) or part[-1] in ". ")):
            raise ValueError(f"the archive has a file that does not belong in {root}: {member}")
    if not parts:
        raise ValueError(f"the archive has a file without a name: {member}")
    dest = os.path.join(root, *parts)
    real, folder = os.path.realpath(root), os.path.realpath(os.path.dirname(dest))
    if folder != real and not folder.startswith(os.path.join(real, "")):
        raise ValueError(f"a link leads out of {root}: {dest}")
    return dest


def restore(archive: str, force: bool = False) -> dict:
    """Restore an archive over the live locations.

    Verifies the whole archive FIRST and refuses if anything fails. Without
    --force, refuses to overwrite existing files, so a restore cannot silently
    clobber a rig that already has data. Everything is on the disk beside its
    place before the first thing that is there is touched.
    """
    check = verify(archive)
    if not check["ok"]:
        raise ValueError(f"archive failed verification, refusing to restore: {check['problems']}")

    manifest = _read_manifest(archive)
    targets = {it.key: it for it in items()}

    put: list[tuple[str, str, str]] = []  # the file in the archive, where it goes, its hash
    clashes: list[str] = []
    databases: set[str] = set()
    with tarfile.open(archive, "r:gz") as tar:
        names = frozenset(tar.getnames())
    for key, meta in manifest["files"].items():
        it = targets.get(key)
        if it is None:
            continue  # schema-1 archives may contain keys not known here
        if meta["kind"] != it.kind:
            raise ValueError(f"the archive has {key} as a {meta['kind']}, and it is a {it.kind}")
        if it.kind == "file":
            put.append((f"data/{key}", it.path, meta["sha256"]))
            databases.add(it.path)
            # A log without its database can be all that is left of it after a crash.
            clashes += [it.path + beside for beside in ("", *_BESIDE, *(name + _AWAY for name in _BESIDE)) if os.path.lexists(it.path + beside)]
        else:
            for rel, digest in meta["files"].items():
                member = _member(names, key, rel)
                put.append((member, _inside(it.path, member), digest))
            clashes += [it.path] if os.path.lexists(it.path) else []
    if clashes and not force:
        raise FileExistsError("these already exist (use --force to overwrite): " + ", ".join(clashes))

    for key in manifest["files"]:
        if key in targets and targets[key].kind == "dir":
            os.makedirs(targets[key].path, exist_ok=True)
    ready: list[tuple[str, str]] = []
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member, dest, digest in put:
                ready.append((_beside(tar, member, dest, digest), dest))
        in_the_way = [dest for _new, dest in ready if os.path.isdir(dest) and not os.path.islink(dest)]
        if in_the_way:
            raise IsADirectoryError("a folder lies where a file is to be: " + ", ".join(in_the_way))
        for new, dest in ready:
            _put(new, dest, with_log=dest in databases)
    finally:
        for new, _dest in ready:
            if os.path.exists(new):
                os.remove(new)
    return {"restored": [dest for _new, dest in ready]}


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
    for beside in _BESIDE if with_log else ():
        if os.path.lexists(dest + beside + _AWAY):  # also from a restore that was cut off
            os.remove(dest + beside + _AWAY)


def _say_pruned(out_dir: str) -> int:
    pruned = prune(out_dir)
    for path in pruned.gone:
        why = "a backup that was cut off left it" if os.path.basename(path).startswith(_WORK) else f"it held personal memory and was more than {PERSONAL_MEMORY_DAYS} days old"
        print(f"deleted {path}: {why}")
    for path in pruned.left:
        print(f"COULD NOT DELETE {path}: it is to go, and is still there", file=sys.stderr)
    for path in pruned.unknown:
        print(f"CANNOT TELL {path}: more than {PERSONAL_MEMORY_DAYS} days old, and it cannot be read whether personal memory is in it. It is kept; delete it yourself if it may be", file=sys.stderr)
    return 1 if pruned.left or pruned.unknown else 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="kaliv-backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create"); c.add_argument("--out", default=".")
    p = sub.add_parser("prune"); p.add_argument("--out", default=".")
    r = sub.add_parser("restore"); r.add_argument("archive"); r.add_argument("--force", action="store_true")
    v = sub.add_parser("verify"); v.add_argument("archive")
    args = ap.parse_args(argv)

    if args.cmd == "create":
        path = create(args.out)
        res = verify(path)  # never hand back a backup without checking it
        if not res["ok"]:
            print(f"NOT VERIFIED {path}: {'; '.join(res['problems'])}", file=sys.stderr)
            return 1
        print(f"created {path} ({res['checked']} files, verified)")
        damaged = sorted(key for key, meta in _read_manifest(path)["files"].items() if meta.get("damaged"))
        for key in damaged:
            print(f"DAMAGED {key}: the database itself is damaged, and is in the backup as it is", file=sys.stderr)
        return max(_say_pruned(args.out), 1 if damaged else 0)
    if args.cmd == "prune":
        return _say_pruned(args.out)
    if args.cmd == "verify":
        res = verify(args.archive)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if args.cmd == "restore":
        res = restore(args.archive, force=args.force)
        print(f"restored {len(res['restored'])} files")
        if holds_personal_memory(args.archive) is not False:
            print("NOTE: memories forgotten since this backup was made are back; forget them again")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())