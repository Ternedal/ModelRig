#!/usr/bin/env python3
"""The tests that turn personal memory on do not touch the rig of the machine they run on (U2-M1i).

With memory on, the worker begins at once to delete old backups in every folder on its list. So each of
these suites is run here as on a machine that has a rig: its files are where the settings say and where
they lie by default, with a backup that is due to go. All of it must be there, unchanged, afterwards.
"""
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITES = ["worker_agent3_memory_api", "worker_agent3_memory_store_path_separation", "support/worker_memory4_write_surface", "worker_memory4_clean_store", "worker_memory4_manage",
          "worker_memory4_one_way_in", "worker_memory4_one_writer", "worker_memory4_personal_journey", "worker_backup", "worker_backup_in_use"]
passed = failed = 0
# The settings that each name one file of the rig.
NAMED = "from app import backup; seen = []; backup._resolved = lambda default, env: seen.append(env) or 'x'; backup.items(); print(' '.join(seen))"
MAKE_A_RIG = """
import os, sqlite3, sys, time
from pathlib import Path
from app import backup
from app.agent3.memory import MemoryStore
from app.memory.ownership import PERSONAL, claim
data = Path(os.environ["KALIV_DATA_DIR"])
for item in backup.items():
    path = Path(item.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if item.key == backup.MEMORY_KEY:
        claim(path, PERSONAL)
        MemoryStore(str(path)).close()
    elif item.key.endswith(".db"):
        store = sqlite3.connect(path)
        store.execute("CREATE TABLE mine(a)")
        store.commit()
        store.close()
    elif item.kind == "dir":
        path.mkdir(exist_ok=True)
        (path / "min.md").write_text("min")
    else:
        path.write_text('{"min": 1}')
made = Path(backup.create(sys.argv[1]))
old = made.with_name(time.strftime("kaliv-backup-%Y%m%d-%H%M%S.tar.gz", time.localtime(time.time() - 40 * 86400)))
made.rename(old)
assert backup.holds_personal_memory(str(old))
"""
LOOK = "from app.memory import backup_expiry; backup_expiry.look_once()"


def check(ok, what, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {what}{'' if ok else f'  <- {seen}'}", flush=True)


def everything(folder):
    return {str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(folder.rglob("*")) if p.is_file()}


def run(task):
    suite, by_name = task
    with tempfile.TemporaryDirectory(prefix="kaliv-real-rig-", ignore_cleanup_errors=True) as base:
        base = Path(base)
        data = base / ("Kaliv" if os.name == "nt" else "kaliv")  # both what is set, and the default place
        data.mkdir()
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(("KALIV_", "MODELRIG_"))}, "PYTHONPATH": str(ROOT / "worker"), "PYTHONUTF8": "1",
               "KALIV_DATA_DIR": str(data), "LOCALAPPDATA": str(base), "XDG_DATA_HOME": str(base), "KALIV_TOOLS_DIR": str(data / "notes"), "MODELRIG_DATA": str(base / "backend" / "modelrig-data.json")}
        if by_name:  # each file has a place of its own, as a rig may have it
            env.update({name: str(base / "named" / name) for name in names})
        python = lambda *a: subprocess.run([sys.executable, *a], env=env, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=500)  # noqa: E731
        made = python("-c", MAKE_A_RIG, str(base / "backups"))
        before = everything(base)
        done = python(str(ROOT / "tests" / f"{suite}.py")) if suite else python("-c", LOOK)
        time.sleep(0.2)
        after = everything(base)
        return f"{suite} ({'files set by name' if by_name else 'files in the data folder'})", made, done, [name for name in {*before, *after} if before.get(name) != after.get(name)], len(before)


names = subprocess.run([sys.executable, "-c", NAMED], env={**os.environ, "PYTHONPATH": str(ROOT / "worker")}, capture_output=True, text=True).stdout.split()
check(len(names) >= 16 and "KALIV_AUDIT_DB" in names, "the settings that name a file are known", names)
_, made, done, changed, there = run(("", False))
check(made.returncode == 0 and there >= 20, "a rig with an old backup is made", made.stderr[-500:])
check(done.returncode == 0 and any(name.startswith("backups") for name in changed), "and a look for old backups there would delete it", (changed, done.stderr[-500:]))
with ThreadPoolExecutor(4) as pool:
    for suite, made, done, changed, there in pool.map(run, [(suite, by_name) for by_name in (True, False) for suite in SUITES]):
        check(made.returncode == 0 and done.returncode == 0, f"{suite} passes on a machine with a rig", (made.stderr + done.stdout + done.stderr)[-700:])
        check(changed == [], f"{suite} leaves it alone", changed)
print(f"\n===== MEMORY 4 TESTS KEEP OUT: {passed} passed, {failed} failed =====")
sys.exit(bool(failed))
