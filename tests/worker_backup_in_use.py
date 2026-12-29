#!/usr/bin/env python3
"""Backups of a rig that runs, and how long one with personal memory lasts (U2-M1i, activation stop 3)."""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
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
    return new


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
    backup.main(["restore", str(made), "--force"])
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
with mock.patch.object(backup, "verify", return_value={"ok": False, "checked": 1, "problems": ["hash mismatch: x"]}), redirect_stdout(said), redirect_stderr(heard):
    code = backup.main(["create", "--out", str(Path(base.name) / "unverified")])
check(code == 1 and "NOT VERIFIED" in heard.getvalue() and "verified)" not in said.getvalue(), "one that fails its check is not called verified", said.getvalue())

from app import tools  # noqa: E402

there = os.environ.pop("KALIV_TOOLS_DIR")
same = [backup._notes_dir() == tools.tools_dir()]
os.environ["KALIV_TOOLS_DIR"] = there
check(all([*same, backup._notes_dir() == tools.tools_dir()]), "the notes are where the tools have them")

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
cut.write_bytes(personal[29].read_bytes()[:200])
half = out / f"kaliv-backup-{stamp(64)}.tar.gz.tmp"
half.write_bytes(b"half")
work = out / ".kaliv-backup-left"
work.mkdir()
(work / backup.MEMORY_KEY).write_bytes(b"left")
os.utime(work, (time.time() - 2 * DAY,) * 2)
others = [out / "kaliv-backup-20249999-000000.tar.gz", out / "ferie-20200101-000000.tar.gz", out / f"kaliv-backup-{stamp(90)}.tar.gz.migration.json", out / "notes.txt"]
for other in others:
    other.write_bytes(b"not one of these")
gone, left = backup.prune(str(out))
check(set(map(Path, gone)) == {personal[31], personal[400], cut, half, work} and left == [], "what holds personal memory and is older than 30 days goes, and what a cut-off backup left", (gone, left))
check(all(p.exists() for p in (personal[29], none, agents, nobodys, *others)), "a younger one, one without it, Agent 3's, nobody's, and other files stay")
os.utime(personal[29], (1, 1))
check(backup.prune(str(out)) == ([], []), "the age is that of the name, not of the file")
check([Path(p) for p in backup.prune(str(out), now=time.time() + 2 * DAY)[0]] == [personal[29]], "and its time comes")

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


with mock.patch.object(backup_expiry, "EVERY_SECONDS", 0.05):
    app = FastAPI()
    write_mount.mount_memory4_write(app, extract_candidates=lambda turn: ())
    check(until(lambda: not old.exists()), "the worker with personal memory deletes it without a new backup")
    (Path(base.name) / "usb-not-here").rename(away)
    check(until(lambda: not gone_disk.exists()), "also on a disk that was not there at first")
    write_mount.close_memory4_write(app)
    late = aged(backup.create(str(out)), 45)
    time.sleep(0.4)
    check(late.exists(), "and stops with the worker")
(rig / "kaliv-backup-folders.json").write_text("{broken")
check(backup.folders() == [], "a list that cannot be read stops nothing")
again = subprocess.run([sys.executable, "-m", "app.backup", "create", "--out", str(out)], cwd=ROOT / "worker", capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "worker")})
check(again.returncode == 0 and not late.exists() and json.loads((rig / "kaliv-backup-folders.json").read_text()) == [str(out)], "the command does the same, and begins the list again", again.stderr)

base.cleanup()
print(f"\n===== BACKUP IN USE: {passed} passed, {failed} failed =====")
sys.exit(bool(failed))
