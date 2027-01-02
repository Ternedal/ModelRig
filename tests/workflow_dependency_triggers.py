"""A workflow that installs the worker's pinned packages runs when a pin changes.

Review 6589645347 of #2825: fastapi went up, and the two contracts for the home rig's nested routes, which are
written in their workflows and nowhere else, did not run. Their paths named the code and not the packages.

The rule is read the strict way round (review 6589915661). A list counts as used when its name stands anywhere in a
workflow's jobs, however the command is broken up and from whatever folder, or in a workflow that it calls. The
trigger has to be one of the few forms written out here, and a command that installs packages has to be one that is
known. What is not recognised is a fault, so that nobody drops out of the count by writing it in another way.

Run: python3 tests/workflow_dependency_triggers.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

LISTS = {path.name for path in (ROOT / "worker").glob("requirements*.txt")}
NAMED = re.compile(r"[\w./\\-]*requirements[\w.*?\[\]-]*")
# Lists that belong to somebody else, by their whole path, and tools that are no package of the worker's.
OTHERS = {"bodyrig/requirements-tracking.txt"}
TOOLS = {"pip", "build", "wheel", "setuptools", "ruff", "pyinstaller"}
# Installs the worker's packages, and is not for pull requests: what starts it instead.
ELSEWHERE = {"build-and-release.yml": "a tag"}

passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


class Odd(Exception):
    """A form that is not one of those written out here."""


def split(flow: str) -> tuple[str, str]:
    """What starts the workflow, and its jobs."""
    parts = re.split(r"^jobs:[ ]*$", flow, flags=re.M)
    on = re.search(r"^on:([^\n]*)\n((?:[ ]+[^\n]*\n|\s*\n)*)", parts[0], re.M)
    if len(parts) != 2 or not on:
        raise Odd("no plain on: and jobs:")
    return on[1].strip() + "\n" + on[2], parts[1]


def installs(jobs: str) -> set[str]:
    """The worker's lists that are named in the jobs; Odd for a command that installs in a way nobody has looked at."""
    found = set()
    for name in NAMED.findall(jobs):
        whole = name.replace("\\", "/").removeprefix("./")
        if whole in OTHERS or not re.search(r"requirements[^/]*\.txt$", whole):
            continue
        last = whole.rsplit("/", 1)[-1]
        if last not in LISTS:
            raise Odd(f"a list nobody knows: {name}")
        found.add(f"worker/{last}")
    one_line = re.sub(r"[ ]*[\\`]\n\s*", " ", jobs)
    for line in one_line.splitlines():
        command = re.search(r"\b(?:pip3?|uv|pipx|poetry|conda)\b.*?\b(?:install|sync|add)\b(.*)", line)
        if not command:
            continue
        words = re.split(r"\s*(?:&&|\|\||[;|>])", command[1])[0].replace('"', "").replace("'", "").split()
        skip = False
        for before, word in zip(["", *words], words):
            skip = before in ("-r", "--requirement")
            if skip or word.startswith("-") or NAMED.fullmatch(word) or word in ("then", "\\"):
                continue
            if re.split(r"[=<>~!]", word)[0] not in TOOLS:
                raise Odd(f"installs {word!r}: {line.strip()[:90]}")
    return found


def starts(on: str) -> list[str] | bool:
    """False: not for pull requests. True: for every one. Else the paths it is for."""
    first, block = on.split("\n", 1)
    events = re.findall(r"\w+", first) if first else re.findall(r"^  (\w+):", block, re.M)
    if "pull_request_target" in events:
        raise Odd("pull_request_target")
    if "pull_request" not in events:
        return False
    if first:
        return True
    own = re.search(r"^  pull_request:([^\n]*)\n((?: {3,}[^\n]*\n|\s*\n)*)", block + "\n", re.M)
    if own[1].strip():
        raise Odd(f"pull_request:{own[1]}")
    keys = dict(re.findall(r"^    ([\w-]+):([^\n]*\n(?: {5,}[^\n]*\n|\s*\n)*)", own[2], re.M))
    if set(keys) - {"types", "branches", "paths"}:
        raise Odd(f"a filter nobody has looked at: {sorted(set(keys) - {'types', 'branches', 'paths'})}")
    if "types" in keys and not {"opened", "synchronize", "reopened"} <= set(re.findall(r"\w+", keys["types"])):
        raise Odd("not for every new commit")
    if "branches" in keys and re.findall(r"[^\s\[\],\"'-]+", keys["branches"]) != ["main"]:
        raise Odd("not for main alone")
    if "paths" not in keys:
        return True
    lines = [line.strip() for line in keys["paths"].splitlines() if line.strip()]
    paths = [re.fullmatch(r"- ([\"']?)([^\"'!\s][^\"'\s]*)\1", line) for line in lines]
    if not paths or not all(paths):
        raise Odd(f"paths that are not a plain list: {[line for line, path in zip(lines, paths) if not path][:2]}")
    return [path[2] for path in paths]


def verdict(name: str, flows: dict[str, str]) -> str | None:
    """What is wrong with this workflow; '' when nothing is, and None when it does not install the worker's packages."""
    def lists(one: str, seen: tuple[str, ...] = ()) -> set[str]:
        jobs = split(flows[one])[1]
        found = installs(jobs)
        for called in re.findall(r"uses:\s*[\"']?\./\.github/workflows/([^\s\"'@]+)", jobs):
            if called not in flows:
                raise Odd(f"calls {called}, which is not there")
            if called not in seen:
                found |= lists(called, (*seen, one))
        if re.search(r"uses:\s*[\"']?\./(?!\.github/workflows/)", jobs):
            raise Odd("an action of our own, which may install anything")
        return found
    try:
        used, when = lists(name), starts(split(flows[name])[0])
    except Odd as why:
        return f"not recognised: {why}"
    if not used:
        return None
    if when is False:
        called_only = "workflow_call" in split(flows[name])[0] and not re.search(r"^  (?:push|schedule):", split(flows[name])[0], re.M)
        return "" if called_only or name in ELSEWHERE else "installs the packages, and no pull request starts it"
    missing = [] if when is True else [one for one in sorted(used) if not {one, "worker/**", "worker/requirements*.txt"} & set(when)]
    return f"does not run for {missing}" if missing else ""


# --- the rule, tried with what it has to see ----------------------------------------------
GOOD = """on:
  pull_request:
    types: [opened, synchronize, reopened, closed]
    branches: [main]
    paths:
      - "worker/app/x.py"
      - "worker/requirements.txt"
  workflow_dispatch:

jobs:
  a:
    steps:
      - run: pip install -q -r worker/requirements.txt --break-system-packages
"""
BARE = GOOD.replace('      - "worker/requirements.txt"\n', "")


def said(flow: str, **others: str) -> str | None:
    return verdict("x.yml", {"x.yml": flow, **{f"{name}.yml": text for name, text in others.items()}})


check(said(GOOD) == "", "a workflow that has the list in its paths is good")
check(said(BARE) == "does not run for ['worker/requirements.txt']", "one that leaves it out is seen")
check(said(BARE.replace("-r worker/requirements.txt", "ruff==1.2")) is None, "one that installs a tool alone is none of ours")
for path in ("worker/**", "worker/requirements*.txt"):
    check(said(GOOD.replace('"worker/requirements.txt"', f'"{path}"')) == "", f"{path} takes it in")
for path in ("worker/*", "**/requirements.txt", "worker/app/**", "requirements.txt"):
    check(said(GOOD.replace('"worker/requirements.txt"', f'"{path}"')), f"{path} is not one of the forms that are known to")
INSTALL = "pip install -q -r worker/requirements.txt --break-system-packages"
for what, command in {
    "over two lines": "|\n          pip install -q \\\n            -r worker/requirements.txt",
    "over two lines in PowerShell": "|\n          python -m pip install `\n            -r worker\\requirements.txt",
    "from the worker's folder": "pip install -r requirements.txt\n        working-directory: worker",
    "after a cd": "cd worker && pip install -r ./requirements.txt",
    "with the long flag": "pip install --requirement=worker/requirements.txt",
    "by another program": "uv pip sync worker/requirements.txt",
    "through a variable": "echo worker/requirements.txt > list",
    "by a script that is given it": "python scripts/setup.py --list worker/requirements.txt",
}.items():
    check(said(BARE.replace(INSTALL, command)) == "does not run for ['worker/requirements.txt']", f"installed {what}: seen")
for what, command in {"by name": "pip install fastapi==0.169.1", "by name on the next line": "|\n          pip install \\\n            fastapi",
                      "from a variable": "pip install -r $LIST $MORE", "as a folder": "pip install ./worker", "by uv": "uv add fastapi",
                      "from a pattern": "pip install -r worker/requirements*.txt", "from a list that is not there": "pip install -r worker/requirements-new.txt"}.items():
    check((said(BARE.replace(INSTALL, command)) or "").startswith("not recognised"), f"installed {what}: not recognised, and so a fault")
check(said(BARE.replace(INSTALL, INSTALL + "\n      - run: pip install -r worker/requirements-release-voice.txt")) ==
      "does not run for ['worker/requirements-release-voice.txt', 'worker/requirements.txt']", "each list is looked for")
CALLED = "on:\n  workflow_call:\n\njobs:\n  b:\n    steps:\n      - run: pip install -r worker/requirements.txt\n"
CALLS = BARE[:BARE.index("    steps:")] + "    uses: ./.github/workflows/y.yml\n"
check(said(CALLS, y=CALLED) == "does not run for ['worker/requirements.txt']", "one that calls a workflow that installs them is seen")
check((said(CALLS) or "").startswith("not recognised"), "and one that calls a workflow that is not there")
check((said(BARE.replace("- run: " + INSTALL, "- uses: ./tools/setup")) or "").startswith("not recognised"), "an action of our own is a fault")
check(verdict("y.yml", {"y.yml": CALLED}) == "", "one that is only called is its callers' matter")

PATHS = '    paths:\n      - "worker/app/x.py"\n      - "worker/requirements.txt"\n'
for what, flow in {
    "a negative path after a good one": GOOD.replace('"worker/requirements.txt"', '"worker/**"\n      - "!worker/requirements.txt"'),
    "paths-ignore": GOOD.replace("    paths:", "    paths-ignore:"),
    "paths on one line": GOOD.replace(PATHS, '    paths: ["worker/requirements.txt"]\n'),
    "types without new commits": GOOD.replace("opened, synchronize, reopened, closed", "opened"),
    "another branch": GOOD.replace("[main]", "[main, next]"),
    "branches-ignore": GOOD.replace("    branches: [main]", "    branches-ignore: [main]"),
    "pull_request_target": GOOD.replace("  pull_request:", "  pull_request_target:"),
    "a pull_request on one line": GOOD.replace("  pull_request:\n", "  pull_request: {}\n", 1),
}.items():
    check((said(flow) or "").startswith("not recognised"), f"{what}: a fault")
check(said(GOOD.replace(PATHS, "")) == "", "without paths it runs each time")
check(said("on: [push, pull_request]\n\n" + GOOD[GOOD.index("jobs:"):]) == "", "also when that is written on one line")
for flow in ("on: push\n\n" + GOOD[GOOD.index("jobs:"):], GOOD.replace("  pull_request:\n    types: [opened, synchronize, reopened, closed]\n", "  push:\n")):
    check(said(flow) == "installs the packages, and no pull request starts it", "a workflow for pushes alone is not taken for one that runs each time")

# --- every workflow there is ---------------------------------------------------------------
files = [path for path in sorted((ROOT / ".github/workflows").iterdir()) if path.is_file()]
check(all(path.suffix in (".yml", ".yaml") for path in files), "there is nothing but workflows in the folder")
flows = {path.name: code_of(path) for path in files}
verdicts = {name: verdict(name, flows) for name in flows}
for name, why in verdicts.items():
    if why is not None:
        check(not why, f"{name}: {why or ('started by ' + ELSEWHERE[name] if name in ELSEWHERE else 'runs when its packages change, or its callers do')}")
check({"t038-operator-router.yml", "t038-home-rig-runtime.yml", "ci.yml", "trial-kit.yml", *ELSEWHERE} <= {name for name, why in verdicts.items() if why is not None},
      f"{sum(why is not None for why in verdicts.values())} workflows install the packages, and those that are known to are among them")

print(f"\n===== DEPENDENCY TRIGGERS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
