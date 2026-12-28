#!/usr/bin/env python3
"""Whose are the five manual voice trials? One answer for all who read them.

Rig 26/12: a file of 15/11 passed the baseline and Stage A for v2.0.23. The report around
it was new and named the right candidate; nobody asked the trials inside (#2275, 8090507358
and 8090538282). The baseline asks before it runs, and the campaign asks again from the
trials in the report, without trusting the baseline's own verdict.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import evidence_age

_moment = evidence_age.moment

SCHEMA = "kaliv-voice-manual-observations/v1"
#: The five trials and what sets each off. More may be reported; none of these may be missing.
TRIGGERS = {
    "manual-01": "tap stop during first audio chunk",
    "manual-02": "tap stop between audio chunks",
    "manual-03": "begin speaking during first audio chunk",
    "manual-04": "begin speaking between audio chunks",
    "manual-05": "network interruption during playback",
}
#: How old evidence may be: the campaign's default for a report, and here for each trial.
MAX_AGE_HOURS = evidence_age.MAX_AGE_HOURS
#: Two clocks read in the same minute may disagree; a trial may be that much "later".
CLOCK_SLACK = timedelta(minutes=1)


def trial_passes(trial: object) -> bool:
    if not isinstance(trial, dict):
        return False
    latency = trial.get("stop_latency_ms")
    return (
        trial.get("recognized") is True
        and trial.get("playback_stopped") is True
        and trial.get("stale_audio_resumed") is False
        and trial.get("ui_terminal_state") in ("cancelled", "idle")
        and isinstance(latency, (int, float))
        and not isinstance(latency, bool)
        and 0 <= float(latency) <= 30_000
    )


def too_old(trial: object, *, now: datetime, max_age_hours: float) -> bool:
    """Done too long ago, or at no known time."""
    when = _moment(trial.get("observed_at")) if isinstance(trial, dict) else None
    return when is None or now - when > timedelta(hours=max_age_hours)


def resumable(trial: object, *, now: datetime, max_age_hours: float) -> bool:
    """May a resumed run keep it? Not one from the future either: the clock was set back, and
    the baseline would refuse the file each time until the clock had caught up."""
    when = _moment(trial.get("observed_at")) if isinstance(trial, dict) else None
    return when is not None and when <= now + CLOCK_SLACK and not too_old(trial, now=now, max_age_hours=max_age_hours)


def binding_problems(manual: object, *, version: object, git_sha: object, made_by: datetime,
                     now: datetime, max_age_hours: float) -> list[str]:
    """Why these trials are not evidence for this candidate today; empty when they are.

    `made_by` is when the trials must have been done: now, or when the report was written.
    Their age is counted to `now`, so a new report does not make old trials new.
    `captured_at` is not used. It says when the file was written, and a resumed run writes a
    new one without a new trial. Only each trial's own `observed_at` says when it was done.
    """
    if not isinstance(manual, dict):
        return ["there are no manual observations"]
    found = []
    if manual.get("schema") != SCHEMA:
        found.append(f"their schema is {manual.get('schema')!r}")
    candidate = manual.get("candidate")
    if not isinstance(candidate, dict):
        found.append("they do not say which candidate they are from")
    else:
        for name, want in (("version", version), ("git_sha", git_sha)):
            if not want or candidate.get(name) != want:
                found.append(f"candidate {name} is {candidate.get(name)!r}, not {want!r}")
    device = manual.get("device")
    app_version = device.get("app_version") if isinstance(device, dict) else None
    if not version or app_version != version:
        found.append(f"the app on the phone was {app_version!r}, not {version!r}")
    trials = manual.get("trials")
    if not isinstance(trials, list) or len(trials) < len(TRIGGERS):
        return [*found, f"fewer than {len(TRIGGERS)} trials"]
    names = [trial.get("id") if isinstance(trial, dict) else None for trial in trials]
    if not all(isinstance(name, str) and name for name in names) or len(set(map(str, names))) != len(names):
        found.append("the trials do not have an id each")
    done = {name: trial.get("trigger") for name, trial in zip(names, trials) if isinstance(name, str)}
    wrong = [name for name, trigger in TRIGGERS.items() if done.get(name) != trigger]
    if wrong:
        found.append(f"missing or not as described: {', '.join(wrong)}")
    for name, trial in zip(names, trials):
        when = _moment(trial.get("observed_at")) if isinstance(trial, dict) else None
        if when is None:
            found.append(f"trial {name} does not say when it was done")
        elif when > made_by + CLOCK_SLACK:
            found.append(f"trial {name} is dated later than the report")
        elif too_old(trial, now=now, max_age_hours=max_age_hours):
            found.append(f"trial {name} is {(now - when).total_seconds() / 3600:.0f} h old; the limit is {max_age_hours:.0f} h")
    return found


def observed_between(manual: dict[str, Any]) -> tuple[str | None, str | None]:
    """When the first and the last trial was done, for the reader of the report."""
    moments = sorted(when for trial in manual.get("trials", []) if isinstance(trial, dict)
                     and (when := _moment(trial.get("observed_at"))) is not None)
    return (moments[0].isoformat(), moments[-1].isoformat()) if moments else (None, None)


def report_problems(report: dict[str, Any], *, version: object, git_sha: object,
                    now: datetime, max_age_hours: float) -> list[str]:
    """The same question to a finished baseline report, answered from the trials in it."""
    made_by = _moment(report.get("generated_at"))
    if made_by is None:
        return ["the report does not say when it was written"]
    manual = report.get("manual_observations")
    found = binding_problems(manual, version=version, git_sha=git_sha, made_by=made_by,
                             now=now, max_age_hours=max_age_hours)
    trials = manual.get("trials") if isinstance(manual, dict) else None
    if isinstance(trials, list):
        failed = [str(trial.get("id")) if isinstance(trial, dict) else "?" for trial in trials if not trial_passes(trial)]
        if failed:
            found.append(f"trials that did not pass: {', '.join(failed)}")
    return found
