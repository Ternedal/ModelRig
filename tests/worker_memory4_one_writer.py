#!/usr/bin/env python3
"""Only one process writes to a store of personal memory (U2-M1g, activation stop 5).

The workers are real processes. The backend trusts a new worker to know which writes are over, so a
new one must have no route while an old one can still store something.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "tests")]
sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
import own_rig  # noqa: E402,F401  before the worker: it must not find the files of a real rig
passed = failed = 0

# A worker: mounts the writer as app/entrypoint.py does, says what came of it, and lives until its input ends.
WORKER = """
import os, sys
from fastapi import FastAPI
from app.memory import one_writer
from app.memory.write_mount import mount_memory4_write, close_memory4_write
one_writer.WAIT_SECONDS = float(os.environ["WAIT"])
app = FastAPI()
try:
    mounted = mount_memory4_write(app, extract_candidates=lambda turn: (), loopback_allowed=lambda _r: True)
except one_writer.StoreInUse:
    print("in use", len([p for p in app.openapi()["paths"]]), flush=True)
    raise SystemExit(3)
print("mounted" if mounted else "off", os.getpid(), flush=True)
if sys.stdin.readline() == "close\\n":
    close_memory4_write(app)
    print("closed", flush=True)
    sys.stdin.readline()
"""
# The packaged worker: what the supervisor starts and kills is only the parent of the one that works.
PACKAGED = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', sys.argv[1]]).wait()"


def check(ok, what, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {what}{'' if ok else f'  <- {seen}'}")


def worker(folder, *, wait=0.3, packaged=False, write="1", **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("KALIV_", "MODELRIG_"))}
    command = [sys.executable, "-c", PACKAGED, WORKER] if packaged else [sys.executable, "-c", WORKER]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={
        **clean, "PYTHONPATH": str(ROOT / "worker"), "KALIV_DATA_DIR": str(folder), "WAIT": str(wait),
        "KALIV_AGENT3_MEMORY_DB": str(Path(folder) / "memory.db"), "KALIV_MEMORY4_WRITE_ENABLED": write, **env})


def said(process, what):
    """Is this what it says next? The pid is that of the one that works: a venv on Windows starts it as a child."""
    word, _, pid = process.stdout.readline().strip().partition(" ")
    if word == what:
        process.works = int(pid)
    return word == what


def kill(pid):
    try:
        os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    except OSError:
        pass  # gone already


def end(process):
    if getattr(process, "works", None):
        kill(process.works)
    if process.poll() is None:
        process.kill()
    process.wait()
    process.stdin.close()
    process.stdout.close()


with tempfile.TemporaryDirectory() as base:
    folder = Path(base) / "one"
    folder.mkdir()
    old = worker(folder)
    check(said(old, "mounted"), "the first worker writes")
    before = (folder / "memory.db").read_bytes()
    new = worker(folder)
    line = new.stdout.readline()
    check(line == "in use 0\n" and new.wait(20) == 3, "a second one does not start, and has no route", line)
    check((folder / "memory.db").read_bytes() == before, "and leaves the store as it was")
    end(new)
    if os.name != "nt":
        os.symlink(folder / "memory.db", folder / "other-name.db")
        new = worker(folder, KALIV_AGENT3_MEMORY_DB=str(folder / "other-name.db"))
        line = new.stdout.readline()
        check(line == "in use 0\n", "nor by another name for the same store", line)
        end(new)
    os.link(folder / "memory.db", folder / "hard.db")
    new = worker(folder, KALIV_AGENT3_MEMORY_DB=str(folder / "hard.db"))
    line = new.stdout.readline()
    check(line == "" and new.wait(20) != 0, "nor by a hard link to it", line)
    end(new)
    (folder / "hard.db").unlink()
    off = worker(folder, write="")
    check(said(off, "off"), "a worker that does not write is not held up")
    end(off)

    # Killed, not closed: the system gives the lock back.
    new = worker(folder, wait=20)
    time.sleep(1.5)
    check(new.poll() is None, "a new one waits for the old")
    end(old)
    check(said(new, "mounted"), "and begins when the old one has been killed")
    # Closed in good order: given back at once, while the process lives.
    new.stdin.write("close\n")
    new.stdin.flush()
    new.stdout.readline()
    third = worker(folder)
    check(said(third, "mounted") and new.poll() is None, "a store that is closed is free, also while the process lives")
    end(third)
    end(new)

    # The supervisor's restart of a packaged worker: the parent is gone, the one that works is not.
    folder = Path(base) / "packaged"
    folder.mkdir()
    old = worker(folder, packaged=True)
    check(said(old, "mounted"), "a packaged worker writes")
    old.kill()
    old.wait()
    new = worker(folder)
    line = new.stdout.readline()
    check(line == "in use 0\n", "while its child lives, a new worker does not start", line)
    end(new)
    kill(old.works)
    new = worker(folder, wait=20)
    check(said(new, "mounted"), "and does when the child is gone")
    end(new)
    end(old)

    # A start that fails after it has the lock gives it back.
    from unittest import mock

    from fastapi import FastAPI

    from app.memory import one_writer, write_mount

    folder = Path(base) / "failed"
    folder.mkdir()
    os.environ.update({"KALIV_DATA_DIR": str(folder), "KALIV_AGENT3_MEMORY_DB": str(folder / "memory.db"), "KALIV_MEMORY4_WRITE_ENABLED": "1"})
    with mock.patch.object(write_mount, "must_be", side_effect=RuntimeError("not this one")):
        try:
            write_mount.mount_memory4_write(FastAPI(), extract_candidates=lambda turn: ())
            check(False, "a store that turns out to be another is refused")
        except RuntimeError as refused:
            check("not this one" in str(refused), "a store that turns out to be another is refused", refused)
    one_writer.hold(folder / "memory.db", wait=0).close()
    check(True, "and the lock is given back")
    with mock.patch.object(one_writer, "_try", side_effect=PermissionError("no locks here")):
        try:
            one_writer.hold(folder / "memory.db", wait=0)
            check(False, "a store that cannot be locked is not written to")
        except PermissionError:
            check(True, "a store that cannot be locked is not written to")

print(f"\n===== MEMORY 4 ONE WRITER: {passed} passed, {failed} failed =====")
sys.exit(bool(failed))
