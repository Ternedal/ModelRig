#!/usr/bin/env python3
"""Backups of a rig that runs, and how long one with personal memory lasts (U2-M1i, activation stop 3)."""
import contextlib
import io
import itertools
import ntpath
import gzip
import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]
base = tempfile.TemporaryDirectory(prefix="kaliv-backup-in-use-", ignore_cleanup_errors=True)
rig = Path(base.name) / "rig"
rig.mkdir()
for name in list(os.environ):
    if name.startswith(("KALIV_", "MODELRIG_")):
        del os.environ[name]
os.environ.update({"KALIV_DATA_DIR": str(rig), "MODELRIG_DATA": str(rig / "modelrig-data.json"), "KALIV_TOOLS_DIR": str(rig / "notes")})

from fastapi import FastAPI  # noqa: E402

from app import backup  # noqa: E402
from app.agent3.memory import MemoryStore  # noqa: E402
from app.memory import backup_expiry, write_mount  # noqa: E402
from app.memory.ownership import AGENT3, PERSONAL, claim  # noqa: E402

DB = rig / "kaliv-agent3-memory.db"
DAY = 86400
passed = failed = 0


def check(ok, what, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {what}{'' if ok else f'  <- {seen}'}")


def remember(value, store=None):
    mine = store or MemoryStore(str(DB))
    mine.create(subject="user", predicate="siger", value=value, source_ref="t", sensitivity="private")
    if store is None:
        mine.close()


def values(path=DB):
    with closing(sqlite3.connect(path)) as conn:
        return sorted(v for (v,) in conn.execute("SELECT value FROM agent_memories WHERE value<>''"))


def aged(archive, days):
    """The same archive, as it would be called if it had been made [days] days ago."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - days * DAY))
    new = Path(archive).with_name(f"kaliv-backup-{stamp}.tar.gz")
    Path(archive).rename(new)
    noted(new)
    return new


def noted(archive):
    """As create notes one it makes."""
    backup._remember(str(archive.parent), made={archive.name: backup._which(os.stat(archive))})


def hurt_where_it_lies(archive, content):
    """As a disk that fails or a power cut does it: the same file, which nobody has written to since."""
    then = archive.stat()
    archive.write_bytes(content)
    os.utime(archive, ns=(then.st_atime_ns, then.st_mtime_ns))


def backdated(archive, schema):
    """As an earlier version wrote it."""
    return rewritten(archive, lambda _files, about: about.get(backup.MEMORY_KEY, {}).pop("owner", None), schema=schema)


print("a rig that runs")
out = Path(base.name) / "backups"
claim(DB, PERSONAL)
store = MemoryStore(str(DB))
remember("husk mig", store)
check(b"husk mig" not in DB.read_bytes(), "the newest is not in the file itself, but in the log beside it")
archive = backup.create(str(out))
check(backup.verify(archive)["ok"] and sorted(p.name for p in out.iterdir()) == [Path(archive).name], "a backup is made, and nothing else is left", list(out.iterdir()))
remember("efter backuppen", store)
store.close()
backup.restore(archive, force=True)
check(values() == ["husk mig"], "it holds what was stored before it, and not what came after", values())
with tarfile.open(archive) as tar:
    header = tar.extractfile(f"data/{backup.MEMORY_KEY}").read(100)
check(header[68:72] == b"KPM1", "and whose the store is")

print("what a log beside it would do")
store = MemoryStore(str(DB))
remember("skrevet efter", store)
log = Path(str(DB) + "-wal").read_bytes()  # the other file beside it is made from this one
store.close()
Path(str(DB) + "-wal").write_bytes(log)
backup.restore(archive, force=True)
check(values() == ["husk mig"], "a restore does not play an old log into what is put back", values())

print("written to all the while")
stop, wrote = threading.Event(), []


def write():
    mine = MemoryStore(str(DB))
    while not stop.is_set():
        remember(f"nr {len(wrote):05d} " + "x" * 3000, mine)
        wrote.append(1)
    mine.close()


writer = threading.Thread(target=write)
writer.start()
while len(wrote) < 20:
    time.sleep(0.01)
before = len(wrote)
busy = backup.create(str(Path(base.name) / "busy"))
stop.set()
writer.join()
with tempfile.TemporaryDirectory() as folder, tarfile.open(busy) as tar:
    copy = Path(folder) / "m.db"
    copy.write_bytes(tar.extractfile(f"data/{backup.MEMORY_KEY}").read())
    numbers = [int(v.split()[1]) for v in values(copy) if v.startswith("nr ")]
check(len(numbers) >= before and numbers == list(range(len(numbers))), "the copy is whole, up to one moment", (before, len(numbers)))

damaged = rig / "kaliv-schedules.db"
with closing(sqlite3.connect(damaged)) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.executemany("INSERT INTO t VALUES(?)", [("y" * 500,) for _ in range(200)])
    conn.commit()
content = bytearray(damaged.read_bytes())
content[4096:4096 * 3] = b"\xff" * (4096 * 2)
damaged.write_bytes(content)
folder = Path(base.name) / "damaged"
said, heard = io.StringIO(), io.StringIO()
with redirect_stdout(said), redirect_stderr(heard):
    code = backup.main(["create", "--out", str(folder)])
[made] = folder.iterdir()
files = backup._read_manifest(str(made))["files"]
check(code == 1 and "DAMAGED schedules.db" in heard.getvalue() and [k for k, m in files.items() if m.get("damaged")] == ["schedules.db"], "a damaged database is said to be", (code, heard.getvalue()))
check(backup.verify(str(made))["ok"] and backup.MEMORY_KEY in files, "and the rest gets its backup")
with mock.patch.object(backup, "_snapshot", side_effect=sqlite3.OperationalError("database is locked")):
    try:
        backup.create(str(folder))
        check(False, "one that cannot be reached is not taken for damaged")
    except sqlite3.OperationalError:
        check(list(p for p in folder.iterdir() if p.name.endswith(".tar.gz")) == [made] and not list(folder.glob(".kaliv-backup-*")), "one that cannot be reached is not taken for damaged", list(folder.iterdir()))
said = io.StringIO()
with redirect_stdout(said):
    backup.main(["restore", str(made), "--force", "--skip-damaged"])
check("forgotten since" in said.getvalue(), "a restore says that what was forgotten is back", said.getvalue())
damaged.unlink()

print("a new machine, with the command as it is typed")


def command(rig, *arguments):
    return subprocess.run([sys.executable, "-m", "app.backup", *arguments], cwd=ROOT / "worker", capture_output=True, text=True, env={
        **os.environ, "PYTHONPATH": str(ROOT / "worker"), "PYTHONUTF8": "1", "KALIV_DATA_DIR": str(rig), "MODELRIG_DATA": str(rig / "m.json"), "KALIV_TOOLS_DIR": str(rig / "notes")})


first, second = Path(base.name) / "first", Path(base.name) / "second"
(first / "notes" / "sub").mkdir(parents=True)
(first / "notes" / "sub" / "dyb.md").write_text("dyb", encoding="utf-8")
(first / "m.json").write_text("{}")
with closing(sqlite3.connect(first / "kaliv-audit.db")) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.execute("INSERT INTO t VALUES('gammel')")
    conn.commit()
second.mkdir()
made = command(first, "create", "--out", str(Path(base.name) / "moved"))
[moved] = (Path(base.name) / "moved").iterdir()
check(made.returncode == 0 and "verified" in made.stdout, "a backup with notes in folders is verified", made.stdout + made.stderr)
check(list(backup._read_manifest(str(moved))["files"]["notes"]["files"]) == ["sub/dyb.md"], "they have the same name on every system")
put = command(second, "restore", str(moved))
with closing(sqlite3.connect(second / "kaliv-audit.db")) as conn:
    row = conn.execute("SELECT a FROM t").fetchall()
check(put.returncode == 0 and row == [("gammel",)] and (second / "notes" / "sub" / "dyb.md").read_text(encoding="utf-8") == "dyb", "and can be restored on a machine that has nothing, without --force", put.stderr)
check(command(second, "restore", str(moved)).returncode != 0 and command(second, "restore", str(moved), "--force").returncode == 0, "over something only with it")

windows = Path(base.name) / "windows.tar.gz"
with tarfile.open(moved) as was, tarfile.open(windows, "w:gz") as new:
    for member in was:
        content = was.extractfile(member).read()
        if member.name == "manifest.json":
            content = content.replace(b"sub/dyb.md", b"sub\\\\dyb.md")
            member.size = len(content)
        new.addfile(member, io.BytesIO(content))
check(list(backup._read_manifest(str(windows))["files"]["notes"]["files"]) == ["sub\\dyb.md"] and backup.verify(str(windows))["ok"], "one made on Windows before is whole after all", backup.verify(str(windows)))
third = Path(base.name) / "third"
third.mkdir()
check(command(third, "restore", str(windows)).returncode == 0 and (third / "notes" / "sub" / "dyb.md").is_file(), "and can be restored, its folders too")

said, heard = io.StringIO(), io.StringIO()
with mock.patch.object(backup, "verify", return_value={"ok": False, "checked": 1, "problems": ["hash mismatch: x"], "misplaced": [], "damaged": []}), redirect_stdout(said), redirect_stderr(heard):
    code = backup.main(["create", "--out", str(Path(base.name) / "unverified")])
check(code == 1 and "NOT VERIFIED" in heard.getvalue() and "verified)" not in said.getvalue(), "one that fails its check is not called verified", said.getvalue())

from app import tools  # noqa: E402

there = os.environ.pop("KALIV_TOOLS_DIR")
same = [backup._notes_dir() == tools.tools_dir()]
os.environ["KALIV_TOOLS_DIR"] = there
check(all([*same, backup._notes_dir() == tools.tools_dir()]), "the notes are where the tools have them")

try:
    (Path(base.name) / "a-link").symlink_to(rig)
    (Path(base.name) / "a-link").unlink()
    links = True
except OSError:
    links = False  # Windows, without the right to make them

print("how long it lasts")
out = Path(base.name) / "lasts"
personal = {days: aged(backup.create(str(out)), days) for days in (29, 31, 400)}
DB.unlink()
none = aged(backup.create(str(out)), 60)
claim(DB, AGENT3)
remember("et mål")
agents = aged(backup.create(str(out)), 61)
DB.unlink()
unowned = MemoryStore(str(DB))
unowned.close()
nobodys = aged(backup.create(str(out)), 62)
DB.unlink()
stamp = lambda days: time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - days * DAY))  # noqa: E731
cut = out / f"kaliv-backup-{stamp(63)}.tar.gz"
cut.write_bytes(personal[29].read_bytes())
noted(cut)
hurt_where_it_lies(cut, cut.read_bytes()[:200])
second = out / f"kaliv-backup-{stamp(64)}-2.tar.gz"
second.write_bytes(personal[29].read_bytes())


def left_folder(name, *files, mark=True):
    folder = out / f".kaliv-backup-{name}"
    folder.mkdir()
    for file in (*files, *([backup._WORK_MARK + ".writer.lock"] if mark else [])):
        (folder / file).parent.mkdir(exist_ok=True)
        (folder / file).write_bytes(b"left")
    os.utime(folder, (time.time() - 2 * DAY,) * 2)
    return folder


work = left_folder("left", backup.MEMORY_KEY, backup.MEMORY_KEY + "-journal", "archive.tar.gz")
somebodys = left_folder("mine", "ferie.jpg", mark=False)
mixed = left_folder("mixed", backup.MEMORY_KEY, "album/ferie.jpg")
mixed_too = left_folder("mixed-too", backup.MEMORY_KEY, "ferie.jpg")
others = [out / f"kaliv-backup-{stamp(65)}.tar.gz.tmp", out / "kaliv-backup-20249999-000000.tar.gz", out / "ferie-20200101-000000.tar.gz", out / f"kaliv-backup-{stamp(90)}.tar.gz.migration.json", out / "notes.txt"]
for other in others:
    other.write_bytes(b"not one of these")
gone, left, _ = backup.prune(str(out))
check(set(map(Path, gone)) == {personal[31], personal[400], second, cut, work}, "what holds personal memory and is older than 30 days goes, and what a cut-off backup left", gone)
check(not cut.exists(), "also one that cannot be read: it may hold it")
check((somebodys / "ferie.jpg").exists() and [Path(p) for p in left] == [mixed, mixed_too] and (mixed_too / "ferie.jpg").exists() and (mixed / "album" / "ferie.jpg").exists() and (mixed / backup.MEMORY_KEY).exists(), "a folder that is not ours is let be, and one with something else in it is not emptied", left)
said = io.StringIO()
with redirect_stderr(said):
    code = backup.main(["prune", "--out", str(out)])
check(code == 1 and f"COULD NOT DELETE {mixed}" in said.getvalue(), "each time, as an error", said.getvalue())
shutil.rmtree(mixed)
shutil.rmtree(mixed_too)
check(all(p.exists() for p in (personal[29], none, agents, nobodys, *others)), "a younger one, one without it, Agent 3's, nobody's, and other files stay")
os.utime(personal[29], (1, 1))
check(backup.prune(str(out)) == ([], [], []), "the age is that of the name, not of the file")
check([Path(p) for p in backup.prune(str(out), now=time.time() + 2 * DAY)[0]] == [personal[29]], "and its time comes")

claim(DB, PERSONAL)
remember("husk mig")
good = DB.read_bytes()


def goes(what, archive):
    old = aged(archive, 50)
    check(backup.holds_personal_memory(str(old)) and backup.prune(str(out)) == ([str(old)], [], []), what)


def rewritten(archive, change, schema=None):
    """The archive as another hand or a fault would have it: [change] gets the files and the manifest."""
    with tarfile.open(archive) as was:
        files = {m.name: was.extractfile(m).read() for m in was}
    manifest = json.loads(files.pop("manifest.json"))
    change(files, manifest["files"])
    manifest["schema"] = manifest["schema"] if schema is None else schema
    with tarfile.open(archive, "w:gz") as new:
        for name, content in (*files.items(), ("manifest.json", json.dumps(manifest).encode())):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            new.addfile(info, io.BytesIO(content))
    return archive


def archive_of(name, files, manifest, whole=None):
    path = Path(base.name) / name
    with tarfile.open(path, "w:gz") as new:
        for member, content in (*files.items(), ("manifest.json", json.dumps(whole or {"schema": backup.BACKUP_SCHEMA, "files": manifest}).encode())):
            info = tarfile.TarInfo(member)
            info.size = len(content)
            new.addfile(info, io.BytesIO(content))
    return str(path)


STORE = f"data/{backup.MEMORY_KEY}"
DB.write_bytes(good[:68] + bytes(4) + good[72:])
without = backup.create(str(out))
check("damaged" not in backup._read_manifest(without)["files"][backup.MEMORY_KEY], "a store that has only lost its mark does not look damaged")
goes("and goes all the same, since somebody's memories are in it", without)
for what, start, end in (("signature", 0, 16), ("mark", 68, 72)):
    DB.write_bytes(good[:start] + b"\xee" * (end - start) + good[end:])
    goes(f"so does one with a damaged {what}", backup.create(str(out)))
DB.write_bytes(good)
goes("and one where the store is not what the list says", rewritten(backup.create(str(out)), lambda files, _about: files.update({STORE: b""})))
goes("or is missing", rewritten(backup.create(str(out)), lambda files, _about: files.pop(STORE)))
goes("or is not on the list", rewritten(backup.create(str(out)), lambda _files, about: about.pop(backup.MEMORY_KEY)))
DB.unlink()
claim(DB, AGENT3)
agents_own = backup.create(str(out))
check(backup.holds_personal_memory(agents_own) is False, "Agent 3's own does not")
goes("but does if it was damaged: what is missing from it cannot be known", rewritten(agents_own, lambda _files, about: about[backup.MEMORY_KEY].update(damaged="x")))
DB.write_bytes(good[:68] + bytes(4) + good[72:])
for what, change in {
    "does not say whose it is": lambda _files, about: about[backup.MEMORY_KEY].pop("owner"),
    "says that it is Agent 3's": lambda _files, about: about[backup.MEMORY_KEY].update(owner=AGENT3),
}.items():
    goes(f"one with memories nobody has marked, that {what}", rewritten(backup.create(str(out)), change))
DB.unlink()
claim(DB, AGENT3)
goes("one where the store says Agent 3 and the list does not", rewritten(backup.create(str(out)), lambda _files, about: about[backup.MEMORY_KEY].update(owner=PERSONAL)))
goes("one where the list does not say", rewritten(backup.create(str(out)), lambda _files, about: about[backup.MEMORY_KEY].pop("owner")))
DB.unlink()
(rig / "notes" / "a.md").parent.mkdir(exist_ok=True)
(rig / "notes" / "a.md").write_text("a")
goes("one without a store, where something else is missing", rewritten(backup.create(str(out)), lambda files, _about: files.pop("data/notes/a.md")))
goes("or is not what the list says", rewritten(backup.create(str(out)), lambda files, _about: files.update({"data/notes/a.md": b"b"})))
goes("or is more than the list says", rewritten(backup.create(str(out)), lambda files, _about: files.update({"data/b": b"b"})))
goes("or that has no such list", rewritten(backup.create(str(out)), lambda _files, about: about.update(notes=[])))
whole = aged(backup.create(str(out)), 50)
check(backup.prune(str(out)) == ([], [], []) and whole.exists(), "one without a store, of which all is there, stays")
content = whole.read_bytes()
strange = {"cut off": content[:len(content) // 2], "not an archive": b"min egen fil", "empty": b""}
for what, bytes_ in {
    "cut off": strange["cut off"], "damaged in the middle": content[:100] + bytes(100) + content[200:],
    "damaged from the first byte": bytes(len(content)), "empty, as after a power cut": b"",
}.items():
    whole.write_bytes(content)
    noted(whole)
    hurt_where_it_lies(whole, bytes_)
    check(backup.prune(str(out)) == ([str(whole)], [], []), f"{what}: goes, if it is the file that was made here")
whole.write_bytes(content)
noted(whole)
whole.unlink()
for what, bytes_ in {"not an archive": strange["not an archive"], "empty": b"", "one that begins as ours did": strange["cut off"]}.items():
    (out / "ny").write_bytes(bytes_)
    (out / "ny").replace(whole)
    check(backup.prune(str(out)) == ([], [], [str(whole)]) and whole.read_bytes() == bytes_, f"{what}: another file that has got the name of one made here is let be")
backup._remember(str(out), gone=(whole.name,))
for what, bytes_ in strange.items():
    whole.write_bytes(bytes_)
    check(whole.name not in backup._made()[str(out)] and backup.prune(str(out)) == ([], [], [str(whole)]) and whole.read_bytes() == bytes_, f"{what}: a file that is only called so is let be")
for what, manifest in (("no", None), ("another program's", b'{"schema": "x/v1", "files": {}}'), ("a broken", b"{")):
    with tarfile.open(whole, "w:gz") as new:
        for name, bytes_ in (("ferie.jpg", b"x"), *([("manifest.json", manifest)] if manifest else [])):
            info = tarfile.TarInfo(name)
            info.size = len(bytes_)
            new.addfile(info, io.BytesIO(bytes_))
    check(backup.prune(str(out)) == ([], [], [str(whole)]) and whole.exists(), f"so is somebody's archive with {what} manifest")
for what, manifest in (("one like ours in schema 3", {"schema": 3, "created": "20260101-000000", "files": {}}), ("one like ours, with files we do not have", {"schema": 2, "created": "20260101-000000", "files": {"ferie": {"kind": "file"}}}), ("one like ours, made some other way", {"schema": 1, "created": "i går", "files": {}})):
    whole.write_bytes(Path(archive_of("theirs.tar.gz", {"ferie.jpg": b"x"}, {}, whole=manifest)).read_bytes())
    check(backup.prune(str(out)) == ([], [], [str(whole)]) and whole.exists(), f"and with {what}")
for what, manifest in (("no manifest", None), ("a manifest of its own", {"schema": 3, "made_by": "somebody", "files": {}})):
    theirs_too = archive_of("theirs.tar.gz", {STORE: good}, {}, whole=manifest)
    if manifest is None:
        with tarfile.open(theirs_too, "w:gz") as new:
            info = tarfile.TarInfo(STORE)
            info.size = len(good)
            new.addfile(info, io.BytesIO(good))
    whole.write_bytes(Path(theirs_too).read_bytes())
    check(backup.prune(str(out)) == ([], [], [str(whole)]) and whole.exists(), f"also with a real store of personal memory in it, and {what}")
own = backup.create(str(out))
Path(own).replace(whole)
content = whole.read_bytes()
noted(whole)
hurt_where_it_lies(whole, Path(theirs_too).read_bytes())
check(backup._which(os.stat(whole)) == backup._made()[str(out)][whole.name] and backup.prune(str(out)) == ([], [], [str(whole)]) and whole.exists(), "somebody's archive is let be also if it lies where ours did, as the same file on the disk")
hurt_where_it_lies(whole, gzip.compress(b"min egen tekst"))
check(backup.prune(str(out)) == ([], [], [str(whole)]), "and so is something else that is whole")
package = io.BytesIO()
with zipfile.ZipFile(package, "w") as new:
    new.writestr("ferie.jpg", b"x" * 100)
hurt_where_it_lies(whole, package.getvalue())
check(backup.prune(str(out)) == ([], [], [str(whole)]), "a whole ZIP archive too")
hurt_where_it_lies(whole, content[:len(content) // 2])
check(backup.prune(str(out)) == ([str(whole)], [], []), "but not our own, cut off")
if links:
    (out / "elsewhere.gz").write_bytes(Path(backup.create(str(out))).read_bytes())
    DB.write_bytes(good)
    theirs_too = backup.create(str(Path(base.name) / "linked-to"))
    DB.unlink()
    whole.symlink_to(theirs_too)
    check(backup.prune(str(out)) == ([], [], [str(whole)]) and whole.is_symlink(), "a link is no backup that was made here, whatever it leads to")
    whole.unlink()
    (out / "elsewhere.gz").unlink()

def lead(link, to):
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(to)], check=True, capture_output=True)
    else:
        link.symlink_to(to)


def unlead(link):
    link.rmdir() if os.name == "nt" else link.unlink()


def refused(archive, kind=ValueError, **how):
    try:
        backup.restore(archive, **how)
    except kind:
        return True
    return False


def everything():
    return {str(p): p.read_bytes() for p in Path(base.name).rglob("*") if p.is_file() and not (p.name.startswith("notes") and p.name.endswith(".tar.gz")) and not p.name.endswith(".lock")}


print("personal memory in another place in the backup")
(rig / "notes").mkdir(exist_ok=True)
for name, content, says in (
    ("gammel-hukommelse.db", good, True), ("uden-endelse", good, True), ("uden-maerke.db", good[:68] + bytes(4) + good[72:], True),
    ("beskadiget.db", good[:4096] + b"\xff" * 4096 + good[8192:], True), ("agent3.db", good[:68] + b"KAG1" + good[72:], False),
    ("signatur.db", b"\xee" * 16 + good[16:], True), ("foerste-side.db", bytes(68) + b"KPM1" + bytes(4096 - 72) + good[4096:], True), ("noter.md", b"tabellen hedder agent_memories, og KPM1 er maerket", False), ("tegn.md", b"x" * 68 + b"KPM1", False),
):
    (rig / "notes" / name).write_bytes(content)
    made = aged(backup.create(str(out)), 50)
    seen = backup.verify(str(made)), backup.holds_personal_memory(str(made)), backup.prune(str(out))
    check(seen[0]["ok"] and seen[1] is says and seen[2] == (([str(made)], [], []) if says else ([], [], [])), f"among the notes, {name}: {'goes' if says else 'stays'}", seen)
    made.unlink(missing_ok=True)
    check((rig / "notes" / name).read_bytes() == content and not [p for p in (rig / "notes").iterdir() if p.name.startswith(name + "-")], f"{name} is left as it was, with nothing beside it")
    (rig / "notes" / name).unlink()

(rig / "notes" / "kopi.db").write_bytes(good)
goes("a personal store among the notes counts in a backup in the old format too", rewritten(backup.create(str(out)), lambda _files, _about: None, schema=2))
(rig / "notes" / "kopi.db").unlink()


def in_the_log(path):
    """A real store of memories whose mark and memory are only in its log, since somebody is reading."""
    MemoryStore(str(path)).close()
    reader = sqlite3.connect(path, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM agent_memories").fetchone()
    claim(path, PERSONAL)
    mine = MemoryStore(str(path))
    remember("kun i loggen", mine)
    check(b"kun i loggen" not in path.read_bytes() and backup._memories(path.read_bytes()) != PERSONAL, "the memory and the mark are only in the log")
    return reader, mine


for path in (rig / "notes").iterdir():
    path.unlink()
blank = good[:68] + bytes(4) + good[72:4096]
check(backup._memories(b"\0" * 32 + blank + good[:4096]) == PERSONAL and backup._memories(b"\0" * 32 + blank.replace(b"agent_memories", b"noget_andet_her")) is None, "a log can hold the first page many times, and the mark only in the last")
live = rig / "notes" / "live.db"
os.environ["KALIV_AUDIT_DB"] = str(rig / "not-there.db")  # this process has the real one open, and Windows does not let it be replaced
reader, mine = in_the_log(live)
raw = aged(backup.create(str(out)), 51)
beside = {p.name: p.read_bytes() for p in (rig / "notes").iterdir() if not p.name.endswith("-shm")}
reader.close()
mine.close()
check({"live.db", "live.db-wal"} <= set(backup._read_manifest(str(raw))["files"]["notes"]["files"]), "a database among the notes is copied as the files it is, its log too")
for path in (rig / "notes").iterdir():
    path.unlink()
# As after a crash, or as somebody copied it: the log is there, and its index is not.
for name, content in beside.items():
    (rig / "notes" / name).write_bytes(content)
crashed = aged(backup.create(str(out)), 50)
check({p.name: p.read_bytes() for p in (rig / "notes").iterdir()} == beside, "a backup leaves the notes as they were, also a database whose log has no index", sorted(p.name for p in (rig / "notes").iterdir()))
for what, archive in (("in use", raw), ("after a crash", crashed)):
    for path in (rig / "notes").iterdir():
        path.unlink()
    said = io.StringIO()
    with redirect_stdout(said):
        code = backup.main(["restore", str(archive), "--force"])
    check(code == 0 and "forgotten since" in said.getvalue() and values(live) == ["kun i loggen"], f"{what}: the memory comes back, and it is said", (code, said.getvalue()))
    check(backup.holds_personal_memory(str(archive)) is True, f"{what}: and the backup counts as one with personal memory")
check(sorted(backup.prune(str(out))[0]) == sorted([str(raw), str(crashed)]), "both go after 30 days")


def no_notes():
    for path in (rig / "notes").iterdir():
        path.unlink()


for end, content in (("-wal", b"\x37\x7f\x06\x82" + b"\0" * 60), ("-wal", b"beskadiget log"), ("-journal", b"\0" * 40)):
    no_notes()
    MemoryStore(str(live)).close()  # nothing in the store itself; a log of it that says nothing of its own
    for path in (rig / "notes").glob("live.db-*"):
        path.unlink()
    Path(str(live) + end).write_bytes(content)
    goes(f"a {end} beside a store of memories counts, whatever can be read in it", backup.create(str(out)))
no_notes()



def later_page(path):
    """A log of a real store of memories with a page that says nothing of what it is: the first pages are in the
    store already, and what was written since is not."""
    MemoryStore(str(path)).close()
    claim(path, PERSONAL)
    mine = MemoryStore(str(path))
    remember("foerst", mine)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    remember("kun i en loes log", mine)
    log = Path(str(path) + "-wal").read_bytes()
    mine.close()
    return log


log = later_page(Path(base.name) / "elsewhere.db")
check(b"kun i en loes log" in log and not any(word in log for word in (b"SQLite format 3", b"KPM1", b"agent_memories")), "a log can hold a memory without a word of whose it is")
with closing(sqlite3.connect(Path(base.name) / "another.db")) as conn:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t(a)")
    conn.commit()
    another = {"another.db": None, "another.db-wal": Path(str(Path(base.name) / "another.db") + "-wal").read_bytes()}
another["another.db"] = (Path(base.name) / "another.db").read_bytes()
used_up = b"\0" * 28 + b"\x01" * 484 + good[4096:8192]
for what, files, says in (
    ("a log alone", {"loes.db-wal": log}, True), ("a log under another name", {"kopi.bin": log}, True),
    ("a journal alone", {"j.db-journal": b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" + b"\0" * 600}, True), ("a journal that is used up", {"j.db-journal": used_up}, True),
    ("a log beside a database whose beginning is damaged", {"d.db": b"\xee" * 100 + another["another.db"][100:], "d.db-wal": another["another.db-wal"]}, True),
    ("a log beside another program's database of the same name", {"loes.db": another["another.db"], "loes.db-wal": log}, True),
    ("a log beside its own database, of which only the first bytes are left", {"d.db": b"SQLite format 3\0" + b"\xee" * 8000, "d.db-wal": log}, True),
    ("a log in capitals", {"LOES.DB-WAL": log}, True), ("a journal that is used up, in capitals", {"J.DB-JOURNAL": used_up}, True), ("another program's database without a log", {"another.db": another["another.db"]}, False), ("texts that are called as logs", {"a-wal": b"min note", "b.db-journal": b"dagbog"}, False),
):
    for name, content in files.items():
        (rig / "notes" / name).write_bytes(content)
    made = aged(backup.create(str(out)), 50)
    no_notes()
    said = io.StringIO()
    with redirect_stdout(said):
        code = backup.main(["restore", str(made), "--force"])
    check(code == 0 and ("forgotten since" in said.getvalue()) is says, f"{what}: {'said' if says else 'not said'} when it is restored", (code, said.getvalue()))
    check(backup.holds_personal_memory(str(made)) is says and backup.prune(str(out))[0] == ([str(made)] if says else []), f"{what}: {'goes' if says else 'stays'}")
    made.unlink(missing_ok=True)
    no_notes()

for schema in (1, 2):
    (rig / "notes" / "loes.db-wal").write_bytes(log)
    goes(f"schema {schema}: a log among the notes counts in the old formats too", backdated(backup.create(str(out)), schema))
    no_notes()
    (rig / "notes" / "a-wal").write_bytes(b"min note")
    text_only = aged(backdated(backup.create(str(out)), schema), 50)
    check(backup.holds_personal_memory(str(text_only)) is False, f"schema {schema}: and a text does not")
    text_only.unlink()
    no_notes()
    # What is hurt in the archive can be what tells whose it is. The rest of it can still be read.
    (rig / "notes" / "loes.db-wal").write_bytes(log)
    old = backdated(backup.create(str(out)), schema)
    no_notes()
    hurt = rewritten(old, lambda files, _about: files.update({"data/notes/loes.db-wal": files["data/notes/loes.db-wal"][:-1] + bytes([files["data/notes/loes.db-wal"][-1] ^ 1])}), schema)
    check(backup.verify(str(hurt))["problems"] == ["hash mismatch: notes/loes.db-wal"], f"schema {schema}: the fixture is hurt in one place", backup.verify(str(hurt))["problems"])
    goes(f"schema {schema}: a log that does not fit the list", hurt)

mine_too = {"ordinary.db-wal": b"USER_NOTE 1", "ordinary.db-shm": b"USER_NOTE 2", "ordinary.db-journal": b"USER_NOTE 3"}
with closing(sqlite3.connect(rig / "notes" / "ordinary.db")) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.commit()
for name, content in mine_too.items():
    (rig / "notes" / name).write_bytes(content)
ordinary = backup.create(str(Path(base.name) / "ordinary"))
no_notes()
backup.restore(ordinary, force=True)
check({name: (rig / "notes" / name).read_bytes() for name in mine_too} == mine_too, "notes that are only called as logs are in the backup, and come back")
no_notes()

with closing(sqlite3.connect(rig / "notes" / "laast.db", isolation_level=None)) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.execute("BEGIN EXCLUSIVE")
    conn.execute("INSERT INTO t VALUES('ikke endnu')")
    began = time.monotonic()
    locked = backup.create(str(Path(base.name) / "locked"))
    check(time.monotonic() - began < 10 and "laast.db" in backup._read_manifest(locked)["files"]["notes"]["files"] and backup.verify(locked)["ok"], "a note that somebody has locked does not hold up the backup", time.monotonic() - began)
no_notes()
schedules = rig / "kaliv-schedules.db"
with closing(sqlite3.connect(schedules, isolation_level=None)) as conn, mock.patch.object(backup, "SNAPSHOT_SECONDS", 1.0):
    conn.execute("CREATE TABLE t(a)")
    conn.execute("BEGIN EXCLUSIVE")
    began, said, there = time.monotonic(), io.StringIO(), Path(base.name) / "never"
    with redirect_stderr(said):
        code = backup.main(["create", "--out", str(there)])
    check(code == 1 and time.monotonic() - began < 15 and "NOT MADE" in said.getvalue() and "locked by somebody" in said.getvalue() and list(there.iterdir()) == [], "one of Kaliv's own that stays locked ends the backup, in words", (time.monotonic() - began, said.getvalue()))
with closing(sqlite3.connect(schedules, isolation_level=None, check_same_thread=False)) as conn:
    conn.execute("BEGIN EXCLUSIVE")
    release = threading.Timer(0.7, lambda: conn.execute("ROLLBACK"))
    release.start()
    check(backup.verify(backup.create(str(there)))["ok"], "and one that is let go in time does not")
    release.join()
schedules.unlink()

with closing(sqlite3.connect(rig / "notes" / "b.db")) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.execute("INSERT INTO t VALUES('ny')")
    conn.commit()
new_b = backup.create(str(Path(base.name) / "b"))
for end in ("-wal", "-journal"):
    old_log = rig / "notes" / f"b.db{end}"
    old_log.write_bytes(b"en gammel log")
    before = (rig / "notes" / "b.db").read_bytes()
    try:
        backup.restore(new_b, force=True)
        why = ""
    except FileExistsError as error:
        why = str(error)
    check(old_log.name in why and old_log.read_bytes() == b"en gammel log" and (rig / "notes" / "b.db").read_bytes() == before, f"an old {end} beside a database among the notes is neither played into the new one nor deleted: it is said", why)
    old_log.unlink()
no_notes()


def two_versions(path, first, second):
    """A database, and the log that turns what it says into something else."""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t(a)")
        conn.execute("INSERT INTO t VALUES(?)", (first,))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        store = path.read_bytes()
        conn.execute("UPDATE t SET a=?", (second,))
        conn.commit()
        return store, Path(str(path) + "-wal").read_bytes()


def says_now(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT a FROM t").fetchall()


store, its_log = two_versions(Path(base.name) / "two.db", "der", "i loggen")
note = rig / "notes" / "to.db"
Path(str(note) + "-wal").write_bytes(its_log)
only_log = backup.create(str(Path(base.name) / "only-log"))
no_notes()
note.write_bytes(store)
before = everything()
check(refused(only_log, FileExistsError, force=True) and everything() == before and says_now(note) == [("der",)], "a log is not put beside a database that is there and not in the backup")
no_notes()
backup.restore(only_log, force=True)
check([p.name for p in (rig / "notes").iterdir()] == ["to.db-wal"], "where there is no such database it is a file like others")
no_notes()
note.write_bytes(b"\xee" * 16 + store[16:])
damaged_one = backup.create(str(Path(base.name) / "damaged-one"))
note.write_bytes(store)
Path(str(note) + "-wal").write_bytes(its_log)
before = everything()
check(refused(damaged_one, FileExistsError, force=True) and everything() == before, "nor is a damaged database put beside a log that could mend it into something else")
no_notes()
Path(str(note) + "-wal").write_bytes(b"en almindelig note")
backup.restore(damaged_one, force=True)
check(note.read_bytes()[:16] == b"\xee" * 16 and Path(str(note) + "-wal").read_bytes() == b"en almindelig note", "beside a text that is only called so it is put, and the text stays")
no_notes()

# A text in the backup, called as the log of a database that is there and has a real one, or none.
Path(str(note) + "-wal").write_bytes(b"en almindelig note")
text_log = backup.create(str(Path(base.name) / "text-log"))
no_notes()
for what, log_there in (("with what is only in its log", its_log), ("without a log", None)):
    no_notes()
    note.write_bytes(store)
    if log_there:
        Path(str(note) + "-wal").write_bytes(log_there)
    before = everything()
    check(refused(text_log, FileExistsError, force=True) and everything() == before, f"a text does not take the place of the log of a database that is there, {what}")
check(says_now(note) == [("der",)], "and that one says what it said")
no_notes()
note.write_bytes(store)
Path(str(note) + "-wal").write_bytes(its_log)
check(refused(text_log, FileExistsError, force=True) and says_now(note) == [("i loggen",)], "nothing that was committed is lost")
no_notes()
(rig / "notes" / "tekst-wal").write_bytes(b"en almindelig note")
texts = backup.create(str(Path(base.name) / "texts"))
(rig / "notes" / "tekst").write_bytes(b"findes, og er ikke i backuppen")
backup.restore(texts, force=True)
check((rig / "notes" / "tekst").read_bytes() == b"findes, og er ikke i backuppen", "a text that is called as the log of a text is a note like others")
no_notes()

# Names that are one where case does not count: on Windows SQLite finds the log.
for archived, there in (({"to.db-WAL": its_log}, {"to.db": store}), ({"TO.DB": store}, {"to.db-wal": its_log}), ({"To.db": store, "to.db-wal": its_log}, {"to.db": store}), ({"x-wal.db-wal": its_log}, {"X-WAL.DB": store}), ({"a-wal-wal": its_log}, {"a-wal": store})):
    for name, content in archived.items():
        (rig / "notes" / name).write_bytes(content)
    mixed_case = backup.create(str(Path(base.name) / "case"))
    no_notes()
    for name, content in there.items():
        (rig / "notes" / name).write_bytes(content)
    before = everything()
    if os.name == "nt" and len(archived) == 2:
        backup.restore(mixed_case, force=True)
        check(says_now(note) == [("i loggen",)], "where case does not count, a database in other letters is replaced with its log")
    else:
        check(refused(mixed_case, FileExistsError, force=True) and everything() == before, f"{sorted(archived)} is not put beside {sorted(there)}")
    no_notes()
for name, content in (("to.db", store), ("to.db-wal", its_log)):
    (rig / "notes" / name).write_bytes(content)
pair = backup.create(str(Path(base.name) / "pair"))
note.write_bytes(b"noget andet")
Path(str(note) + "-wal").write_bytes(b"\0 noget andet")
backup.restore(pair, force=True)
check(says_now(note) == [("i loggen",)], "a database and its log of the same backup are put over both that are there")
no_notes()

for end in ("-wal", "-journal"):
    note.write_bytes(store)
    (rig / "notes" / "anden.md").write_bytes(b"fra backup")
    two_notes = backup.create(str(Path(base.name) / "two-notes"))
    no_notes()
    (rig / "notes" / "anden.md").write_bytes(b"nu")
    in_its_place = Path(str(note) + end)
    in_its_place.mkdir()
    before = everything()
    check(refused(two_notes, FileExistsError, force=True) and everything() == before and in_its_place.is_dir() and not note.exists(), f"a folder where the {end[1:]} of a note would be is seen before anything is replaced")
    in_its_place.rmdir()
    no_notes()

# Two folders of the archive that are one here: the log of one database must not be played into another.
def of_two_folders(**files):
    shutil.rmtree(rig / "notes")
    (rig / "notes").mkdir()
    for name, content in files.items():
        place = rig / "notes" / name.replace("__", "/").replace("_wal", ".db-wal").replace("_db", ".db")
        place.parent.mkdir(exist_ok=True)
        place.write_bytes(content)
    made = backup.create(str(Path(base.name) / "two-folders"))
    shutil.rmtree(rig / "notes")
    (rig / "notes" / "a").mkdir(parents=True)
    return made


a_first, a_wal = two_versions(Path(base.name) / "to-a.db", "A", "A i loggen")
b_first, b_wal = two_versions(Path(base.name) / "to-b.db", "B", "B i loggen")
in_a, in_b = rig / "notes" / "a", rig / "notes" / "b"
torn = of_two_folders(a__to_db=a_first, b__to_wal=b_wal)
lead(in_b, in_a)
(in_a / "to.db").write_bytes(b_first)
before = everything()
check(refused(torn, force=True) and everything() == before, "a log of another folder is not put beside a database, though the two folders are one here")
(in_a / "to.db").unlink()
check(refused(torn, force=True) and not any(in_a.iterdir()), "nor when nothing is there yet")
unlead(in_b)
backup.restore(torn, force=True)
check(says_now(in_a / "to.db") == [("A",)] and (in_b / "to.db-wal").read_bytes() == b_wal, "two folders that are two get what is theirs")
both = of_two_folders(a__to_db=a_first, a__to_wal=a_wal, b__andet_db=b_first)
lead(in_b, in_a)
backup.restore(both, force=True)
check(says_now(in_a / "andet.db") == [("B",)] and says_now(in_a / "to.db") == [("A i loggen",)], "a database with its log and another one can come from two folders to one")
unlead(in_b)
shutil.rmtree(rig / "notes")
(rig / "notes").mkdir()

# In a backup the same letters belong together. What was one where it was made is given one name, so that it is one everywhere.
note.write_bytes(a_first)
(rig / "notes" / "TO.db-wal").write_bytes(a_wal)
named = sorted(backup._read_manifest(backup.create(str(Path(base.name) / "letters")))["files"]["notes"]["files"])
check(named == (["to.db", "to.db-wal"] if os.name == "nt" else ["TO.db-wal", "to.db"]), "a log in other letters gets its database's where they are one, and keeps its own where they are not", named)
no_notes()
note.write_bytes(a_first)
strangers = rewritten(backup.create(str(Path(base.name) / "strangers")), lambda files, about: (files.update({"data/notes/TO.db-wal": b_wal}), about["notes"]["files"].update({"TO.db-wal": backup._sha256_bytes(b_wal)})))
no_notes()
if os.name == "nt":
    check(refused(strangers, force=True) and not any((rig / "notes").iterdir()), "two that were not one where the backup was made are not made one here")
else:
    backup.restore(strangers, force=True)
    check(says_now(note) == [("A",)] and (rig / "notes" / "TO.db-wal").read_bytes() == b_wal, "two that are not one here either are put back as they were")
no_notes()

# The ending can be in other letters too, and the log can be empty. What it gets is the name SQLite looks for.
def insensitive(real):
    """Finds a file as Windows does. The folder still says what it is called."""
    def looks(path, *more):
        path = str(path)
        folder = os.path.dirname(path)
        if folder == str(rig / "notes"):
            path = next((os.path.join(folder, name) for name in os.listdir(folder) if name.casefold() == os.path.basename(path).casefold()), path)
        return real(path, *more)
    return looks


for its_name, end, content in (("to.db-WAL", "-wal", a_wal), ("TO.db-Wal", "-wal", a_wal), ("to.db-WAL", "-wal", b""), ("to.db-JOURNAL", "-journal", b"")):
    note.write_bytes(a_first)
    (rig / "notes" / its_name).write_bytes(content)
    as_there = mock.patch.multiple(os.path, lexists=insensitive(os.path.lexists), samefile=insensitive(os.path.samefile)) if os.name != "nt" else contextlib.nullcontext()
    with as_there:
        moved = backup.create(str(Path(base.name) / "endings"))
    named = sorted(backup._read_manifest(moved)["files"]["notes"]["files"])
    check(named == ["to.db", "to.db" + end], f"{its_name} with {len(content)} bytes is called as SQLite calls it, where they are one", named)
    shutil.rmtree(rig / "notes")
    (rig / "notes").mkdir()
    counts = os.name != "nt" or subprocess.run(["fsutil", "file", "setCaseSensitiveInfo", str(rig / "notes"), "enable"], capture_output=True).returncode == 0
    backup.restore(moved, force=True)
    check(says_now(note) == [("A i loggen" if content else "A",)], f"and what is in it is there after a move to a folder {'where case counts' if counts else 'like the first (WITHOUT case)'}")
    shutil.rmtree(rig / "notes")
    (rig / "notes").mkdir()
# A backup can be put back on the rig it is from, whatever its notes are called, also logs without a database.
def there(place):
    """What is in the notes, by names as the disk takes them."""
    return {str(path.relative_to(place)).casefold() if os.name == "nt" else str(path.relative_to(place)): path.read_bytes() for path in place.rglob("*") if path.is_file()}


with closing(sqlite3.connect(Path(base.name) / "to-c.db")) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.executemany("INSERT INTO t VALUES(?)", [("x" * 500,)] * 200)
    conn.commit()
    conn.execute("PRAGMA cache_size=1")
    conn.execute("UPDATE t SET a='y'")
    real_journal = (Path(base.name) / "to-c.db-journal").read_bytes()
    conn.rollback()
check(backup._is_log("x", real_journal), "the fixture is a real journal")
notes_are = rig / "notes"


def like_windows():
    """The names of the notes as Windows takes them. What is replaced is asked of the disk, and that is another test."""
    if os.name == "nt":
        return contextlib.nullcontext()
    return mock.patch.multiple(os.path, lexists=insensitive(os.path.lexists), samefile=insensitive(os.path.samefile), normcase=str.lower)


for journal in (b"", real_journal):
    for loose in ({"loose-WAL": a_wal, "loose-journal": journal}, {"Loose-wal": a_wal, "loose-JOURNAL": journal}, {"x": b"tekst", "x-WAL": a_wal, "X-Journal": journal}, {"x-WAL": a_first, "x-wal-wal": a_wal, "X-WAL-journal": journal}):
        for name, content in (loose | {"readme.txt": b"min"}).items():
            (notes_are / name).write_bytes(content)
        had_notes = there(notes_are)
        with like_windows():
            own = backup.create(str(Path(base.name) / "own"))
            if os.name == "nt":
                backup.restore(own, force=True)
        now = {name: there(notes_are).get(name) for name in had_notes}
        no_notes()
        with like_windows():
            backup.restore(own, force=True)
        check(now == had_notes and sorted(there(notes_are).values()) == sorted(had_notes.values()), f"{sorted(loose)} with a journal of {len(journal)} bytes go back where they are from, and to an empty rig", sorted(there(notes_are)))
        no_notes()

# The same for names nobody thought of: all that belong together get the same letters, and no two the same name.
chance = random.Random(11)
wrong = []
for _ in range(400 if os.name == "nt" else 4000):
    some = {}
    for _ in range(chance.randint(1, 6)):
        name = chance.choice("ab") + "".join(chance.choice(("-wal", "-journal")) for _ in range(chance.randint(0, 3)))
        some.setdefault(name, "".join(chance.choice((sign, sign.upper())) for sign in name))
    for name in some.values():
        (notes_are / name).write_bytes(a_wal)
    with like_windows():
        called = [os.path.basename(backup._as_its_database(str(notes_are / name))) for name in some.values()]
        if [name.casefold() for name in called] != [name.casefold() for name in some.values()] or backup._mixed([(f"data/notes/{name}", str(notes_are / name), True) for name in called]):
            wrong.append((sorted(some.values()), called))
    if os.name != "nt" and [str(notes_are / name) for name in some.values()] != [backup._as_its_database(str(notes_are / name)) for name in some.values()]:
        wrong.append(sorted(some.values()))
    no_notes()
check(not wrong, "so it is for names made by chance, and where case counts none is changed", wrong[:3])

apart = [("data/notes/to.db", str(note), True), ("data/notes/to.db-WAL", str(rig / "notes" / "to.db-WAL"), True)]
check(bool(backup._mixed(apart)) is (os.name == "nt"), "an ending in other letters, that was not one where it was made, is a stranger only where case does not count")
with mock.patch.object(os.path, "normcase", str.lower):
    check(backup._mixed(apart) == ["notes/to.db", "notes/to.db-WAL"], "and is named there")

# Two names are two notes, though they are one file on the disk.
if os.name != "nt":
    for how in (os.link, os.symlink):
        note.write_bytes(a_first)
        (rig / "notes" / "to.db-wal").write_bytes(a_wal)
        for other in ("TO.db-wal", "to.db-WAL"):
            how(rig / "notes" / "to.db-wal" if how is os.link else "to.db-wal", rig / "notes" / other)
        three = backup.create(str(Path(base.name) / "names"))
        named = sorted(backup._read_manifest(three)["files"]["notes"]["files"])
        check(named == ["TO.db-wal", "to.db", "to.db-WAL", "to.db-wal"] and backup.verify(three)["restorable"], f"names made with {how.__name__} are notes of their own", named)
        no_notes()
        backup.restore(three, force=True)
        check(says_now(note) == [("A i loggen",)] and (rig / "notes" / "TO.db-wal").read_bytes() == a_wal, "and all are put back")
        no_notes()
(rig / "notes" / "en.md").write_bytes(b"1")
(rig / "notes" / "to.md").write_bytes(b"2")
said = io.StringIO()
with mock.patch.object(backup, "_as_its_database", lambda _path: str(rig / "notes" / "en.md")), redirect_stderr(said):
    code = backup.main(["create", "--out", str(Path(base.name) / "same-name")])
check(code == 1 and "NOT MADE" in said.getvalue() and not [*(Path(base.name) / "same-name").glob("*.tar.gz")], "two notes with the same name in the backup end it before it is there", said.getvalue())
no_notes()

two_spellings = [("data/notes/to.db", str(note), True), ("data/notes/TO.db-wal", str(rig / "notes" / "TO.db-wal"), True)]
with mock.patch.object(os.path, "normcase", str.lower):
    check(backup._mixed(two_spellings) == ["notes/TO.db-wal", "notes/to.db"], "where case does not count they are named")
    check(backup._mixed([(name, there, False) for name, there, _ in two_spellings]) == [], "and texts are not databases")
no_notes()

# Case can count in one folder and not in the next, also on Windows. Here is what the two mean for the same names.
sensitive = os.name != "nt"
if os.name == "nt":
    shutil.rmtree(rig / "notes")
    (rig / "notes").mkdir()
    sensitive = subprocess.run(["fsutil", "file", "setCaseSensitiveInfo", str(rig / "notes"), "enable"], capture_output=True).returncode == 0
print(f"  ({'with' if sensitive else 'WITHOUT'} a folder where case counts)")
if sensitive:
    note.write_bytes(store)
    (rig / "notes" / "To.db-wal").write_bytes(b"en tekst")
    odd = backup.create(str(Path(base.name) / "odd"))
    no_notes()
    other = rig / "notes" / "To.db"
    other.write_bytes(store)
    Path(str(other) + "-wal").write_bytes(its_log)
    before = everything()
    check(refused(odd, (ValueError, FileExistsError), force=True) and everything() == before and says_now(other) == [("i loggen",)], "a database in other letters is not taken for the one in the backup, and keeps its log")
    no_notes()
if os.name == "nt":
    shutil.rmtree(rig / "notes")
    (rig / "notes").mkdir()
    import ctypes

    def short_name(path):
        room = ctypes.create_unicode_buffer(1024)
        return Path(room.value).name if ctypes.windll.kernel32.GetShortPathNameW(str(path), room, 1024) else ""

    long_name = rig / "notes" / "et meget langt navn.md"
    long_name.write_bytes(b"min")
    short = short_name(long_name)
    print(f"  ({'with' if '~' in short else 'WITHOUT'} short names)")
    if "~" in short:
        no_notes()
        (rig / "notes" / short).write_bytes(b"fra backup")
        by_short_name = backup.create(str(Path(base.name) / "short"))
        no_notes()
        long_name.write_bytes(b"min")
        check(short_name(long_name) == short and refused(by_short_name, FileExistsError, force=True) and long_name.read_bytes() == b"min", "a short name that is another file's is not taken for its own", short)
    no_notes()

print("what cannot be read, and what is not gone into")
(rig / "notes" / "synlig.md").write_text("synlig")
closed = rig / "notes" / "lukket"
closed.mkdir()
(closed / "skal-med.md").write_text("skal med")
real_scandir = os.scandir


def shut(path="."):
    if str(path) == str(closed):
        raise PermissionError(13, "Permission denied", str(path))
    return real_scandir(path)


def tries(what):
    said, there = io.StringIO(), Path(base.name) / "shut"
    shutil.rmtree(there, ignore_errors=True)
    with redirect_stderr(said), redirect_stdout(io.StringIO()):
        code = backup.main(["create", "--out", str(there)])
    check(code == 1 and "NOT MADE" in said.getvalue() and "lukket" in said.getvalue() and list(there.iterdir()) == [], what, (code, said.getvalue(), list(there.iterdir())))


with mock.patch.object(backup.os, "scandir", side_effect=shut):
    tries("a folder among the notes that cannot be read ends the backup, and says which")
if os.name != "nt" and os.geteuid() != 0:
    closed.chmod(0)
    tries("also when it is the system that says no")
    closed.chmod(0o700)
print(f"  ({'with' if os.name != 'nt' and os.geteuid() != 0 else 'WITHOUT'} a folder that is really closed)")
real_stat = os.stat


def out_of_reach(path, *a, **k):
    if str(path) == str(rig / "notes"):
        raise PermissionError(13, "Permission denied", str(path) + "/lukket")
    return real_stat(path, *a, **k)


with mock.patch.object(backup.os, "stat", side_effect=out_of_reach):
    tries("and so does the folder of notes itself: out of reach is not the same as not there")
shutil.rmtree(closed)
with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(rig / "notes" / "synlig.md")}):
    said = io.StringIO()
    with redirect_stderr(said), redirect_stdout(io.StringIO()):
        code = backup.main(["create", "--out", str(Path(base.name) / "a-file")])
    check(code == 1 and "NOT MADE" in said.getvalue() and "is a file" in said.getvalue(), "a folder of notes that is a file is not passed over", said.getvalue())
places = {"goes through a file": rig / "notes" / "synlig.md" / "under"}
if links:
    (rig / "til-ingenting").symlink_to(rig / "findes-ikke")
    places["is a link to nothing"] = rig / "til-ingenting"
    places["is under a link to nothing"] = rig / "til-ingenting" / "noter"
for what, place in places.items():
    with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(place)}):
        said = io.StringIO()
        with redirect_stderr(said), redirect_stdout(io.StringIO()):
            code = backup.main(["create", "--out", str(Path(base.name) / "no-folder")])
        check(code == 1 and "NOT MADE" in said.getvalue(), f"nor one that {what}", said.getvalue())
if os.name != "nt":
    # What `..` leads back from is for the disk to say, and a link can lead to a place under one that leads nowhere.
    (rig / "fysisk" / "under").mkdir(parents=True)
    (rig / "genvej").symlink_to(rig / "fysisk" / "under")
    (rig / "fremtid").symlink_to(rig / "findes-ikke")
    (rig / "kommer.db").symlink_to(rig / "fysisk" / "kommer.db")
    (rig / "forbi.db").symlink_to(rig / "til-ingenting" / "kommer.db")
    for setting, place, fine in (
        ("KALIV_TOOLS_DIR", f"{rig}/til-ingenting/../noter", False), ("KALIV_TOOLS_DIR", f"{rig}/genvej/../fremtid/noter", True),
        ("KALIV_AUDIT_DB", f"{rig}/kommer.db", True), ("KALIV_AUDIT_DB", f"{rig}/forbi.db", False),
    ):
        said = io.StringIO()
        with mock.patch.dict(os.environ, {setting: place}), redirect_stderr(said), redirect_stdout(io.StringIO()):
            code = backup.main(["create", "--out", str(Path(base.name) / "the-way")])
        check(("NOT MADE" not in said.getvalue()) if fine else (code == 1 and "is a link to nothing" in said.getvalue()), f"{setting} as {place.removeprefix(str(rig))} is {'fine' if fine else 'said'}", said.getvalue())
    for made in ("genvej", "fremtid", "kommer.db", "forbi.db"):
        (rig / made).unlink()
    shutil.rmtree(rig / "fysisk")
with mock.patch.dict(os.environ, {"KALIV_TOOLS_DIR": str(rig / "ikke" / "lavet" / "endnu")}):
    check(backup.verify(backup.create(str(Path(base.name) / "not-yet")))["ok"], "one that is not made yet is nothing to stop for")
far_notes = Path(base.name) / "far-notes"
far_notes.mkdir()
(far_notes / "langt-vaek.md").write_text("x")
lead(rig / "notes" / "genvej", far_notes)
said, heard = io.StringIO(), io.StringIO()
with redirect_stderr(heard), redirect_stdout(said):
    code = backup.main(["create", "--out", str(Path(base.name) / "led")])
[led] = (Path(base.name) / "led").glob("*.tar.gz")
check(code == 1 and "NOT IN THE BACKUP notes/genvej" in heard.getvalue() and "NOT everything" in said.getvalue(), "a folder that is a link is not gone into, and that is said, as an error", (code, said.getvalue(), heard.getvalue()))
check(backup.verify(str(led))["left_out"] == ["notes/genvej"] and backup.verify(str(led))["restorable"], "and it is written in the backup")
unlead(rig / "notes" / "genvej")
heard = io.StringIO()
with redirect_stderr(heard), redirect_stdout(io.StringIO()):
    code = backup.main(["restore", str(led), "--force"])
check(code == 0 and "NOT IN THE BACKUP notes/genvej" in heard.getvalue() and (far_notes / "langt-vaek.md").exists(), "and said again when it is restored")
no_notes()

print("what is only in a log")
[main_store] = [Path(item.path) for item in backup.items() if item.key == backup.MEMORY_KEY]
main_log, had = Path(str(main_store) + "-wal"), main_store.read_bytes() if main_store.exists() else None
main_store.unlink(missing_ok=True)
for what, content in (("missing", None), ("empty", b"")):
    if content is not None:
        main_store.write_bytes(content)
    main_log.write_bytes(log)
    said, heard = io.StringIO(), io.StringIO()
    there = Path(base.name) / f"log-only-{what}"
    with redirect_stdout(said), redirect_stderr(heard):
        code = backup.main(["create", "--out", str(there)])
    [half] = there.glob("*.tar.gz")
    seen = backup.verify(str(half))
    check(code == 1 and f"NOT IN THE BACKUP {backup.MEMORY_KEY}" in heard.getvalue() and "NOT everything" in said.getvalue() and seen["left_out"] == [backup.MEMORY_KEY] and seen["restorable"], f"with the database {what} and something in its log, the backup says that it is not in it", (code, said.getvalue(), heard.getvalue()))
    with redirect_stdout(io.StringIO()):
        backup.main(["create", "--out", str(Path(base.name) / f"log-only-{what}-2")])
    [half] = (Path(base.name) / f"log-only-{what}-2").glob("*.tar.gz")
    backup.restore(str(half), force=True)
    check(main_log.read_bytes() == log and main_store.exists() is (content is not None), "and a restore of it leaves the log where it is")
main_log.write_bytes(b"")
with redirect_stdout(io.StringIO()):
    check(backup.verify(backup.create(str(Path(base.name) / "empty-log")))["left_out"] == [], "an empty log is nothing")
main_log.unlink()
aside = Path(str(main_store) + "-wal.before-restore")
aside.write_bytes(b"flyttet")
said = io.StringIO()
with redirect_stderr(said):
    code = backup.main(["create", "--out", str(Path(base.name) / "of-two-times")])
check(code == 1 and "a restore was cut off" in said.getvalue(), "after a restore that was cut off no backup is made of what it left", said.getvalue())
aside.unlink()
main_store.unlink()
if had is not None:
    main_store.write_bytes(had)

# The same name can also be one of Kaliv's stores.
memories = rig / "notes" / "b.db-wal"
memories.write_bytes(good)
with mock.patch.dict(os.environ, {"KALIV_AGENT3_MEMORY_DB": str(memories)}):
    for how in ({"force": True}, {"force": True, "skip_damaged": True}):
        try:
            backup.restore(new_b, **how)
            refused_it = False
        except (FileExistsError, ValueError):
            refused_it = True
        check(refused_it and memories.read_bytes() == good, "a store that is called as a note's log is not deleted for it")
no_notes()
del os.environ["KALIV_AUDIT_DB"]
for path in (rig / "notes").iterdir():
    path.unlink()

DB.write_bytes(good)
ours = Path(backup.create(str(out)))
ours.replace(whole)
real_look = backup._may_hold


def and_then_another(file):
    answer = real_look(file)
    if file.name != str(whole):
        return answer
    check(answer is True, "it is ours when it is looked at")
    file.close()  # Windows does not let it be replaced while it is open
    (out / "ny").write_bytes(b"min egen")
    (out / "ny").replace(whole)
    return answer


with mock.patch.object(backup, "_may_hold", side_effect=and_then_another):
    seen = backup.prune(str(out))
check(seen == ([], [], []) and whole.read_bytes() == b"min egen", "one that gets the name after ours has been looked at is not deleted in its place", seen)
DB.unlink()
whole.unlink()
for schema in (1, 2, 3):
    whole_one = backup.create(str(out))
    whole.write_bytes(Path(whole_one if schema == 3 else backdated(whole_one, schema)).read_bytes())
    Path(whole_one).unlink()
    stays = backup.prune(str(out))
    for missing in (1, 8):
        whole.write_bytes(whole.read_bytes()[:-missing] if missing == 1 else whole.read_bytes()[:-7])
        with tarfile.open(whole) as tar:
            readable = "manifest.json" in tar.getnames()
        check(readable and backup.holds_personal_memory(str(whole)) is True and not backup.verify(str(whole))["ok"], f"schema {schema}: one that only lacks its last {missing} bytes is not whole, although every file can be read")
    check(stays == ([], [], []) and backup.prune(str(out)) == ([str(whole)], [], []), f"schema {schema}: the whole one stayed, and this goes")
whole.write_bytes(b"")
said = io.StringIO()
with redirect_stderr(said):
    code = backup.main(["prune", "--out", str(out)])
check(code == 0 and f"LET BE {whole}" in said.getvalue(), "and it is said", said.getvalue())
whole.unlink()
whole.mkdir()
check(backup.prune(str(out)) == ([], [], []) and whole.is_dir(), "a folder with such a name is no backup")
whole.rmdir()
DB.write_bytes(good)
copied = aged(backup.create(str(out)), 50)
backup._remember(str(out), gone=(copied.name,))
check(backup.prune(str(out)) == ([str(copied)], [], []), "one that can be read, and holds personal memory, goes also when it was copied here")
DB.write_bytes(good[:68] + bytes(4) + good[72:])
before_it = aged(backdated(backup.create(str(out)), 2), 50)
check(backup.prune(str(out)) == ([], [], []) and before_it.exists(), "one from before there was personal memory stays")
before_it.unlink()
DB.write_bytes(good)
away_now = aged(backup.create(str(out)), 50)
with mock.patch.object(backup.tarfile, "open", side_effect=PermissionError("in use")):
    gone, left, _ = backup.prune(str(out))
    check(gone == [] and str(away_now) in left and away_now.exists(), "one that is out of reach is said, and tried again, not guessed at")
away_now.unlink()
DB.write_bytes(b"")
check(backup.holds_personal_memory(backup.create(str(Path(base.name) / "empty"))) is False, "an empty file holds nothing")
DB.unlink()

for key in ("schedules.db", backup.MEMORY_KEY):
    [path] = [Path(item.path) for item in backup.items() if item.key == key]
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE t(a)")
        conn.commit()
    path.write_bytes(b"\0" * 16 + path.read_bytes()[16:])
    said, heard = io.StringIO(), io.StringIO()
    with redirect_stdout(said), redirect_stderr(heard):
        code = backup.main(["create", "--out", str(Path(base.name) / "signature")])
    check(code == 1 and f"DAMAGED {key}" in heard.getvalue() and "verified" not in said.getvalue(), f"a database that does not look like one is damaged, not another file ({key})", (code, said.getvalue()))
    path.unlink()

print("a folder that leads elsewhere, and one in use")
theirs = Path(base.name) / "theirs"
theirs.mkdir()
for name in (backup._WORK_MARK + ".writer.lock", backup.MEMORY_KEY, "archive.tar.gz"):
    (theirs / name).write_bytes(b"theirs")
os.utime(theirs, (time.time() - 2 * DAY,) * 2)


lead(out / ".kaliv-backup-leads", theirs)
check((out / ".kaliv-backup-leads" / "archive.tar.gz").exists() and backup.prune(str(out)) == ([], [], []) and len(list(theirs.iterdir())) == 3, "a folder that is a link or a junction is not emptied", list(theirs.iterdir()))
unlead(out / ".kaliv-backup-leads")
with mock.patch.object(backup.os, "lstat", return_value=mock.Mock(st_mode=0o040755, st_reparse_tag=0x9000001A)):
    check(not backup._leads_elsewhere("x"), "a folder in the cloud is no link")
SLOW = """
import os, sys, time
from app import backup
real = backup._create
def slow(out_dir, work):
    print(work, flush=True)
    print(os.getpid(), flush=True)
    sys.stdin.readline()
    return real(out_dir, work)
backup._create = slow
backup.create(sys.argv[1])
"""
slow = subprocess.Popen([sys.executable, "-c", SLOW, str(out)], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
working = Path(slow.stdout.readline().strip())
os.utime(working, (time.time() - 3 * DAY,) * 2)
check(backup.prune(str(out)) == ([], [], []) and working.is_dir(), "the folder of a backup that has been under way for days is let be")
known = set(out.glob("*.tar.gz"))
slow.communicate("go\n", timeout=60)
[finished] = set(out.glob("*.tar.gz")) - known
check(slow.returncode == 0 and backup.verify(str(finished))["ok"] and not working.exists(), "and it ends as it should")
finished.unlink()
killed = subprocess.Popen([sys.executable, "-c", SLOW, str(out)], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
working = Path(killed.stdout.readline().strip())
works = int(killed.stdout.readline())  # a venv on Windows starts the one that works as a child
os.utime(working, (time.time() - 3 * DAY,) * 2)
os.kill(works, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
killed.wait(30)
check(working.is_dir() and set(out.glob("*.tar.gz")) == known, "one that is killed leaves its folder, and makes no backup")
end = time.time() + 20
while working.exists() and time.time() < end:
    backup.prune(str(out))
    time.sleep(0.1)
check(not working.exists(), "and that goes")
killed.stdin.close()
killed.stdout.close()

print("two at a time")
folder = Path(base.name) / "together"
same = 1_700_000_000
SAME = "import sys, time; from app import backup; time.localtime = lambda *_: time.gmtime(%d); [backup.create(sys.argv[1] + '/' + str(i) if i else sys.argv[1]) for i in range(int(sys.argv[2]), int(sys.argv[2]) + 12, 1) for i in (0, i)]" % same
two = [subprocess.Popen([sys.executable, "-c", SAME, str(folder), str(first_one)], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")}, stderr=subprocess.PIPE, text=True) for first_one in (100, 200)]
said = [process.communicate(timeout=300)[1] for process in two]
made = [p for p in folder.iterdir() if p.is_file()]
check([p.returncode for p in two] == [0, 0] and len(made) == 24 and all(backup.verify(str(p))["ok"] for p in made), "two that make backups in the same second lose none", (len(made), said))
check({str(folder), *(str(folder / str(n)) for start in (100, 200) for n in range(start, start + 12))} <= set(backup.folders()), "nor a folder on the list", len(backup.folders()))
late = Path(base.name) / "late"
with backup._folders_held():
    waiting = subprocess.Popen([sys.executable, "-c", "import sys; from app import backup; backup._remember(sys.argv[1])", str(late)], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")})
    time.sleep(2)
    held = waiting.poll() is None and str(late) not in backup._made()
check(waiting.wait(30) == 0 and held and str(late) in backup.folders(), "one waits while another has the list", held)
check(all(backup._ARCHIVE.fullmatch(p.name) for p in made), "and all have a name that is known again")

print("what a restore does not do")


count = itertools.count()  # each has a file of its own: two can be in use at the same time


def notes(*names):
    digest = backup._sha256_bytes(b"ny")
    return archive_of(f"notes-{next(count)}.tar.gz", {f"data/notes/{n}": b"ny" for n in names}, {"notes": {"kind": "dir", "files": {n: digest for n in names}}})


before = everything()
escapes = ["../ud.txt", "a/../../ud.txt", "/ud.txt", str(Path(base.name) / "ud.txt"), "..", ".", "a//b", "a/./b"]
check([e for e in escapes if not refused(notes("fin.md", e), force=True)] == [] and everything() == before, "a name that leads out of the folder is refused, and nothing is written")
bad = [r"..\ud.txt", r"C:\ud.txt", "C:ud.txt", r"\\server\ud.txt", "a/fil:skjult", "a/.. /ud.txt", "a/x."]


def fits(name, windows):
    return bool(backup._parts(f"data/notes/{name}", windows=windows))


bad += ["NUL", "nul.txt", "con/x.md", "COM1.tar.gz", "Lpt9", "aux .md", "CONOUT$", "COM\u00b9", "a?.md", "a|b", 'a"b', "a<b", "a*", "a\tb"]
check([n for n in ("console.md", "com10", "nul-er-nul.md", "a.con", "æøå (2).md", ".skjult", "com") if not fits(n, True)] == [], "names that only look like them are let through")
check(all(fits(n, False) for n in ("NUL", "a?.md", "a|b")), "and here they are names like others")
check([n for n in bad if fits(n, True)] == [] and fits("a/b c.md", True) and fits(r"a\b:c.", False), "on Windows also with its own signs")
old_way = archive_of("notes.tar.gz", {"data/notes/../../ud.txt": b"ny"}, {"notes": {"kind": "dir", "files": {r"..\..\ud.txt": backup._sha256_bytes(b"ny")}}})
check(refused(old_way, force=True) and everything() == before, "nor by the old Windows names")
outside = Path(base.name) / "outside"
outside.mkdir()
(rig / "notes").mkdir(exist_ok=True)
lead(rig / "notes" / "vej", outside)
check(refused(notes("vej/ud.txt"), force=True) and refused(notes("vej/ny/ud.txt"), force=True) and list(outside.iterdir()) == [], "nor through a link that lies there")
unlead(rig / "notes" / "vej")
check(refused(archive_of("kind.tar.gz", {"data/audit.db/x": b"ny"}, {"audit.db": {"kind": "dir", "files": {"x": backup._sha256_bytes(b"ny")}}}), force=True), "nor as another kind of thing")
for what, archive in {
    "a name that leads out": notes("../ud.txt"),
    "a file that is also to be a folder": notes("a", "a/b"),
    "the same, the other way round": notes("a/b/c", "a/b"),
    "another kind of thing": archive_of("kind.tar.gz", {"data/audit.db/x": b"ny"}, {"audit.db": {"kind": "dir", "files": {"x": backup._sha256_bytes(b"ny")}}}),
}.items():
    seen = backup.verify(archive)
    check(seen["ok"] and seen["misplaced"] and not seen["restorable"], f"and verify says so of {what}", seen)
check(backup.verify(notes("a/b", "a/c", "ab", "a.b/c"))["restorable"], "but files side by side are as they should be")
with mock.patch.object(backup.os.path, "normcase", side_effect=str.lower):
    check(backup.verify(notes("A", "a/b"))["misplaced"], "also where case does not count")
with mock.patch.object(backup.os.path, "normcase", side_effect=ntpath.normcase):
    check(backup.verify(notes("a", "a/b"))["misplaced"] and not backup.verify(notes("a/b", "a/c"))["misplaced"], "and where the slashes are turned")
    seen = backup.verify(notes("A.md", "a.md"))
    check(seen["misplaced"] and refused(notes("A.md", "a.md"), force=True), "two notes that are one where case does not count are refused", seen)
DIGEST = backup._sha256_bytes(b"ny")
whole_list = {"notes": {"kind": "dir", "files": {"n.md": DIGEST}}}


def with_members(*members):
    path = Path(base.name) / "members.tar.gz"
    with tarfile.open(path, "w:gz") as new:
        for name, bytes_ in (*members, ("manifest.json", json.dumps({"schema": 3, "made_by": backup._MADE_BY, "created": "20260101-000000", "files": whole_list}).encode())):
            info = tarfile.TarInfo(name)
            if bytes_ is None:
                info.type, info.linkname = tarfile.SYMTYPE, "data/notes/n.md"
                new.addfile(info)
                continue
            info.size = len(bytes_)
            new.addfile(info, io.BytesIO(bytes_))
    return str(path)


NOTE = ("data/notes/n.md", b"ny")
for what, archive in {
    "the same name twice, with other content first": with_members(("data/notes/n.md", b"en anden"), NOTE),
}.items():
    seen = backup.verify(archive)
    check(not seen["ok"] and not seen["restorable"] and refused(archive, force=True), f"an archive with {what} is not whole", seen)
for what, members in {"a file that is not on the list": (NOTE, ("data/notes/ekstra.md", b"x")), "something beside": (NOTE, ("readme.txt", b"x")), "a link that is not on it": (NOTE, ("data/notes/link.md", None)), "two manifests": (("manifest.json", b"{}"), NOTE)}.items():
    archive = with_members(*members)
    seen = backup.verify(archive)
    check(not seen["ok"] and refused(archive, force=True), f"nor one with {what}", seen)
strange_key = archive_of("strange.tar.gz", {"data/unknown.db": b""}, {"unknown.db": {"kind": "file", "sha256": backup._sha256_bytes(b"")}})
seen = backup.verify(strange_key)
check(seen["misplaced"] and not seen["restorable"] and refused(strange_key), "something we have no place for is said, and not passed over", seen)
with mock.patch.object(backup, "_parts", return_value=[]), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
    (rig / "notes" / "n.md").write_bytes(b"ny")
    code = backup.main(["create", "--out", str(Path(base.name) / "misplaced")])
    (rig / "notes" / "n.md").unlink()
check(code == 1 and "NOT VERIFIED" in said.getvalue(), "a backup that could not be put back is not called verified", said.getvalue())
for left_out in (7, "notes/x", [7], {"a": 1}, None, ["../ud"], [""], ["notes/"], ["notes/../ud"], ["ukendt.db"], ["data.json"], ["notes"]):
    wrong = archive_of("wrong.tar.gz", {"data/notes/n.md": b"ny"}, {}, whole={"schema": 3, "made_by": backup._MADE_BY, "created": "20260101-000000", "files": whole_list, "left_out": left_out})
    (rig / "notes" / "n.md").write_bytes(b"gammel")
    said = io.StringIO()
    with redirect_stderr(said), redirect_stdout(io.StringIO()):
        codes = [backup.main(["verify", wrong]), backup.main(["restore", wrong, "--force"])]
    check(codes == [1, 1] and "left out" in said.getvalue() and (rig / "notes" / "n.md").read_bytes() == b"gammel", f"left_out as {left_out!r} is refused by both, before anything is replaced", (codes, said.getvalue()))
    (rig / "notes" / "n.md").unlink()
for what, manifest in (("no files", {"schema": 3}), ("an item without a kind", {"schema": 3, "files": {"audit.db": {}}}), ("no list", [])):
    formed = archive_of("formed.tar.gz", {}, {}, whole=manifest or [1])
    said = io.StringIO()
    with redirect_stderr(said), redirect_stdout(io.StringIO()):
        codes = [backup.main([word, formed]) for word in ("verify", "restore")]
    check(codes == [1, 1], f"a manifest with {what} is said to be wrong, by both", said.getvalue())
if os.name != "nt":
    (outside / "min.md").write_text("min")
    (rig / "notes" / "n.md").symlink_to(outside / "min.md")
    backup.restore(notes("n.md"), force=True)
    check((outside / "min.md").read_text() == "min" and not (rig / "notes" / "n.md").is_symlink() and (rig / "notes" / "n.md").read_bytes() == b"ny", "a note that is a link is replaced itself, and what it led to is not touched")
    (rig / "notes" / "n.md").unlink()
    (outside / "min.md").unlink()
    (rig / "notes" / "rigtig").mkdir()
    (rig / "notes" / "vej").symlink_to(rig / "notes" / "rigtig")
    backup.restore(notes("vej/n.md"), force=True)
    check((rig / "notes" / "rigtig" / "n.md").read_bytes() == b"ny" and (rig / "notes" / "vej").is_symlink(), "a folder that is a link within the notes is followed")
    check(refused(notes("vej/n.md", "rigtig/n.md"), force=True), "and two notes that become one by it are refused")
    (rig / "notes" / "vej").unlink()
    shutil.rmtree(rig / "notes" / "rigtig")

plans = rig / "kaliv-agent3-plans.db"
with closing(sqlite3.connect(plans)) as conn:
    conn.execute("CREATE TABLE t(a)")
    conn.execute("INSERT INTO t VALUES('fra backup')")
    conn.commit()
(Path(base.name) / "good.db").write_bytes(plans.read_bytes())
one = archive_of("one.tar.gz", {"data/agent3-plans.db": plans.read_bytes()}, {"agent3-plans.db": {"kind": "file", "sha256": backup._sha256_file(str(plans))}})
plans.unlink()
for beside in ("-wal", "-shm", "-journal"):
    log = Path(str(plans) + beside)
    log.write_bytes(b"alt hvad der er tilbage")
    check(refused(one, FileExistsError) and log.read_bytes() == b"alt hvad der er tilbage" and not plans.exists(), f"a {beside} without its database is something that is there")
    log.unlink()
plans.write_bytes(b"gammel")
log = Path(str(plans) + "-wal")
log.write_bytes(b"gammel log")


def as_it_was():
    return plans.read_bytes() == b"gammel" and log.read_bytes() == b"gammel log" and not [p for p in rig.iterdir() if p.name.startswith(".kaliv-restore-") or p.name.endswith(".before-restore")]


def as_it_was_but_for_new():
    return plans.read_bytes() == b"gammel" and log.read_bytes() == b"gammel log"


with mock.patch.object(backup.os, "fsync", side_effect=OSError("disk full")):
    check(refused(one, OSError, force=True) and as_it_was(), "with --force, nothing is touched before all of the new is on the disk")
real = os.replace


def not_in_place(source, target):
    if source != target and str(target) == os.path.realpath(plans):  # on Windows the short name of a folder is written out
        raise PermissionError("in use")
    return real(source, target)


with mock.patch.object(backup.os, "replace", side_effect=not_in_place):
    check(refused(one, PermissionError, force=True) and as_it_was(), "and a database that cannot be replaced keeps its log")
backup.restore(one, force=True)
with closing(sqlite3.connect(plans)) as conn:
    check(conn.execute("SELECT a FROM t").fetchall() == [("fra backup",)] and not [p for p in rig.iterdir() if p.name.startswith(plans.name + "-")], "and then it is replaced, log and all")
plans.write_bytes(b"gammel")
torn = bytearray(sqlite_bytes := (Path(base.name) / "good.db").read_bytes())
torn[:16] = b"\0" * 16
(rig / "notes").rmdir() if (rig / "notes").is_dir() and not any((rig / "notes").iterdir()) else None
for what, about in (("is said to be damaged", {"damaged": "x"}), ("is damaged, and nobody has said it", {})):
    content = sqlite_bytes if about else bytes(torn)
    hurt = archive_of("hurt.tar.gz", {"data/agent3-plans.db": content, "data/notes/n.md": b"ny"}, {
        "agent3-plans.db": {"kind": "file", "sha256": backup._sha256_bytes(content), **about}, "notes": {"kind": "dir", "files": {"n.md": backup._sha256_bytes(b"ny")}}})
    check(refused(hurt, force=True) and plans.read_bytes() == b"gammel" and not (rig / "notes" / "n.md").exists(), f"a database that {what} is not put in the place of another")
    if about:
        with redirect_stdout(io.StringIO()):
            code = backup.main(["verify", hurt])
        check(code == 1 and backup.verify(hurt)["ok"], "and verify says that it cannot be restored, although the archive is whole")
    said, heard = io.StringIO(), io.StringIO()
    with redirect_stdout(said), redirect_stderr(heard):
        backup.main(["restore", hurt, "--force", "--skip-damaged"])
    check("NOT RESTORED agent3-plans.db" in heard.getvalue() and plans.read_bytes() == b"gammel" and (rig / "notes" / "n.md").read_bytes() == b"ny" and not list(rig.glob(".kaliv-restore-*")), "asked to leave it out, it restores the rest", heard.getvalue())
    (rig / "notes" / "n.md").unlink()

print("what is left out does not stand in the way")
hurt = archive_of("hurt.tar.gz", {"data/agent3-plans.db": bytes(torn), "data/notes/n.md": b"ny"}, {
    "agent3-plans.db": {"kind": "file", "sha256": backup._sha256_bytes(bytes(torn))}, "notes": {"kind": "dir", "files": {"n.md": backup._sha256_bytes(b"ny")}}})
shutil.rmtree(rig / "notes")
beside_it = {Path(str(plans) + end): b"fra foer" for end in ("", "-wal", "-wal.before-restore")}
for path, content in beside_it.items():
    path.write_bytes(content)
check(refused(hurt) and not (rig / "notes").exists(), "it is refused without a word about leaving out")
backup.restore(hurt, skip_damaged=True)
check((rig / "notes" / "n.md").read_bytes() == b"ny" and all(path.read_bytes() == content for path, content in beside_it.items()), "without --force, and with what a cut-off restore left of it, which stays")
for path in beside_it:
    path.unlink()
shutil.rmtree(rig / "notes")
(rig / "notes" / "tom").mkdir(parents=True)
backup.restore(notes("n.md"))
check((rig / "notes" / "n.md").read_bytes() == b"ny", "an empty folder is nothing that is there")
(rig / "notes" / "n.md").unlink()

print("old databases that nobody has said are damaged")
for schema in (1, 2, 3):
    about = {"agent3-plans.db": {"kind": "file", "sha256": backup._sha256_bytes(bytes(torn))}}
    old = archive_of("old.tar.gz", {"data/agent3-plans.db": bytes(torn)}, {}, whole={"schema": schema, "created": "20260101-000000", "files": about})
    with redirect_stdout(io.StringIO()):
        code = backup.main(["verify", old])
    seen = backup.verify(old)
    check(code == 1 and seen["ok"] and not seen["restorable"] and seen["damaged"] == ["agent3-plans.db"], f"schema {schema}: verify says what a restore would", seen)

print("other names for the same file")
far = Path(base.name) / "far"
far.mkdir()
plans.write_bytes(b"gammel")
os.link(plans, far / "hard.db")
check(refused(one, FileExistsError, force=True) and plans.read_bytes() == b"gammel", "a hard link is refused, also with --force")
(far / "hard.db").unlink()
plans.unlink()
try:
    plans.symlink_to(far / "real.db")
    links = True
except OSError:
    links = False  # Windows, without the right to make them
print(f"  ({'with' if links else 'WITHOUT'} symbolic links)")
if links:
    backup.restore(one)
    check(plans.is_symlink() and backup._sha256_file(str(far / "real.db")) == backup._sha256_file(str(Path(base.name) / "good.db")), "a link leads to where the file is put, also when nothing is there")
    (far / "real.db-wal").write_bytes(b"gammel log")
    check(refused(one, FileExistsError), "and what is there is seen there")
    backup.restore(one, force=True)
    check(plans.is_symlink() and not (far / "real.db-wal").exists(), "and replaced there")
    plans.unlink()
    (far / "real.db").unlink()
    [memories] = [Path(item.path) for item in backup.items() if item.key == backup.MEMORY_KEY]
    put_aside = memories.read_bytes() if memories.exists() else None
    memories.unlink(missing_ok=True)
    claim(far / "memory.db", PERSONAL)
    mine = archive_of("mine.tar.gz", {STORE: (far / "memory.db").read_bytes()}, {backup.MEMORY_KEY: {"kind": "file", "sha256": backup._sha256_file(str(far / "memory.db"))}})
    memories.symlink_to(far / "memory.db")
    from app.memory.one_writer import StoreInUse, hold as take  # noqa: E402

    seen = []
    real_put = backup._put

    def looks(new, dest, **how):
        real_put(new, dest, **how)
        try:
            take(Path(os.path.realpath(memories)), wait=0).close()
            seen.append("free")
        except (StoreInUse, PermissionError):
            seen.append("held")

    with mock.patch.object(backup, "_put", side_effect=looks):
        backup.restore(mine, force=True)
    check(seen == ["held"] and memories.is_symlink(), "a worker that starts after the file is replaced meets the same lock", seen)
    memories.unlink()
    if put_aside is not None:
        memories.write_bytes(put_aside)
plans.write_bytes(b"gammel")

print("a note where something of Kaliv's is")
MINE = {"MEMORY": "KALIV_AGENT3_MEMORY_DB", "OTHER": "KALIV_AGENT3_PLAN_DB"}
from app.memory.one_writer import StoreInUse as InUse, hold as grab  # noqa: E402

shutil.rmtree(rig / "notes", ignore_errors=True)
(rig / "notes").mkdir()
(far / "actual.db").write_bytes(good)
with_store = lambda name: archive_of("over.tar.gz", {STORE: good, f"data/notes/{name}": b"ny"}, {backup.MEMORY_KEY: {"kind": "file", "sha256": backup._sha256_bytes(good)}, "notes": {"kind": "dir", "files": {name: DIGEST}}})  # noqa: E731
only_note = lambda name: notes(name)  # noqa: E731
places = {"its lock": ("m.db", "m.db.writer.lock"), "its log": ("m.db", "m.db-wal"), "the file itself": ("m.db", "m.db"), "what a restore moves aside": ("m.db", "m.db-wal.before-restore")}
for what, (store_name, note) in places.items():
    with mock.patch.dict(os.environ, {"KALIV_AGENT3_MEMORY_DB": str(rig / "notes" / store_name)}):
        for archive in (with_store(note), only_note(note)):
            check(refused(archive, force=True) and not (rig / "notes" / note).exists() or note.endswith(".lock") and refused(archive, force=True) and (rig / "notes" / note).read_bytes() != b"ny", f"a note is not put where {what} is, with the store in the archive or not")
with mock.patch.dict(os.environ, {"MODELRIG_DATA": str(rig / "notes" / "d.json")}):
    check(refused(only_note("d.json.lock"), force=True), "nor where the backend's lock is")
with mock.patch.dict(os.environ, {"KALIV_DATA_DIR": str(rig / "notes")}):
    check(all(refused(only_note(name), force=True) for name in ("kaliv-backup-folders.json", "kaliv-backup.writer.lock", "kaliv-audit.db")), "nor where our own list and lock are, nor another store")
if links:
    (rig / "notes" / "m.db").symlink_to(far / "actual.db")
    (rig / "notes" / "one.db").symlink_to("m.db")
    (far / "in").symlink_to(rig / "notes" / "sub")
    (rig / "notes" / "sub").mkdir()
    (rig / "notes" / "to-far").symlink_to(rig / "notes" / "sub")
    (rig / "notes" / "back.db").symlink_to("to-far/../m.db")
    ways = [("the link that the store is set to", "notes/m.db", "m.db"), ("the second link on the way", "notes/one.db", "m.db"), ("a linked folder on the way", "notes/to-far/x.db", "to-far")]
    if os.name != "nt":  # Windows takes .. out of the name before it looks, so there it is no way
        ways += [("a linked folder that is gone back from", "notes/to-far/../m.db", "to-far"), ("one that a link goes back from", "notes/back.db", "to-far")]
    for what, store, note in ways:
        with mock.patch.dict(os.environ, {"KALIV_AGENT3_MEMORY_DB": str(rig / store)}):
            for archive in (with_store(note), only_note(note)):
                was = os.readlink(rig / "notes" / note)
                check(refused(archive, (ValueError, OSError), force=True) and os.readlink(rig / "notes" / note) == was and (far / "actual.db").read_bytes() == good, f"a note does not take the place of {what}")
    with mock.patch.dict(os.environ, {"KALIV_AGENT3_MEMORY_DB": str(rig / "notes" / "m.db")}):
        held = []
        real_put = backup._put
        ASK = "import sys; from pathlib import Path; from app.memory.one_writer import hold; hold(Path(sys.argv[1]).resolve(), wait=0)"

        def asks(*a, **k):
            real_put(*a, **k)
            held.append(subprocess.run([sys.executable, "-c", ASK, os.environ["KALIV_AGENT3_MEMORY_DB"]], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")}, capture_output=True, text=True).stderr)

        with mock.patch.object(backup, "_put", side_effect=asks):
            backup.restore(with_store("fri.md"), force=True)
        check(len(held) == 2 and all("StoreInUse" in one for one in held) and values(rig / "notes" / "m.db") == ["husk mig"], "after each file another process still does not get the store, and the path leads to what was put back", held)
shutil.rmtree(rig / "notes")

print("a file that is in use")
in_use = archive_of("in_use.tar.gz", {"data/agent3-plans.db": sqlite_bytes, "data/schedules.db": sqlite_bytes}, {key: {"kind": "file", "sha256": backup._sha256_bytes(sqlite_bytes)} for key in ("agent3-plans.db", "schedules.db")})
schedules = rig / "kaliv-schedules.db"
for path in (plans, schedules):
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS gammel(a)")
        conn.commit()
before = plans.read_bytes(), schedules.read_bytes()


def in_windows(source, target):
    if Path(target) == Path(os.path.realpath(schedules)):
        raise PermissionError("in use")
    return real(source, target)


with closing(sqlite3.connect(schedules)) as conn:
    conn.execute("SELECT count(*) FROM gammel").fetchone()
    with mock.patch.object(backup.os, "replace", side_effect=os.replace if os.name == "nt" else in_windows):
        check(refused(in_use, PermissionError, force=True), "a restore is refused when one of the files is in use")
check((plans.read_bytes(), schedules.read_bytes()) == before and not list(rig.glob(".kaliv-restore-*")), "and has not replaced those that were not")
# Only the log of the second one, by somebody who reads it.
schedules_log = Path(str(schedules) + "-wal")
schedules_log.write_bytes(b"en log")


def in_windows_too(source, target):
    if Path(source) == Path(os.path.realpath(schedules_log)):
        raise PermissionError("in use")
    return real(source, target)


with open(schedules_log, "rb"), mock.patch.object(backup.os, "replace", side_effect=os.replace if os.name == "nt" else in_windows_too):
    check(refused(in_use, PermissionError, force=True), "also when it is only the log of one of them")
check((plans.read_bytes(), schedules.read_bytes()) == before and schedules_log.read_bytes() == b"en log" and not list(rig.glob("*.before-restore")), "and nothing has been moved or replaced")
schedules_log.unlink()
for end in ("-wal", "-shm", "-journal"):
    in_its_place = Path(str(schedules) + end)
    in_its_place.mkdir()
    (in_its_place / "min.txt").write_text("min")
    check(refused(in_use, IsADirectoryError, force=True) and (plans.read_bytes(), schedules.read_bytes()) == before and (in_its_place / "min.txt").read_text() == "min" and not list(rig.glob("*.before-restore")), f"a folder called {end[1:]} beside a database is seen before anything is replaced")
    shutil.rmtree(in_its_place)
schedules.unlink()
plans.write_bytes(b"gammel")

print("a lock that is a link")
(rig / "notes").mkdir(exist_ok=True)
(rig / "notes" / "n.md").write_bytes(b"gammel")
locks = {"the memories'": Path(str(DB) + ".writer.lock"), "the backend's": Path(os.environ["MODELRIG_DATA"] + ".lock"), "that of backups": rig / "kaliv-backup.writer.lock"}
for what, lock in locks.items() if links else ():
    lock.unlink(missing_ok=True)
    lock.symlink_to(rig / "notes" / "n.md")
    check(refused(with_store("n.md"), (OSError, InUse), force=True) and (rig / "notes" / "n.md").read_bytes() == b"gammel", f"a restore is refused when {what} lock is a link")
    lock.unlink()
if links:
    lock = locks["the memories'"]
    lock.symlink_to(rig / "notes" / "n.md")
    os.environ[write_mount.MEMORY4_WRITE_FLAG] = "1"
    try:
        write_mount.mount_memory4_write(FastAPI(), extract_candidates=lambda turn: ())
        began = True
    except OSError as error:
        began = "is a link" not in str(error)
    os.environ[write_mount.MEMORY4_WRITE_FLAG] = "0"
    check(not began, "and a worker does not begin to write with one")
    if os.name != "nt":
        with mock.patch("app.memory.one_writer.leads_elsewhere", return_value=False):
            try:
                grab(DB, wait=0).close()
                check(False, "nor if it becomes one after it was looked at")
            except OSError:
                check(True, "nor if it becomes one after it was looked at")
    lock.unlink()
backup.restore(with_store("n.md"), force=True)
check((rig / "notes" / "n.md").read_bytes() == b"ny", "with files of their own it goes as it should")
shutil.rmtree(rig / "notes")

print("what is said about memories that are back")
personal_one = archive_of("personal.tar.gz", {STORE: good, "data/notes/n.md": b"ny"}, {backup.MEMORY_KEY: {"kind": "file", "sha256": backup._sha256_bytes(good)}, "notes": {"kind": "dir", "files": {"n.md": DIGEST}}})
real_check = backup._check
for what in ("another gets its name", "its name is gone"):
    moving = Path(base.name) / "moving.tar.gz"
    moving.write_bytes(Path(personal_one).read_bytes())

    def moves(file, **more):
        seen = real_check(file, **more)
        try:
            moving.unlink()
            if what.startswith("another"):
                moving.write_bytes(Path(notes("n.md")).read_bytes())
        except PermissionError:
            pass  # Windows does not let go of a name that is in use
        return seen

    said = io.StringIO()
    with mock.patch.object(backup, "_check", side_effect=moves), redirect_stdout(said):
        code = backup.main(["restore", str(moving), "--force"])
    check(code == 0 and "forgotten since" in said.getvalue() and values() == ["husk mig"], f"it is said from what was put back, also if {what} meanwhile", (code, said.getvalue()))
torn_store = b"\0" * 16 + good[16:]
for what, archive, says in (
    ("without memories", notes("n.md"), False),
    ("where the store is left out", archive_of("left_out.tar.gz", {STORE: torn_store, "data/notes/n.md": b"ny"}, {backup.MEMORY_KEY: {"kind": "file", "sha256": backup._sha256_bytes(torn_store)}, "notes": {"kind": "dir", "files": {"n.md": DIGEST}}}), False),
    ("with a store among the notes", archive_of("among.tar.gz", {"data/notes/g.db": good}, {"notes": {"kind": "dir", "files": {"g.db": backup._sha256_bytes(good)}}}), True),
):
    said = io.StringIO()
    with redirect_stdout(said), redirect_stderr(io.StringIO()):
        code = backup.main(["restore", archive, "--force", "--skip-damaged"])
    check(code == 0 and ("forgotten since" in said.getvalue()) is says, f"and one {what}: {'said' if says else 'not said'}", (code, said.getvalue()))
nameless = io.BytesIO(Path(personal_one).read_bytes())
done = backup._restore(nameless, {item.key: backup._by_its_one_name(item) for item in backup.items()}, True, False)
check(done["memories"] and len(done["restored"]) == 2, "all of it comes from the archive that is open: one that has no name can be restored")
DB.unlink()
shutil.rmtree(rig / "notes")
(rig / "notes").mkdir()

print("two that are set to the same file, and an archive that changes")
both = archive_of("both.tar.gz", {"data/agent3-plans.db": sqlite_bytes, "data/schedules.db": sqlite_bytes, "data/notes/n.md": b"ny"}, {
    **{key: {"kind": "file", "sha256": backup._sha256_bytes(sqlite_bytes)} for key in ("agent3-plans.db", "schedules.db")}, "notes": {"kind": "dir", "files": {"n.md": backup._sha256_bytes(b"ny")}}})
settings_of = {"by the same name": str(plans), "as the other's log": str(plans) + "-wal"}
if links:
    (far / "other.db").symlink_to(plans)
    settings_of["through a link"] = str(far / "other.db")
if os.name == "nt":
    settings_of["in other letters"] = str(plans).upper()
for what, path in settings_of.items():
    with mock.patch.dict(os.environ, {"KALIV_SCHEDULES_DB": path}):
        check(refused(both, force=True) and plans.read_bytes() == b"gammel", f"two databases on one file, {what}, are refused")
with mock.patch.dict(os.environ, {"KALIV_AGENT3_PLAN_DB": str(rig / "notes" / "n.md")}):
    check(refused(both, force=True) and not (rig / "notes" / "n.md").exists(), "and a database that is set to one of the notes")
half_bad = archive_of("half_bad.tar.gz", {"data/agent3-plans.db": bytes(torn), "data/schedules.db": sqlite_bytes}, {
    "agent3-plans.db": {"kind": "file", "sha256": backup._sha256_bytes(bytes(torn))}, "schedules.db": {"kind": "file", "sha256": backup._sha256_bytes(sqlite_bytes)}})
with mock.patch.dict(os.environ, {"KALIV_SCHEDULES_DB": str(plans)}):
    check(refused(half_bad, force=True, skip_damaged=True) and plans.read_bytes() == b"gammel", "also when one of them is left out: it is to stay as it is")

bad_one = Path(archive_of("bad_one.tar.gz", {"data/agent3-plans.db": bytes(torn)}, {"agent3-plans.db": {"kind": "file", "sha256": backup._sha256_bytes(bytes(torn))}})).read_bytes()
real_check = backup._check
for how in ("another gets its name", "it is written over where it lies"):
    changing = Path(base.name) / "changing.tar.gz"
    changing.write_bytes(Path(one).read_bytes())
    plans.write_bytes(b"gammel")

    def changes(file, **more):
        seen = real_check(file, **more)
        if how.startswith("another"):
            (out / "ny").write_bytes(bad_one)
            try:
                (out / "ny").replace(changing)
            except PermissionError:
                (out / "ny").unlink()  # Windows does not let go of a name that is in use
        else:
            changing.write_bytes(bad_one)
        return seen

    with mock.patch.object(backup, "_check", side_effect=changes):
        try:
            backup.restore(str(changing), force=True)
            done = True
        except (ValueError, OSError, EOFError, KeyError, tarfile.TarError):
            done = False
    now = plans.read_bytes()
    check(now == (sqlite_bytes if how.startswith("another") else b"gammel") and done == how.startswith("another") and not list(rig.glob(".kaliv-restore-*")), f"an archive that changes after the check ({how}): only what was checked is put back", (done, now[:20]))
plans.write_bytes(b"gammel")

print("two restores, a restore and a backup, a restore and Kaliv")
STOPS = """
import sys
from app import backup
real = backup._put
def stops(*a, **k):
    print("checked", flush=True)
    sys.stdin.readline()
    return real(*a, **k)
backup._put = stops
backup.restore(sys.argv[1], force=True)
"""
plans.write_bytes(b"gammel")
log.write_bytes(b"gammel log")
quick = {**os.environ, "PYTHONPATH": str(ROOT / "worker")}
first_one = subprocess.Popen([sys.executable, "-c", STOPS, one], env=quick, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
check(first_one.stdout.readline() == "checked\n", "one restore has looked, and is about to write")
SECOND = "import sys; from app import backup; real = backup._alone; backup._alone = lambda wait: real(wait=1); backup.restore(sys.argv[1], force=True) if sys.argv[2] == 'restore' else backup.create(sys.argv[1])"
for what, argument in (("restore", one), ("create", str(Path(base.name) / "meanwhile"))):
    other = subprocess.run([sys.executable, "-c", SECOND, argument, what], env=quick, capture_output=True, text=True, timeout=60)
    check(other.returncode != 0 and "StoreInUse" in other.stderr and as_it_was_but_for_new(), f"a {what} does not begin meanwhile", other.stderr[-300:])
first_one.communicate("go\n", timeout=60)
with closing(sqlite3.connect(plans)) as conn:
    check(first_one.returncode == 0 and conn.execute("SELECT a FROM t").fetchall() == [("fra backup",)] and not log.exists(), "and the first ends as it should")
from app.memory.one_writer import hold  # noqa: E402

for key, lock, who in (("data.json", ".lock", "the backend"), (backup.MEMORY_KEY, ".writer.lock", "the worker that writes memories")):
    [path] = [Path(item.path) for item in backup.items() if item.key == key]
    before = plans.read_bytes()
    with closing(hold(path, wait=0, lock=lock)):
        try:
            backup.restore(one, force=True)
            why = ""
        except RuntimeError as error:
            why = str(error)
    check("stop Kaliv" in why and plans.read_bytes() == before, f"nor does one begin while {who} runs, also not with --force", why)

half_way = Path(str(plans) + "-wal.before-restore")
half_way.write_bytes(b"fra en afbrudt")
kept = plans.read_bytes()
check(all(refused(one, FileExistsError, force=force) for force in (False, True)) and half_way.read_bytes() == b"fra en afbrudt" and plans.read_bytes() == kept, "what a cut-off restore moved aside is not written over, also not with --force")
half_way.unlink()
plans.unlink()
paired = Path(os.environ["MODELRIG_DATA"])
beside = Path(str(paired) + "-journal")
beside.write_bytes(b"min egen")
settings = archive_of("json.tar.gz", {"data/data.json": b"{}"}, {"data.json": {"kind": "file", "sha256": backup._sha256_bytes(b"{}")}})
paired.unlink(missing_ok=True)
backup.restore(settings)
backup.restore(settings, force=True)
check(beside.read_bytes() == b"min egen" and paired.read_bytes() == b"{}", "a file beside one that is no database is not its log")
beside.unlink()
paired.unlink()
if os.name != "nt":
    (outside / "hos-mig.md").write_text("delt")
    (rig / "notes" / "delt.md").symlink_to(outside / "hos-mig.md")
    linked = backup.create(str(Path(base.name) / "linked"))
    check(backup.verify(linked)["ok"], "a note that is a link is backed up as what it leads to", backup.verify(linked))
    (rig / "notes" / "delt.md").unlink()

print("who does it")
claim(DB, PERSONAL)
remember("husk mig")
out = Path(base.name) / "made"
old = aged(backup.create(str(out)), 31)
said = io.StringIO()
with redirect_stdout(said):
    code = backup.main(["create", "--out", str(out)])
check(code == 0 and not old.exists() and len(list(out.iterdir())) == 1 and "deleted" in said.getvalue(), "making a new one deletes the old one, and says so", said.getvalue())
old = aged(next(out.iterdir()), 31)
said = io.StringIO()
with mock.patch.object(backup.os, "remove", side_effect=PermissionError), redirect_stderr(said):
    code = backup.main(["prune", "--out", str(out)])
check(code == 1 and "COULD NOT DELETE" in said.getvalue() and old.exists(), "one that cannot be deleted is an error, not silence", said.getvalue())

away = Path(base.name) / "usb"
gone_disk = aged(backup.create(str(away)), 40)
away.rename(Path(base.name) / "usb-not-here")
check({str(out), str(away)} <= set(backup.folders()) and len(backup.folders()) == len(set(backup.folders())), "every folder is remembered once", backup.folders())
os.environ.update({"KALIV_AGENT3_MEMORY_DB": str(DB), write_mount.MEMORY4_WRITE_FLAG: "1"})


def until(true, seconds=10):
    end = time.time() + seconds
    while time.time() < end and not true():
        time.sleep(0.02)
    return true()


from contextlib import asynccontextmanager, contextmanager  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.memory import context_mount  # noqa: E402


def looking():
    return sum(thread.name == "backup-expiry" for thread in threading.enumerate())


@contextmanager
def worker(write, context, starts=lambda: None, last=lambda: None, waits=True):
    """Mounted and run as app/entrypoint.py does it."""
    os.environ.update({write_mount.MEMORY4_WRITE_FLAG: write, context_mount.MEMORY4_CONTEXT_FLAG: context})

    @asynccontextmanager
    async def inner(_app):
        starts()
        yield

    app = FastAPI()
    write_mount.mount_memory4_write(app, extract_candidates=lambda turn: ())
    context_mount.mount_memory4_context(app)
    memory = write_mount.compose_memory4_write_lifespan(context_mount.compose_memory4_context_lifespan(inner))

    @asynccontextmanager
    async def around(app):
        async with memory(app):
            last()
            yield

    app.router.lifespan_context = backup_expiry.compose_backup_expiry_lifespan(around)
    try:
        check(not waits or looking() == 0, "what is only mounted does not look")
        with TestClient(app):
            yield app
    finally:
        write_mount.close_memory4_write(app)
        context_mount.close_memory4_context(app)


with mock.patch.object(backup_expiry, "EVERY_SECONDS", 0.05):
    with worker("1", "0"):
        check(until(lambda: not old.exists()), "the worker with personal memory deletes it without a new backup")
        (Path(base.name) / "usb-not-here").rename(away)
        check(until(lambda: not gone_disk.exists()), "also on a disk that was not there at first")
    late = aged(backup.create(str(out)), 45)
    time.sleep(0.4)
    check(late.exists() and looking() == 0, "and stops with the worker")
    late.unlink()
    old = aged(backup.create(str(out)), 45)
    with worker("0", "0"):
        check(looking() == 0, "with memory off nobody looks")
    for api in ("0", "true", "1"):  # only what the backend takes as on
        with mock.patch.dict(os.environ, {"KALIV_CONVERSATIONS_API": api}), worker("0", "0"):
            check(looking() == (api == "1"), f"with memory off, and conversations set to {api}, {'one looks' if api == '1' else 'nobody does'}")
    old.unlink(missing_ok=True)
    old = aged(backup.create(str(out)), 45)
    with worker("0", "1"):
        check(looking() == 1 and until(lambda: not old.exists()), "with memory that is only read, the worker deletes old backups too")
    check(looking() == 0, "and has stopped when it is closed")
    with worker("1", "1"):
        check(looking() == 1, "with both there is one that looks")
    check(looking() == 0, "and none afterwards")

    def breaks():
        raise RuntimeError("something else does not start")

    def breaks_late():
        time.sleep(0.5)
        breaks()

    old = aged(backup.create(str(out)), 45)
    for what, how in (("inside", {"starts": breaks}), ("outside, and late", {"last": breaks_late})):
        try:
            with worker("1", "1", **how):
                check(False, "a worker that does not start is not run")
        except RuntimeError:
            time.sleep(0.2)
            check(looking() == 0 and old.exists(), f"a worker where something {what} does not start leaves nobody who looks, and has deleted nothing")

    # One archive that takes long to read, and a worker that is closed and started again meanwhile.
    reads, go_on, at_once = threading.Event(), threading.Event(), []
    real_look, real_once = backup._may_hold, backup_expiry.look_once

    def slowly(file):
        if file.name == str(second_old):  # others lie in the folders from before
            reads.set()
            go_on.wait(30)
        return real_look(file)

    def once(may):
        at_once.append(1)
        try:
            counted.append(len(at_once))
            real_once(may)
        finally:
            at_once.pop()

    counted = []
    second_old = aged(backup.create(str(out)), 46)
    with mock.patch.object(backup, "_may_hold", side_effect=slowly), mock.patch.object(backup_expiry, "look_once", side_effect=once), mock.patch.object(backup_expiry, "END_SECONDS", 0.2):
        with worker("1", "0"):
            check(reads.wait(10), "a big archive is being read")
        check(looking() == 1 and old.exists() and second_old.exists(), "the worker is closed without waiting for it to its end")
        go_on.set()
        check(until(lambda: looking() == 0) and old.exists() and second_old.exists(), "and it deletes nothing after that, neither this one nor the next")
        reads.clear()
        go_on.clear()
        with worker("1", "0"):
            reads.wait(10)
        with worker("0", "1", waits=False):
            time.sleep(0.5)
            check(max(counted) == 1 and looking() == 2, "one that is started meanwhile waits for it", (counted, looking()))
            go_on.set()
            check(until(lambda: not old.exists() and not second_old.exists()) and max(counted) == 1, "and then takes over", counted)
    check(until(lambda: looking() == 0), "nobody is left")

    # What a cut-off backup left, on a disk that is slow just then.
    folder = left_folder("slow", backup.MEMORY_KEY, "archive.tar.gz")
    folder.rename(out / folder.name)
    folder = out / folder.name
    reads.clear()
    go_on.clear()
    real_scan = os.scandir

    def slow_disk(path="."):
        if str(path) == str(folder):
            reads.set()
            go_on.wait(30)
        return real_scan(path)

    with mock.patch.object(backup.os, "scandir", side_effect=slow_disk), mock.patch.object(backup_expiry, "END_SECONDS", 0.2):
        with worker("1", "0"):
            check(reads.wait(10), "the folder is being looked through")
        go_on.set()
        check(until(lambda: looking() == 0) and len(list(folder.iterdir())) == 3, "after the worker is closed, nothing of it is deleted either", list(folder.iterdir()))
    with worker("1", "0"):
        check(until(lambda: not folder.exists()), "and with the next one it goes")

    # A deletion that has begun is waited for, and none begins after it.
    may, order, begun = backup.MayDelete(), [], threading.Event()

    def slow_delete(path):
        begun.set()
        time.sleep(0.5)
        order.append(path)

    done = []
    first = threading.Thread(target=lambda: done.append(may.delete(slow_delete, "first")))
    first.start()
    begun.wait(5)
    may.take_back(10)
    order.append("closed")
    first.join()
    check(done == [True] and may.delete(slow_delete, "second") is False and order == ["first", "closed"], "closing waits for a deletion that has begun, and no other begins, and it is known that it was done", (order, done))
os.environ[context_mount.MEMORY4_CONTEXT_FLAG] = "0"
os.environ[write_mount.MEMORY4_WRITE_FLAG] = "1"
late = aged(backup.create(str(out)), 45)
FOLDERS = rig / "kaliv-backup-folders.json"


def unknown():
    try:
        backup.folders()
    except backup.FoldersUnknown:
        return True
    return False


late.rename(out / late.name)
for broken in ("{broken", '{"a": 1}', "[1]", '{"a": [1]}', '{"a": {"b": ["invalid"]}}', '{"a": {"b": [1, 2]}}', '{"a": {"b": [1, 2, true]}}', ""):
    FOLDERS.write_text(broken)
    said, heard = io.StringIO(), io.StringIO()
    before = set(out.iterdir())
    with redirect_stdout(said), redirect_stderr(heard):
        code = backup.main(["create", "--out", str(out)])
    [new] = set(out.glob("*.tar.gz")) - before
    check(unknown() and code == 1 and "BACKUP FOLDERS NOT KNOWN" in heard.getvalue() and FOLDERS.read_text() == broken and backup.verify(str(new))["ok"], f"a list that cannot be read is said, and not written over ({broken!r}); the backup is made", heard.getvalue())
    new.unlink()
FOLDERS.unlink()
late = aged(backup.create(str(out)), 45)
FOLDERS.unlink()
again = subprocess.run([sys.executable, "-m", "app.backup", "create", "--out", str(out)], cwd=ROOT / "worker", capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "worker")})
check(again.returncode == 0 and not late.exists() and list(json.loads((rig / "kaliv-backup-folders.json").read_text())) == [str(out)], "the command does the same, and begins the list again", again.stderr)

base.cleanup()
print(f"\n===== BACKUP IN USE: {passed} passed, {failed} failed =====")
sys.exit(bool(failed))
