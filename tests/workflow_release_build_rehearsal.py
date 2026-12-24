#!/usr/bin/env python3
"""The release rehearsal builds what the release builds, and can release nothing.

release-build-rehearsal.yml runs the build steps of build-and-release.yml on pull requests and
main. It is worth something only while the two are the same, so this compares them step by step.
The differences allowed are written here; any other fails. Each rule is checked with a mutation.

PyYAML is not in the test environment, so the workflows are read as text: the steps are copied
word for word, and only comments and blank lines are left out of the comparison.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
JOBS = {  # rehearsal job -> (release job, the release job's steps that are left out)
    "rehearse-android-release": ("android-build", (
        "Unit tests (JVM)", "Build release APK",
        "Verify the release APK (signed, right package + version, not debuggable)",
        "Name APK with the release tag", "Upload straight to the release")),
    "rehearse-desktop-jar": ("desktop-build", ("Upload straight to the release",)),
    "rehearse-windows-exes": ("server-binaries", ("Upload straight to the release",)),
}
TAG_VERSION = '$expected = $env:GITHUB_REF_NAME.TrimStart("v")'
FILE_VERSION = "$expected = (Get-Content VERSION -Raw).Trim()"
RELEASE_VARIANT = ("./gradlew :app:compileReleaseKotlin :app:processReleaseResources :app:mergeDexRelease "
                   ":app:lintVitalRelease --no-daemon --console=plain")
FORBIDDEN = re.compile(r"\bgh\b|secrets|github\.token|GITHUB_TOKEN|attest|upload|git push|assembleRelease|bundleRelease|packageRelease", re.I)


def live(text: str) -> str:
    """Without comments (whole lines, and the version note after a pinned action) and blank lines."""
    lines = [re.sub(r"(uses: \S+@[0-9a-f]{40}) #.*$", r"\1", line.rstrip()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip() and not line.strip().startswith("#"))


def jobs(text: str) -> dict[str, tuple[str, list[str]]]:
    """job -> (its lines before the steps, its steps), all without comments."""
    out = {}
    body = live(text).split("\njobs:\n", 1)[1]
    for block in re.split(r"^(?=  [\w-]+:$)", body, flags=re.M):
        if not block.strip():
            continue
        name = block.splitlines()[0].strip().rstrip(":")
        head, _, steps = block.partition("\n    steps:\n")
        out[name] = (head, [s.rstrip("\n") for s in re.split(r"^(?=      - )", steps, flags=re.M) if s.strip()])
    return out


def step_name(step: str) -> str:
    found = re.match(r"      - name: (.*)", step)
    return found.group(1) if found else step.splitlines()[0].strip()


def runner(head: str) -> list[str]:
    return re.findall(r"^    runs-on: (.*)$", head, flags=re.M)


def problems(release: str, rehearsal: str) -> list[str]:
    found = []
    theirs, ours = jobs(release), jobs(rehearsal)
    if set(ours) != {*JOBS, "rehearse-version"}:
        found.append(f"unexpected jobs: {sorted(ours)}")
    for name, (source, left_out) in JOBS.items():
        if source not in theirs or name not in ours:
            found.append(f"{name}: a job is missing")
            continue
        (their_head, steps), (our_head, got) = theirs[source], ours[name]
        missing = set(left_out) - {step_name(s) for s in steps}
        if missing:
            found.append(f"{name}: the release no longer has {sorted(missing)}; look at the list again")
        want = [s.replace(TAG_VERSION, FILE_VERSION) for s in steps if step_name(s) not in left_out]
        if name == "rehearse-android-release":
            if not got or RELEASE_VARIANT not in got[-1]:
                found.append(f"{name}: the release variant is not built last")
            got = got[:-1]
        if not runner(their_head) or runner(their_head) != runner(our_head):
            found.append(f"{name}: another runner than the release")
        if want != got or not want:
            differs = next((step_name(a) for a, b in zip(want, got) if a != b), "the number of steps")
            found.append(f"{name}: differs from {source} at: {differs}")
    text = live(rehearsal)
    if re.findall(r"^( *)permissions:(.*)$", text, flags=re.M) != [("", "")] or "\npermissions:\n  contents: read\nconcurrency:" not in text:
        found.append("the rehearsal has more than read access")
    if re.search(r"^    (if|continue-on-error):|^        continue-on-error:", text, flags=re.M):
        found.append("a job may be skipped or fail quietly")
    hit = FORBIDDEN.search(text)
    if hit:
        found.append(f"a step can sign, upload or publish: {hit.group(0)}")
    return found


def main() -> None:
    release = (WORKFLOWS / "build-and-release.yml").read_text(encoding="utf-8")
    rehearsal = (WORKFLOWS / "release-build-rehearsal.yml").read_text(encoding="utf-8")
    assert problems(release, rehearsal) == [], problems(release, rehearsal)
    assert [len(jobs(release)[source][1]) for source, _ in JOBS.values()] == [9, 5, 9], "the release's steps are not all read"

    triggers = live(rehearsal).split("\npermissions:", 1)[0]
    lists = [re.findall(r'^      - "(.*)"$', part, flags=re.M) for part in triggers.split("  pull_request:\n")]
    assert len(lists) == 2 and lists[0] == lists[1], "push and pull_request do not watch the same paths"
    assert {"android/**", "backend/**", "desktop/**", "worker/**", "VERSION",
            ".github/workflows/build-and-release.yml"} <= set(lists[0]), lists[0]

    def swap(text: str, old: str, new: str) -> str:
        assert old in text, f"the mutation no longer fits: {old}"
        return text.replace(old, new, 1)

    java, variant = 'java-version: "21"', ":app:mergeDexRelease :app:lintVitalRelease"
    version_job = "  rehearse-version:\n    runs-on: ubuntu-latest\n"
    mutations = {
        "the release builds the worker with another flag": (swap(release, "--collect-all av ", "--collect-all avx "), rehearsal),
        "the release gets a new build step": (
            swap(release, "      - name: Locate the packaged jar\n", "      - name: New\n        run: 'true'\n      - name: Locate the packaged jar\n"), rehearsal),
        "the release uses another Java": (release.replace(java, 'java-version: "25"'), rehearsal),
        "the release renames a step that is left out": (swap(release, "- name: Build release APK\n", "- name: Build APK\n"), rehearsal),
        "the smoke test is weaker here": (release, swap(rehearsal, "$sh.version -ne $expected", "$false")),
        "the release variant is not built": (release, swap(rehearsal, variant, ":app:mergeDexRelease")),
        "the rehearsal signs an APK": (release, swap(rehearsal, variant, variant + " :app:assembleRelease")),
        "the rehearsal uploads": (release, swap(rehearsal, "run: python3 scripts/version_tool.py", "run: gh release upload v1 x; python3 scripts/version_tool.py")),
        "the rehearsal may write": (release, swap(rehearsal, "contents: read", "contents: write")),
        "a job may write": (release, swap(rehearsal, version_job, version_job + "    permissions:\n      contents: write\n")),
        "a job fails quietly": (release, swap(rehearsal, version_job, version_job + "    continue-on-error: true\n")),
        "a job is skipped": (release, swap(rehearsal, version_job, version_job + "    if: false\n")),
        "another runner": (release, swap(rehearsal, "  rehearse-windows-exes:\n    runs-on: windows-latest", "  rehearse-windows-exes:\n    runs-on: ubuntu-latest")),
    }
    for name, (their, our) in mutations.items():
        assert problems(their, our), f"not caught: {name}"
    print(f"release rehearsal: the same steps as the release, and it can publish nothing; {len(mutations)} mutations caught")


if __name__ == "__main__":
    sys.exit(main())
