"""A workflow that tries the worker with its pinned packages runs when a pin changes.

Review 6589645347 of #2825: fastapi went up, and the two contracts for the home rig's nested routes, which are
written in their workflows and nowhere else, did not run. Their paths named the code and not the packages. A pull
request that changes only worker/requirements.txt was green without them.

Run: python3 tests/workflow_dependency_triggers.py
"""
from __future__ import annotations

import re
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

PINS = re.compile(r"\bworker[/\\](requirements[\w.-]*\.txt)")  # on Windows it is written with the other slash
INSTALL = re.compile(r"^.*\bpip\b.*\binstall\b.*$", re.M)
# Installs the worker's packages and runs nothing with them that the full suite does not run on every pull request.
IN_THE_SUITE = {"agent4-a4-18r-harness.yml", "agent4-a4-25f-harness.yml"}
SUITE = ("tests/backend_*.py", "tests/worker_*.py", "tests/workflow_*.py")

passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


def pull_request_paths(flow: str) -> list[str] | None:
    """The paths under ``pull_request``; None when there is no such filter, and the workflow runs each time."""
    block = re.search(r"^  pull_request:[^\n]*\n((?:(?: {4,}[^\n]*)?\n)*)", flow, re.M)
    found = re.search(r"^    paths:\s*\n((?:\s*- [^\n]+\n)+)", block[1] + "\n", re.M) if block else None
    return re.findall(r"- [\"']?([^\"'\n]+)", found[1]) if found else None


def installed(flow: str) -> set[str]:
    return {f"worker/{name}" for line in INSTALL.findall(flow) for name in PINS.findall(line)}


def unseen(flow: str) -> list[str]:
    """The pinned lists that this workflow installs and does not run for when they change."""
    paths = pull_request_paths(flow)
    if paths is None:
        return []
    return sorted({pins for pins in installed(flow) if not any(fnmatch(pins, path.replace("**", "*")) for path in paths)})


SAMPLE = """on:
  pull_request:
    types: [opened]
    paths:
      - "worker/app/x.py"
  workflow_dispatch:

jobs:
  a:
    steps:
      - run: pip install -r worker/requirements.txt
"""
check(unseen(SAMPLE) == ["worker/requirements.txt"], "a workflow that leaves the list out is seen")
for line in ('"worker/requirements.txt"', '"worker/**"', '"worker/requirements*.txt"', "worker/requirements.txt"):
    check(not unseen(SAMPLE.replace('"worker/app/x.py"', line)), f"{line} is enough")
check(unseen(SAMPLE.replace("worker/requirements.txt", "worker\\requirements.txt")) == ["worker/requirements.txt"], "also when it is written as on Windows")
check(not unseen(SAMPLE.replace('    paths:\n      - "worker/app/x.py"\n', "")), "without a filter it runs each time")
check(not unseen(SAMPLE.replace("  pull_request:\n    types: [opened]\n    paths:", "  push:\n    paths:")), "a filter on push is no filter on pull requests")
check(unseen(SAMPLE + "      - run: pip install -r worker/requirements-release-voice.txt\n") == ["worker/requirements-release-voice.txt", "worker/requirements.txt"], "each list is looked for")

flows = {path.name: code_of(path) for path in sorted((ROOT / ".github/workflows").glob("*.yml"))}
filtered = [name for name, flow in flows.items() if installed(flow) and pull_request_paths(flow) is not None]
check(len(filtered) >= 5, f"there are workflows to look at: {len(filtered)}")
for name in filtered:
    missing = unseen(flows[name])
    if name in IN_THE_SUITE:
        ran = re.findall(r"python3? (\S+\.py)", flows[name])
        check(missing and ran and all(any(fnmatch(file, glob) for glob in SUITE) for file in ran) and "<<" not in flows[name],
              f"{name}: what it runs in Python is in the full suite")
    else:
        check(not missing, f"{name} runs when its packages change: {missing or 'yes'}")
check(IN_THE_SUITE <= set(filtered), "the exceptions are workflows that are there")

print(f"\n===== DEPENDENCY TRIGGERS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
