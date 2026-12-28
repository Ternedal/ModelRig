#!/usr/bin/env python3
"""Manual voice trials count only for the candidate they were done on.

Rig 26/12: trials of 15/11 passed the baseline and Stage A for v2.0.23, inside a report that
was new (#2275, 8090507358). Here the real collector writes the file, the real baseline reads
it, and the real campaign validator judges the report; only the phone's answers are typed in.

Run: python3 tests/workflow_voice_manual_evidence.py
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]


def load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


collector, baseline, campaign = load("stage_a_voice_observations"), load("voice_baseline"), load("physical_validation_campaign_core")
receipts, evidence = load("proof_campaign_gate_receipt"), sys.modules["voice_manual_evidence"]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
SHA = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
CANDIDATE = {"version": VERSION, "git_sha": SHA}
OLD = {"version": "2.0.19", "git_sha": "1" * 40}
CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"  {'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILED.append(label)


print("\n-- the collector, with the operator's own answers")


class Stopped(Exception):
    pass


def collect(folder: Path, answers: list[str], clock: list[str], candidate: dict[str, str] = CANDIDATE) -> str:
    """The real collect() on typed answers. Returns why it stopped, or its exit code.

    A stop in the middle leaves the resume file in `folder`, and the next call goes on from it.
    """
    typed, times = iter(answers), iter(clock)

    def answer(_prompt: str = "") -> str:
        try:
            return next(typed)
        except StopIteration:
            raise Stopped from None

    store = folder / "pairing.json"
    store.write_text('{"devices": [{"id": "pixel"}]}', encoding="utf-8")
    args = argparse.Namespace(phone_state=Path("p"), resume=Path("resume.json"), output=Path("manual.json"))
    with (patch.object(collector, "ROOT", folder), patch.object(collector, "_candidate", lambda: dict(candidate)),
          patch.object(collector, "_phone_state", lambda _p, _c: {"pairing_store": store}),
          patch.object(collector, "_ensure_new_pairing", lambda *_a: None),
          patch.object(collector, "_device_metadata", lambda c: {"model": "Pixel 6a", "os_version": "17", "app_version": c["version"]}),
          patch.object(collector, "_voice_module", lambda: baseline), patch.object(collector, "_now", lambda: next(times)),
          patch("builtins.input", answer), contextlib.redirect_stdout(io.StringIO())):
        try:
            return str(collector.collect(args))
        except Stopped:
            return "stopped"


def stamp(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


with tempfile.TemporaryDirectory() as raw:
    folder = Path(raw).resolve()
    done_at = [stamp(300 - n) for n in range(5)]
    first = collect(folder, ["", "2", "N", "", "2,5", "N"], [done_at[0], "saved", done_at[1], "saved"])
    second = collect(folder, ["", "0,3", "A", "", "1", "N", "", "3", "N"],
                     [done_at[2], "saved", done_at[3], "saved", done_at[4], "saved", stamp(0)])
    MANUAL = json.loads((folder / "manual.json").read_text(encoding="utf-8"))
check((first, second) == ("stopped", "0"), f"five trials, with a stop after two and a later run ({first}, {second})")
check([trial["observed_at"] for trial in MANUAL["trials"]] == done_at, "each keeps the time it was done, also the two from before the stop")
check(MANUAL["captured_at"] > max(done_at), "captured_at is the later time the file was written")
GOOD_ANSWERS = [word for _ in range(5) for word in ("", "1", "N")]
for label, days, answers, times, want in (
    ("six days old: exported as they are, with no new trial", 6, [], [stamp(0)], "0"),
    ("43 days old, same candidate (review 6528080270): all five are done again", 43, GOOD_ANSWERS, [stamp(5)] * 11, "0"),
    ("the clock was an hour ahead (review 6528728471, N3): all five are done again", -1 / 24, GOOD_ANSWERS, [stamp(5)] * 11, "0"),
    ("43 days old, and the operator walks away: nothing is exported", 43, [], [], "stopped"),
):
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw).resolve()
        then = stamp(days * 24 * 60)
        collect(folder, GOOD_ANSWERS, [then] * 11)
        (folder / "manual.json").unlink()
        came = collect(folder, answers, times)
        out = folder / "manual.json"
        dates = {trial["observed_at"] for trial in json.loads(out.read_text(encoding="utf-8"))["trials"]} if out.is_file() else set()
        kept = len(list((folder / "validation" / "archive").glob("*.json"))) if (folder / "validation").exists() else 0
    check(came == want and dates == ({then} if days == 6 else {times[0]} if times else set()) and kept == (0 if days == 6 else 1), f"{label} ({came}, {kept} archived)")
check([trial["stop_latency_ms"] for trial in MANUAL["trials"]] == [2000, 2500, 300, 1000, 3000], "2 and 2,5 are seconds")
for typed in ("250", "2000", "30.0004", "9" * 400, "-1", "", "2 s", "nan", "1e3"):
    try:
        collector._latency(typed, allow_unknown=False)
        refused = False
    except collector.ObservationError:
        refused = True
    check(refused, f"{typed!r} is asked for again")

print("\n-- the baseline asks before it runs anything")


def baseline_says(manual: dict[str, Any], *, required: bool = True) -> str:
    """'' when run_baseline goes on to its next step, else what it stopped on."""
    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / "manual.json"
        path.write_text(json.dumps(manual), encoding="utf-8")
        args = argparse.Namespace(
            manifest=ROOT / "eval" / "voice_baseline_manifest.v1.json", worker_url="http://127.0.0.1:9", manual_observations=path,
            model=None, language="da", repetitions=1, cold_start_confirmed=False, cold_turn="turn-01", cancellation_probes=0,
            timeout=5.0, cleanup_timeout=1.0, max_wer=-1.0, max_warm_first_audio_ms=0.0, validate_only=False, require_manual=required)
        with patch.object(baseline, "resolve_audio_path", lambda *_a: Path(raw) / "no-such.wav"):
            try:
                report, _code = baseline.run_baseline(args)
            except baseline.VoiceBaselineError as exc:
                return str(exc)
    assert report["manual_observations"] == manual and len(report["missing_audio"]) == 20
    return ""


def changed(edit: Callable[[dict[str, Any]], object]) -> dict[str, Any]:
    value = copy.deepcopy(MANUAL)
    edit(value)
    return value


def every(name: str, value: object) -> Callable[[dict[str, Any]], object]:
    return lambda manual: [trial.update({name: value}) for trial in manual["trials"]]


OF_NOVEMBER = changed(lambda m: (m.update(candidate=OLD, captured_at="2026-11-15T12:00:00Z"), m["device"].update(app_version="2.0.19"),
                                 [trial.pop("observed_at") for trial in m["trials"]]))
BAD: list[tuple[str, dict[str, Any], str]] = [
    ("the file of 15/11", OF_NOVEMBER, "candidate version"),
    ("the same version, another commit", changed(lambda m: m["candidate"].update(git_sha="2" * 40)), "candidate git_sha"),
    ("no candidate", changed(lambda m: m.pop("candidate")), "do not say which candidate"),
    ("another app on the phone", changed(lambda m: m["device"].update(app_version="2.0.19")), "the app on the phone"),
    ("no device", changed(lambda m: m.pop("device")), "the app on the phone"),
    ("a new export of trials without a time", changed(lambda m: (m.update(captured_at=stamp(0)), m["trials"][1].pop("observed_at"))), "manual-02 does not say when"),
    ("the template's own words", changed(every("observed_at", "FILL_ME")), "does not say when"),
    ("a time without a zone", changed(every("observed_at", "2026-12-26T10:00:00")), "does not say when"),
    ("a time to come", changed(every("observed_at", stamp(-60))), "dated later"),
    ("one trial five times", changed(every("id", "manual-01")), "an id each"),
    ("a trial without a name", changed(lambda m: m["trials"][0].update(id="")), "an id each"),
    ("a number for a name", changed(lambda m: m["trials"][0].update(id=1)), "an id each"),
    ("five trials, but not the five", changed(lambda m: m["trials"][4].update(id="manual-06")), "not as described: manual-05"),
    ("another trigger", changed(lambda m: m["trials"][3].update(trigger="tap stop")), "not as described: manual-04"),
    ("43 days old, same candidate (review 6528080270)", changed(every("observed_at", stamp(43 * 24 * 60))), "1032 h old; the limit is 168 h"),
    ("one of them just over the limit", changed(lambda m: m["trials"][2].update(observed_at=stamp(169 * 60))), "manual-03 is 169 h old"),
    ("another schema", changed(lambda m: m.update(schema="x")), "schema"),
]
check(baseline_says(MANUAL) == "", "the collector's file is accepted")
check(baseline_says(changed(every("observed_at", stamp(167 * 60)))) == "", "and so it is one hour before the limit")
for label, manual, why in BAD:
    said = baseline_says(manual)
    if label in ("another schema",):
        check("schema" in said, f"{label}: stopped ({said})")
        continue
    check(why in said and "START_STAGE_A_VOICE_TEST.cmd" in said, f"{label}: stopped ({said[45:130]})")
check(baseline_says(OF_NOVEMBER, required=False) == "", "without --require-manual it is reported, not demanded, as before")

print("\n-- the campaign asks the trials themselves")


def report(manual: dict[str, Any] | None, **summary: Any) -> dict[str, Any]:
    """A baseline report that is new and green, whatever is inside it."""
    return {
        "schema": "kaliv-voice-baseline/v1", "generated_at": datetime.now(timezone.utc).isoformat(), "build": CANDIDATE,
        "gate": {"passed": True}, "manual_observations": manual,
        "summary": {"errors": 0, "cold_probe_completed": True, "cancellation": {"probes": 4, "passed": 4},
                    "manual": {"provided": True, "passed": True, "trials": 5, **summary}},
    }


def judged(value: dict[str, Any]) -> list[str]:
    """validate_evidence itself: the whole way a report goes in the campaign."""
    return evidence_for(ROOT, value, CANDIDATE)["errors"]


def evidence_for(root: Path, value: dict[str, Any], candidate: dict[str, str]) -> dict[str, Any]:
    path = Path(tempfile.mkdtemp(dir=root / "validation")) / "voice.json"
    try:
        path.write_text(json.dumps(value), encoding="utf-8")
        return campaign.validate_evidence(root, "voice", path, candidate=candidate, thresholds={},
                                          now=datetime.now(timezone.utc), max_age_hours=168.0)
    finally:
        path.unlink()
        path.parent.rmdir()


check(judged(report(MANUAL)) == [], "the collector's trials in a new report: accepted")
for label, manual, why in BAD:
    found = judged(report(manual))
    check(any(why in problem for problem in found), f"{label}, in a report that says passed: refused")
FAILED_TRIAL = changed(lambda m: m["trials"][2].update(stale_audio_resumed=True))
for label, value, why in (
    ("a trial that failed, under a summary that says passed", report(FAILED_TRIAL), "did not pass: manual-03"),
    ("no trials in the report", report(None), "no manual observations"),
    ("four trials", report(changed(lambda m: m["trials"].pop())), "fewer than 5"),
    ("a report without a time", {**report(MANUAL), "generated_at": None}, "when it was written"),
    ("a report of 5 days ago, with trials 3 days older: too old today", {
        **report(changed(every("observed_at", stamp(8 * 24 * 60)))), "generated_at": stamp(5 * 24 * 60)}, "192 h old"),
    ("trials done after the report", {**report(MANUAL), "generated_at": stamp(400)}, "dated later"),
):
    found = judged(value)
    check(any(why in problem for problem in found), f"{label}: refused ({'; '.join(found)[:80]})")

print("\n-- a proof is carried to another commit only when nothing it is about has changed")
GRADLE = 'versionName = "1.0.0"\nversionCode = 1\nimplementation("androidx.media3:media3-exoplayer:1.11.1")\n'
FILES = {"android/app/build.gradle.kts": GRADLE, "android/gradle.properties": "a", "worker/requirements.txt": "a",
         "worker/requirements-release-voice.txt": "a", "backend/go.mod": "module modelrig\n\ngo 1.23\n",
         "scripts/voice_manual_evidence.py": "a", "scripts/evidence_age.py": "a",
         "worker/run_worker.py": "a", "scripts/stage-a-voice-test.ps1": "a", "scripts/start-stage-a-validation-stack.ps1": "a",
         "worker/app/local_model.py": "a", "worker/app/person_registry.py": "a",
         "android/app/src/main/Voice.kt": "a", "worker/app/voice_tts.py": "a", "scripts/voice_baseline.py": "a", "scripts/other.py": "a",
         "scripts/stage_a_voice_observations.py": "a", "eval/voice_baseline_manifest.v1.json": "a", "docs/x.md": "a", "VERSION": "1.0.0\n"}
FINAL = receipts.SOURCES["stage_a"]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root,
                          capture_output=True, text=True, check=True).stdout.strip()


def carried(change: str, after: str = "b") -> tuple[str, str]:
    """(the campaign's verdict on a voice report, the verdict on a Stage A receipt), both
    taken on one commit and asked about on the next, which changes only `change`."""
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw).resolve()
        for name, first in FILES.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(first, encoding="utf-8")
        (root / "validation").mkdir()
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "taken on")
        old = {"version": "1.0.0", "git_sha": git(root, "rev-parse", "HEAD")}
        manual = changed(lambda m: (m.update(candidate=old), m["device"].update(app_version="1.0.0")))
        value = {**report(manual), "build": old}
        (root / FINAL).write_text(json.dumps({
            "schema": "kaliv-physical-validation-candidate-final/v1", "candidate": old, "generated_at": stamp(1), "evidence_from": stamp(1),
            "gate": {"passed": True, "production_activation": False}}), encoding="utf-8")
        with patch.object(receipts, "ROOT", root):
            receipts.record("stage_a", old["git_sha"], "1.0.0", planner_model="m")
            (root / change).write_text(after, encoding="utf-8")
            git(root, "add", "--", change)
            git(root, "commit", "-qm", "next")
            new = {"version": "1.0.1", "git_sha": git(root, "rev-parse", "HEAD")}
            try:
                receipts.validate("stage_a", new["git_sha"], planner_model="m")
                receipt = "reused"
            except receipts.ReceiptError as exc:
                receipt = str(exc)
        return evidence_for(root, value, new)["status"], receipt


NO = "scope cannot be reused: False"
for text, voice, receipt, label in (
    (GRADLE.replace("1.11.1", "1.11.2"), "fail", NO, "another Media3 (review 6528728471)"),
    (GRADLE.replace("= 1\n", "= 2\n"), "pass", "reused", "only the build number"),
    (GRADLE.replace("1.0.0", "1.0.1").replace("1.11.1", "1.11.2"), "fail", NO, "the version and Media3"),
):
    got = carried("android/app/build.gradle.kts", text)
    check(got == (voice, receipt), f"build.gradle.kts, {label}: voice {got[0]}, Stage A receipt {got[1]}")
for change, voice, receipt in (
    ("android/gradle.properties", "fail", NO),
    # Reached by the voice chain only through other modules (review 6530220013).
    ("worker/app/local_model.py", "fail", NO),
    ("worker/app/person_registry.py", "fail", NO),
    ("worker/requirements.txt", "fail", NO),
    ("worker/requirements-release-voice.txt", "fail", NO),
    ("worker/run_worker.py", "fail", NO),  # outside worker/app (review 6536731852)
    ("scripts/stage-a-voice-test.ps1", "fail", NO),
    ("scripts/start-stage-a-validation-stack.ps1", "fail", NO),
    ("backend/go.mod", "fail", NO),
    ("backend/go.sum", "fail", NO),  # there is none before the change
    # The judges do not make the proof. The campaign asks the new ones; a receipt asks nobody.
    ("scripts/voice_manual_evidence.py", "pass", NO),
    ("scripts/evidence_age.py", "pass", NO),
    ("android/app/src/main/Voice.kt", "fail", NO),
    ("worker/app/voice_tts.py", "fail", NO),
    ("scripts/voice_baseline.py", "fail", NO),
    ("scripts/stage_a_voice_observations.py", "fail", NO),
    ("eval/voice_baseline_manifest.v1.json", "fail", NO),
    ("scripts/other.py", "pass", NO),
    ("docs/x.md", "pass", "reused"),
    ("VERSION", "pass", "reused"),  # the sites follow it in the scope test
):
    got = carried(change)
    check(got == (voice, receipt), f"{change} changed: voice {got[0]}, Stage A receipt {got[1]}")
with patch.dict(evidence.TRIGGERS, {"manual-01": "another trigger"}):
    check(carried("docs/x.md")[0] == "fail", "a carried report is judged by the trials' rule of today")
strict = lambda raw, *, now, max_age_hours: "are too old" if now - evidence.evidence_age.moment(raw) > timedelta(hours=2) else None
with patch.object(evidence.evidence_age, "problem", strict):
    check(carried("VERSION")[0] == "fail", "and by the age rule of today")
SCOPES = receipts.proof_scope.PROOF_SCOPES
check("worker" in SCOPES["voice"], "voice depends on the whole worker, not on a list of its modules")
for path in ("backend/go.mod", "backend/go.sum", "worker/requirements.txt"):
    without = [name for name, paths in SCOPES.items() if not any(path == p or path.startswith(p + "/") for p in paths)]
    check(not without, f"every proof depends on {path} {without}")
for path in ("android/app/build.gradle.kts", "android/gradle/wrapper/gradle-wrapper.properties"):
    check(all(any(path == p or path.startswith(p + "/") for p in SCOPES[name]) for name in ("voice", "stage_a", "t023")),
          f"the proofs made on the phone depend on {path}")
real = subprocess.run(["git", "ls-files", "scripts/physical_validation_campaign_core.py", "scripts/voice_manual_evidence.py", "scripts/proof_scope.py"],
                      cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
check(len(real) == 3 and "scripts" in receipts.proof_scope.PROOF_SCOPES["stage_a"], "the judges themselves lie in the receipt's scope")
check(evidence.TRIGGERS == {trial["id"]: trial["trigger"] for trial in collector.TRIALS}, "the five trials are the collector's own")

print("\n-- no report on the way starts the clock again (review 6528728471)")
gate = load("physical_validation_candidate_gate")


def journey(root: Path, item: dict[str, Any], candidate: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The real candidate gate on a campaign that holds this voice item. The freeze and the
    browser proof are stand-ins; tests/workflow_candidate_gate.py is about them."""
    frozen = root / "validation" / "freeze.json"
    frozen.write_text("{}", encoding="utf-8")
    new = {"generated_at": now.isoformat()}
    names = list(gate.PROOF_NAMES)
    files = {"campaign": {
        "schema": gate.CAMPAIGN_SCHEMA, **new, "mode": "verify", "candidate": candidate, "proof_allowlist": names,
        "freeze": {"path": "validation/freeze.json", "sha256": gate.hashlib.sha256(b"{}").hexdigest(), "schema": gate.freeze.SCHEMA},
        "evidence": {**{name: {"status": "pass", "evidence_from": now.isoformat()} for name in names}, "voice": item},
        "summary": {"total": len(names), "passed": names, "failed": [], "missing": [], "candidate_errors": []},
        "gate": {"passed": True, "candidate_campaign_complete": True, "release_validation_pending": True,
                 "release_complete": False, "production_activation": False}}, "browser": new}
    for name, value in files.items():
        (root / "validation" / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return decide(root, candidate, now)


def decide(root: Path, candidate: dict[str, Any], now: datetime) -> dict[str, Any]:
    browser = root / "validation" / "browser.json"
    with (patch.object(gate.freeze, "load_receipt", lambda *_a, **_k: {"schema": gate.freeze.SCHEMA}),
          patch.object(gate.release_gate, "validate_attestation", lambda *_a, **_k: ({}, browser.read_bytes(), browser))):
        return gate.evaluate_candidate_gate(root, Path("validation/campaign.json"), Path("validation/browser.json"),
                                            candidate=candidate, now=now, max_age_hours=168.0)[0]


with tempfile.TemporaryDirectory() as raw:
    root, start = Path(raw).resolve(), datetime.now(timezone.utc)
    (root / "validation").mkdir()
    (root / "docs").mkdir()
    (root / "docs/x.md").write_text("a", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "docs")
    git(root, "commit", "-qm", "taken on")
    sha = git(root, "rev-parse", "HEAD")
    who = {"version": VERSION, "git_sha": sha, "code_sha256": "c" * 64, "identity_source": "git",
           "working_tree_clean": True, "version_stamps_consistent": True}
    trials = changed(lambda m: (every("observed_at", stamp(5))(m), m["trials"][2].update(observed_at=stamp(167 * 60)), m.update(candidate=who)))
    item = evidence_for(root, {**report(trials), "build": who}, who)
    check(item["status"] == "pass" and item["evidence_from"] == evidence.evidence_age.oldest([trials["trials"][2]["observed_at"]]),
          "one trial of 167 hours passes the campaign, and the item says it is that old")
    final = journey(root, item, who, start)
    check(final["gate"]["passed"] is True and final["evidence_from"] == item["evidence_from"], f"so does the final gate {final['summary']['errors']}")
    (root / FINAL).write_text(json.dumps(final), encoding="utf-8")

    def reuse(sha_now: str, hours: float) -> str:
        try:
            receipts.validate("stage_a", sha_now, planner_model="m", now=start + timedelta(hours=hours))
            return "reused"
        except receipts.ReceiptError as exc:
            return str(exc)

    with patch.object(receipts, "ROOT", root):
        receipts.record("stage_a", sha, VERSION, planner_model="m", now=start)
        (root / "docs/x.md").write_text("b", encoding="utf-8")
        git(root, "commit", "-qam", "docs only")
        later = git(root, "rev-parse", "HEAD")
        for label, head in (("the same commit", sha), ("a docs-only commit later", later)):
            check(reuse(head, 0.5) == "reused", f"half an hour later, {label}: the receipt is reused")
            check("169.0h old" in reuse(head, 2), f"two hours later, {label}: refused ({reuse(head, 2)[-60:]})")
    check(decide(root, who, start + timedelta(hours=0.5))["gate"]["passed"] is True, "the final gate again after half an hour: passed")
    again = decide(root, who, start + timedelta(hours=2))
    check(again["gate"]["passed"] is False and "169.0h old" in str(again["summary"]["errors"]), "and after two hours: refused, though every report is new")
    old_report = journey(root, {"status": "pass"}, who, start)
    check("do not all say when" in str(old_report["summary"]["errors"]), "a campaign from before this was recorded: refused")

print("\n-- what the trials leave behind does not make the checkout dirty")
for name in ("voice-manual-observations.json", "voice-change-observations.json", "voice-change-observations-state.json"):
    ignored = subprocess.run(["git", "check-ignore", "-q", f"validation/{name}"], cwd=ROOT, check=False).returncode == 0
    check(ignored, name)

print(f"\n===== VOICE MANUAL EVIDENCE: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
