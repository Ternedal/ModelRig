"""Run the repository's Python suite several tests at a time, and say what that costs. A probe.

The same files as the loop in _tests.yml, each in its own process with the same environment.
Every test that fails is then run again alone, so a failure that only happens next to other
tests can be told from one that happens anyway.
"""
from __future__ import annotations

import concurrent.futures
import glob
import os
import subprocess
import sys
import time
from pathlib import Path

PATTERNS = ("tests/backend_*.py", "tests/e2e.py", "tests/worker_*.py", "tests/workflow_*.py", "tests/test_kaliv_vr_fixture_*.py")
DELEGATED = "tests/workflow_stage_b_physical_gate.py"
LOGS = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "suite-logs"


def one(path: str, suffix: str = "") -> tuple[str, int, float]:
    log = LOGS / (path.replace("/", "__") + suffix + ".log")
    start = time.monotonic()
    with open(log, "wb") as out:
        try:
            code = subprocess.run([sys.executable, path], stdout=out, stderr=subprocess.STDOUT, timeout=900).returncode
        except subprocess.TimeoutExpired:
            code = 124
    return path, code, time.monotonic() - start


def tail(path: str, suffix: str = "", lines: int = 12) -> str:
    log = LOGS / (path.replace("/", "__") + suffix + ".log")
    text = log.read_text(errors="replace").splitlines()
    return "\n".join("      | " + line[:200] for line in text[-lines:])


def main() -> int:
    at_a_time = int(sys.argv[1])
    LOGS.mkdir(parents=True, exist_ok=True)
    tests = sorted(p for pattern in PATTERNS for p in glob.glob(pattern) if p != DELEGATED)
    print(f"{len(tests)} tests, {at_a_time} at a time, {os.cpu_count()} processors", flush=True)
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(at_a_time) as pool:
        results = list(pool.map(one, tests))
    wall = time.monotonic() - start
    total = sum(r[2] for r in results)
    failed = [r for r in results if r[1] != 0]
    print(f"\n===== SEVERAL AT A TIME =====\nwall {wall:.0f} s ({wall / 60:.1f} min) | the tests' own times added up {total:.0f} s "
          f"({total / 60:.1f} min) | failed {len(failed)} of {len(results)}", flush=True)
    print("-- the 15 longest:")
    for path, code, seconds in sorted(results, key=lambda r: -r[2])[:15]:
        print(f"   {seconds:6.0f} s  exit {code}  {path}")
    alone_start = time.monotonic()
    only_together, anyway = [], []
    for path, code, _ in failed:
        _, again, seconds = one(path, ".alone")
        (only_together if again == 0 else anyway).append((path, code, again, seconds))
    print(f"\n===== EACH FAILED TEST AGAIN, ALONE ({time.monotonic() - alone_start:.0f} s) =====")
    print(f"failed only next to others: {len(only_together)} | failed alone too: {len(anyway)}")
    for path, code, again, seconds in only_together:
        print(f"   ONLY TOGETHER  exit {code} then {again} ({seconds:.0f} s alone)  {path}\n{tail(path)}")
    for path, code, again, seconds in anyway:
        print(f"   ALONE TOO      exit {code} then {again} ({seconds:.0f} s alone)  {path}\n{tail(path, '.alone', 6)}")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
