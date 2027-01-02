"""A workflow that installs the worker's pinned packages runs when a pin changes.

Review 6589645347 of #2825: fastapi went up, and the two contracts for the home rig's nested routes, which are
written in their workflows and nowhere else, did not run. Their paths named the code and not the packages.

There is no YAML reader in the test environment, and a half one was fooled twice (reviews 6589915661 and 6590349791).
So this does not read YAML. It is a convention: packages are installed in one way, a workflow that installs the
worker's is started in one way, both are written out below to the last character, and all else is a fault, also where
it is right. Every line that names an installer has to be an installation in that way, and the workflows that install
the worker's packages are listed by name, so that none can leave the list unseen.

An installation is more than its command, so where it stands is held to as well: which keys its job and its step
may have, which variables, and which lines may come before it. And a workflow that others call is only as good as
the one that calls it for a pull request, so that one is named too.

Not seen: a program that installs packages without the workflow naming an installer or a list, the `if:` of a job
or a step, and what an earlier step does to the files.

Run: python3 tests/workflow_dependency_triggers.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LISTS = {path.name for path in (ROOT / "worker").glob("requirements*.txt")}
OTHERS = {"bodyrig/requirements-tracking.txt"}  # a list that belongs to somebody else
# The workflows that install the worker's packages. One more or one less is written here, by somebody who has looked.
KNOWN = {
    "_stage_b_slices.yml", "_tests.yml", "agent3-diagnostics.yml", "agent3-full-diagnostics.yml",
    "agent3-memory-reader-windows.yml", "agent4-a4-18r-harness.yml", "agent4-a4-25f-harness.yml", "build-and-release.yml",
    "ci.yml", "exact-head-qualification.yml", "personal-memory-trial-windows.yml", "release-build-rehearsal.yml",
    "rig-simulator.yml", "t038-home-assistant-e2e.yml", "t038-home-rig-runtime.yml", "t038-operator-router.yml", "trial-kit.yml",
}
# Of those, the ones that others call, and who does it for every pull request.
CALLED_BY = {"_tests.yml": "ci.yml", "_stage_b_slices.yml": "exact-head-qualification.yml"}
# And the one that is not for pull requests: all that starts it, as it stands there.
ELSEWHERE = {"build-and-release.yml": """on:
  push:
    tags:
      - "v*"
  workflow_dispatch:
    inputs:
      force_full_matrix:
        description: "Byg Windows-jar + server-exes, selv hvis intet er ændret"
        type: boolean
        default: true"""}

# --- how packages are installed ------------------------------------------------------------
INSTALLER = re.compile(r"(?<![\w.])(?:pip[\d.]*|pipx|pipenv|uvx?|poetry|pdm|hatch|conda|mamba|micromamba|easy_install|ensurepip|get-pip)(?!\w)", re.I)
FLAG = "--quiet|-q|--upgrade|--disable-pip-version-check|--break-system-packages"
TOOL = r"(?:pip|build|wheel|setuptools|ruff|pyinstaller)(?:==[\d.]+)?"
LIST = r"-r (?:worker[/\\](?:%s)|%s)" % ("|".join(map(re.escape, sorted(LISTS))), "|".join(map(re.escape, sorted(OTHERS))))
INSTALL = re.compile(
    r'(?:if ! PIP_PROGRESS_BAR=off )?(?:(?:python|& "\$env:RUNNER_TEMP\\venv\\Scripts\\python\.exe") -m )?'
    rf'pip install(?: (?:{FLAG}|{LIST}|{TOOL}))+(?: >"\$log" 2>&1; then)?')
A_LIST = re.compile(r"[\w.*?\[\]$(){}-]*requirements[\w.*?\[\]$(){}-]*\.txt", re.I)

# --- where it may stand ----------------------------------------------------------------------
JOB_KEYS = {"name", "runs-on", "if", "needs", "strategy", "timeout-minutes", "permissions", "concurrency", "outputs", "env", "steps"}
STEP_KEYS = {"name", "id", "if", "shell", "env", "run"}
# The keys whose value decides where the command runs, and all the values they may have.
VALUES = {"shell": {"bash", "pwsh", "powershell"}, "runs-on": {"ubuntu-latest", "windows-latest"}}
VARIABLES = {"EXPECTED_BUILD_SHA", "KALIV_TRIAL_MUST_RUN", "PYTHONUTF8"}
BEFORE = {  # in the same run, before the installation
    '$ErrorActionPreference = "Stop"', 'python -m venv "$env:RUNNER_TEMP\\venv"', 'log="$RUNNER_TEMP/browser-use-install.log"',
    "$actual = (git rev-parse HEAD).Trim()", "$env:GITHUB_SHA = $actual",
    'if ($LASTEXITCODE -ne 0 -or $actual -ne $env:EXPECTED_BUILD_SHA) { throw "worker package checkout identity mismatch" }',
}
# What pip takes from its surroundings, and what one step leaves for the next.
SETTING = re.compile(r"PIP_(?!PROGRESS_BAR=off python -m pip install )\w*|GITHUB_ENV|GITHUB_PATH|set-env|add-path", re.I)

# --- how a workflow is started ---------------------------------------------------------------
TOP = re.compile(r"(name|run-name|on|permissions|concurrency|env|defaults|jobs):(?: .*)?")
EVENT = re.compile(r"  (push|pull_request|merge_group|workflow_dispatch|workflow_call|schedule):")
TYPES = re.compile(r"    types: \[(\w+(?:, \w+)*)\]")
PATH = re.compile(r'      - "([\w.*][\w./*-]*)"')
COVERS = {"worker/**", "worker/requirements*.txt"}

passed = failed = 0


def check(cond, msg):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(f"  {'PASS' if cond else 'FAIL'}: {msg}")


class Odd(Exception):
    """Something that is not written in the one way."""


def parts(flow: str) -> dict[str, list[str]]:
    """The lines under each key at the margin, without blank ones and those that are a comment from the start."""
    found: dict[str, list[str]] = {}
    for line in flow.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] != " ":
            key = TOP.fullmatch(line)
            if not key or key[1] in found:
                raise Odd(f"at the margin: {line[:60]!r}")
            found[key[1]] = [line]
        elif not found:
            raise Odd(f"before the first key: {line[:60]!r}")
        else:
            found[key[1]].append(line)
    if found.get("jobs", [""])[0] != "jobs:" or "on" not in found:
        raise Odd("no plain on: and jobs:")
    return found


def commands(jobs: list[str]) -> tuple[list[str], list[str]]:
    """The command lines of every plain `run:`, and all the other lines."""
    run, rest, at = [], [], 0
    while at < len(jobs):
        line, at = jobs[at], at + 1
        key = re.fullmatch(r"( +(?:- )?)run: (\S.*)", line)
        if not key:
            rest.append(line)
            continue
        below = at
        while below < len(jobs) and len(jobs[below]) - len(jobs[below].lstrip(" ")) > len(key[1]):
            below += 1
        body, at = jobs[at:below], below
        if key[2] == "|":
            whole = re.sub(r" \\\n +", " ", "\n".join(body))
            run += [one.strip(" ") for one in whole.split("\n")]
        elif body or key[2][0] in "|>\"'&*!%@`[{":
            rest += [line, *body]  # folded, quoted, or going on below: not the plain form
        else:
            run.append(key[2])
    return run, rest


def keys(lines: list[str], at: int, allowed: set[str], where: str) -> None:
    """Holds the keys at this depth to the list, and the variables under env: to theirs."""
    under = ""
    for line in lines:
        depth = len(line) - len(line.lstrip(" "))
        if depth == at:
            key = re.match(r" *([\w-]+):(.*)", line)
            if not key or key[1] not in allowed:
                raise Odd(f"{where} has {line.strip()[:60]!r}")
            under = key[1]
            if under == "env" and key[2].strip():
                raise Odd(f"{where} has variables in another way: {line.strip()[:60]!r}")
            if under in VALUES and not any(line == f"{' ' * at}{under}: {value}" for value in VALUES[under]):
                raise Odd(f"{where} has {line.strip()[:60]!r}")
        elif depth < at:
            raise Odd(f"{where} is set in another way: {line.strip()[:60]!r}")
        elif under in VALUES:
            raise Odd(f"{where} has more below {under}: {line.strip()[:60]!r}")
        elif under == "env":
            name = re.match(r" *(\w+): ", line)
            if depth != at + 2 or not name or name[1] not in VARIABLES:
                raise Odd(f"{where} has the variable {line.strip()[:60]!r}")


def place(found: dict[str, list[str]]) -> None:
    """Holds every job that installs, and the step that does it, to the one way of setting them up."""
    jobs: list[list[str]] = []
    for line in found["jobs"][1:]:
        if re.fullmatch(r"  [\w-]+:", line):
            jobs.append([])
        elif not jobs or not line.startswith("    "):
            raise Odd(f"a job in another way: {line[:60]!r}")
        else:
            jobs[-1].append(line)
    for job in jobs:
        if not any(INSTALLER.search(line) for line in job):
            continue
        for key in ("env", "defaults"):
            if key in found:
                raise Odd(f"{key}: for the whole workflow")
        for line in job:
            if setting := SETTING.search(line):
                raise Odd(f"changes how packages are installed: {setting[0]}")
        if "    steps:" not in job:
            raise Odd("a job without plain steps:")
        start = job.index("    steps:") + 1
        end = next((n for n in range(start, len(job)) if not job[n].startswith("      ")), len(job))
        keys(job[:start] + job[end:], 4, JOB_KEYS, "the job")
        steps: list[list[str]] = []
        for line in job[start:end]:
            if line.startswith("      - "):
                steps.append(["        " + line[8:]])
            elif not steps or not line.startswith("        "):
                raise Odd(f"a step in another way: {line[:60]!r}")
            else:
                steps[-1].append(line)
        for step in steps:
            if not any(INSTALLER.search(line) for line in step):
                continue
            keys(step, 8, STEP_KEYS, "the step")
            run, _ = commands(step)
            last = max((n for n, line in enumerate(run) if INSTALL.fullmatch(line)), default=-1)
            for line in run[:last + 1]:
                if line not in BEFORE and not INSTALL.fullmatch(line):
                    raise Odd(f"before the installation: {line[:100]!r}")


def installs(found: dict[str, list[str]]) -> set[str]:
    """The worker's lists that are named; Odd for an installer that is used in any other way than the one."""
    run, rest = commands(found["jobs"])
    rest += [line for key, lines in found.items() if key not in ("jobs", "on") for line in lines]
    for line in run:
        if INSTALLER.search(line) and not INSTALL.fullmatch(line):
            raise Odd(f"installs in another way: {line[:100]!r}")
    for line in rest:
        if INSTALLER.search(line):
            raise Odd(f"an installer outside a plain run: {line.strip()[:100]!r}")
    place(found)
    text = "\n".join([*run, *rest])
    names = set(A_LIST.findall(text)) - {path.rsplit("/", 1)[-1] for path in OTHERS}
    if names - LISTS:
        raise Odd(f"a list nobody knows: {sorted(names - LISTS)}")
    return {f"worker/{name}" for name in names}


def events(on: list[str]) -> dict[str, list[str]]:
    if on[0] != "on:":
        raise Odd(f"started in another way: {on[0]!r}")
    found: dict[str, list[str]] = {}
    below: list[str] | None = None  # the lines under the last event
    for line in on[1:]:
        if line.startswith("    ") and below is not None:
            below.append(line)
            continue
        event = EVENT.fullmatch(line)
        if not event or event[1] in found:
            raise Odd(f"started in another way: {line!r}")
        below = found[event[1]] = []
    return found


def pull_request(lines: list[str]) -> list[str] | None:
    """The paths it is for, or None when it is for every pull request to main."""
    seen: list[str] = []
    paths: list[str] | None = None
    for line in lines:
        types, path = TYPES.fullmatch(line), PATH.fullmatch(line)
        if path and seen and seen[-1] == "paths":
            paths.append(path[1])
            continue
        key = "types" if types else {"    branches: [main]": "branches", "    paths:": "paths"}.get(line)
        if key is None or key in seen:
            raise Odd(f"pull_request in another way: {line!r}")
        if types and not {"opened", "synchronize", "reopened"} <= set(types[1].split(", ")):
            raise Odd("not for every new commit")
        seen.append(key)
        paths = [] if key == "paths" else paths
    if paths == []:
        raise Odd("paths: with nothing below")
    return paths


def verdict(name: str, flows: dict[str, str]) -> str | None:
    """What is wrong with this workflow; '' when nothing is, and None when it does not install the worker's packages."""
    def lists(one: str, seen: tuple[str, ...] = ()) -> set[str]:
        found = parts(flows[one])
        used = installs(found)
        for line in found["jobs"]:
            if not re.match(r" +(?:- )?[\"']?uses[\"']? *:|.*[{,] *[\"']?uses[\"']? *:", line):
                continue
            plain = re.fullmatch(r" +(?:- )?uses: ([\w./@-]+)(?: +#.*)?", line)
            if not plain:
                raise Odd(f"uses in another way: {line.strip()!r}")
            called = plain[1].removeprefix("./.github/workflows/")
            if plain[1].startswith(".") and called not in flows or plain[1].lower().startswith("ternedal/modelrig/"):
                raise Odd(f"an action of our own, or a workflow that is not there: {plain[1]}")
            if called in flows and called not in seen:
                used |= lists(called, (*seen, one))
        return used
    try:
        used = lists(name)
        if not used:
            return None
        on = parts(flows[name])["on"]
        if name in ELSEWHERE:
            return "" if "\n".join(on) == ELSEWHERE[name] else "is no longer started as it is written here"
        when = events(on)
        if "pull_request" not in when:
            caller = CALLED_BY.get(name)
            if set(when) != {"workflow_call"} or caller not in flows:
                return "installs the packages, and no pull request starts it"
            other = parts(flows[caller])
            if "pull_request" not in events(other["on"]) or f"    uses: ./.github/workflows/{name}" not in other["jobs"]:
                return f"is no longer called by {caller} for pull requests"
            return verdict(caller, flows) and f"is called by {caller}, which {verdict(caller, flows)}"
        paths = pull_request(when["pull_request"])
    except Odd as why:
        return f"not the one way: {why}"
    missing = [] if paths is None else [one for one in sorted(used) if not {one, *COVERS} & set(paths)]
    return f"does not run for {missing}" if missing else ""


# --- the rule, tried with what it has to see ----------------------------------------------
GOOD = """name: x
on:
  pull_request:
    types: [opened, synchronize, reopened, closed]
    branches: [main]
    paths:
      - "worker/app/x.py"
      - "worker/requirements.txt"
  workflow_dispatch:

jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: a/b@c
      - name: Install
        run: pip install -q -r worker/requirements.txt --break-system-packages
      - run: python3 tests/x.py
"""
LINE = '      - "worker/requirements.txt"\n'
BARE = GOOD.replace(LINE, "")
NOT_RUN = "does not run for ['worker/requirements.txt']"
COMMAND = "pip install -q -r worker/requirements.txt --break-system-packages"


def said(flow: str, **others: str) -> str | None:
    return verdict("x.yml", {"x.yml": flow, **{f"{name}.yml": text for name, text in others.items()}})


def odd(flow: str, **others: str) -> bool:
    return (said(flow, **others) or "").startswith("not the one way")


def block(*lines: str, mark: str = "|") -> str:
    return mark + "".join(f"\n          {line}" for line in lines)


check(said(GOOD) == "", "a workflow that has the list in its paths is good")
check(said(BARE) == NOT_RUN, "one that leaves it out is seen")
check(said(BARE.replace("-r worker/requirements.txt", "ruff==1.2")) is None, "one that installs a tool alone is none of ours")
for path in sorted(COVERS):
    check(said(GOOD.replace(LINE, f'      - "{path}"\n')) == "", f"{path} takes it in")
for path in ("worker/*", "**/requirements.txt", "worker/app/**", "requirements.txt"):
    check(said(GOOD.replace(LINE, f'      - "{path}"\n')), f"{path} is not one of the forms that are known to")
for what, command in {
    "in a block": block('$ErrorActionPreference = "Stop"', COMMAND),
    "over two lines": block("python -m pip install -q \\", "  -r worker/requirements.txt"),
    "by the Python of a venv": block('& "$env:RUNNER_TEMP\\venv\\Scripts\\python.exe" -m pip install -r worker\\requirements.txt'),
    "by a script that is given the list": "python scripts/setup.py --list worker/requirements.txt",
}.items():
    check(said(BARE.replace(COMMAND, command)) == NOT_RUN, f"installed {what}: seen")
check(said(BARE.replace(COMMAND, "pip install -r worker/requirements.txt -r worker/requirements-release-voice.txt")) ==
      "does not run for ['worker/requirements-release-voice.txt', 'worker/requirements.txt']", "each list is looked for")
for what, command in {
    "by name": "pip install fastapi==0.169.1",
    "from a variable": 'pip install -r "$LIST"',
    "from a variable, the long way": 'pip install --requirement="$LIST"',
    "from an expression": "pip install -r ${{ vars.LIST }}",
    "by name after a tool, on one line": "pip install wheel && pip install fastapi",
    "by name after a tool, on two lines": block("pip install wheel", "pip install fastapi"),
    "by name after a semicolon": "pip install wheel; pip install fastapi",
    "folded": block("pip install", "fastapi", mark=">"),
    "folded, after a tool": block("pip install wheel", "fastapi", mark=">-"),
    "on a line that goes on below": "pip install wheel\n          fastapi",
    "in quotes": '"pip install wheel"',
    "under an anchor": "&again pip install wheel",
    "over two lines in PowerShell": block("python -m pip install wheel `", "fastapi"),
    "over two lines, by name": block("pip install wheel \\", "  fastapi"),
    "with a break between the program and its word": block("python -m pip \\", "  install fastapi"),
    "through xargs": "echo fastapi | xargs pip install",
    "behind a # that is no comment": "echo a#b; pip install fastapi",
    "from the worker's folder": "pip install -r requirements.txt\n        working-directory: worker",
    "after a cd": "cd worker && pip install -r ./requirements.txt",
    "as a folder": "pip install ./worker",
    "editable": "pip install -e worker",
    "from a pattern": "pip install -r worker/requirements*.txt",
    "from a list that is not there": "pip install -r worker/requirements-new.txt",
    "by another version": "pip3.13 install fastapi",
    "by uv": "uv pip sync worker/requirements.txt",
    "by pipx": "pipx install fastapi",
    "inside Python": "python -c \"import subprocess; subprocess.run(['pip', 'install', 'fastapi'])\"",
}.items():
    check(odd(BARE.replace(COMMAND, command)), f"installed {what}: a fault")
STEP = "      - name: Install\n        run: " + COMMAND + "\n"
for what, step in {
    "a step on one line": "      - {run: pip install wheel}\n",
    "a quoted key": '      - "run": pip install wheel\n',
    "a command below its key": "      - run:\n          pip install wheel\n",
    "an input of an action": "      - uses: a/b@c\n        with:\n          pip-install: fastapi\n",
    "an action of our own": "      - uses: ./tools/setup\n",
    "an action of our own, quoted": '      - uses: "./tools/setup"\n',
    "an action of our own, by its whole name": "      - uses: Ternedal/ModelRig/tools/setup@main\n",
    "an action below its key": "      - uses:\n          ./tools/setup\n",
}.items():
    check(odd(BARE.replace(STEP, step)), f"{what}: a fault")
check(odd(BARE.replace("jobs:", "env:\n  HOW: pip install\njobs:")), "an installer in a variable: a fault")

for what, context in {
    "pip's own variable on the step": STEP.replace("        run:", "        env:\n          PIP_REQUIREMENT: worker/extra.txt\n        run:"),
    "a variable nobody knows on the step": STEP.replace("        run:", "        env:\n          HOME: /tmp/x\n        run:"),
    "variables from an expression": STEP.replace("        run:", "        env: ${{ fromJSON(vars.X) }}\n        run:"),
    "another folder for the step": STEP + "        working-directory: bodyrig\n",
    "another folder before it": STEP.replace("run: " + COMMAND, "run: " + block("cd bodyrig", COMMAND)),
    "a variable before it": STEP.replace("run: " + COMMAND, "run: " + block("export PIP_REQUIREMENT=worker/extra.txt", COMMAND)),
    "a setting left by a step before": "      - run: echo PIP_REQUIREMENT=worker/extra.txt >> x\n" + STEP,
    "a variable left by a step before": '      - run: cat x >> "$GITHUB_ENV"\n' + STEP,
    "pip's own file": "      - run: cp x ~/.config/pip/pip.conf\n" + STEP,
}.items():
    check(context != STEP and odd(GOOD.replace(STEP, context)), f"{what}: a fault")
for what, job in {
    "a variable on the job": "    env:\n      PIP_REQUIREMENT: worker/extra.txt\n",
    "a folder for the job": "    defaults:\n      run:\n        working-directory: bodyrig\n",
    "a container": "    container: python:3\n",
}.items():
    check(odd(GOOD.replace("    steps:\n", job + "    steps:\n")), f"{what}: a fault")
    check(odd(GOOD + job), f"{what}, below the steps: a fault")
check(odd(GOOD.replace("jobs:", "env:\n  PIP_REQUIREMENT: worker/extra.txt\njobs:")), "a variable for the whole workflow: a fault")
check(odd(GOOD.replace("jobs:", "defaults:\n  run:\n    working-directory: bodyrig\njobs:")), "a folder for the whole workflow: a fault")

SHELL = "        shell: bash\n"
check(said(GOOD.replace(STEP, STEP + SHELL)) == "", "a shell by its name is good")
for what, line in {
    "a shell of one's own": "        shell: bash -c 'cd bodyrig && bash {0}'\n",
    "a shell with options": "        shell: bash -l {0}\n",
    "a shell from an expression": "        shell: ${{ matrix.shell }}\n",
    "a shell in quotes": '        shell: "bash"\n',
    "a folded shell": "        shell: >-\n          bash\n",
    "a shell that goes on below": "        shell: bash\n          -c x {0}\n",
    "a shell below its key": "        shell:\n          bash\n",
    "another shell by its name": "        shell: python\n",
}.items():
    check(odd(GOOD.replace(STEP, STEP + line)), f"{what}: a fault")
for where in ("self-hosted", "[self-hosted, windows]", "${{ vars.RUNNER }}"):
    check(odd(GOOD.replace("runs-on: ubuntu-latest", f"runs-on: {where}")), f"on {where}: a fault")

CALLED = GOOD.replace(GOOD[GOOD.index("on:"):GOOD.index("jobs:")], "on:\n  workflow_call:\n")
CALLS = BARE[:BARE.index("    runs-on:")] + "    uses: ./.github/workflows/y.yml\n"
check(said(CALLS, y=CALLED) == NOT_RUN, "one that calls a workflow that installs them is seen")
check(odd(CALLS), "and one that calls a workflow that is not there")
check(verdict("y.yml", {"y.yml": CALLED}) == "installs the packages, and no pull request starts it", "one that is only called, and by nobody that is written here, is a fault")
REUSED, CI = "_tests.yml", CALLS.replace("y.yml", "_tests.yml")
FULL = CI.replace("      - \"worker/app/x.py\"\n", "      - \"worker/**\"\n")
check(verdict(REUSED, {REUSED: CALLED, "ci.yml": FULL}) == "", "one that its caller runs for each change of the packages is good")
check("which does not run for" in (verdict(REUSED, {REUSED: CALLED, "ci.yml": CI}) or ""), "but not when the caller leaves them out")
for what, caller in {"no longer calls it": GOOD, "is not for pull requests": FULL.replace(FULL[FULL.index("on:"):FULL.index("jobs:")], "on:\n  push:\n")}.items():
    check(verdict(REUSED, {REUSED: CALLED, "ci.yml": caller}) == "is no longer called by ci.yml for pull requests", f"nor when the caller {what}")
check(verdict(REUSED, {REUSED: CALLED}), "nor when it is gone")

PATHS = '    paths:\n      - "worker/app/x.py"\n' + LINE
ON = GOOD[GOOD.index("on:"):GOOD.index("jobs:")]
for what, on in {
    "a negative path after a good one": ON.replace(LINE, '      - "worker/**"\n      - "!worker/requirements.txt"\n'),
    "paths-ignore": ON.replace("    paths:", "    paths-ignore:"),
    "paths on one line": ON.replace(PATHS, '    paths: ["worker/requirements.txt"]\n'),
    "paths twice": ON.replace(PATHS, PATHS + '    paths:\n      - "worker/app/x.py"\n'),
    "paths with nothing below": ON.replace(PATHS, "    paths:\n"),
    "a path without quotes": ON.replace(LINE, "      - worker/requirements.txt\n"),
    "types without new commits": ON.replace("opened, synchronize, reopened, closed", "opened"),
    "another branch": ON.replace("[main]", "[next]"),
    "a branch whose name begins as main does": ON.replace("[main]", "[main-]"),
    "branches as a list": ON.replace("    branches: [main]\n", "    branches:\n      - main\n"),
    "branches-ignore": ON.replace("    branches: [main]", "    branches-ignore: [main]"),
    "a key nobody knows": ON.replace("    branches: [main]\n", "    branches: [main]\n    labels: [x]\n"),
    "filters set further in": ON.replace("\n    ", "\n      "),
    "paths set further in": ON.replace("    paths:", "      paths:"),
    "the whole on one line": 'on: {pull_request: {paths: ["worker/app/x.py"]}}\n',
    "events on one line": "on: [push, pull_request]\n",
    "pull_request on one line": 'on:\n  pull_request: {paths: ["worker/app/x.py"]}\n',
    "pull_request twice": ON + "  pull_request:\n",
    "pull_request_target": ON.replace("  pull_request:", "  pull_request_target:"),
    "on: in quotes": ON.replace("on:", '"on":', 1),
    "on: twice": ON + ON,
    "an anchor": ON.replace("  pull_request:", "  pull_request: &a"),
}.items():
    check(on != ON and odd(GOOD.replace(ON, on)), f"{what}: a fault")
check(odd(GOOD + "on:\n  push:\n"), "on: once more after the jobs: a fault")
check(said(GOOD.replace(PATHS, "")) == "", "without paths it runs each time")
check(said(GOOD.replace(ON, "on:\n  push:\n")) == "installs the packages, and no pull request starts it", "pushes alone are not each pull request")
check(said(GOOD.replace(ON, "on:\n  workflow_call:\n  push:\n")) == "installs the packages, and no pull request starts it", "nor are pushes and a caller")

# --- every workflow there is ---------------------------------------------------------------
files = [path for path in sorted((ROOT / ".github/workflows").iterdir()) if path.is_file()]
check(all(path.suffix in (".yml", ".yaml") for path in files), "there is nothing but workflows in the folder")
flows = {path.name: path.read_text(encoding="utf-8") for path in files}
verdicts = {name: verdict(name, flows) for name in flows}
for name, why in verdicts.items():
    if why is not None:
        check(not why, f"{name}: {why or ('started by a tag' if name in ELSEWHERE else f'runs when its packages change{(", by " + CALLED_BY[name]) if name in CALLED_BY else ""}')}")
there = {name for name, why in verdicts.items() if why is not None}
check(there == KNOWN, f"the workflows that install the packages are the {len(KNOWN)} that are written here"
      + "".join(f"; {name} is {what}" for what, names in (("new", there - KNOWN), ("gone", KNOWN - there)) for name in sorted(names)))

print(f"\n===== DEPENDENCY TRIGGERS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
