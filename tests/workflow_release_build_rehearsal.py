#!/usr/bin/env python3
"""The release rehearsal builds what the release builds, and can release nothing.

release-build-rehearsal.yml runs the build steps of build-and-release.yml on pull requests and
main. It is worth something only while the two are the same. So this does not look for known
mistakes. It builds the whole rehearsal file from the release workflow and the few differences
written here, and the file must be exactly that. An env, a default, a condition, a path or a
step that is not written here fails, whatever it is called (#2713 review 6499201653).

PyYAML is not in the test environment, so the release is read by a small reader that knows one
layout and refuses everything else, instead of reading past it: unknown keys on workflow and
job level (such as env and defaults, which would change what the steps do), other indentation,
tabs. Only blank lines, comments outside the steps' commands and the version note after a pinned
action are ignored.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
PATHS = (  # everything the rehearsed steps build from
    "VERSION", "android/**", "backend/**", "bodyrig/**", "desktop/**", "worker/**",
    "scripts/stamp_build_identity.py", "scripts/verify_frozen_voice_package.py", "scripts/version_tool.py",
    ".github/workflows/build-and-release.yml", ".github/workflows/release-build-rehearsal.yml")
UPLOAD = "Upload straight to the release"
JOBS = (  # rehearsal job, release job, its runner, how many steps it has, the steps left out
    ("rehearse-android-release", "android-build", "ubuntu-latest", 9, (
        "Unit tests (JVM)", "Build release APK",
        "Verify the release APK (signed, right package + version, not debuggable)",
        "Name APK with the release tag", UPLOAD)),
    ("rehearse-desktop-jar", "desktop-build", "windows-latest", 5, (UPLOAD,)),
    ("rehearse-windows-exes", "server-binaries", "windows-latest", 9, (UPLOAD,)),
)
TAG_VERSION = '$expected = $env:GITHUB_REF_NAME.TrimStart("v")'
FILE_VERSION = "$expected = (Get-Content VERSION -Raw).Trim()"
CHECKOUT = "      - uses: actions/checkout@"
HEAD = """name: release-build-rehearsal
on:
  push:
    branches: [main]
    paths:
{paths}
  pull_request:
    branches: [main]
    paths:
{paths}
permissions:
  contents: read
concurrency:
  group: release-build-rehearsal-${{{{ github.event.pull_request.number || github.sha }}}}
  cancel-in-progress: true
jobs:
  rehearse-version:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
{checkout}
      - name: Version sites agree with VERSION
        run: python3 scripts/version_tool.py check --tag "v$(tr -d '[:space:]' < VERSION)"
"""
ANDROID_RELEASE_VARIANT = """      - name: Release variant, unsigned and unpackaged
        working-directory: android
        run: |
          echo "sdk.dir=${ANDROID_HOME:-$ANDROID_SDK_ROOT}" > local.properties
          ./gradlew :app:compileReleaseKotlin :app:processReleaseResources :app:mergeDexRelease :app:lintVitalRelease --no-daemon --console=plain"""
WORKFLOW_KEYS = {"name", "on", "permissions", "jobs"}
JOB_KEYS = {"needs", "if", "runs-on", "outputs", "steps", "uses"}
FORBIDDEN = re.compile(r"\bgh\b|secrets|github\.token|GITHUB_TOKEN|attest|upload|git push|assembleRelease|bundleRelease|packageRelease", re.I)


class Unknown(Exception):
    """Something in the release workflow that this reader does not know. Look at it by hand."""


def live(text: str) -> str:
    """Without comments, except inside a step: there they can be part of a command."""
    lines = [re.sub(r"(uses: \S+@[0-9a-f]{40}) # v\S+$", r"\1", line.rstrip()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip() and not re.match(r" {0,9}#", line)) + "\n"


def key(line: str) -> str:
    found = re.match(r" *([\w-]+):( |$)", line)
    if not found:
        raise Unknown(f"not a plain key: {line!r}")
    return found.group(1)


def step_name(step: str) -> str:
    found = re.match(r"      - name: (.*)", step)
    return found.group(1) if found else step.splitlines()[0].strip()


def release_jobs(text: str) -> dict[str, tuple[dict[str, str], list[str]]]:
    """job -> (its keys, its steps). Raises Unknown on anything outside the one known layout."""
    if "\t" in text:
        raise Unknown("a tab")
    lines = live(text).splitlines()
    top = [key(line) for line in lines if not line.startswith(" ")]
    if set(top) != WORKFLOW_KEYS or len(top) != len(set(top)) or top[-1] != "jobs":
        raise Unknown(f"workflow keys: {top}")
    out: dict[str, tuple[dict[str, str], list[str]]] = {}
    keys: dict[str, str] = {}
    steps: list[str] = []
    section = ""
    for line in lines[lines.index("jobs:") + 1:]:
        indent = len(line) - len(line.lstrip(" "))
        if indent == 2:
            if not line.endswith(":") or key(line) in out:
                raise Unknown(f"job: {line!r}")
            keys, steps, section = {}, [], ""
            out[key(line)] = (keys, steps)
        elif indent == 4:
            section = key(line)
            if section not in JOB_KEYS or section in keys or (section == "steps" and line != "    steps:"):
                raise Unknown(f"job key: {line!r}")
            keys[section] = line.split(":", 1)[1].strip()
        elif section == "steps" and indent == 6 and line.startswith("      - "):
            steps.append(line)
        elif section == "steps" and indent >= 8 and steps:
            steps[-1] += "\n" + line
        elif section == "outputs" and indent == 6:
            continue
        else:
            raise Unknown(f"layout: {line!r}")
    return out


def expected(release: str) -> str:
    """The whole rehearsal, without comments, as it follows from the release."""
    jobs = release_jobs(release)
    parts = []
    checkouts = set()
    for name, source, runner, count, left_out in JOBS:
        if source not in jobs:
            raise Unknown(f"the release has no job {source}")
        keys, steps = jobs[source]
        if keys.get("runs-on") != runner or len(steps) != count:
            raise Unknown(f"{source}: runs on {keys.get('runs-on')} with {len(steps)} steps")
        names = [step_name(step) for step in steps]
        if any(names.count(step) != 1 for step in left_out):
            raise Unknown(f"{source}: the steps left out are not each there once: {names}")
        kept = [step for step in steps if step_name(step) not in left_out]
        checkouts.add(kept[0])
        if source == "server-binaries":
            if sum(step.count(TAG_VERSION) for step in kept) != 1 or sum(step.count("GITHUB_REF") for step in kept) != 1:
                raise Unknown(f"{source}: the tag is used in another way")
            kept = [step.replace(TAG_VERSION, FILE_VERSION) for step in kept]
        if source == "android-build":
            kept.append(ANDROID_RELEASE_VARIANT)
        parts.append(f"  {name}:\n    runs-on: {runner}\n    timeout-minutes: 45\n    steps:\n" + "\n".join(kept) + "\n")
    if len(checkouts) != 1 or not next(iter(checkouts)).startswith(CHECKOUT):
        raise Unknown(f"checkout: {checkouts}")
    for script in set(re.findall(r"scripts/\w+\.py", "".join(parts))):
        if script not in PATHS:
            raise Unknown(f"the build uses {script}, which PATHS does not watch")
    paths = "\n".join(f'      - "{path}"' for path in PATHS)
    return HEAD.format(paths=paths, checkout=checkouts.pop()) + "".join(parts)


def problems(release: str, rehearsal: str) -> list[str]:
    try:
        want = expected(release)
    except Unknown as exc:
        return [f"the release workflow has something new: {exc}"]
    found = []
    hit = FORBIDDEN.search(re.sub(r"^ *#.*$", "", want, flags=re.M))
    if hit:
        found.append(f"a rehearsed step can sign, upload or publish: {hit.group(0)}")
    got = live(rehearsal)
    if "\t" in rehearsal or got != want:
        a, b = want.splitlines(), got.splitlines()
        at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        found.append(f"line {at + 1} without comments: expected {a[at:at + 1]}, found {b[at:at + 1]}")
    return found


def main() -> None:
    release = (WORKFLOWS / "build-and-release.yml").read_text(encoding="utf-8")
    rehearsal = (WORKFLOWS / "release-build-rehearsal.yml").read_text(encoding="utf-8")
    assert problems(release, rehearsal) == [], problems(release, rehearsal)
    assert problems(release + "\n# a comment\n", "# a comment\n" + rehearsal) == [], "comments are not a difference"

    caught = 0

    def refuse(name: str, their: str, our: str) -> None:
        nonlocal caught
        assert (their, our) != (release, rehearsal), f"the mutation changes nothing: {name}"
        assert problems(their, our), f"not caught: {name}"
        caught += 1

    def swap(text: str, old: str, new: str) -> str:
        assert old in text, f"the mutation no longer fits: {old}"
        return text.replace(old, new, 1)

    # Settings that change what every step does, on each level of each file.
    settings = {
        "env": "env:\n{i}  GRADLE_OPTS: -Dx=1\n", "defaults": "defaults:\n{i}  run:\n{i}    shell: sh\n",
        "if": "if: false\n", "continue-on-error": "continue-on-error: true\n", "permissions": "permissions:\n{i}  contents: write\n",
        "strategy": "strategy:\n{i}  matrix:\n{i}    os: [a]\n", "container": "container: ubuntu:20.04\n",
        "services": "services:\n{i}  x:\n{i}    image: y\n", "environment": "environment: production\n", "a quoted key": '"env":\n{i}  A: b\n',
        "a flow mapping": "env: {{A: b}}\n", "an unknown key": "something-new: 1\n",
    }
    ours = [name for name, *_ in JOBS] + ["rehearse-version"]
    theirs = [source for _, source, *_ in JOBS]
    for what, block in settings.items():
        for job in ours:
            refuse(f"rehearsal job {job}: {what}", release, swap(rehearsal, f"\n  {job}:\n", f"\n  {job}:\n    " + block.format(i="    ")))
        for job in theirs:
            if what != "if":  # the release's own jobs may have a condition
                refuse(f"release job {job}: {what}", swap(release, f"\n  {job}:\n", f"\n  {job}:\n    " + block.format(i="    ")), rehearsal)
        refuse(f"rehearsal workflow: {what}", release, swap(rehearsal, "\njobs:\n", "\n" + block.format(i="") + "jobs:\n"))
        refuse(f"release workflow: {what}", swap(release, "\njobs:\n", "\n" + block.format(i="") + "jobs:\n"), rehearsal)

    # Settings on a single step, in the version job and the Android step too.
    for step in ("Version sites agree with VERSION", "Release variant, unsigned and unpackaged", "Build updater exe", "Install platform + build-tools"):
        for line in ("if: false", "continue-on-error: true", "shell: bash {0} || true", "env: {A: b}", "timeout-minutes: 1"):
            refuse(f"{step}: {line}", release, swap(rehearsal, f"- name: {step}\n", f"- name: {step}\n        {line}\n"))
    for line in ("if: false", "continue-on-error: true", "env: {A: b}"):
        refuse(f"release step: {line}", swap(release, "- name: Build updater exe\n", f"- name: Build updater exe\n        {line}\n"), rehearsal)

    # Every watched path, in each trigger; and the triggers themselves.
    push, pull = rehearsal.split("  pull_request:\n", 1)
    for path in PATHS:
        entry = f'      - "{path}"\n'
        refuse(f"push no longer watches {path}", release, swap(push, entry, "") + "  pull_request:\n" + pull)
        refuse(f"pull_request no longer watches {path}", release, push + "  pull_request:\n" + swap(pull, entry, ""))
    refuse("only drafts are ready", release, swap(rehearsal, "  pull_request:\n", "  pull_request:\n    types: [closed]\n"))
    refuse("another trigger", release, swap(rehearsal, "  pull_request:\n", "  pull_request_target:\n"))
    refuse("paths are ignored instead", release, rehearsal.replace("    paths:\n", "    paths-ignore:\n"))

    java, variant = 'java-version: "21"', ":app:mergeDexRelease :app:lintVitalRelease"
    for name, their, our in (
        ("the release builds the worker with another flag", swap(release, "--collect-all av ", "--collect-all avx "), rehearsal),
        ("the release gets a new build step", swap(release, "      - name: Locate the packaged jar\n", "      - name: New\n        run: 'true'\n      - name: Locate the packaged jar\n"), rehearsal),
        ("the release uses another Java", release.replace(java, 'java-version: "25"'), rehearsal),
        ("both use another script that no path watches", release.replace("stamp_build_identity", "stamp_other"), rehearsal.replace("stamp_build_identity", "stamp_other")),
        ("the release renames a step that is left out", swap(release, "- name: Build release APK\n", "- name: Build APK\n"), rehearsal),
        ("the release indents its steps differently", swap(release, "      - name: Build updater exe\n", "       - name: Build updater exe\n"), rehearsal),
        ("the release indents a job differently", swap(release, "\n  server-binaries:\n", "\n   server-binaries:\n"), rehearsal),
        ("a with field here", release, swap(rehearsal, java, 'java-version: "25"')),
        ("a new with field here", release, swap(rehearsal, java, java + "\n          cache: gradle")),
        ("other indentation here", release, swap(rehearsal, "      - name: Build updater exe\n", "       - name: Build updater exe\n")),
        ("a tab here", release, swap(rehearsal, "\njobs:\n", "\njobs:\t\n")),
        ("the smoke test is weaker here", release, swap(rehearsal, "$sh.version -ne $expected", "$false")),
        ("the release variant is not linted", release, swap(rehearsal, variant, ":app:mergeDexRelease")),
        ("the release variant's failure is hidden", release, swap(rehearsal, variant + " --no-daemon --console=plain", variant + " --no-daemon --console=plain || true")),
        ("the rehearsal signs an APK", release, swap(rehearsal, variant, variant + " :app:assembleRelease")),
        ("a comment ends a command early", release, swap(rehearsal, 'echo "Found: $jar"', '#echo "Found: $jar"')),
        ("a comment differs inside a command", release, swap(rehearsal, "          # Dead Ollama URL on purpose", "          # Live Ollama URL on purpose")),
        ("the version check checks nothing", release, swap(rehearsal, 'check --tag "v$(tr', '--help "v$(tr')),
        ("the version job uploads", release, swap(rehearsal, "run: python3 scripts/version_tool.py", "run: gh release upload v1 x; python3 scripts/version_tool.py")),
        ("the release uploads in a build step", swap(release, "run: go build -o ../modelrig-updater", "run: gh release upload v1 x; go build -o ../modelrig-updater"),
         swap(rehearsal, "run: go build -o ../modelrig-updater", "run: gh release upload v1 x; go build -o ../modelrig-updater")),
        ("the rehearsal may write", release, swap(rehearsal, "contents: read", "contents: write")),
        ("another runner", release, swap(rehearsal, "    runs-on: windows-latest", "    runs-on: ubuntu-latest")),
        ("a job more", release, rehearsal + "  extra:\n    runs-on: ubuntu-latest\n    steps:\n      - run: 'true'\n"),
        ("a job less", release, rehearsal[:rehearsal.index("\n  rehearse-windows-exes:\n") + 1]),
    ):
        refuse(name, their, our)
    print(f"release rehearsal: exactly what follows from the release, and it can publish nothing; {caught} mutations caught")


if __name__ == "__main__":
    sys.exit(main())
