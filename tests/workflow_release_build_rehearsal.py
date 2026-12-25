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
tabs. A job that calls another workflow may pass it inputs (`with`); a job with steps of its
own may not, and no rehearsed job is such a job: their keys are pinned whole below. Commands are compared character by character, blank lines and comments included. Ignored
are only blank lines and comments outside them, and the version note after a pinned action.

The two steps that cannot be copied, the version check and the Android release build, are
derived from the release's own by one written replacement. If the release changes them, the
rehearsal must follow or the replacement no longer fits; both fail here (review 6499758906).
The two steps that are left out but run before a rehearsed one, the tag guard and the Android
unit tests, are pinned whole (review 6500185075).

Not covered, because it does not change what the rehearsed steps build: the release's triggers
and permissions, and its other jobs (server-tests, ensure-draft-release, determine-matrix,
release). What the rehearsed jobs need and when they run is pinned below, so a change is seen.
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
UNIT_TESTS = """      - name: Unit tests (JVM)
        working-directory: android
        run: |
          echo "sdk.dir=${ANDROID_HOME:-$ANDROID_SDK_ROOT}" > local.properties
          ./gradlew :app:testDebugUnitTest --no-daemon --console=plain"""
TAG_GUARD = r'''      - name: Refuse anything but a release tag
        env:
          REF_TYPE: ${{ github.ref_type }}
          REF_NAME: ${{ github.ref_name }}
        run: |
          if [ "$REF_TYPE" != "tag" ]; then
            echo "::error::build-and-release runs only on a release tag; this run is on $REF_TYPE '$REF_NAME'. Nothing was built or published."
            exit 1
          fi
          if ! [[ "$REF_NAME" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
            echo "::error::tag '$REF_NAME' is not a release tag (vX.Y.Z). Nothing was built or published."
            exit 1
          fi
          echo "release tag $REF_NAME"'''
JOBS = (  # rehearsal job, release job, all its keys, how many steps it has, the steps left out at the end
    ("rehearse-version", "version-check", {"runs-on": "ubuntu-latest", "steps": ""}, 3, ()),
    ("rehearse-android-release", "android-build",
     {"needs": "[server-tests, ensure-draft-release]", "runs-on": "ubuntu-latest", "steps": ""}, 9, (
         "Verify the release APK (signed, right package + version, not debuggable)",
         "Name APK with the release tag", UPLOAD)),
    ("rehearse-desktop-jar", "desktop-build",
     {"needs": "[server-tests, determine-matrix, ensure-draft-release]",
      "if": "needs.determine-matrix.outputs.build_desktop == 'true'", "runs-on": "windows-latest", "steps": ""}, 5, (UPLOAD,)),
    ("rehearse-windows-exes", "server-binaries",
     {"needs": "[determine-matrix, server-tests, ensure-draft-release]",
      "if": "needs.determine-matrix.outputs.server_bins == 'true'", "runs-on": "windows-latest", "steps": ""}, 9, (UPLOAD,)),
)
TIMEOUT = {"rehearse-version": 10}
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
"""
REPLACED = {  # release job -> (step, what is replaced in it), each text exactly once
    "version-check": ("Version sites and tag match VERSION", (
        ("        env:\n          REF_NAME: ${{ github.ref_name }}\n", ""),
        ('"$REF_NAME"', '"v$(tr -d \'[:space:]\' < VERSION)"'))),
    "android-build": ("Build release APK", (
        ("- name: Build release APK\n", "- name: Release variant, unsigned and unpackaged\n"),
        (" :app:assembleRelease ", " :app:compileReleaseKotlin :app:processReleaseResources :app:mergeDexRelease :app:lintVitalRelease "))),
    "server-binaries": ("Smoke test both exes on the real Windows runner", ((TAG_VERSION, FILE_VERSION),)),
}
WORKFLOW_KEYS = {"name", "on", "permissions", "jobs"}
JOB_KEYS = {"needs", "if", "runs-on", "outputs", "steps", "uses", "with"}
FORBIDDEN = re.compile(r"\bgh\b|secrets|github\.token|GITHUB_TOKEN|attest|upload|git push|assembleRelease|bundleRelease|packageRelease", re.I)


class Unknown(Exception):
    """Something in the release workflow that this reader does not know. Look at it by hand."""


def live(text: str) -> str:
    """Without comments and blank lines, except in a command: there both can change what runs.
    A command stands ten spaces in; a blank line belongs to it when the next line does."""
    kept: list[str] = []
    blank: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            blank.append(line)
            continue
        inside = line.startswith(" " * 10)
        if inside:
            kept += blank
        blank = []
        if inside or not line.lstrip().startswith("#"):
            kept.append(re.sub(r"^( {6}- | {8})(uses: \S+@[0-9a-f]{40}) # v\S+$", r"\1\2", line))
    return "\n".join(kept) + "\n"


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
    lines = live(text).removesuffix("\n").split("\n")
    top = [key(line) for line in lines if line.strip() and not line.startswith(" ")]
    if set(top) != WORKFLOW_KEYS or len(top) != len(set(top)) or top[-1] != "jobs":
        raise Unknown(f"workflow keys: {top}")
    out: dict[str, tuple[dict[str, str], list[str]]] = {}
    keys: dict[str, str] = {}
    steps: list[str] = []
    section = ""
    for line in lines[lines.index("jobs:") + 1:]:
        indent = len(line) - len(line.lstrip(" "))
        if not line.strip() and section == "steps" and steps:
            steps[-1] += "\n" + line  # live() keeps a blank line only inside a command
        elif indent == 2:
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
        elif section in ("outputs", "with") and indent == 6:
            continue
        else:
            raise Unknown(f"layout: {line!r}")
    for name, (have, _) in out.items():
        if "with" in have and "uses" not in have:  # inputs go to a called workflow, never to steps
            raise Unknown(f"{name}: with, but it calls no workflow")
    return out


def expected(release: str) -> str:
    """The whole rehearsal, without comments, as it follows from the release."""
    jobs = release_jobs(release)
    parts = []
    checkouts = set()
    for name, source, keys, count, left_out in JOBS:
        if source not in jobs:
            raise Unknown(f"the release has no job {source}")
        have, steps = jobs[source]
        if have != keys or len(steps) != count:
            raise Unknown(f"{source}: {have} with {len(steps)} steps")
        names = [step_name(step) for step in steps]
        if len(set(names)) != len(names) or tuple(names[len(names) - len(left_out):]) != left_out:
            raise Unknown(f"{source}: the steps left out are not its last ones: {names}")
        kept = steps[:len(steps) - len(left_out)]
        if source == "android-build":
            if UNIT_TESTS not in kept:  # it runs before the build, so it could change it
                raise Unknown(f"{source}: the unit test step is not the known one")
            kept.remove(UNIT_TESTS)
        if source == "version-check":
            if kept[0] != TAG_GUARD:  # it runs before the version check, so it could change it
                raise Unknown(f"{source}: the first step is not the known tag guard")
            kept = kept[1:]
        if source in REPLACED:
            target, changes = REPLACED[source]
            at = [step_name(step) for step in kept].index(target) if target in names else -1
            if at < 0:
                raise Unknown(f"{source}: no step {target}")
            for old, new in changes:
                if kept[at].count(old) != 1:
                    raise Unknown(f"{source}, {target}: {old.strip()!r} is not there once")
                kept[at] = kept[at].replace(old, new)
        if any(re.search(r"GITHUB_REF|github\.(ref|event)|REF_NAME", step) for step in kept):
            raise Unknown(f"{source}: the tag is used in another way")
        first = kept[0] if kept[0].startswith(CHECKOUT) else f"{source}: {kept[0]}"
        checkouts.add(first)
        parts.append(f"  {name}:\n    runs-on: {keys['runs-on']}\n    timeout-minutes: {TIMEOUT.get(name, 45)}\n    steps:\n" + "\n".join(kept) + "\n")
    if len(checkouts) != 1 or not next(iter(checkouts)).startswith(CHECKOUT):
        raise Unknown(f"checkout: {checkouts}")
    for script in set(re.findall(r"scripts/[\w/-]+\.\w+", "".join(parts))):
        if script not in PATHS:
            raise Unknown(f"the build uses {script}, which PATHS does not watch")
    paths = "\n".join(f'      - "{path}"' for path in PATHS)
    return HEAD.format(paths=paths) + "".join(parts)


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
        a, b = want.split("\n"), got.split("\n")
        at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        found.append(f"line {at + 1} without comments: expected {a[at:at + 1]}, found {b[at:at + 1]}")
    return found


def main() -> None:
    release = (WORKFLOWS / "build-and-release.yml").read_text(encoding="utf-8")
    rehearsal = (WORKFLOWS / "release-build-rehearsal.yml").read_text(encoding="utf-8")
    assert problems(release, rehearsal) == [], problems(release, rehearsal)
    assert problems(release + "\n# a comment\n", "# a comment\n\n" + rehearsal) == [], "comments outside the commands are not a difference"
    both = [text.replace('java-version: "21"', 'java-version: "25"') for text in (release, rehearsal)]
    assert problems(*both) == [], "a change made on both sides is accepted"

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
        "with": "with:\n{i}  a: b\n",
    }
    ours = [name for name, *_ in JOBS]
    theirs = {source: keys for _, source, keys, *_ in JOBS}
    for what, block in settings.items():
        for job in ours:
            refuse(f"rehearsal job {job}: {what}", release, swap(rehearsal, f"\n  {job}:\n", f"\n  {job}:\n    " + block.format(i="    ")))
        for job, keys in theirs.items():
            if what not in keys:  # a second one is not valid YAML; another condition is tried below
                refuse(f"release job {job}: {what}", swap(release, f"\n  {job}:\n", f"\n  {job}:\n    " + block.format(i="    ")), rehearsal)
        refuse(f"rehearsal workflow: {what}", release, swap(rehearsal, "\njobs:\n", "\n" + block.format(i="") + "jobs:\n"))
        refuse(f"release workflow: {what}", swap(release, "\njobs:\n", "\n" + block.format(i="") + "jobs:\n"), rehearsal)

    # Settings on a single step, in the version job and the Android step too.
    for step in ("Version sites and tag match VERSION", "Release variant, unsigned and unpackaged", "Build updater exe", "Install platform + build-tools"):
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

    at = release.index("      - name: Refuse anything but a release tag\n")
    guard = release[at:release.index("      - uses: ", at)]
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
        # The release's side of the steps that are derived, and of what is left out (review 6499758906).
        ("the release APK is built with a project property", swap(release, ":app:assembleRelease --no-daemon", ":app:assembleRelease -Pfast=true --no-daemon"), rehearsal),
        ("the release APK is built in another folder", swap(release, "- name: Build release APK\n        working-directory: android\n", "- name: Build release APK\n        working-directory: android2\n"), rehearsal),
        ("the release APK is built with another variant", swap(release, ":app:assembleRelease ", ":app:assembleStore "), rehearsal),
        ("the release APK is built with an env", swap(release, "- name: Build release APK\n", "- name: Build release APK\n        env: {A: b}\n"), rehearsal),
        ("the release APK build runs one more task", swap(release, ":app:assembleRelease ", ":app:generate :app:assembleRelease "), rehearsal),
        ("the release's unit test step does something else first", swap(release, "./gradlew :app:testDebugUnitTest", "./prepare.sh && ./gradlew :app:testDebugUnitTest"), rehearsal),
        ("a step that is left out runs before the build", swap(swap(release, "- name: Name APK with the release tag\n", "- name: X\n"), "- name: Build release APK\n", "- name: Name APK with the release tag\n"), rehearsal),
        ("the tag guard does something more", swap(release, '          echo "release tag $REF_NAME"\n', '          echo "release tag $REF_NAME"\n          echo A=b >> "$GITHUB_ENV"\n'), rehearsal),
        ("the tag guard accepts more", swap(release, r"^v[0-9]+\.[0-9]+\.[0-9]+$", r"^v[0-9]+"), rehearsal),
        ("the tag guard gets a setting", swap(release, "- name: Refuse anything but a release tag\n", "- name: Refuse anything but a release tag\n        continue-on-error: true\n"), rehearsal),
        ("the tag guard has another name", swap(release, "- name: Refuse anything but a release tag\n", "- name: Guard\n"), rehearsal),
        ("the tag guard comes after the checkout", swap(swap(release, guard, ""), "      - name: Version sites and tag match VERSION\n", guard + "      - name: Version sites and tag match VERSION\n"), rehearsal),
        ("the tag guard is gone", swap(release, guard, ""), rehearsal),
        ("the release checks the version differently", swap(release, 'version_tool.py check --tag "$REF_NAME"', 'version_tool.py check --tag "$REF_NAME" --loose'), rehearsal),
        ("the release's version check gets an env", swap(release, "- name: Version sites and tag match VERSION\n        env:\n", "- name: Version sites and tag match VERSION\n        env:\n          A: b\n"), rehearsal),
        ("the release's version check gets a step", swap(release, "      - name: Version sites and tag match VERSION\n", "      - run: 'true'\n      - name: Version sites and tag match VERSION\n"), rehearsal),
        ("a release job with steps of its own gets inputs", swap(release, "\n  determine-matrix:\n", "\n  determine-matrix:\n    with:\n      a: b\n"), rehearsal),
        ("an input to the called workflow is a block", swap(release, "    uses: ./.github/workflows/_tests.yml\n    with:\n", "    uses: ./.github/workflows/_tests.yml\n    with:\n      a:\n        b: c\n"), rehearsal),
        ("a line under another job key", swap(release, "\n  determine-matrix:\n    needs: version-check\n", "\n  determine-matrix:\n    needs: version-check\n      and: more\n"), rehearsal),
        ("a release build waits for less", swap(release, "needs: [server-tests, determine-matrix, ensure-draft-release]", "needs: [determine-matrix, ensure-draft-release]"), rehearsal),
        ("a release build has another condition", swap(release, "if: needs.determine-matrix.outputs.server_bins == 'true'", "if: always()"), rehearsal),
        ("a release build has no condition", swap(release, "    if: needs.determine-matrix.outputs.build_desktop == 'true'\n", ""), rehearsal),
        ("the release uses the tag in a build", swap(release, "run: go build -o ../modelrig-updater", "run: go build -ldflags $env:GITHUB_REF_NAME -o ../modelrig-updater"), rehearsal),
        ("a blank line inside a command here", release, swap(rehearsal, '          echo "Found: $jar"\n', '\n          echo "Found: $jar"\n')),
        ("a blank line inside a command in the release", swap(release, '          echo "Found: $jar"\n', '\n          echo "Found: $jar"\n'), rehearsal),
        ("a space after a line inside a command", release, swap(rehearsal, '          echo "Found: $jar"\n', '          echo "Found: $jar" \n')),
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
