#!/usr/bin/env python3
"""The rig's own backup tool, for the trial of personal memory: on the trial's files, and on no others.

personal_memory_trial.py runs this as a process of its own, with the trial's environment:

    python personal_memory_trial_backup.py <the trial's folder> <which folder it is> create
    python personal_memory_trial_backup.py <the trial's folder> <which folder it is> look <archive> <sha256>
    python personal_memory_trial_backup.py <the trial's folder> <which folder it is> restore <archive> <sha256>

Before anything is done, every path the tool has a name for is looked at, and then the whole of the trial's folder: a link,
a file with more than one name, or a place outside the folder, and nothing is done. While the tool works, Python asks [_Border] before it
opens, lists, moves or deletes anything. The last line on stdout is what came of it, as JSON after [MARK].

What this does not stop: somebody else who exchanges a folder for a link between the question and the act. In the trial
nobody else writes there.
"""
import hashlib
import json
import os
import stat
import sys
import traceback
from urllib.parse import urlsplit
from urllib.request import url2pathname

MARK = "\x1eresult "
WHOLE, PARTLY, REFUSED, UNKNOWN = "hel", "delvis", "afvist", "ukendt"
BESIDE = ("-wal", "-shm", "-journal")
RESTORED = {"restored", "skipped", "left_out", "memories", "stays_deleted", "newer_here", "deleted_here", "unreadable", "replaced"}
VERIFIED = {"ok", "checked", "problems", "damaged", "misplaced", "left_out", "unreadable", "restorable"}


class Outside(PermissionError):
    pass


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def _within(folder, path):
    try:
        return os.path.commonpath([folder, path]) == folder
    except ValueError:  # another drive
        return False


class _Border:
    """Python's own questions (PEP 578) about files, answered: yes in the trial's folder. Outside it only two things, both
    for Python's import: to list a folder that it imports from, and to read a file there that is code by its name."""

    CODE = (".py", ".pyc", ".pyd", ".so", ".dll", ".zip")

    WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    # How many of the first arguments are paths.
    PATHS = {"os.listdir": 1, "os.scandir": 1, "os.mkdir": 1, "os.rmdir": 1, "os.remove": 1, "os.truncate": 1, "os.chmod": 1, "os.chown": 1, "os.utime": 1,
             "os.chflags": 1, "os.lockf": 0, "os.setxattr": 1, "os.removexattr": 1, "os.chdir": 1, "os.rename": 2, "os.link": 2, "os.symlink": 2,
             "shutil.rmtree": 1, "shutil.copyfile": 2, "shutil.copytree": 2, "shutil.move": 2, "shutil.copymode": 2, "shutil.copystat": 2}
    NEVER = ("subprocess.", "os.system", "os.exec", "os.fork", "os.posix_spawn", "os.spawn", "os.startfile", "socket.connect", "_winapi.CreateProcess", "_winapi.CreateJunction")

    def __init__(self, ours):
        self.ours, self.denied, self.began = _norm(ours), [], False
        self.code = [_norm(path) for path in {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__), *filter(None, sys.path)} if os.path.isdir(path)]

    def _no(self, what):
        self.denied.append(what)
        raise Outside(f"{what}: uden for prøvens mappe, eller ikke kun dens")

    def _ask(self, path, *, reads=False, lists=False):
        if path is None or isinstance(path, int):  # one that is open already, and was asked about then
            return
        name = os.fsdecode(path)
        real = _norm(name)
        if _within(self.ours, real):
            try:
                there = os.lstat(real)
            except OSError:
                return
            if stat.S_ISREG(there.st_mode) and there.st_nlink > 1:
                self._no(name)
        elif not (reads and any(_within(code, real) for code in self.code) and (lists or real.endswith(self.CODE))) and os.path.normcase(name) != os.path.normcase(os.devnull):
            self._no(name)

    def __call__(self, event, args):
        if event == "open":
            path, _mode, flags = args
            self._ask(path, reads=not (flags or 0) & self.WRITES)
        elif event == "sqlite3.connect":
            name = os.fsdecode(args[0])
            if name.startswith("file:"):
                name = url2pathname(urlsplit(name).path)
            if name != ":memory:":
                for one in (name, *(name + beside for beside in BESIDE)):
                    self._ask(one)
        elif event in self.PATHS:
            for path in args[:self.PATHS[event]]:
                self._ask(path, reads=event in ("os.listdir", "os.scandir"), lists=True)
        elif event.startswith(self.NEVER):
            self._no(event)


def root_of(folder):
    """Which folder it is: where it lies, and the number it has on the disk. personal_memory_trial.py notes it when the trial is made."""
    there = os.stat(folder)
    return f"{there.st_dev}:{there.st_ino}:{os.path.realpath(folder)}"


def _plain(there, *, file=None):
    """A folder or a file, and no other name for something else. [file]: which of the two it must be."""
    if stat.S_ISLNK(there.st_mode) or getattr(there, "st_reparse_tag", 0) & 0x20000000:  # the second is a junction or the like on Windows
        return False
    return stat.S_ISDIR(there.st_mode) and not file or stat.S_ISREG(there.st_mode) and there.st_nlink == 1 and file is not False


def look(ours, files, folders):
    """Why the tool may not be let loose on these, or "". Each must lie in [ours] by its plain name, with no link on the
    way, and be what it is to be, if it is there. And there may be nothing at all in the whole of [ours] that is a link, has
    more than one name, or is neither file nor folder: so also a name that the tool makes up by itself is safe."""
    real = _norm(ours)
    for paths, file in ((files, True), (folders, False)):
        for path in paths:
            plain = os.path.normcase(os.path.abspath(path))
            way = [os.path.relpath(plain, base) for base in (os.path.normcase(os.path.abspath(ours)), real) if _within(base, plain)]
            if not any(_norm(path) == os.path.normpath(os.path.join(real, rel)) for rel in way):
                return f"{path} ligger uden for prøvens mappe, eller vejen dertil er et link."
            try:
                if not _plain(os.lstat(path), file=file):
                    return f"{path} er ikke en almindelig {'fil' if file else 'mappe'} med ét navn."
            except FileNotFoundError:
                pass
    todo = [os.path.realpath(ours)]
    while todo:
        folder = todo.pop()
        try:
            names = os.listdir(folder)
        except FileNotFoundError:  # it went while we looked: both processes may be running
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                there = os.lstat(path)
            except FileNotFoundError:
                continue
            if not _plain(there):
                return f"{path} er et link, har flere navne, eller er hverken fil eller mappe."
            if stat.S_ISDIR(there.st_mode):
                todo.append(path)
    return ""


def places(backup):
    """Every file and folder the tool uses by a name of its own, from its own list of them (backup._reserved)."""
    targets = {item.key: backup._by_its_one_name(item) for item in backup.items()}
    files = {*backup._reserved(targets), *(item.path for item in backup.items() if item.kind == "file")}
    folders = {item.path for item in backup.items() if item.kind != "file"}
    return files, folders | {os.path.dirname(path) for path in files}


def _sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def run(border, backup, what, archive=None, sha256=None):
    ours = border.ours
    out = os.path.join(sys.argv[1], "backups")
    files, folders = places(backup)
    why = look(ours, [*files, *([archive] if archive else [])], [*folders, out])
    if not why:
        try:
            why = look(ours, [], backup._made())  # the folders the tool remembers: it deletes old backups in them
        except backup.FoldersUnknown as error:
            why = str(error)
    if not why and archive and _sha256(archive) != sha256:
        why = f"{os.path.basename(archive)} er ikke den fil, prøven lavede."
    if why:
        print(f"Ikke gjort: {why}")
        return {"result": REFUSED}
    seen, put, border.began = {}, [], True

    def noted(name):
        real = getattr(backup, name)

        def instead(*args, **more):
            seen[name] = real(*args, **more)
            return seen[name]
        setattr(backup, name, instead)

    if what == "look":
        found = backup.verify(archive)
        if set(found) != VERIFIED or found["restorable"] is not True:
            print(f"Ikke gjort: {os.path.basename(archive)} kan ikke lægges tilbage. {json.dumps(found, ensure_ascii=False)}")
            return {"result": REFUSED}
        try:
            backup.would_restore(archive, force=True)  # the restore's own plan, without what it writes
        except (ValueError, OSError) as why_not:
            print(f"Ikke gjort: {os.path.basename(archive)} kan ikke lægges tilbage, som her ser ud nu. {why_not}")
            return {"result": REFUSED}
        return {"result": WHOLE}
    if what == "create":
        noted("create"), noted("verify")
        code = backup.main(["create", "--out", out])
        if "create" not in seen:
            return {"result": REFUSED}
        found = seen.get("verify") or {}
        whole = code == 0 and set(found) == VERIFIED and found["restorable"] is True and not any(found[name] for name in ("problems", "damaged", "misplaced", "left_out", "unreadable"))
        return {"result": WHOLE if whole else PARTLY, "archive": os.path.basename(seen["create"]), "sha256": _sha256(seen["create"])}
    noted("restore")
    one_put = backup._put

    def counted(*args, **more):
        put.append(args)  # before: one that fails may have moved something
        return one_put(*args, **more)
    backup._put = counted
    code = backup.main(["restore", archive, "--force"])
    if "restore" not in seen:  # it says why. What was put in place before it gave up, is there
        return {"result": PARTLY if put else REFUSED}
    found = seen["restore"]
    if code != 0 or set(found) != RESTORED:
        return {"result": UNKNOWN}
    # That something is deleted since, or newer here, is as it should be, and is said. That something is missing is not.
    return {"result": PARTLY if any(found[name] for name in ("skipped", "left_out", "unreadable")) else WHOLE}


def main(ours, root, what, *more):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    from app import backup

    border, came = _Border(ours), {"result": UNKNOWN}
    sys.addaudithook(border)
    try:
        if root_of(ours) != root:
            print("Prøvens mappe er ikke den, prøven lavede.")
        else:
            came = run(border, backup, what, *more)
    except BaseException:  # noqa: B036 -- whatever it was, what it did is not known
        traceback.print_exc()
    if border.denied:  # the tool may have gone on without it
        print("Standset ved: " + ", ".join(dict.fromkeys(border.denied)))
        came["result"] = UNKNOWN
    if not border.began:  # the tool was not let loose
        print("Ikke gjort.")
        came["result"] = REFUSED
    sys.stderr.flush()
    print(MARK + json.dumps(came), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
