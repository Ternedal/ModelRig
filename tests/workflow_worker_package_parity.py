"""The worker that CI proves is the worker that ships (#2559 review, non-blocking).

ci.yml builds and smoke-tests the frozen Windows worker (frozen Piper synthesis,
health/version). build-and-release.yml builds the worker that is released. If the
two PyInstaller commands drift -- one gains --collect-all piper_tts, the other
does not -- CI goes green on a worker that is never shipped. This pins them to the
same command, token for token, and pins what the release command must collect.

Run: python3 tests/workflow_worker_package_parity.py
"""
from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILS = 0


def check(cond: bool, label: str) -> None:
    global FAILS
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS += 1


def commands(path: Path) -> list[list[str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text.startswith("pyinstaller ") and "modelrig-worker-windows-x64" in text:
            out.append(shlex.split(text))
    return out


def collected(cmd: list[str]) -> set[str]:
    return {cmd[i + 1] for i, tok in enumerate(cmd[:-1]) if tok == "--collect-all"}


ci = commands(ROOT / ".github/workflows/ci.yml")
release = commands(ROOT / ".github/workflows/build-and-release.yml")
check(len(ci) == 1, f"ci.yml builds the frozen worker exactly once ({len(ci)})")
check(len(release) == 1, f"build-and-release.yml builds the frozen worker exactly once ({len(release)})")
if len(ci) == 1 and len(release) == 1:
    check(ci[0] == release[0], "the CI-tested and the released worker use the same PyInstaller command")
    only_ci = sorted(collected(ci[0]) - collected(release[0]))
    only_release = sorted(collected(release[0]) - collected(ci[0]))
    check(not only_ci and not only_release,
          f"the same packages are collected in both (only CI: {only_ci}, only release: {only_release})")
    # Voice must ship: these are what the frozen smoke test exercises.
    for pkg in ("faster_whisper", "ctranslate2", "soundfile", "onnxruntime", "nvidia"):
        check(pkg in collected(release[0]), f"the release collects {pkg}")
    piper = {"piper", "piper_tts"} & collected(release[0])
    check(bool(piper), f"the release collects Piper ({sorted(piper)})")
    entry = [t for t in release[0] if re.fullmatch(r"worker/run_worker\.py", t)]
    check(entry == ["worker/run_worker.py"], "the entry point is worker/run_worker.py")

print(f"\n===== WORKER PACKAGE PARITY: {'FAILED ' + str(FAILS) if FAILS else 'all passed'} =====")
sys.exit(1 if FAILS else 0)
