"""Run one Python script and say where its wall time went. A probe; nothing on main uses it.

Counts the time in time.sleep and in child processes (subprocess.run, and a Popen's wait or
communicate when it is used directly), and prints the sums when the script ends. The script
runs unchanged, in this process, as __main__.
"""
from __future__ import annotations

import collections
import re
import runpy
import subprocess
import sys
import threading
import time

START = time.monotonic()
SLEEP = collections.Counter()      # asked seconds -> (times)
SLEPT = [0.0]
CALLS: list[tuple[float, str, float]] = []   # seconds, label, at
DEPTH = threading.local()

_sleep = time.sleep
_run = subprocess.run
_communicate = subprocess.Popen.communicate
_wait = subprocess.Popen.wait


def label(args) -> str:
    if isinstance(args, (list, tuple)):
        a = [str(x) for x in args]
        exe = re.split(r"[\\/]", a[0])[-1].lower() if a else "?"
        if exe.startswith("pwsh") or exe.startswith("powershell"):
            if "-File" in a:
                script = re.split(r"[\\/]", a[a.index("-File") + 1])[-1]
                mode = a[a.index("-Mode") + 1] if "-Mode" in a else "?"
                return f"pwsh -File {script} -Mode {mode}"
            if "-Command" in a:
                text = a[a.index("-Command") + 1].replace("$ErrorActionPreference='Stop'; ", "")
                text = re.sub(r"[0-9a-f]{8,}", "#", text)
                text = re.sub(r"\d+", "N", text)
                return "pwsh -Command " + text[:58]
        return (exe + " " + " ".join(a[1:3]))[:72]
    return str(args)[:72]


def sleep(seconds):
    t = time.monotonic()
    _sleep(seconds)
    SLEPT[0] += time.monotonic() - t
    SLEEP[round(float(seconds), 2)] += 1


def run(*args, **kwargs):
    t = time.monotonic()
    DEPTH.n = getattr(DEPTH, "n", 0) + 1
    try:
        return _run(*args, **kwargs)
    finally:
        DEPTH.n -= 1
        CALLS.append((time.monotonic() - t, label(args[0] if args else kwargs.get("args")), t - START))


def _outer(real):
    def wrapped(self, *args, **kwargs):
        if getattr(DEPTH, "n", 0):
            return real(self, *args, **kwargs)
        t = time.monotonic()
        DEPTH.n = 1
        try:
            return real(self, *args, **kwargs)
        finally:
            DEPTH.n = 0
            CALLS.append((time.monotonic() - t, "Popen wait: " + label(self.args), t - START))
    return wrapped


time.sleep = sleep
subprocess.run = run
subprocess.Popen.communicate = _outer(_communicate)
subprocess.Popen.wait = _outer(_wait)


def report() -> None:
    wall = time.monotonic() - START
    child = sum(c[0] for c in CALLS)
    print("\n===== WHERE THE TIME WENT =====", flush=True)
    print(f"wall {wall:.0f} s | in child processes {child:.0f} s ({len(CALLS)} calls) | in time.sleep {SLEPT[0]:.0f} s "
          f"({sum(SLEEP.values())} calls) | the rest {wall - child - SLEPT[0]:.0f} s")
    print("-- sleeps, by the seconds asked for:")
    for seconds, times in sorted(SLEEP.items(), key=lambda kv: -kv[0] * kv[1])[:12]:
        print(f"   {seconds:8.2f} s x {times:5d} = {seconds * times:8.0f} s")
    groups: dict[str, list[float]] = collections.defaultdict(list)
    for seconds, name, _ in CALLS:
        groups[name].append(seconds)
    print("-- child processes, by kind (sum, calls, mean, longest):")
    for name, values in sorted(groups.items(), key=lambda kv: -sum(kv[1]))[:40]:
        print(f"   {sum(values):7.0f} s  {len(values):4d}  {sum(values) / len(values):6.1f}  {max(values):6.1f}  {name}")
    print("-- the 20 longest single calls (seconds, at second, what):")
    for seconds, name, at in sorted(CALLS, reverse=True)[:20]:
        print(f"   {seconds:7.1f}  {at:7.0f}  {name}")
    pwsh = [c for c in CALLS if "pwsh" in c[1]]
    print(f"-- all pwsh calls: {len(pwsh)}, {sum(c[0] for c in pwsh):.0f} s; shorter than 3 s: "
          f"{sum(1 for c in pwsh if c[0] < 3)}; 3 to 10 s: {sum(1 for c in pwsh if 3 <= c[0] < 10)}; "
          f"10 s or more: {sum(1 for c in pwsh if c[0] >= 10)}")
    sys.stdout.flush()


if __name__ == "__main__":
    target = sys.argv[1]
    sys.argv = sys.argv[1:]
    try:
        runpy.run_path(target, run_name="__main__")
    finally:
        report()
