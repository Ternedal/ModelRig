#!/usr/bin/env python3
"""The release rehearsal builds what the release builds, and can release nothing.

release-build-rehearsal.yml runs the build steps of build-and-release.yml on pull requests and
main. It is worth something only while the two are the same, so this compares them step by step.
The differences allowed are written here; any other fails. Each rule is checked with a mutation.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

import yaml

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


def live(run: str) -> str:
    return "\n".join(line for line in run.splitlines() if not line.strip().startswith("#"))


def problems(release: dict, rehearsal: dict) -> list[str]:
    found = []
    if set(rehearsal["jobs"]) != {*JOBS, "rehearse-version"}:
        found.append(f"unexpected jobs: {sorted(rehearsal['jobs'])}")
    for name, (source, left_out) in JOBS.items():
        theirs, ours = release["jobs"].get(source), rehearsal["jobs"].get(name)
        if not theirs or not ours:
            found.append(f"{name}: a job is missing")
            continue
        steps = theirs["steps"]
        missing = set(left_out) - {s.get("name") for s in steps}
        if missing:
            found.append(f"{name}: the release no longer has {sorted(missing)}; look at the list again")
        want = [copy.deepcopy(s) for s in steps if s.get("name") not in left_out]
        for step in want:
            if "run" in step:
                step["run"] = step["run"].replace(TAG_VERSION, FILE_VERSION)
        got = ours["steps"]
        if name == "rehearse-android-release":
            if RELEASE_VARIANT not in live(got[-1].get("run", "")):
                found.append(f"{name}: the release variant is not built last")
            got = got[:-1]
        if theirs["runs-on"] != ours["runs-on"]:
            found.append(f"{name}: another runner than the release")
        if want != got:
            differs = next((s.get("name") or s.get("uses") for s, t in zip(want, got) if s != t), "the number of steps")
            found.append(f"{name}: differs from {source} at: {differs}")
        if "if" in ours or "continue-on-error" in ours:
            found.append(f"{name}: may be skipped or fail quietly")
    if rehearsal.get("permissions") != {"contents": "read"}:
        found.append("the rehearsal has more than read access")
    for name, job in rehearsal["jobs"].items():
        if "permissions" in job:
            found.append(f"{name}: sets its own permissions")
        for step in job["steps"]:
            text = live(step.get("run", "")) + " " + str(step.get("uses", "")) + " " + str(step.get("env", ""))
            if re.search(r"\bgh\b|secrets|github\.token|attest|upload|git push|assembleRelease|bundleRelease|packageRelease", text, re.I):
                found.append(f"{name}: a step can sign, upload or publish")
    return found


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def main() -> None:
    release, rehearsal = load("build-and-release.yml"), load("release-build-rehearsal.yml")
    assert problems(release, rehearsal) == [], problems(release, rehearsal)
    on = rehearsal[True]  # YAML 1.1 reads the key `on` as true
    assert set(on) == {"push", "pull_request"} and on["push"]["paths"] == on["pull_request"]["paths"], on
    assert {"android/**", "backend/**", "desktop/**", "worker/**", "VERSION",
            ".github/workflows/build-and-release.yml"} <= set(on["pull_request"]["paths"])

    def step(doc: dict, job: str, part: str) -> dict:
        return next(s for s in doc["jobs"][job]["steps"] if part in (s.get("name") or ""))

    def mutate(which: str, change) -> list[str]:
        docs = {"release": copy.deepcopy(release), "rehearsal": copy.deepcopy(rehearsal)}
        change(docs[which])
        return problems(docs["release"], docs["rehearsal"])

    def replace(job: str, part: str, old: str, new: str):
        def change(doc: dict) -> None:
            target = step(doc, job, part)
            assert old in target["run"], (job, part, old)
            target["run"] = target["run"].replace(old, new)
        return change

    mutations = {
        "the release builds the worker with another flag": ("release", replace(
            "server-binaries", "voice-capable worker", "--collect-all av", "--collect-all avx")),
        "the release gets a new build step": ("release", lambda d: d["jobs"]["desktop-build"]["steps"].insert(3, {"name": "new", "run": "true"})),
        "the release uses another Java": ("release", lambda d: d["jobs"]["android-build"]["steps"][1]["with"].update({"java-version": "25"})),
        "the release renames a step that is left out": ("release", lambda d: step(d, "android-build", "Build release APK").update(name="Build")),
        "the smoke test is weaker here": ("rehearsal", replace(
            "rehearse-windows-exes", "Smoke test", "$sh.version -ne $expected", "$false")),
        "the release variant is not built": ("rehearsal", replace(
            "rehearse-android-release", "Release variant", ":app:lintVitalRelease", "")),
        "the rehearsal signs an APK": ("rehearsal", replace(
            "rehearse-android-release", "Release variant", ":app:lintVitalRelease", ":app:lintVitalRelease :app:assembleRelease")),
        "the rehearsal uploads": ("rehearsal", lambda d: d["jobs"]["rehearse-version"]["steps"].append({"run": "gh release upload v1 x"})),
        "the rehearsal may write": ("rehearsal", lambda d: d.update(permissions={"contents": "write"})),
        "a job may write": ("rehearsal", lambda d: d["jobs"]["rehearse-version"].update(permissions={"contents": "write"})),
        "a job fails quietly": ("rehearsal", lambda d: d["jobs"]["rehearse-desktop-jar"].update({"continue-on-error": True})),
        "another runner": ("rehearsal", lambda d: d["jobs"]["rehearse-windows-exes"].update({"runs-on": "ubuntu-latest"})),
    }
    for name, (which, change) in mutations.items():
        assert mutate(which, change), f"not caught: {name}"
    print(f"release rehearsal: the same steps as the release, and it can publish nothing; {len(mutations)} mutations caught")


if __name__ == "__main__":
    sys.exit(main())
