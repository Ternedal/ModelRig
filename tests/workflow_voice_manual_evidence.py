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
    """The real collect() on typed answers. Returns why it stopped, or its exit code."""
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
check([trial["stop_latency_ms"] for trial in MANUAL["trials"]] == [2000, 2500, 300, 1000, 3000], "2 and 2,5 are seconds")
for typed in ("250", "2000", "-1", "", "2 s", "nan", "1e3"):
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
]
check(baseline_says(MANUAL) == "", "the collector's file is accepted")
for label, manual, why in BAD:
    said = baseline_says(manual)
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
    result: dict[str, Any] = {"errors": []}
    campaign._validate_voice(value, result, CANDIDATE, {})
    return result["errors"]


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
    ("trials done after the report", {**report(MANUAL), "generated_at": stamp(400)}, "dated later"),
):
    found = judged(value)
    check(any(why in problem for problem in found), f"{label}: refused ({'; '.join(found)[:80]})")

print("\n-- what the trials leave behind does not make the checkout dirty")
for name in ("voice-manual-observations.json", "voice-change-observations.json", "voice-change-observations-state.json"):
    ignored = subprocess.run(["git", "check-ignore", "-q", f"validation/{name}"], cwd=ROOT, check=False).returncode == 0
    check(ignored, name)

print(f"\n===== VOICE MANUAL EVIDENCE: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
raise SystemExit(1 if FAILED else 0)
