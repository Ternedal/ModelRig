#!/usr/bin/env python3
"""Contract for scripts/stage_b_authority.py (ADR-SYS-005, draft).

The tool decides whether a green Stage B chain run on main may stand in for a
commit, from GitHub's own run history and from nothing else. This test holds
it against a real git repository made here (a main line of commits with known
chain inputs), a made-up GitHub that answers the way the real one does
(counted, paged listings; one object per path), and real answers kept as
fixtures:

* what one attempt of one run shows: green, red, pending or nothing;
* the times of a chain job, under one contract;
* the fingerprint of a commit, read from git or through the API;
* main's line must be whole, and every listing of runs too;
* the two listings of runs, held to one contract;
* whose runs count;
* which evidence is newest, and when the order is open;
* nothing may move while it is read;
* the environment report of each job, whole and bound to that job;
* every answer that cannot be used is a no, in one form;
* ``accept``, the only reader a workflow may use, and ``look-back``, which is
  never a verdict.

Cases named P2.1 to P2.5 and N1 are the findings of review 6562614488 on the
earlier design, in which a cache record said these things of itself. P2-A to
P2-D are the findings of review 6573711101, P2-A.1, P2-B.1, P2-D.1 and
P2-D.2 those of review 6574597588, and P2-A.2 and P2-D.2a those of review
6577070441.

Run: python3 tests/workflow_stage_b_authority.py
"""
from __future__ import annotations

import atexit
import base64
import contextlib
import copy
import io
import json
import random
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stage_b_authority as tool  # noqa: E402
import stage_b_chain as chain  # noqa: E402

REPO = "owner/repo"
ENV = "ubuntu26-py3.12.16"
OTHER_ENV = "ubuntu24-py3.12.3"
NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
SOON = NOW + chain.CLOCK_SKEW  # the latest moment a time may show
MAIN = tool.SOURCES[0]
passed = failed = 0
malformed: list = []


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {label}")


def refused(action, label: str, kind: type = tool.AuthorityError) -> None:
    try:
        action()
        check(False, label)
    except kind:
        check(True, label)


def at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def job(name: str, attempt: int = 1, conclusion: str | None = "success", began: float = 5.0, ended: float = 3.0, steps: dict | None = None, caller: str = MAIN.caller, absent: tuple = ()) -> dict:
    """One job as GitHub lists it, without the ids a run gives it.

    A step named in ``steps`` has ended the way it says (None or "running": it
    is listed as running; "waiting": as not begun).
    The job's other named steps have ended green in a job that has ended, and
    run now in one that has not. ``absent`` steps are not listed at all, as
    GitHub does with a step the job never reached.
    """
    named = (tool.PREFIX_STEP, tool.CHAIN_STEP) if name == "stage-b-admission" else (tool.SHARD_STEP,)
    done = conclusion is not None
    listed = [{"name": "Set up job", "status": "completed", "conclusion": "success", "started_at": at(began), "completed_at": at(began)}]
    for key in [*named, *[key for key in (steps or {}) if key not in named]]:
        if key in absent:
            continue
        how = (steps or {}).get(key, "success" if done else None)
        if how == "waiting":  # it has not begun
            listed.append({"name": key, "status": "pending", "conclusion": None, "started_at": None, "completed_at": None})
        elif how in (None, "running"):  # it runs now, or it is still listed as running
            listed.append({"name": key, "status": "in_progress", "conclusion": None, "started_at": at(began), "completed_at": None})
        else:
            listed.append({"name": key, "status": "completed", "conclusion": how, "started_at": at(began), "completed_at": at(ended)})
    if not done:
        listed.append({"name": "Post Run actions/checkout", "status": "pending", "conclusion": None, "started_at": None, "completed_at": None})
    return {"name": f"{caller} / {name}", "run_attempt": attempt, "status": "completed" if done else "in_progress", "conclusion": conclusion, "created_at": at(began), "started_at": at(began), "completed_at": at(ended) if done else None, "steps": listed}


def nine(attempt: int = 1, began: float = 5.0, ended: float = 3.0, caller: str = MAIN.caller, **changed: dict) -> list[dict]:
    jobs = [job(name, attempt, **{"began": began, "ended": ended, "caller": caller, **changed.get(name.replace("-", "_"), {})}) for name in chain.REQUIRED_CHAIN_JOBS]
    return jobs + [{"name": "exact-head-core", "run_attempt": attempt, "status": "completed", "conclusion": "success", "created_at": at(began), "started_at": at(began), "completed_at": at(ended), "steps": []}]


def a_run(attempts: int = 1, status: str = "completed", made: float = 24 * 30, changed: float = 0.0) -> dict:
    """A run's record as the tool holds it, for looking at one attempt by itself: made long ago, last changed now."""
    return {"id": 1, "head_sha": "a" * 40, "run_attempt": attempts, "status": status, "calls_chain": True, "created_at": utc(at(made)), "updated_at": utc(at(changed))}


def parsed(jobs: list[dict], run_id: int = 1, sha: str = "a" * 40) -> list[dict]:
    """The jobs as the tool holds them once they have passed its boundary."""
    run = {"id": run_id, "head_sha": sha}
    return [tool._job(dict(item, id=1000 + index, run_id=run_id, head_sha=sha), run) for index, item in enumerate(jobs)]


def shows(jobs: list[dict], attempt: int = 1, finished: bool = True, caller: str = MAIN.caller, run: dict | None = None, now: datetime = NOW) -> dict:
    return tool.classify(parsed(jobs), attempt, caller=caller, finished=finished, run=run or a_run(max(attempt, 1), "completed" if finished else "in_progress"), now=now)


def state(jobs: list[dict], attempt: int = 1, finished: bool = True, caller: str = MAIN.caller, **more: object) -> str:
    return shows(jobs, attempt, finished, caller, **more)["state"]


RED_SHARD = {"stage_b_midchain_2": {"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}}}

# ---------------------------------------------------------------------------
print("== what one attempt shows ==")

green = shows(nine())
check(green["state"] == "green" and green["start"] == utc(at(5.0)) and green["end"] == utc(at(3.0)) and sorted(green["job_ids"]) == sorted(chain.REQUIRED_CHAIN_JOBS),
      "nine jobs green in a finished first attempt: green, with when the chain began and ended and the jobs' ids")
for label, jobs, attempt, want in (
    ("a shard red", nine(**RED_SHARD), 1, "red"),
    ("a shard job red though its own step was green (a later step failed)", nine(stage_b_midchain_2={"conclusion": "failure"}), 1, "red"),
    ("a shard job timed out", nine(stage_b_downstream_4={"conclusion": "timed_out"}), 1, "red"),
    ("the admission chain red behind a green prefix", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.CHAIN_STEP: "failure"}}), 1, "red"),
    ("the prefix red (product code)", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.PREFIX_STEP: "failure"}, "absent": (tool.CHAIN_STEP,)}), 1, "none"),
    ("the admission job red elsewhere", nine(stage_b_admission={"conclusion": "failure", "steps": {"Verify exact-head Stage-B shared cache": "failure"}}), 1, "none"),
    ("P2.1: prefix and chain taken from this head's cache", nine(stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("only the chain step skipped", nine(stage_b_admission={"steps": {tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("a shard skipped (a reused run)", nine(stage_b_midchain_1={"conclusion": "skipped", "absent": (tool.SHARD_STEP,)}), 1, "none"),
    ("a shard green without its own step", nine(stage_b_downstream_1={"steps": {tool.SHARD_STEP: "skipped"}}), 1, "none"),
    ("green in a second attempt", nine(attempt=2), 2, "none"),
    ("P2.2: attempt 2 in which no chain job ran again", nine(attempt=1), 2, "none"),
    ("a red shard in a second attempt", nine(attempt=2, stage_b_midchain_2b={"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}}), 2, "red"),
    ("no chain jobs at all (a draft)", nine()[-1:], 1, "none"),
):
    check(state(jobs, attempt) == want, f"{label}: {want}")
print("   -- the life of a step and of its job (P2-B.1) --")
for label, jobs, finished, want in (
    ("a shard's own step has gone red while its job still clears up", nine(stage_b_midchain_3={"conclusion": None, "steps": {tool.SHARD_STEP: "failure"}}), False, ("red", None)),
    ("a shard's own step has timed out while its job still clears up", nine(stage_b_midchain_3={"conclusion": None, "steps": {tool.SHARD_STEP: "timed_out"}}), False, ("red", None)),
    ("a shard's step went red and the job was then cancelled", nine(stage_b_midchain_3={"conclusion": "cancelled", "steps": {tool.SHARD_STEP: "failure"}}), True, ("red", utc(at(3.0)))),
    ("a shard was cancelled while its own step ran (broken off)", nine(stage_b_midchain_3={"conclusion": "cancelled", "steps": {tool.SHARD_STEP: "cancelled"}}), True, ("red", utc(at(3.0)))),
    ("a shard was cancelled under its own step, and GitHub still lists the step as running", nine(stage_b_midchain_3={"conclusion": "cancelled", "steps": {tool.SHARD_STEP: "running"}}), True, ("red", utc(at(3.0)))),
    ("a shard job failed under its own step (a lost runner), and the step is still listed as running", nine(stage_b_midchain_3={"conclusion": "failure", "steps": {tool.SHARD_STEP: "running"}}), True, ("red", utc(at(3.0)))),
    ("a shard was cancelled before its own step began (the step is not listed)", nine(stage_b_midchain_3={"conclusion": "cancelled", "absent": (tool.SHARD_STEP,)}), True, ("none", None)),
    ("a shard was cancelled before its own step began (the step is listed as waiting)", nine(stage_b_midchain_3={"conclusion": "cancelled", "steps": {tool.SHARD_STEP: "waiting"}}), True, ("none", None)),
    ("the admission job was cancelled under its chain, and the chain step is still listed as running", nine(stage_b_admission={"conclusion": "cancelled", "steps": {tool.CHAIN_STEP: "running"}}), True, ("red", utc(at(3.0)))),
    ("a shard was cancelled after its own step had ended green", nine(stage_b_midchain_3={"conclusion": "cancelled"}), True, ("none", None)),
    ("a shard's step runs now, and no step is red", nine(stage_b_midchain_3={"conclusion": None}), False, ("pending", None)),
    ("the admission chain has gone red while the job still clears up", nine(stage_b_admission={"conclusion": None, "steps": {tool.PREFIX_STEP: "success", tool.CHAIN_STEP: "failure"}}), False, ("red", None)),
    ("the admission chain was cancelled while it ran, behind a green prefix", nine(stage_b_admission={"conclusion": "cancelled", "steps": {tool.CHAIN_STEP: "cancelled"}}), True, ("red", utc(at(3.0)))),
    ("the admission job was cancelled while the prefix ran", nine(stage_b_admission={"conclusion": "cancelled", "steps": {tool.PREFIX_STEP: "cancelled"}, "absent": (tool.CHAIN_STEP,)}), True, ("none", None)),
    ("an attempt that waits and has no chain job yet", [], False, ("pending", None)),
    ("nine jobs green while the attempt itself has not ended", nine(), False, ("pending", None)),
):
    said = shows(jobs, finished=finished)
    check((said["state"], said.get("end")) == want, f"P2-B.1: {label}: {want[0]}{' at once, with no end yet' if want == ('red', None) else ''}")
print("   -- states the rules do not know (P2-D.2) --")
running = nine(stage_b_midchain_3={"conclusion": None})
for label, action in (
    ("an attempt said to have ended while one of its chain jobs has not", lambda: state(running, finished=True)),
    ("a chain job listed twice in one attempt (a second copy could hide a red one)", lambda: state(nine() + [job("stage-b-midchain-1")])),
    ("the chain's jobs under another name than this workflow's caller", lambda: state([dict(item, name=item["name"].replace(MAIN.caller, "test / stage-b-slices")) for item in nine()])),
    ("a shard that says success while its own step is red", lambda: state(nine(stage_b_midchain_1={"steps": {tool.SHARD_STEP: "failure"}}))),
    ("a shard that says success and lists no step of its own", lambda: state(nine(stage_b_midchain_1={"absent": (tool.SHARD_STEP,)}))),
    ("an admission job that says success and lists no chain step", lambda: state(nine(stage_b_admission={"absent": (tool.CHAIN_STEP,)}))),
    ("a shard's own step listed twice", lambda: state([dict(item, steps=item["steps"] + item["steps"][1:2]) if "midchain-1" in item["name"] else item for item in nine()])),
    ("a chain job that ended as neutral", lambda: state(nine(stage_b_midchain_1={"conclusion": "neutral"}))),
    ("a chain job that ended as action_required", lambda: state(nine(stage_b_midchain_1={"conclusion": "action_required"}))),
    ("a chain job that ran and ended before it began", lambda: state(nine(stage_b_midchain_1={"began": 2.0, "ended": 4.0}))),
    ("a job whose conclusion is a word GitHub does not use", lambda: state(nine(stage_b_midchain_1={"conclusion": "failed"}))),
    ("a job whose status is a word GitHub does not use", lambda: parsed([dict(job("stage-b-midchain-1", conclusion=None), status="waiting-for-something")])),
    ("a job outside the chain whose conclusion is a word GitHub does not use", lambda: parsed([dict(nine()[-1], conclusion="failed")])),
    ("a step outside the chain's own whose conclusion is a word GitHub does not use", lambda: state(nine(stage_b_midchain_1={"steps": {"Build backend": "passed"}}))),
    ("a step that waits under a word GitHub does not use", lambda: parsed([dict(job("stage-b-midchain-1", conclusion=None), steps=[{"name": "x", "status": "waiting", "conclusion": None, "started_at": None, "completed_at": None}])])),
    ("a step whose conclusion is a word GitHub does not use", lambda: state(nine(stage_b_midchain_1={"steps": {tool.SHARD_STEP: "passed"}}))),
    ("a step whose status is a word GitHub does not use", lambda: parsed([dict(job("stage-b-midchain-1"), steps=[{"name": "x", "status": "finished", "conclusion": "success", "started_at": at(1), "completed_at": at(1)}])])),
    ("a step that has ended without a conclusion", lambda: parsed([dict(job("stage-b-midchain-1"), steps=[{"name": "x", "status": "completed", "conclusion": None, "started_at": at(1), "completed_at": at(1)}])])),
    ("a step that has a conclusion and has not ended", lambda: parsed([dict(job("stage-b-midchain-1"), steps=[{"name": "x", "status": "in_progress", "conclusion": "success", "started_at": at(1), "completed_at": None}])])),
    ("a shard that says success while its own step is still listed as running", lambda: state(nine(stage_b_midchain_1={"steps": {tool.SHARD_STEP: "running"}}))),
    ("a job without its list of steps", lambda: parsed([{key: value for key, value in job("stage-b-midchain-1").items() if key != "steps"}])),
    ("a job whose steps are null", lambda: parsed([dict(job("stage-b-midchain-1"), steps=None)])),
    ("a job that has ended without a conclusion", lambda: parsed([dict(job("stage-b-midchain-1"), conclusion=None)])),
    ("a job that runs and has a conclusion", lambda: parsed([dict(job("stage-b-midchain-1", conclusion=None), conclusion="success")])),
):
    refused(action, f"P2-D.2: {label}: unusable, never read as nothing having happened")
check(state(nine(caller="test / stage-b-slices", **RED_SHARD), caller="test / stage-b-slices") == "red", "the same jobs under the caller the source names are read")
mixed = nine(attempt=2, stage_b_midchain_1={"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}})
mixed = [dict(item, run_attempt=1) if "midchain-1" not in item["name"] else item for item in mixed]
check(state(mixed, 2) == "red" and state(mixed, 1) == "none", "a run started again for one shard that went red: red in attempt 2; attempt 1 lacks that shard")
REAL = json.loads((ROOT / "tests" / "fixtures" / "stage_b_authority_run_52745374491.json").read_text(encoding="utf-8"))
REAL_REPO = "Ternedal/ModelRig"
LATER = utc("2026-12-31T19:00:00Z")  # after everything the fixture holds


def really(jobs: list[dict], run: dict, attempt: int = 1, finished: bool = True, now: datetime = LATER) -> dict:
    return tool.classify(jobs, attempt, caller=MAIN.caller, finished=finished, run=run, now=now)


real_run = tool._run(REAL["run"], REAL_REPO, LATER)
real_jobs = [tool._job(item, real_run) for item in REAL["jobs"]["jobs"]]
real = really(real_jobs, real_run)
check(real_run["source"] is MAIN and real_run["calls_chain"] and real["state"] == "green" and tool._stamp(real["start"]) == "2026-12-30T11:59:47Z" and tool._stamp(real["end"]) == "2026-12-30T14:13:05Z" and len(real["job_ids"]) == 9,
      "GitHub's own answer for main run 52745374491 (30/12) passes the boundary and is green")
check(really(real_jobs, real_run, 2)["state"] == "none", "and nothing in an attempt that run never had")
before, begun, ended_ = tool._as_of(real_jobs, 1, utc("2026-12-30T13:00:00Z"))
check(begun and not ended_ and really(before, real_run, finished=False, now=utc("2026-12-30T13:00:00Z"))["state"] == "pending", "looked at as it stood an hour into the run, the same answer is a pending attempt")
# Three older runs of main, from before the admission job's steps had today's names. Their shards are read as they are.
red_run = tool._run(REAL["red_shard"]["run"], REAL_REPO, LATER)
old_jobs = [tool._job(item, red_run) for item in REAL["red_shard"]["jobs"]["jobs"]]
real_red = really([item for item in old_jobs if not item["name"].endswith("stage-b-admission")], red_run)
check(red_run["conclusion"] == "failure" and (real_red["state"], real_red["why"], tool._stamp(real_red["end"])) == ("red", "stage-b-downstream-3 red or broken off", "2026-11-18T16:45:59Z"),
      "GitHub's own answer for the shards of main run 44305462572 (18/11), one of which went red: red, by that shard")
refused(lambda: really(old_jobs, red_run), "P2-D.2: with its admission job, which says success and lists no step of today's names, the same run is refused: a chain with other steps is not read as this chain")
gone = tool._run(REAL["cancelled"]["run"], REAL_REPO, LATER)
real_gone = really([item for item in (tool._job(item, gone) for item in REAL["cancelled"]["jobs"]["jobs"]) if not item["name"].endswith("stage-b-admission")], gone)
check(gone["conclusion"] == "cancelled" and real_gone["state"] == "red" and real_gone["why"].count("stage-b-") == 6, "P2-B.1: GitHub's own answer for the shards of main run 43186954411 (12/11), cancelled while six of them ran: the chain was broken off, and that is red")
lost_run = tool._run(REAL["runner_lost"]["run"], REAL_REPO, LATER)
lost_jobs = [tool._job(item, lost_run) for item in REAL["runner_lost"]["jobs"]["jobs"]]
stepless = [item for item in lost_jobs if item["conclusion"] == "failure" and not item["steps"]]
real_lost = really([item for item in lost_jobs if not item["name"].endswith("stage-b-admission")], lost_run)
check([item["name"] for item in stepless] == ["stage-b-slices / stage-b-downstream-3"] and (real_lost["state"], real_lost["why"]) == ("red", "stage-b-downstream-3 red or broken off"),
      "GitHub's own answer for the shards of main run 50983464823 (22/12): one shard failed after an hour without listing a single step (its runner was lost), and it is red by what its job says")
frozen_run = tool._run(REAL["frozen_step"]["run"], REAL_REPO, LATER)
frozen = tool._job(REAL["frozen_step"]["job"], frozen_run)
check(frozen["conclusion"] == "cancelled" and [step["status"] for step in frozen["steps"]].count("in_progress") == 1 and tool._step(frozen, "Full repository Python suite on exact head") == "running"
      and tool._broken(frozen, "Full repository Python suite on exact head") and not tool._broken(frozen, "Upload exact-head failed Python log"),
      "P2-B.1: GitHub's own answer for a job that was cancelled while a step ran (run 52540083473, 29/12): the job has ended, the step is still listed as running, and that reads as broken off; a step that never began does not")
flying_run = tool._run(REAL["in_flight"]["run"], REAL_REPO, LATER)
flying = tool._job(REAL["in_flight"]["job"], flying_run)
check(flying_run["status"] == "in_progress" and really([flying], flying_run, finished=False, now=utc("2026-12-31T18:00:00Z"))["state"] == "pending" and [step["status"] for step in flying["steps"]].count("in_progress") == 1
      and [(step["started_at"], step["completed_at"]) for step in flying["steps"] if step["status"] == "pending"] == [(None, None)] * 3,
      "GitHub's own answer for a shard whose step runs now, in a run that is going (main run 52988607279, 31/12): a step in progress with a start and no end, three that wait with neither; it passes the boundary and is pending")
print("   -- the times of a chain job: one contract (P2-D.2a) --")
whole = shows(nine(ended=3.0, stage_b_midchain_1={"conclusion": "failure", "ended": 4.0}))
check(whole["state"] == "red" and whole["end"] == utc(at(3.0)) and whole["start"] == utc(at(5.0)), "a finished red attempt ends when the last of its chain jobs ended, not when the red job did")


def timed(name: str = "stage-b-midchain-1", **times: object) -> list[dict]:
    """Nine jobs in which one job, or the own step of one job, carries other times than the rest."""
    step_times = {key[5:]: times.pop(key) for key in list(times) if key.startswith("step_")}
    jobs = nine(**{name.replace("-", "_"): {key: times.pop(key) for key in list(times) if key in ("conclusion", "steps", "absent", "began", "ended")}})
    own = tool.CHAIN_STEP if name == "stage-b-admission" else tool.SHARD_STEP
    return [dict(item, **times, steps=[dict(step, **step_times) if step["name"] == own else step for step in item["steps"]]) if item["name"].endswith(name) else item for item in jobs]


RED_HERE = {"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}}
for label, action in (
    ("a shard that went red and ended before it began", lambda: state(timed(began=2.0, ended=4.0, **RED_HERE))),
    ("a shard that was cancelled under its own step and ended before it began", lambda: state(timed(began=2.0, ended=4.0, conclusion="cancelled", steps={tool.SHARD_STEP: "cancelled"}))),
    ("a green shard that ended before it began", lambda: state(timed(began=2.0, ended=4.0))),
    ("a shard that has ended and has no start", lambda: state(timed(started_at=None))),
    ("a shard that runs and has no start", lambda: state(timed(conclusion=None, started_at=None), finished=False)),
    ("a red shard without a start", lambda: state(timed(started_at=None, **RED_HERE))),
    ("a shard that began before its run was made", lambda: state(nine(), run=a_run(made=4.5))),
    ("a red shard that began before its run was made", lambda: state(nine(**RED_SHARD), run=a_run(made=4.5))),
    ("a skipped shard that began before its run was made", lambda: state(timed(conclusion="skipped", absent=(tool.SHARD_STEP,), began=9.0, ended=9.0), run=a_run(made=8.0))),
    ("a shard that ended after its run, which has ended, last changed", lambda: state(nine(), run=a_run(changed=3.5))),
    ("a red shard that ended after its run, which has ended, last changed", lambda: state(nine(**RED_SHARD), run=a_run(changed=3.5))),
    ("a shard whose own step began before the job did", lambda: state(timed(step_started_at=at(5.5)))),
    ("a shard whose own step ended after the job did", lambda: state(timed(step_completed_at=at(2.5)))),
    ("a red shard whose own step ended after the job did", lambda: state(timed(step_completed_at=at(2.5), **RED_HERE))),
    ("the admission job whose chain step began before the job did", lambda: state(timed("stage-b-admission", step_started_at=at(5.5)))),
    ("a shard whose record was made after it began, in a first attempt (only a later attempt lists a job an earlier one ran)", lambda: state(timed(created_at=at(4.0)))),
    ("a shard with an end that has not been yet", lambda: state(timed(ended=-0.2), run=a_run(changed=-0.2))),
    ("a red shard with an end that has not been yet", lambda: state(timed(ended=-0.2, **RED_HERE), run=a_run(changed=-0.2))),
    ("a shard that runs, with a start that has not been yet", lambda: state(timed(conclusion=None, began=-0.2), finished=False)),
    ("a shard whose own step has an end that has not been yet", lambda: state(timed(conclusion=None, steps={tool.SHARD_STEP: "failure"}, ended=-0.2), finished=False)),
    ("a step that has ended before it began", lambda: parsed(timed(step_started_at=at(2.0)))),
    ("a step that has ended and has no start", lambda: parsed(timed(step_started_at=None))),
    ("a step that has ended and has no end", lambda: parsed(timed(step_completed_at=None))),
    ("a step that runs and has no start", lambda: parsed(timed(conclusion=None, step_started_at=None))),
    ("a step that runs and has an end", lambda: parsed(timed(conclusion=None, step_completed_at=at(4.0)))),
    ("a step that waits and has a start", lambda: parsed(timed(conclusion="cancelled", steps={tool.SHARD_STEP: "waiting"}, step_started_at=at(4.0)))),
    ("a step that waits and has an end", lambda: parsed(timed(conclusion="cancelled", steps={tool.SHARD_STEP: "waiting"}, step_completed_at=at(4.0)))),
    ("a job without the time its record was made", lambda: parsed([{key: value for key, value in job("stage-b-midchain-1").items() if key != "created_at"}])),
    ("a run that lists the chain's jobs and does not say that it calls the chain", lambda: state(nine(), run=dict(a_run(), calls_chain=False))),
    ("a shard that failed without listing a step, and ended before it began (a job that ran to an end of its own began, whatever it lists)",
     lambda: state([dict(job("stage-b-midchain-1", conclusion="failure", began=2.0, ended=4.0), steps=[]) if item["name"].endswith("midchain-1") else item for item in nine()])),
    ("a shard that timed out without listing a step, and ended before it began",
     lambda: state([dict(job("stage-b-midchain-1", conclusion="timed_out", began=2.0, ended=4.0), steps=[]) if item["name"].endswith("midchain-1") else item for item in nine()])),
    ("a job whose record was made at a time that has not been yet (a later attempt, a run that is going)", lambda: state([dict(item, created_at=at(-0.2)) for item in nine(attempt=2)], 2, finished=True, run=a_run(3, "in_progress"))),
    ("a job whose record was made before its run was", lambda: state(timed(created_at=at(6.0)), run=a_run(made=5.5))),
    ("a skipped job that ended before its run was made", lambda: state([dict(job("stage-b-downstream-1", conclusion="skipped", began=4.0, ended=6.0), steps=[]) if item["name"].endswith("downstream-1") else item for item in nine()], run=a_run(made=5.5))),
    ("a job that began its work, with a record made after its run, which has ended, last changed", lambda: state([dict(item, created_at=at(1.0)) for item in nine(attempt=2)], 2, run=a_run(2, changed=2.0))),
    ("a job that waits and lists a step that began", lambda: state([dict(job("stage-b-midchain-1", conclusion=None), status="queued", started_at=None) if item["name"].endswith("midchain-1") else item for item in nine()], finished=False)),
    ("a job that waits, has a start, and lists a step that began", lambda: state([dict(job("stage-b-midchain-1", conclusion=None), status="queued") if item["name"].endswith("midchain-1") else item for item in nine()], finished=False)),
    ("a shard cancelled under its own step, which is still listed as running and began after the job ended", lambda: state(timed(conclusion="cancelled", steps={tool.SHARD_STEP: "running"}, step_started_at=at(2.5)))),
    ("a red shard whose own step began after the job ended", lambda: state(timed(step_started_at=at(2.5), step_completed_at=at(2.4), **RED_HERE))),
    ("a shard whose own step ended before the job began", lambda: state(timed(step_started_at=at(5.6), step_completed_at=at(5.5)))),
    ("a shard that runs, whose own step ended before the job began", lambda: state(timed(conclusion=None, steps={tool.SHARD_STEP: "failure"}, step_started_at=at(5.6), step_completed_at=at(5.5), ended=5.5), finished=False)),
    ("a shard whose only step runs now, and began before the job did",
     lambda: state([dict(job("stage-b-midchain-1", conclusion=None), steps=[{"name": tool.SHARD_STEP, "status": "in_progress", "conclusion": None, "started_at": at(5.5), "completed_at": None}]) if item["name"].endswith("midchain-1") else item
                    for item in nine()], finished=False)),
):
    refused(action, f"P2-D.2a: {label}: unusable, never read as a time and never as nothing having happened")
refused(lambda: tool.weigh([{"state": "green", "run_id": 1, "run_attempt": 1, "start": NOW - timedelta(hours=1), "end": NOW - timedelta(hours=2)}], now=NOW, max_age_days=14), "P2-D.2a: weigh refuses evidence that ended before it began by itself")
check(state(nine(), run=a_run(made=5.0, changed=3.0)) == "green" and state(nine(), run=a_run(changed=3.5, status="in_progress"), finished=False) == "pending",
      "a run made in the second its first job began and last changed in the second its last job ended is in order; while a run is going its last change is no bound")
check(shows(nine(ended=-0.05), run=a_run(changed=-0.05))["state"] == "green", "a time less than five minutes ahead of the asking runner's clock is clock skew, not the future")
# What GitHub is seen to do with jobs that never began, kept as it is.
for seconds in (1, 11, 743):
    late = dict(job("stage-b-downstream-1", conclusion="skipped", began=4.0 - seconds / 3600, ended=4.0), steps=[])
    said = shows([late if item["name"].endswith("downstream-1") else item for item in nine(**RED_SHARD)])
    check(said["state"] == "red" and said["end"] == max(utc(at(3.0)), utc(at(4.0 - seconds / 3600))) and said["start"] == utc(at(5.0)),
          f"P2-D.2a: a skipped job whose start is {seconds} s after its end (as GitHub lists them) is not refused; its times are in no order, so only the latest of them is read, and its start is never an attempt's start")
early = dict(job("stage-b-downstream-1", conclusion="skipped", began=5.5, ended=5.6), steps=[])
check(shows([early if item["name"].endswith("downstream-1") else item for item in nine(**RED_SHARD)])["start"] == utc(at(5.0)),
      "P2-D.2a: a job that never began does not give an attempt its start, however early the start it carries")
tail = dict(job("stage-b-downstream-1", conclusion="skipped", began=2.5, ended=2.6), steps=[])
check(shows([tail if item["name"].endswith("downstream-1") else item for item in nine(**RED_SHARD)])["end"] == utc(at(2.5)),
      "P2-D.2a: a red attempt ends at the latest time any of its chain jobs shows: a job skipped after the others ended carries that time as its start")
check(state([dict(job("stage-b-midchain-3", conclusion="cancelled", began=4.0 - 1 / 3600, ended=4.0), steps=[]) if item["name"].endswith("midchain-3") else item for item in nine()]) == "none",
      "P2-D.2a: a job cancelled before its first step, with a start one second after its end and no steps (as GitHub lists them), is not refused and shows nothing")
waits = [dict(job("stage-b-midchain-1", conclusion=None), status="queued", started_at=None, steps=[]) if item["name"].endswith("midchain-1") else item for item in nine()]
check(state(waits, finished=False) == "pending" and state([dict(item, steps=[step for step in item["steps"] if step["status"] == "pending"]) if item["status"] == "queued" else item for item in
                                                                 [dict(job("stage-b-midchain-1", conclusion=None), status="queued", started_at=None) if item["name"].endswith("midchain-1") else item for item in nine()]], finished=False) == "pending",
      "P2-D.2a: a job that waits, with no start and no step that began (none listed, or only steps that wait), is in order: the attempt is pending")
after_the_run = [dict(job("stage-b-downstream-1", conclusion="skipped", began=1.99, ended=2.0), created_at=at(1.99), steps=[]) if item["name"].endswith("downstream-1") else item for item in nine(**RED_SHARD)]
check(state(after_the_run, run=a_run(changed=2.0)) == "red", "P2-D.2a: a skipped job whose record was made, and whose start is, ten seconds after its run last changed (as GitHub lists them) is not refused: the bound is for jobs that began their work")
check(state([dict(item, created_at=at(1.0)) for item in nine(attempt=2)], 2, finished=True, run=a_run(3, "in_progress", changed=2.0)) == "none",
      "P2-D.2a: while a run is going, the time of its last change bounds neither the ends of its jobs nor the making of their records")
copied = [dict(item, created_at=at(1.0)) for item in nine(attempt=2, **RED_SHARD)]
check(shows(copied, 2, run=a_run(2))["state"] == "red" and shows([dict(item, created_at=at(1.0)) for item in nine(attempt=2)], 2, run=a_run(2))["state"] == "none",
      "P2-D.2a: jobs a partial re-run did not run again are listed in the new attempt with their old times and a record made later: they pass, a red one of them is red there too, and green ones are not a green")
again = REAL["partial_rerun"]
again_run = tool._run(again["run"], REAL_REPO, LATER)
first, second = ([tool._job(item, again_run) for item in again["attempts"][key]] for key in ("1", "2"))
kept_ = [item for item in second if item["conclusion"] == "success" and item["created_at"] > item["completed_at"]]
ran_again = [item for item in second if item["conclusion"] == "failure"]
for item in first + second:
    tool._usable_times(item, again_run, item["run_attempt"], LATER)
check(again_run["run_attempt"] == 2 and {item["run_attempt"] for item in second} == {2} and len(kept_) == 1 and len(ran_again) == 1 and ran_again[0]["created_at"] <= ran_again[0]["started_at"]
      and [(item["started_at"], item["completed_at"], len(item["steps"])) for item in first if item["name"] == kept_[0]["name"]] == [(kept_[0]["started_at"], kept_[0]["completed_at"], len(kept_[0]["steps"]))],
      "GitHub's own answer for run 50254210477 (18/12), whose second attempt ran one failed job again: the job it did not run again is listed in attempt 2 with that attempt's number, a record made an hour after it ended, and the times and steps of attempt 1; every job of both attempts passes the time contract")
refused(lambda: tool._usable_times(kept_[0], again_run, 1, LATER), "and the same record in a first attempt would be refused")
between = again_run["created_at"] + (again_run["started_at"] - again_run["created_at"]) / 2
then_first, then_second = tool._as_of(first + second, 1, between), tool._as_of(second, 2, between)
check(again_run["started_at"] > again_run["created_at"] and then_second == ([], False, False) and then_first[1:] == (True, True) and {item["run_attempt"] for item in then_first[0]} == {1},
      "looked at as it stood between its two attempts, the same answer shows a finished first attempt and no second one: a job whose record was made later was not there to see, whatever times it carries")
late_skip = next(item for item in second if item["conclusion"] == "skipped")
early_skip = next(item for item in first if item["conclusion"] == "skipped")
check(early_skip["started_at"] > early_skip["completed_at"] and early_skip["steps"] == [] and late_skip["steps"] == [], "the same answer holds a skipped job whose start is after its end, and that has no steps")
print("   -- an admission job that ended red without a step (a lost runner) --")
for label, changed, want in (
    ("the admission job failed and lists no step at all", {"conclusion": "failure"}, "red"),
    ("the admission job timed out and lists no step at all", {"conclusion": "timed_out"}, "red"),
    ("the admission job was cancelled and lists no step at all (it never began)", {"conclusion": "cancelled"}, "none"),
    ("the admission job was skipped and lists no step at all", {"conclusion": "skipped"}, "none"),
):
    jobs = [dict(job("stage-b-admission", **changed), steps=[]) if item["name"].endswith("stage-b-admission") else item for item in nine()]
    check(state(jobs) == want, f"P2-D.2a: {label}: {want}{' (it cannot be shown that it was the prefix that failed)' if want == 'red' else ''}")
check(state([dict(item, steps=[]) if item["name"].endswith("midchain-2") else item for item in nine(**RED_SHARD)]) == "red", "a shard that failed and lists no step at all is red by its job, as before")

# ---------------------------------------------------------------------------
print("== the fingerprint of a commit ==")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def commit(repo: Path, message: str, **files: str) -> str:
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def tree_api(repo: Path, sha: str, spoil: str = "") -> dict:
    """GitHub's answers for one commit of a local repository."""
    entries, list_blob = [], None
    for record in git(repo, "ls-tree", "-r", "-t", "-z", sha).split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        mode, kind, obj = meta.split()
        entries.append({"path": path, "mode": mode, "type": kind, "sha": obj})
        if path == chain.INPUTS_FILE:
            list_blob = obj
    if spoil == "shuffled":
        random.Random(7).shuffle(entries)
    if spoil == "twice":
        entries.append(dict(entries[-1]))
    answers = {f"repos/{REPO}/git/trees/{sha}?recursive=1": {"sha": sha, "tree": entries, "truncated": spoil == "truncated"}}
    if spoil == "unsaid":
        del answers[f"repos/{REPO}/git/trees/{sha}?recursive=1"]["truncated"]
    if list_blob:
        raw = subprocess.run(["git", "cat-file", "blob", list_blob], cwd=repo, capture_output=True, check=True).stdout
        answers[f"repos/{REPO}/git/blobs/{list_blob}"] = {"encoding": "utf-8" if spoil == "encoding" else "base64", "content": base64.b64encode(raw + (b"# more\n" if spoil == "other bytes" else b"")).decode("ascii")}
    return answers


WORK = Path(tempfile.mkdtemp(prefix="stage-b-authority-"))
atexit.register(shutil.rmtree, WORK, True)
CLONE = WORK / "clone"
CLONE.mkdir()
git(CLONE, "init", "-q")
LIST = "\n".join(("chain/**", *chain.REQUIRED_SELF_INPUTS)) + "\n"
C: dict[str, str] = {}
# Main's line: a commit from before the list existed, three with the inputs called F, one with other inputs (G), and two with F again.
C["nolist"] = commit(CLONE, "before the list", **{"chain/a.txt": "a\n", "chain/deep/b.txt": "b\n", "other.txt": "0\n",
                                                # Names whose order differs between a tree walked directory by directory and one sorted as plain text.
                                                "chain/a-b": "1\n", "chain/a/c": "2\n", "chain/a.b": "3\n", "chain/a0": "4\n", "chain/æ": "5\n",
                                                **{name: f"# {name}\n" for name in chain.REQUIRED_SELF_INPUTS[1:]}})
C["f1"] = commit(CLONE, "the list", **{chain.INPUTS_FILE: LIST})
C["f2"] = commit(CLONE, "outside the inputs", **{"other.txt": "2\n"})
C["f3"] = commit(CLONE, "outside the inputs again", **{"other.txt": "3\n"})
C["g4"] = commit(CLONE, "inside the inputs", **{"chain/deep/b.txt": "changed\n"})
git(CLONE, "checkout", "-q", "-b", "side", C["f3"])
C["side"] = commit(CLONE, "a branch that is merged into main", **{"side.txt": "s\n"})
git(CLONE, "checkout", "-q", "-")
git(CLONE, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "--no-commit", "side")
C["f5"] = commit(CLONE, "and back, by a merge", **{"chain/deep/b.txt": "b\n"})
C["f6"] = commit(CLONE, "main's tip", **{"other.txt": "6\n"})
git(CLONE, "update-ref", tool.MAIN_REF, C["f6"])
# Beside main: a pull request's head with F, one with inputs nobody has run (H), and a release branch with F.
git(CLONE, "checkout", "-q", "-b", "pr")
C["pr"] = commit(CLONE, "a pull request", **{"other.txt": "pr\n"})
C["ph"] = commit(CLONE, "a pull request that changes an input", **{"chain/deep/b.txt": "h\n"})
git(CLONE, "checkout", "-q", "-b", "rel", C["f3"])
C["rel"] = commit(CLONE, "a release branch", **{"other.txt": "rel\n"})
git(CLONE, "checkout", "-q", "pr")
FP = {kind: chain.compute(CLONE, C[name])["chain_fingerprint"] for kind, name in (("F", "f1"), ("G", "g4"), ("H", "ph"))}
check(len(set(FP.values())) == 3 and all(chain.compute(CLONE, C[name])["chain_fingerprint"] == FP["F"] for name in ("f2", "f3", "f5", "f6", "pr", "rel", "side")) and len(git(CLONE, "rev-list", "--parents", "-n", "1", C["f5"]).split()) == 3,
      "the test's own repository: three sets of inputs, F on five of main's commits (one of them a merge) and on three commits beside main")

one, three, four = C["f1"], C["g4"], C["nolist"]
answers = tree_api(CLONE, one)
local = FP["F"]
check(tool.fingerprint_of_commit(answers.__getitem__, REPO, one) == local, "the API's tree gives the fingerprint git gives")
check(tool.fingerprint_of_commit(tree_api(CLONE, one, "shuffled").__getitem__, REPO, one) == local, "in whatever order GitHub lists the tree: the entries are sorted before they are hashed")
never = lambda path: (_ for _ in ()).throw(tool.AuthorityError(f"asked GitHub for {path}"))  # noqa: E731
here = tool.Inputs(never, REPO, CLONE)
check(here.of(one) == local and (here.local, here.remote) == (1, 0), "a commit that is in this clone is fingerprinted from its git objects, with no call to GitHub")
git(CLONE, "replace", one, three)
swapped = subprocess.run(["git", "ls-tree", "-r", one], cwd=CLONE, capture_output=True, text=True, check=True, env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(WORK)}).stdout
check(swapped == git(CLONE, "ls-tree", "-r", three) and tool.Inputs(never, REPO, CLONE).of(one) == local,
      "a replace ref in the clone makes git show another tree under the commit's id; the tool switches replace refs off and still reads the commit's own")
git(CLONE, "replace", "-d", one)
check(tool.fingerprint_of_commit(tree_api(CLONE, C["f2"]).__getitem__, REPO, C["f2"]) == local, "a commit that changes a file outside the list: the same fingerprint")
check(tool.fingerprint_of_commit(tree_api(CLONE, three).__getitem__, REPO, three) == FP["G"] != local and here.of(three) == FP["G"], "a commit that changes an input: another fingerprint, and again git's, by both ways")
absent = "e" * 40
elsewhere = tool.Inputs({key.replace(one, absent): value for key, value in answers.items()}.__getitem__, REPO, CLONE)
check(elsewhere.of(absent) == local and (elsewhere.local, elsewhere.remote) == (0, 1), "a commit that is not in this clone is read through the API instead")
for spoil in ("truncated", "unsaid", "encoding", "other bytes", "twice"):
    refused(lambda spoil=spoil: tool.fingerprint_of_commit(tree_api(CLONE, one, spoil).__getitem__, REPO, one), f"P2-D: a tree or list that came {spoil} is refused, not fingerprinted")
refused(lambda: tool.fingerprint_of_commit(answers.__getitem__, REPO, "HEAD"), "a name that is not a commit id is refused")


def list_lost(path: str) -> object:
    if "/git/blobs/" in path:
        raise ValueError("the list did not come")
    return answers[path]


refused(lambda: tool.fingerprint_of_commit(list_lost, REPO, one), "P2-D: a list that could not be fetched is an error, whatever kind of error, and never a commit without a list", ValueError)
for label, change in (("a tree that is not a list", lambda body: dict(body, tree="x")), ("a file without a path", lambda body: dict(body, tree=[{key: value for key, value in item.items() if key != "path"} if item["type"] == "blob" else item for item in body["tree"]])),
                      ("an entry of a kind git does not have", lambda body: dict(body, tree=[dict(body["tree"][0], type="tag")] + body["tree"][1:])), ("an entry whose object id is not one", lambda body: dict(body, tree=[dict(item, sha="x") for item in body["tree"]]))):
    spoiled = {key: change(value) if "/git/trees/" in key else value for key, value in tree_api(CLONE, one).items()}
    refused(lambda spoiled=spoiled: tool.fingerprint_of_commit(spoiled.__getitem__, REPO, one), f"P2-D.2: {label} is refused")

check(tool.fingerprint_of_commit(tree_api(CLONE, four).__getitem__, REPO, four) is None and here.of(four) is None, "a commit without an input list has no fingerprint: its inputs are not these")
git(CLONE, "checkout", "-q", "-b", "odd", C["f6"])
five = commit(CLONE, "a list that matches nothing", **{chain.INPUTS_FILE: "no/such/file.txt\n"})
git(CLONE, "checkout", "-q", "pr")
check(tool.fingerprint_of_commit(tree_api(CLONE, five).__getitem__, REPO, five) is None and here.of(five) is None, "nor has a commit whose list cannot be used")
FAR = WORK / "far"
FAR.mkdir()
git(FAR, "init", "-q")
far_sha = commit(FAR, "another repository's commit, with a list this clone does not hold", **{chain.INPUTS_FILE: LIST + "# elsewhere\n", "chain/a.txt": "a\n", **{name: f"# {name}\n" for name in chain.REQUIRED_SELF_INPUTS[1:]}})
TREES = {"e" * 40: {key.replace(one, "e" * 40): value for key, value in answers.items()}, "d" * 40: {key.replace(three, "d" * 40): value for key, value in tree_api(CLONE, three).items()},
         "c" * 40: {key.replace(far_sha, "c" * 40): value for key, value in tree_api(FAR, far_sha).items()}}

# ---------------------------------------------------------------------------
print("== main's line in the clone (P2-A.1) ==")

line = tool.Mainline(CLONE, tool.MAIN_REF)
check(line.commits == [C[name] for name in ("f6", "f5", "g4", "f3", "f2", "f1", "nolist")] and line.tip == C["f6"] and C["side"] not in line.on_line,
      "main's first-parent line is read from the clone, newest first, back to the first commit: the commits main has pointed at, not the commits a merge brought in")
check(line.with_inputs(FP["F"], line.list_oid(C["pr"]), tool.Inputs(never, REPO, CLONE)) == [C[name] for name in ("f6", "f5", "f3", "f2", "f1")],
      "the commits on it with the asked inputs: five, on both sides of the commit that had others; found with git alone, however old they are")
check(line.with_inputs(FP["H"], line.list_oid(C["ph"]), tool.Inputs(never, REPO, CLONE)) == [] and line.list_oid(C["nolist"]) is None, "inputs that main never had are on none of its commits; a commit from before the list has no list")
shallow = WORK / "shallow"
subprocess.run(["git", "clone", "-q", "--depth", "3", "--no-local", "--branch", "pr", f"file://{CLONE}", str(shallow)], check=True, capture_output=True)
git(shallow, "update-ref", tool.MAIN_REF, C["f6"])
refused(lambda: tool.Mainline(shallow, tool.MAIN_REF), "P2-A.1: a clone that holds only the last commits of main cannot show which commits had these inputs: incomplete", tool.Incomplete)
grafted = WORK / "grafted"
subprocess.run(["git", "clone", "-q", "--no-local", "--branch", "pr", f"file://{CLONE}", str(grafted)], check=True, capture_output=True)
git(grafted, "update-ref", tool.MAIN_REF, C["f6"])
check(tool.Mainline(grafted, tool.MAIN_REF).commits == line.commits, "a whole clone of the same repository gives the same line")
(grafted / ".git" / "info").mkdir(exist_ok=True)
(grafted / ".git" / "info" / "grafts").write_text(f"{C['f5']}\n")
refused(lambda: tool.Mainline(grafted, tool.MAIN_REF), "a clone in which a grafts file cuts main's history: incomplete", tool.Incomplete)
refused(lambda: tool.Mainline(CLONE, "refs/remotes/origin/nowhere"), "a clone without the ref for main: incomplete", tool.Incomplete)

# From here on the repositories do not change, and git answers the same question the same way. The decisions
# below ask it the same few questions a thousand times, so its answers are kept.
kept: dict[tuple, object] = {}


def keeping(ask):
    def asked(root: Path, *args: str):
        key = (ask.__name__, str(root), args)
        if key not in kept:
            kept[key] = ask(root, *args)
        return kept[key]
    return asked


chain.rf._git, chain._git_bytes = keeping(chain.rf._git), keeping(chain._git_bytes)

# ---------------------------------------------------------------------------


class GitHub:
    """A made-up GitHub: runs of each workflow, their jobs, the jobs' check runs and notices, and where main is.

    It answers the paths the tool asks the way the real API does: a listing is
    filtered by ``head_sha``, ``created`` and ``branch``, counted, and cut into
    pages.
    """

    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.jobs: dict[tuple[int, int], list[dict]] = {}
        self.checks: dict[int, dict] = {}
        self.notes: dict[int, list[dict]] = {}
        self.compare: dict[str, dict] = {}
        self.main = C["f6"]
        self.calls: list[str] = []
        self.hooks: list[list] = []
        self.spoil: list[tuple[str, object]] = []
        self.corrupt: tuple[int, object] | None = None

    def run(self, run_id: int, created: float, attempts: list[list[dict]], *, on: str = "f6", sha: str | None = None, event: str = "push", branch: str = "main", repo: str = REPO, workflow: str = MAIN.workflow,
            status: str = "completed", conclusion: str | None = None, environment: object = ENV, behind_main: bool | None = None, other_notes: list | None = None, calls_chain: bool | None = None,
            references: tuple = ()) -> "GitHub":
        sha = sha or C[on]
        calls_chain = any(workflow == source.workflow for source in tool.SOURCES) if calls_chain is None else calls_chain
        if conclusion is None and status == "completed":
            last = [item for item in (attempts[-1] if attempts else []) if item["run_attempt"] == max(len(attempts), 1)]
            conclusion = "failure" if any(item["conclusion"] in ("failure", "timed_out") for item in last) else "cancelled" if any(item["conclusion"] == "cancelled" for item in last) else "success"
        times = sorted(item[key] for jobs in attempts for item in jobs for key in ("started_at", "completed_at") if item.get(key))
        newest = [item["started_at"] for item in (attempts[-1] if attempts else []) if item["run_attempt"] == len(attempts) and item.get("started_at")]
        self.runs.append({"id": run_id, "head_sha": sha, "event": event, "head_branch": branch, "head_repository": {"full_name": repo}, "repository": {"full_name": REPO}, "path": f".github/workflows/{workflow}",
                          "workflow_id": 1000 + sum(map(ord, workflow)), "run_attempt": max(len(attempts), 1), "status": status, "conclusion": conclusion if status == "completed" else None, "created_at": at(created),
                          "run_started_at": min(newest) if len(attempts) > 1 and newest else at(created), "updated_at": max([at(created), *times]) if status == "completed" else at(0),
                          "referenced_workflows": [{"path": path, "sha": sha, "ref": f"refs/heads/{branch}"} for path in (*references, *((f"{REPO}/.github/workflows/_tests.yml@{sha}", f"{REPO}/{tool.CHAIN_WORKFLOW}@{sha}") if calls_chain else ()))]})
        behind_main = sha in (C[name] for name in ("f6", "f5", "g4", "f3", "f2", "f1", "nolist")) if behind_main is None else behind_main
        self.compare[sha] = {"status": "ahead" if behind_main else "diverged", "base_commit": {"sha": sha}, "merge_base_commit": {"sha": sha if behind_main else "0" * 40}}
        for number, jobs in enumerate(attempts or [[]], start=1):
            listed = []
            for index, item in enumerate(jobs):
                item = dict(item, id=run_id * 1000 + item["run_attempt"] * 100 + index, run_id=run_id, head_sha=sha)
                listed.append(item)
                if item["run_attempt"] != number:
                    continue
                said = environment.get(item["name"].rpartition(" / ")[2], ENV) if isinstance(environment, dict) else environment
                self.notes[item["id"]] = list(other_notes or []) + ([] if said is None else [{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": said}])
                self.checks[item["id"]] = {"id": item["id"], "head_sha": sha, "name": item["name"], "status": item["status"], "details_url": f"https://github.com/{REPO}/actions/runs/{run_id}/job/{item['id']}",
                                           "app": {"id": tool.ACTIONS_APP_ID}, "output": {"annotations_count": len(self.notes[item["id"]])}}
            self.jobs[(run_id, number)] = listed
        return self

    def when(self, part: str, nth: int, action) -> "GitHub":
        """Something happens on GitHub just before it answers the nth call whose path holds ``part``."""
        self.hooks.append([part, nth, action, 0])
        return self

    def _answer(self, path: str) -> object:
        base, _, query = path.removeprefix(f"repos/{REPO}/").partition("?")
        asked = dict(item.split("=", 1) for item in query.split("&")) if query else {}
        per, page = int(asked.get("per_page", 30)), int(asked.get("page", 1))
        cut = slice((page - 1) * per, page * per)
        parts = base.split("/")
        if base == "git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": {"sha": self.main, "type": "commit"}}
        if base == "actions/runs" or base.startswith("actions/workflows/"):
            since = unquote(asked.get("created", ">=")).removeprefix(">=")
            runs = sorted((run for run in self.runs if run["created_at"] >= since and asked.get("branch") in (None, run["head_branch"]) and asked.get("head_sha") in (None, run["head_sha"])
                           and (base == "actions/runs" or run["path"].endswith("/" + parts[2]))), key=lambda run: (run["created_at"], run["id"]), reverse=True)
            return {"total_count": len(runs), "workflow_runs": copy.deepcopy(runs[cut])}
        if base.startswith("actions/runs/") and len(parts) == 3:
            return copy.deepcopy(next(run for run in self.runs if run["id"] == int(parts[2])))
        if base.startswith("actions/runs/"):
            jobs = self.jobs[(int(parts[2]), int(parts[4]))]
            return {"total_count": len(jobs), "jobs": copy.deepcopy(jobs[cut])}
        if base.startswith("check-runs/"):
            return copy.deepcopy(self.notes[int(parts[1])][cut] if base.endswith("/annotations") else self.checks[int(parts[1])])
        if base.startswith("compare/"):
            return copy.deepcopy(self.compare[parts[1].split("...")[0]])
        if base.startswith("git/trees/") or base.startswith("git/blobs/"):
            return next(copy.deepcopy(answers[path]) for answers in TREES.values() if path in answers)
        raise tool.AuthorityError(f"404: {path}")

    def api(self, path: str) -> object:
        self.calls.append(path)
        for hook in self.hooks:
            if hook[0] in path:
                hook[3] += 1
                if hook[3] == hook[1]:
                    hook[2](self)
        if self.corrupt and self.corrupt[0] == len(self.calls):
            if isinstance(self.corrupt[1], BaseException):
                raise self.corrupt[1]
            return self.corrupt[1]
        answer = self._answer(path)
        for part, change in self.spoil:
            if part in path:
                answer = change(answer)
        return answer

    def decide(self, environment: object = ENV, ask: str = "pr", **more: object) -> dict:
        said = tool.decide(self.api, REPO, C[ask], environment, now=more.pop("now", NOW), root=more.pop("root", CLONE), **more)
        try:
            tool.check_verdict(said)
        except Exception as exc:  # noqa: BLE001
            malformed.append((str(exc), said))
        return said


def rule(hub: GitHub, **more: object) -> tuple:
    said = hub.decide(**more)
    return said["reuse"], said["rule"], (said["source"] or {}).get("run_id")


def one_green() -> GitHub:
    return GitHub().run(7, 6, [nine(began=5, ended=3)])


def red_at(began: float, ended: float, run_id: int = 8, on: str = "f5") -> GitHub:
    return GitHub().run(run_id, began + 0.5, [nine(began=began, ended=ended, **RED_SHARD)], on=on)


def also_red(hub: GitHub, began: float, ended: float, run_id: int = 8, on: str = "f5", **more: object) -> GitHub:
    return hub.run(run_id, began + 0.5, [nine(began=began, ended=ended, **RED_SHARD)], on=on, **more)


RUNS_OF = "actions/runs?head_sha="

# ---------------------------------------------------------------------------
print("== every run of every commit with these inputs (P2-A, P2-A.1) ==")

check(rule(one_green()) == (True, None, 7), "one green run on main for these inputs, in this environment: it may stand in for a pull request with the same inputs")
hub = one_green()
said = hub.decide()
by_commit = [call for call in hub.calls if RUNS_OF in call]
check(said["history"] == {"main": C["f6"], "first_parent_commits": 7, "same_input_commits": 5, "runs": 1, "attempts_read": 1, "passed_over": 0, "commits_fingerprinted": 6, "api_calls": len(hub.calls), "max_age_days": 14}
      and [call.split("head_sha=")[1][:40] for call in by_commit[:5]] == [C[name] for name in ("f6", "f5", "f3", "f2", "f1")] and len(by_commit) == 10,
      "the answer says what was read: main's seven commits, the six with this input list fingerprinted from git, the five with these inputs, each one's runs listed by its commit (and once more at the end)")
other_way = [call.split("/actions/workflows/")[1].split("&per_page")[0] for call in hub.calls if "/actions/workflows/" in call]
check(other_way[:4] == [f"{source.workflow}/runs?created=%3E%3D{at(24 * 15)}" + ("&branch=main" if source.branch else "") for source in tool.SOURCES] and len(other_way) == 8,
      "beside them, each source's runs of the last 15 days listed the other way: by branch main for three of them, on every ref for release builds (a release build names its tag)")
check(rule(one_green(), ask="ph") == (False, "none", None) and one_green().decide(ask="ph")["history"]["same_input_commits"] == 0, "a pull request whose inputs main never had: no commit to look at, and nothing to stand in")
check(rule(GitHub()) == (False, "none", None) and rule(GitHub().run(7, 6, [nine()], on="g4")) == (False, "none", None), "no run, or only a run for a commit with other inputs: nothing to stand in")
for label, hub in (
    ("a run made 200 days ago that is started again today and goes red", GitHub().run(9, 30, [nine(began=29, ended=27)]).run(7, 24 * 200, [nine(began=24 * 200 - 1, ended=24 * 200 - 3), nine(attempt=2, began=2, ended=0.5, **RED_SHARD)], on="f1")),
    ("a run that waited 150 days for a runner, ran today and went red", GitHub().run(9, 30, [nine(began=29, ended=27)]).run(7, 24 * 150, [nine(began=2, ended=0.5, **RED_SHARD)], on="f2")),
):
    said = hub.decide()
    check((said["reuse"], said["rule"], said["source"]["run_id"]) == (False, "red", 7), f"P2-A.1: {label} ends the reuse: a commit's runs are listed whatever their age, so no span of time has to be assumed")
check(rule(GitHub().run(9, 30, [nine(began=29, ended=27)]).run(7, 24 * 150, [nine(began=2, ended=0.5, **RED_SHARD)], on="g4")) == (True, None, 9), "the same on a commit with other inputs says nothing about these")
waited = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 24 * 24, [], status="queued", on="f3")
check(rule(waited) == (False, "pending", 7) and waited.decide()["pending"] == [{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}],
      "P2-A.1: a run for the same inputs that has waited 24 days without a job (as main run 47899496892 has since 7/12) is seen, however old, and is an open attempt")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 24 * 24, [], status="queued", on="g4")) == (True, None, 7), "the same on a commit with other inputs is not read at all")
crowd = GitHub().run(1, 590, [nine(began=589, ended=588)], on="f1")
for number in range(2, 251):
    crowd.run(number, 590 - number, [], workflow="codeql.yml" if number % 2 else "ci.yml", on="f1")
crowd.run(300, 595, [nine(began=587, ended=586, **RED_SHARD)], on="f1")
said = crowd.decide(max_age_days=30)
check(said["rule"] == "red" and said["source"]["run_id"] == 300 and said["history"]["runs"] == 127 and said["history"]["passed_over"] == 125 and sum(RUNS_OF + C["f1"] in call and "page=3" in call for call in crowd.calls) == 1,
      "251 runs of one commit come in three pages and all are read: the only red is the last entry of the last page, and it decides")
for size, want in ((999, "none"), (1000, "incomplete")):
    full = GitHub()
    for number in range(1, size + 1):
        full.run(number, 1 + number / 1000, [], workflow="ci.yml")
    said = full.decide()
    check(said["rule"] == want and (size == 1000 or said["history"]["passed_over"] == 999), f"{size} runs of one commit: {'ten pages, all read' if size == 999 else 'at the cap, where a count may be a cut count: incomplete, though every page would have come'}")
for label, part, change, want in (
    ("GitHub counts 1000 runs or more for a commit", RUNS_OF + C["f6"], lambda body: dict(body, total_count=1000), "incomplete"),
    ("the count is higher than what came", RUNS_OF + C["f6"], lambda body: dict(body, total_count=body["total_count"] + 1), "incomplete"),
    ("the count is lower than what came", RUNS_OF + C["f6"], lambda body: dict(body, total_count=body["total_count"] - 1), "incomplete"),
    ("the count is missing", RUNS_OF + C["f6"], lambda body: {key: value for key, value in body.items() if key != "total_count"}, "unreadable"),
    ("a run is listed twice", RUNS_OF + C["f6"], lambda body: dict(body, workflow_runs=body["workflow_runs"] * 2, total_count=2), "incomplete"),
    ("a run of another commit comes in a commit's listing", RUNS_OF + C["f6"], lambda body: dict(body, workflow_runs=[dict(item, head_sha=C["f5"]) for item in body["workflow_runs"]]), "unreadable"),
    ("main's own listing names a run the commit's listing lacks", RUNS_OF + C["f6"], lambda body: dict(body, workflow_runs=[], total_count=0), "incomplete"),
    ("the recent listing of release builds counts more than came", "/actions/workflows/build-and-release.yml/runs", lambda body: dict(body, total_count=3), "incomplete"),
    ("a run of another workflow comes in main's own listing", f"/actions/workflows/{MAIN.workflow}/runs", lambda body: dict(body, workflow_runs=[dict(item, path=".github/workflows/ci.yml") for item in body["workflow_runs"]]), "unreadable"),
):
    hub = one_green()
    hub.spoil.append((part, change))
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == want and said["newest"] == "unknown" and said["source"] is None, f"{label}: {want}, and nothing is concluded from the part that came")
hub = one_green()
hub.spoil.append((RUNS_OF + C["f6"], lambda body: dict(body, workflow_runs=[dict(item, head_sha=C["f5"]) for item in body["workflow_runs"]])))
refused(lambda: tool.read_runs(hub.api, REPO, line, [C["f6"]], recent=NOW - timedelta(days=15), late=SOON), "P2-A.1: the listing of one commit's runs is not allowed to hold a run of another commit, whatever is checked later")
release_twice = one_green().run(8, 30, [nine(began=29, ended=28, caller=tool.SOURCES[3].caller)], workflow="build-and-release.yml", branch="v9", on="g4")
release_twice.spoil.append(("/actions/workflows/build-and-release.yml/runs", lambda body: dict(body, workflow_runs=body["workflow_runs"] * 2, total_count=body["total_count"] * 2)))
check(release_twice.decide()["rule"] == "incomplete", "a release build listed twice among the recent ones, with a count to match: incomplete")
odd_state = one_green().run(8, 2, [], status="done", workflow="ci.yml", on="f5")
check(odd_state.decide()["rule"] == "unreadable" and "not a value this tool knows" in odd_state.decide()["error"], "P2-D.2: a run whose status is not one GitHub documents is not read as a run that waits: unreadable")
missing = one_green().run(8, 2, [nine(began=1.9, ended=1.5, caller=tool.SOURCES[3].caller, **RED_SHARD)], workflow="build-and-release.yml", branch="v2.0.24", on="f5")
missing.spoil.append((RUNS_OF + C["f5"], lambda body: dict(body, workflow_runs=[], total_count=0)))
check(missing.decide()["rule"] == "incomplete", "P2-A.1: a recent red release build that the listing of release builds names and its own commit's listing lacks: the two ways do not agree, and that is incomplete, not a yes")
moving = GitHub().run(1, 500, [nine(began=499, ended=498)], on="f1")
for number in range(2, 151):
    moving.run(number, 500 - number, [], workflow="codeql.yml", on="f1")
moving.when(RUNS_OF + C["f1"], 2, lambda hub: hub.run(900, 0.1, [], status="queued", workflow="codeql.yml", on="f1"))
check(moving.decide(max_age_days=30)["rule"] == "incomplete", "a run is made between two pages (the count changes, a run comes twice): incomplete")
short = GitHub().run(1, 500, [nine(began=499, ended=498)], on="f1")
for number in range(2, 151):
    short.run(number, 500 - number, [], workflow="codeql.yml", on="f1")
short.spoil.append(("page=2", lambda body: dict(body, workflow_runs=[]) if "workflow_runs" in body else body))
check(short.decide(max_age_days=30)["rule"] == "incomplete", "the second page comes empty though the count says more: incomplete")
many = one_green()
many.jobs[(7, 1)] = [item for item in many.jobs[(7, 1)] if not item["name"].endswith("downstream-4")] + [dict(many.jobs[(7, 1)][-1], id=70000 + index, name=f"other-{index}") for index in range(150)]
many.jobs[(7, 1)].append(dict(job("stage-b-downstream-4", conclusion="failure", steps={tool.SHARD_STEP: "failure"}), id=79999, run_id=7, head_sha=C["f6"]))
many.runs[0]["conclusion"] = "failure"
check(rule(many) == (False, "red", 7) and sum("/attempts/1/jobs" in call and "page=2" in call for call in many.calls) == 1, "the jobs of an attempt are read page by page too: a red shard on the second page is seen")
fewer = one_green()
fewer.spoil.append(("/attempts/1/jobs", lambda body: dict(body, jobs=body["jobs"][:-1])))
check(fewer.decide()["rule"] == "incomplete", "jobs that do not add up to their count: incomplete")
edge = lambda seconds: GitHub().run(7, 24 * 14 + 3, [nine(began=24 * 14 + 2, ended=24 * 14 + seconds / 3600)])  # noqa: E731
check(rule(edge(0)) == (True, None, 7) and rule(edge(1)) == (False, "age", 7), "a green that ended exactly 14 days ago stands; one second older does not. Its age is the chain's end, not the moment of asking")
longer = edge(1)
said = longer.decide(max_age_days=30)
check(said["reuse"] is True and said["history"]["max_age_days"] == 30 and any(f"created=%3E%3D{at(24 * 31)}" in call for call in longer.calls), "the owner may set the age limit, from 1 to 30 days")
for days in (0, 31, 90, True, "14", None):
    hub = one_green()
    said = hub.decide(max_age_days=days)
    check(said["reuse"] is False and said["rule"] == "unreadable" and not hub.calls, f"an age limit of {days!r} is refused before anything is read")
old_cap = tool.MAX_API_CALLS
tool.MAX_API_CALLS = 20
check(one_green().decide()["rule"] == "unreadable", "P2-A.1: a decision that would need more calls than its budget is a no, not a half-read history")
tool.MAX_API_CALLS = old_cap
print("   -- the two listings, held to one contract (P2-A.2) --")
BY_WORKFLOW = f"/actions/workflows/{MAIN.workflow}/runs"


def clean_calls() -> list[str]:
    hub = one_green()
    hub.decide()
    return hub.calls


def said_otherwise(part: str, hub: GitHub | None = None, **changed: object) -> dict:
    """The decision when one listing says something else of its runs than GitHub holds."""
    hub = hub or one_green()
    hub.spoil.append((part, lambda body: dict(body, workflow_runs=[dict(item, **changed) for item in body["workflow_runs"]])))
    return hub.decide()


def in_both(**changed: object) -> dict:
    hub = one_green()
    hub.spoil.append(("/actions/workflows/", lambda body: dict(body, workflow_runs=[dict(item, **changed) for item in body["workflow_runs"]])))
    return said_otherwise(RUNS_OF, hub, **changed)


for label, part, changed, names in (
    ("another attempt", BY_WORKFLOW, {"run_attempt": 2}, "run_attempt"),
    ("that it has not ended", BY_WORKFLOW, {"status": "in_progress", "conclusion": None}, "status, conclusion"),
    ("another conclusion", BY_WORKFLOW, {"conclusion": "failure"}, "conclusion"),
    ("another event", BY_WORKFLOW, {"event": "workflow_dispatch"}, "event"),
    ("another branch (its commit's listing does)", RUNS_OF + C["f6"], {"head_branch": "topic"}, "head_branch"),
    ("another commit with these inputs", BY_WORKFLOW, {"head_sha": C["f5"]}, "head_sha"),
    ("another workflow id", BY_WORKFLOW, {"workflow_id": 5}, "workflow_id"),
    ("that it does not call the chain", BY_WORKFLOW, {"referenced_workflows": []}, "calls_chain"),
    ("another time of making", BY_WORKFLOW, {"created_at": at(5.5), "run_started_at": at(5.5)}, "created_at, started_at"),
    ("another start", BY_WORKFLOW, {"run_started_at": at(5.9)}, "started_at"),
    ("a time of making before the recent days (its commit's listing does)", RUNS_OF + C["f6"], {"created_at": at(24 * 40), "run_started_at": at(24 * 40)}, "created_at, started_at"),
):
    said = said_otherwise(part, **changed)
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"].endswith(f"do not say the same of run 7: {names}"), f"P2-A.2: one listing says {label} of the green run: the two do not say the same, and that is incomplete, whichever of them is right")
open_run = lambda: one_green().run(8, 1, [nine(began=0.9, ended=0.5, stage_b_midchain_3={"conclusion": None})], status="in_progress", on="f5")  # noqa: E731
check(open_run().decide()["rule"] == "pending", "(a run on main for these inputs that is going: an open attempt)")
hub = open_run()
hub.spoil.append((BY_WORKFLOW, lambda body: dict(body, workflow_runs=[dict(item, status="queued") if item["id"] == 8 else item for item in body["workflow_runs"]])))
said = hub.decide()
check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"].endswith("do not say the same of run 8: status"), "P2-A.2: one listing says the open run waits and the other that it runs: the two do not say the same, and that is incomplete")
check(len(tool.RUN_FACTS) == 13 and tool.RUN_FACTS == ("id", "run_attempt", "status", "conclusion", "event", "head_branch", "head_sha", "home", "workflow", "workflow_id", "calls_chain", "created_at", "started_at"),
      "those are the facts of a run a decision rests on: its number, attempt, state and conclusion, what started it and on which branch, its commit, whose it is, its workflow, whether it calls the chain, and when it was made and started")
for label, part, change, where in (
    ("its workflow's listing lacks the green run", BY_WORKFLOW, lambda body: dict(body, workflow_runs=[], total_count=0), "in the listing of its commit and not in the listing of its workflow"),
    ("its commit's listing lacks the green run", RUNS_OF + C["f6"], lambda body: dict(body, workflow_runs=[], total_count=0), "in the listing of its workflow and not in the listing of its commit"),
    ("its workflow's listing has it for a commit with other inputs", BY_WORKFLOW, lambda body: dict(body, workflow_runs=[dict(item, head_sha=C["g4"]) for item in body["workflow_runs"]]), "in the listing of its commit and not in the listing of its workflow"),
    ("its workflow's listing has it as another repository's", BY_WORKFLOW, lambda body: dict(body, workflow_runs=[dict(item, head_repository={"full_name": "fork/repo"}) for item in body["workflow_runs"]]), "in the listing of its commit and not in the listing of its workflow"),
):
    hub = one_green()
    hub.spoil.append((part, change))
    said = hub.decide()
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"] == f"run 7 is {where}", f"P2-A.2: {label}: a run both listings can show must be in both, either way round")
release_lost = one_green().run(8, 2, [nine(began=1.9, ended=1.5, caller=tool.SOURCES[3].caller)], workflow="build-and-release.yml", branch="v9", on="f5")
release_lost.spoil.append(("/actions/workflows/build-and-release.yml/runs", lambda body: dict(body, workflow_runs=[], total_count=0)))
check(release_lost.decide()["rule"] == "incomplete" and "run 8 is in the listing of its commit and not in the listing of its workflow" in release_lost.decide()["error"],
      "P2-A.2: the same for a recent release build of main's commit, which its workflow's listing shows on every ref")
for label, changed in (("made before the days that were asked for", {"created_at": at(24 * 20), "run_started_at": at(24 * 20)}), ("on another branch than the one that was asked for", {"head_branch": "topic"})):
    said = said_otherwise(BY_WORKFLOW, **changed)
    check(said["rule"] == "unreadable" and "did not ask for it" in said["error"], f"P2-A.2: a run {label} comes in a workflow's listing: the listing is not the one that was asked for, and nothing is read from it")
old_and_elsewhere = lambda: one_green().run(8, 24 * 40, [nine(began=24 * 40 - 1, ended=24 * 40 - 2)], on="f3").run(  # noqa: E731
    9, 2, [nine(began=1.9, ended=1.5, caller=tool.SOURCES[1].caller)], workflow="ci.yml", event="workflow_dispatch", branch="v9", on="f5")
hub = old_and_elsewhere()
said = hub.decide()
BY_ITSELF = lambda calls: [call.rpartition("/")[2] for call in calls if "/actions/runs/" in call and "/attempts/" not in call]  # noqa: E731
check(said["reuse"] is True and said["history"]["runs"] == 3 and BY_ITSELF(hub.calls) == ["8", "9", "8", "9"] and BY_ITSELF(one_green().decide() and clean_calls()) == [],
      "P2-A.2: a run only its commit's listing can show (made before the recent days, or on another branch than its workflow's listing is by) is not demanded of a listing that cannot show it. It is read once more by itself instead, "
      "one call a run in each reading: nothing a decision rests on comes from one listing alone")
for run_id, changed, names in ((8, {"run_attempt": 2}, "run_attempt"), (8, {"status": "in_progress", "conclusion": None}, "status, conclusion"), (9, {"conclusion": "failure"}, "conclusion"), (9, {"event": "push"}, "event"),
                               (8, {"referenced_workflows": []}, "calls_chain"), (9, {"head_sha": C["f6"]}, "head_sha")):
    hub = old_and_elsewhere()
    hub.spoil.append((f"/actions/runs/{run_id}", lambda body, changed=changed: dict(body, **changed) if isinstance(body, dict) and "run_attempt" in body else body))
    said = hub.decide()
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"].endswith(f"run {run_id} does not say of itself what the listing of its commit says of it: {names}"),
          f"P2-A.2: such a run says another thing of itself ({names}) than its commit's listing says of it: incomplete (an old run that was started again a moment ago is seen, whichever answer lags)")
hub = old_and_elsewhere()
hub.decide()
alone = [index + 1 for index, call in enumerate(hub.calls) if BY_ITSELF([call])]
wrong = []
for number in alone:
    for value in (None, [], {}, "text", 7, {"id": 8}, {"workflow_runs": []}, KeyError("x"), ValueError("x"), tool.AuthorityError("x"), subprocess.TimeoutExpired("gh", 1)):
        hub = old_and_elsewhere()
        hub.corrupt = (number, value)
        said = hub.decide()
        if said["reuse"] is not False or said["rule"] not in ("unreadable", "incomplete") or said["source"] is not None or said["history"] is not None:
            wrong.append((number, value, said["rule"]))
check(len(alone) == 4 and not wrong, f"each of those four answers replaced in turn by 11 things that are not a run: every one a no in the same form {wrong[:2] or ''}")
at_the_edge = one_green().run(8, 24 * 15, [nine(began=24 * 15 - 0.5, ended=24 * 15 - 1, **RED_SHARD)], on="f5")
check(rule(at_the_edge) == (True, None, 7) and rule(at_the_edge, now=NOW.replace(microsecond=500000)) == (True, None, 7),
      "P2-A.2: a run made in the very second the recent days begin is in both listings, also when the asking clock is between two seconds: the bound is one whole second for the question and for the check")
print("   -- a run says itself whether it calls the chain --")
check(rule(one_green().run(8, 2, [], workflow="nightly.yml", on="f5")) == (True, None, 7), "a run of a workflow that does not call the chain, for a commit with these inputs, is nobody's evidence")
stranger = one_green().run(8, 2, [], workflow="nightly.yml", on="f5", calls_chain=True)
check(stranger.decide()["rule"] == "unreadable" and "nightly.yml calls the chain, and that workflow is not one of the known callers" in stranger.decide()["error"],
      "P2-A.2: a run of a workflow that calls the chain and is not one of the four known callers, for a commit with these inputs: its jobs' names are not known, so it is not passed by: unreadable")
near = (f"{REPO}/.github/workflows/_tests.yml@{C['f5']}", f"{REPO}/.github/workflows/not_stage_b_slices.yml@{C['f5']}", f"{REPO}/{tool.CHAIN_WORKFLOW}.old@{C['f5']}", f"{REPO}/.github/workflows/other.yml@refs/heads/_stage_b_slices.yml")
check(rule(one_green().run(8, 2, [], workflow="nightly.yml", on="f5", references=near)) == (True, None, 7),
      "P2-A.2: a run that references other reusable workflows, also ones whose names are near the chain's, does not call the chain: the chain is its whole path, up to the @")
elsewhere = one_green().run(8, 2, [], workflow="nightly.yml", on="f5", references=(f"other/place/{tool.CHAIN_WORKFLOW}@{C['f5']}",))
check(elsewhere.decide()["rule"] == "unreadable" and "calls the chain" in elsewhere.decide()["error"], "a workflow of that path in another repository counts as the chain: a doubt is not passed by")
record = one_green().runs[0]
check(tool._run(record, REPO, SOON)["calls_chain"] is True and tool._run(dict(record, run_started_at=record["created_at"], updated_at=record["created_at"]), REPO, SOON)["id"] == 7, "(a run made, started and last changed in one second is in order)")
for label, changed in (("started before it was made", {"run_started_at": at(7)}), ("last changed before it started", {"updated_at": at(6.5)}), ("last changed before it was made", {"run_started_at": at(7), "updated_at": at(6.5)})):
    refused(lambda: tool._run(dict(record, **changed), REPO, SOON), f"P2-D.2a: a run's record that says it {label} is refused where it is read, whatever else is read later")
check(rule(one_green().run(8, 2, [], workflow="nightly.yml", on="g4", calls_chain=True)) == (True, None, 7) and rule(one_green().run(8, 2, [], workflow="nightly.yml", on="f5", calls_chain=True, repo="fork/repo")) == (True, None, 7),
      "the same for a commit with other inputs, or in another repository's name, is not read")
check(rule(GitHub().run(7, 6, [nine()[-1:]], calls_chain=False)) == (False, "none", None), "a run of a known caller that does not say it calls the chain, and lists none of the chain's jobs (a caller from before it called the chain), shows nothing")
silent = GitHub().run(7, 6, [nine()], calls_chain=False)
check(silent.decide()["rule"] == "unreadable" and "does not say that it calls the chain" in silent.decide()["error"], "P2-A.2: a run that lists the chain's jobs and does not say that it calls the chain: the two do not agree, unreadable")
for label, changed in (
    ("a run that this repository's listing gives as another repository's Actions", {"repository": {"full_name": "other/repo"}}),
    ("a run that started before it was made", {"run_started_at": at(7)}),
    ("a run that last changed before it started", {"updated_at": at(6.5)}),
    ("a run that last changed at a time that has not been yet", {"updated_at": at(-0.2)}),
    ("a run that references something that is not a workflow's path", {"referenced_workflows": [{"sha": "x"}]}),
):
    check(in_both(**changed)["rule"] == "unreadable", f"P2-A.2: {label}, said the same way by both listings: unreadable")
print("   -- and nothing may differ between the two, or from the first reading to the last --")
for label, action, want in (
    ("the green run is started again", lambda hub: hub.runs[0].update(run_attempt=2, status="queued", conclusion=None), "do not say the same of run 7: run_attempt, status, conclusion"),
    ("a run is made for main's tip", lambda hub: hub.run(9, 0.001, [], status="queued"), "run 9 is in the listing of its workflow and not in the listing of its commit"),
):
    said = one_green().when(BY_WORKFLOW, 1, action).decide()
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"].endswith(want), f"P2-A.2: {label} between the listing by commit and the listing by workflow: the two differ, and that is a no")
facts = tool.read_runs(one_green().api, REPO, line, [C["f6"]], recent=NOW - timedelta(days=15), late=SOON)
other_value = {"id": 8, "run_attempt": 2, "status": "in_progress", "conclusion": "failure", "event": "workflow_dispatch", "head_branch": "topic", "head_sha": C["f5"], "home": "fork/repo", "workflow": ".github/workflows/ci.yml",
               "workflow_id": 5, "calls_chain": False, "created_at": utc(at(7)), "started_at": utc(at(5.5))}
check(sorted(other_value) == sorted(tool.RUN_FACTS) and all(tool._differ(facts[7], dict(facts[7], **{field: other_value[field]})) == [field] for field in tool.RUN_FACTS if field != "status")
      and tool._differ(facts[7], dict(facts[7], status="in_progress")) == ["status"] and tool._differ(facts[7], dict(facts[7])) == [],
      "P2-A.2: one rule says whether two observations of a run agree (_differ), and it is the rule for the two listings, for a run read by itself and for the reading at the end: a change in any single one of the thirteen facts is a difference")
going_on = dict(facts[7], status="in_progress", conclusion=None)
check(tool._differ(facts[7], dict(facts[7], updated_at=utc(at(0.1)))) == ["updated_at"] and tool._differ(going_on, dict(going_on, updated_at=utc(at(0.1)))) == []
      and tool._differ(facts[7], dict(going_on, updated_at=utc(at(0.1)))) == ["status", "conclusion"],
      "P2-A.2: a run that has ended is held to the time of its last change as well, which bounds the ends of its jobs; a run that is going changes all the time, and is held to the rest")
check(tool._moved(facts, {7: dict(facts[7], updated_at=utc(at(0.1)))}) and tool._moved(facts, {}) and tool._moved(facts, {**facts, 9: facts[7]}) and tool._moved({}, facts) and not tool._moved(facts, {7: dict(facts[7])}),
      "two readings differ when a run came, a run went, or they do not say the same of one; otherwise they do not")
for label, part, hub, want in (
    ("its workflow's listing says another time of last change of the green run", BY_WORKFLOW, one_green(), "the two listings do not say the same of run 7: updated_at"),
    ("its commit's listing says another time of last change of the green run", RUNS_OF + C["f6"], one_green(), "the two listings do not say the same of run 7: updated_at"),
    ("an old run says another time of last change of itself than its commit's listing", "/actions/runs/8", old_and_elsewhere(), "run 8 does not say of itself what the listing of its commit says of it: updated_at"),
):
    hub.spoil.append((part, lambda body: dict(body, updated_at=at(0.02)) if isinstance(body, dict) and "run_attempt" in body else dict(body, workflow_runs=[dict(item, updated_at=at(0.02)) for item in body["workflow_runs"]]) if isinstance(body, dict) and "workflow_runs" in body else body))
    said = hub.decide()
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["error"].endswith(want), f"P2-A.2: {label}: the time that bounds its jobs' ends does not come from one answer alone, and that is incomplete")
hub = open_run()
hub.spoil.append((BY_WORKFLOW, lambda body: dict(body, workflow_runs=[dict(item, updated_at=at(0.02)) if item["id"] == 8 else item for item in body["workflow_runs"]])))
check(hub.decide()["rule"] == "pending", "a run that is going may show another time of last change in the next answer: it changes while it is read, and it is an open attempt in any case")
for label, part, changed, hub in (
    ("its workflow's listing gives the green run a last change that has not been yet", BY_WORKFLOW, {"updated_at": at(-0.2)}, one_green()),
    ("its commit's listing gives a run nobody opens a last change that has not been yet", RUNS_OF + C["f5"], {"updated_at": at(-0.2)}, one_green().run(8, 2, [], workflow="ci.yml", on="f5")),
    ("an old run, read by itself, has a last change that has not been yet", "/actions/runs/8", {"updated_at": at(-0.2)}, old_and_elsewhere()),
    ("an old run, read by itself, started before it was made", "/actions/runs/8", {"run_started_at": at(24 * 41)}, old_and_elsewhere()),
):
    hub.spoil.append((part, lambda body, changed=changed: dict(body, **changed) if isinstance(body, dict) and "run_attempt" in body else dict(body, workflow_runs=[dict(item, **changed) for item in body["workflow_runs"]]) if isinstance(body, dict) and "workflow_runs" in body else body))
    said = hub.decide()
    check((said["reuse"], said["rule"]) == (False, "unreadable"), f"P2-A.2: {label}: every observation of a run is held to the form and the plausibility of its own times where it is read, in whichever way it came: unreadable")
refused(lambda: tool._run(dict(record, updated_at=at(-0.2)), REPO, SOON), "a run's record with a last change beyond the clock skew is refused where it is read")
check(tool._run(dict(record, updated_at=at(-0.05)), REPO, SOON)["id"] == 7 and tool._run(dict(record, updated_at=at(-0.2)), REPO, None)["id"] == 7, "within the skew it is not; and only a look back, which is never a decision, reads without that bound")
gone_again = one_green().run(9, 2, [], workflow="ci.yml", on="f5").when(RUNS_OF + C["f5"], 2, lambda hub: hub.runs.pop())
said = gone_again.decide()
check((said["reuse"], said["rule"]) == (False, "unsettled"), "P2-A.2: a run that is gone at the second reading (someone deleted it while the history was read): a no")
said = one_green().when(RUNS_OF + C["f6"], 2, lambda hub: hub.runs[0].update(updated_at=at(0.01))).decide()
check((said["reuse"], said["rule"]) == (False, "unsettled") and "changed while it was read" in said["source"]["why"], "P2-A.2: the green run is touched while the history is read (nothing but the time of its last change differs): a no")
ways = REAL["two_ways"]


def real_listings(changed: dict | None = None, drop: str = ""):
    def api(path: str) -> object:
        where = "by_commit" if f"head_sha={ways['commit']}" in path else next(name for name in ways["by_workflow"] if f"/actions/workflows/{name}/runs?created=%3E%3D{ways['since']}" in path)
        body = copy.deepcopy(ways["by_commit"] if where == "by_commit" else ways["by_workflow"][where])
        if where == MAIN.workflow and changed:
            body["workflow_runs"] = [dict(item, **changed) if item["head_sha"] == ways["commit"] else item for item in body["workflow_runs"]]
        if drop and drop == where:
            body["workflow_runs"] = [item for item in body["workflow_runs"] if item["head_sha"] != ways["commit"] or tool.CHAIN_WORKFLOW not in json.dumps(item["referenced_workflows"])]
            body["total_count"] = len(body["workflow_runs"])
        return body
    return api


class RealLine:
    on_line = {item["head_sha"] for body in ways["by_workflow"].values() for item in body["workflow_runs"]}


both_ways = tool.read_runs(real_listings(), REAL_REPO, RealLine, [ways["commit"]], recent=utc(ways["since"]), late=LATER)
check(sorted(run["source"].workflow for run in both_ways.values()) == ["agent3-full-diagnostics.yml", "ci.yml", "exact-head-qualification.yml"] and all(run["calls_chain"] for run in both_ways.values())
      and ways["by_commit"]["total_count"] == 8 and sum(tool._run(item, REAL_REPO, LATER)["calls_chain"] for item in ways["by_commit"]["workflow_runs"]) == 3,
      "GitHub's own two listings for main's commit d28ac93b (31/12): eight runs by commit, of which the three that say they call the chain are the three known callers, and the listings by workflow say the same of each in every fact")
for label, api in (("a fact of the qualification run changed in its workflow's listing", real_listings({"run_attempt": 2})), ("the run left out of its workflow's listing", real_listings(drop=MAIN.workflow)), ("the callers' runs left out of the commit's listing", real_listings(drop="by_commit"))):
    refused(lambda: tool.read_runs(api, REAL_REPO, RealLine, [ways["commit"]], recent=utc(ways["since"]), late=LATER), f"and with {label}, the same real answers are refused", tool.Incomplete)
print("   -- the clone and GitHub must be at the same main --")
behind = one_green()
behind.main = "9" * 40
said = behind.decide()
check(said["rule"] == "incomplete" and "GitHub's is " + "9" * 40 in said["error"] and not any(RUNS_OF in call for call in behind.calls), "P2-A.1: GitHub's main is another commit than the clone's: the line read from the clone is not main's, and nothing more is asked")
for label, root in (("a clone cut short", shallow), ("a clone with a grafts file", grafted)):
    said = one_green().decide(root=root)
    check((said["reuse"], said["rule"]) == (False, "incomplete") and said["chain_fingerprint"] == FP["F"], f"P2-A.1: {label} gives no decision: incomplete")
said = one_green().decide(root=None)
check((said["reuse"], said["rule"]) == (False, "unreadable"), "and without a clone there is no decision at all")
# A clone that holds main's commits and not every tree of them (a partial clone that cannot fetch what it lacks).
partial = WORK / "partial"
shutil.copytree(CLONE, partial)
git(partial, "checkout", "-q", "--detach", C["f6"])
ahead = commit(partial, "main moves on, outside the inputs, in a folder of its own", **{"misc/n.txt": "n\n"})
git(partial, "update-ref", tool.MAIN_REF, ahead)
git(partial, "checkout", "-q", "pr")
TREES["partial"] = tree_api(partial, ahead)
hub = one_green()
hub.main = ahead
check(rule(hub, root=partial) == (True, None, 7), "the test's own second clone, whole: main is one commit further, with the same inputs, and the green run on the commit before it stands")
lost = git(partial, "rev-parse", f"{ahead}:misc").strip()
(partial / ".git" / "objects" / lost[:2] / lost[2:]).unlink()
for key in [key for key in kept if key[1] == str(partial)]:
    del kept[key]
hub = one_green()
hub.main = ahead
said = hub.decide(root=partial)
check((said["reuse"], said["rule"]) == (False, "incomplete") and not any("/git/trees/" in call or "/git/blobs/" in call for call in hub.calls),
      "P2-A.1: a clone that lacks a tree of one of main's commits gives no decision: main's inputs are read from this clone's git objects or not at all, and GitHub is never asked for them")
top = git(partial, "rev-parse", f"{ahead}^{{tree}}").strip()
(partial / ".git" / "objects" / top[:2] / top[2:]).unlink()
for key in [key for key in kept if key[1] == str(partial)]:
    del kept[key]
hub = one_green()
hub.main = ahead
check(hub.decide(root=partial)["rule"] == "incomplete" and not any("/git/trees/" in call for call in hub.calls), "nor does a clone that lacks the commit's own tree: incomplete")
for label, changed in (("a pull request's run", {"event": "pull_request", "branch": "side"}), ("a run that says main, made too long ago for main's own recent listing", {"created": 24 * 40})):
    hub = one_green().run(8, changed.pop("created", 2), [nine(began=1.9, ended=1.5, **RED_SHARD)], on="side", **changed)
    check(rule(hub) == (True, None, 7) and not any(RUNS_OF + C["side"] in call for call in hub.calls), f"a commit that a merge brought into main is not one main pointed at: {label} for it is not read")
strays = one_green().run(8, 2, [nine(began=1.9, ended=1.5)], on="rel")
side_says_main = one_green().run(8, 2, [nine(began=1.9, ended=1.5, **RED_SHARD)], on="side")
check(side_says_main.decide()["rule"] == "incomplete", "P2-A.1: the same for a recent run that says main for a commit a merge brought in")
check(strays.decide()["rule"] == "incomplete" and "not on main's first-parent line" in strays.decide()["error"],
      "P2-A.1: a recent run that says main, for a commit that is not on main's line in the clone: what the tool assumes about main does not hold here, and that is incomplete")

# ---------------------------------------------------------------------------
print("== whose runs count (P2-A: the authoritative workflows) ==")

for label, changed in (("a pull request from a fork whose branch is called main", {"event": "pull_request", "repo": "fork/repo"}), ("a run of another repository", {"repo": "fork/repo"})):
    hub = GitHub().run(7, 6, [nine()], **changed)
    check(rule(hub) == (False, "none", None) and not any("/jobs" in call for call in hub.calls), f"N1: {label} is not read as evidence, green or red")
for label, changed in (("on a schedule", {"event": "schedule"}), ("from a merge group", {"event": "merge_group"}), ("for a pull request", {"event": "pull_request", "branch": "topic"}), ("by dispatch on another branch", {"event": "workflow_dispatch", "branch": "topic"})):
    check(rule(GitHub().run(7, 6, [nine()], **changed)) == (False, "none", None), f"N1: a green run of the qualification workflow {label} does not stand in: only a push to main or a dispatch on main does")
    check(rule(also_red(one_green(), 1.5, 1, **changed)) == (False, "red", 8), f"but a red one {label}, for a commit of main with these inputs, counts: red is taken wherever this repository measured it")
check(rule(GitHub().run(7, 6, [nine()], event="workflow_dispatch")) == (True, None, 7), "a green run by dispatch on main stands in")
for source in tool.SOURCES[1:]:
    ref, event = ("main", "workflow_dispatch") if source.branch else ("v2.0.24", "push")
    theirs = lambda **more: nine(caller=source.caller, **more)  # noqa: E731
    hub = GitHub().run(7, 6, [theirs()], workflow=source.workflow, branch=ref, event=event)
    check(rule(hub) == (False, "none", None) and hub.decide()["history"]["passed_over"] == 1 and not any("/jobs" in call for call in hub.calls),
          f"a green chain in {source.workflow} does not stand in, and a run of it that says success is passed over: it is not red either")
    check(rule(one_green().run(8, 2, [theirs(began=1.5, ended=1, **RED_SHARD)], workflow=source.workflow, branch=ref, event=event, on="f5")) == (False, "red", 8), f"a red chain in {source.workflow} on {ref} for the same inputs ends the reuse")
again_green = one_green().run(8, 2, [nine(began=1.9, ended=1.5, caller=tool.SOURCES[1].caller, **RED_SHARD), nine(attempt=2, began=1.4, ended=1.2, caller=tool.SOURCES[1].caller)], workflow="ci.yml", event="workflow_dispatch", on="f5")
check(again_green.runs[-1]["conclusion"] == "success" and rule(again_green) == (False, "red", 8), "a run of ci.yml that says success in its second attempt is read all the same: its first attempt was red, and a run is passed over only in its first")
release = tool.SOURCES[3]
theirs = lambda **more: nine(caller=release.caller, **more)  # noqa: E731
for label, where in (("a release branch's commit with the same inputs", {"on": "rel", "branch": "release/2.0"}), ("a commit this clone does not hold", {"sha": "e" * 40, "branch": "v9"})):
    hub = one_green().run(8, 2, [theirs(began=1.5, ended=1, **RED_SHARD)], workflow=release.workflow, **where)
    check(rule(hub) == (True, None, 7) and not any("/git/trees/" in call or "/actions/runs/8/" in call for call in hub.calls),
          f"P2-A: a red release build of {label}, which main never pointed at, is not read: evidence is what was measured for main's own commits, in any workflow and under any ref")
check(rule(also_red(one_green(), 1.5, 1, on="g4")) == (True, None, 7), "nor does a red run on main for a commit with other inputs")
check(rule(GitHub().run(7, 6, [nine()], behind_main=False)) == (False, "ref", 7), "N1: a run for a commit that GitHub's own comparison does not put on main: no, whatever the clone says")
for label, change, want in (
    ("main and the commit have parted, whatever the merge base", lambda body: dict(body, status="diverged"), "ref"),
    ("main is behind the commit", lambda body: dict(body, status="behind"), "ref"),
    ("the comparison says ahead, and its merge base is another commit", lambda body: dict(body, merge_base_commit={"sha": "c" * 40}), "ref"),
    ("the comparison is of another commit", lambda body: dict(body, base_commit={"sha": "c" * 40}), "unreadable"),
    ("the comparison's status is a word GitHub does not use", lambda body: dict(body, status="near"), "unreadable"),
):
    hub = one_green()
    hub.spoil.append(("/compare/", change))
    check(hub.decide()["reuse"] is False and hub.decide()["rule"] == want, f"N1: {label}: {want}")
cached = nine(began=2, ended=1, stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}})
check(rule(GitHub().run(7, 6, [cached])) == (False, "none", None) and rule(GitHub().run(6, 9, [nine(began=8, ended=7)], on="f5").run(7, 5, [cached])) == (True, None, 6),
      "P2.1: a run whose admission came from a cache is no evidence; an older run in which the chain ran still is")
liar = one_green()
liar.jobs[(7, 1)] = [dict(item, conclusion="failure") if item["name"].endswith("midchain-2") else item for item in liar.jobs[(7, 1)]]
check(liar.decide()["rule"] == "unreadable" and "says success" in liar.decide()["error"], "P2-D.2: a run that says success while a chain job of it is red: the two do not agree, and what is passed over on a run's word could not be trusted")

# ---------------------------------------------------------------------------
print("== which evidence is newest, and when the order is open (P2-B) ==")

check(rule(also_red(GitHub().run(7, 9, [nine(began=8, ended=7)]), 3, 1)) == (False, "red", 8), "a red run that ended after the green one ends the reuse, with nothing written anywhere")
check(rule(also_red(GitHub().run(7, 12, [nine(began=11, ended=10)], on="f3"), 8, 6).run(9, 4, [nine(began=3, ended=1)])) == (True, None, 9), "and a green run that began after the red one had ended begins it again")
check(rule(red_at(9, 7).run(7, 6, [nine(began=5, ended=3)])) == (True, None, 7), "a red that ended two hours before the green began is clearly older: the green stands")
check(rule(red_at(7, 4).run(7, 6, [nine(began=5, ended=3)])) == (False, "unsettled", 7),
      "P2-B: a red run that was still going when the green one began, and ended before it: the two overlap, their order is open, and open is a no")
check(rule(GitHub().run(8, 2, [nine(began=1.9, ended=1.5)]).run(7, 7, [nine(began=6, ended=0.5, stage_b_downstream_2={"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}})], on="f5")) == (False, "red", 7),
      "P2.4: a red run that was created earlier but ended later decides over a green one; there is no record whose arrival could reorder them")
close = lambda seconds: red_at(9, 5 + seconds / 3600).run(7, 6, [nine(began=5, ended=3)])  # noqa: E731
check(rule(close(120)) == (False, "unsettled", 7) and rule(close(121)) == (True, None, 7), "P2-B: a red that ended less than two minutes before the green began is not told apart from it by the clock; 121 seconds is")
check(rule(red_at(6, 3).run(7, 6, [nine(began=5, ended=3)])) == (False, "unsettled", 7), "P2-B: a red and a green that ended in the same second: no tie is broken in the green's favour")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3)]).run(6, 7, [nine(began=6, ended=3)], on="f5"))[:2] == (False, "unsettled") and rule(GitHub().run(7, 6, [nine(began=5, ended=3)]).run(6, 7, [nine(began=6, ended=3.001)], on="f5")) == (True, None, 7),
      "P2-B: two green runs that ended in the same second are not told apart either; a few seconds apart, the later is the newest")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=1, began=5, ended=3) + [dict(nine()[-1], name="stage-b-chain-shadow", run_attempt=2, completed_at=at(0.2))]])) == (True, None, 7),
      "P2.2: starting one other job of a green run again changes nothing: the evidence is still attempt 1, with its own time")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1)])) == (True, None, 7) and GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1)]).decide()["source"]["end"] == at(3),
      "P2.2: a whole green second attempt adds no evidence and makes the first no younger")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1, **RED_SHARD)])) == (False, "red", 7), "a red second attempt of the same run ends the reuse")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3, **RED_SHARD), nine(attempt=2, began=2, ended=1)])) == (False, "red", 7), "and a green second attempt does not undo a red first one")
half_red = {"stage_b_midchain_1": {"conclusion": "failure", "steps": {tool.SHARD_STEP: "failure"}}, "stage_b_downstream_3": {"conclusion": None}}
open_red = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 9, [nine(began=8, ended=7, **half_red)], status="in_progress", on="f5")
said = open_red.decide()
check((said["reuse"], said["rule"], said["source"]["run_id"], said["source"]["end"]) == (False, "red", 8, None), "P2-B: a run that began before the green one, has a red shard and has not finished is red and newer than the green: nobody waits for its end")
both = also_red(GitHub().run(7, 6, [nine(began=5, ended=3)]), 12, 10, run_id=5, on="f3").run(8, 9, [nine(began=8, ended=7, **half_red)], status="in_progress", on="f5")
check(rule(both) == (False, "red", 8), "with an old finished red and an unfinished one, the unfinished one is the newest")
step_red = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 1, [nine(began=0.9, ended=0.5, stage_b_midchain_3={"conclusion": None, "steps": {tool.SHARD_STEP: "failure"}})], status="in_progress", on="f5")
check(rule(step_red) == (False, "red", 8), "P2-B.1: a shard whose own step has gone red while its job has not ended: red at once, in a run that is still going")
broken = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 2, [nine(began=1.9, ended=1.5, stage_b_midchain_3={"conclusion": "cancelled", "steps": {tool.SHARD_STEP: "cancelled"}})], on="f5")
check(rule(broken) == (False, "red", 8), "P2-B.1: a run on main that was cancelled while a shard ran, after the green one: the chain was broken off, and the older green does not stand over it")
future = GitHub().run(7, 6, [nine(began=5, ended=-0.2)])
check(future.decide()["rule"] == "unreadable" and GitHub().run(7, 6, [nine(began=5, ended=-0.05)]).decide()["reuse"] is True, "a chain that ended later than now (beyond five minutes of clock skew) is not a time order anyone can use")
refused(lambda: tool.weigh([{"state": "green", "run_id": 1, "start": NOW + timedelta(hours=1), "end": NOW + timedelta(hours=2)}], now=NOW, max_age_days=14), "weigh refuses evidence from the future by itself")
print("   -- attempts that have not finished (Q19) --")
going = {"stage_b_midchain_3": {"conclusion": None}, "stage_b_downstream_4": {"conclusion": None}}
waiting = lambda: GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 1, [nine(began=0.9, ended=0.5, **going)], status="in_progress", on="f5")  # noqa: E731
said = waiting().decide()
check((said["reuse"], said["rule"], said["newest"], said["source"]["run_id"]) == (False, "pending", "green", 7) and said["pending"] == [{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}] and "run 8 attempt 1" in said["source"]["why"],
      "Q19, as built: a run on main for the same inputs that is still going is a no; the answer names the green that would stand and the run that is open")
check(tool.OPEN_ATTEMPTS_BLOCK is True, "that is the setting until the owner says otherwise")
tool.OPEN_ATTEMPTS_BLOCK = False
try:
    hub = waiting()
    said = hub.decide()
    check(said["reuse"] is True and said["pending"] == [{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}] and sum("/actions/runs/8/attempts/1/jobs" in call for call in hub.calls) == 2,
          "Q19, the other setting: the finished green stands, the answer names the open run, and the open run is looked at once more at the end")
    hub = waiting().when("/actions/runs/8/attempts/1/jobs", 2, lambda hub: hub.jobs.__setitem__((8, 1), [dict(item, steps=[dict(step, status="completed", conclusion="failure", completed_at=at(0.01)) if step["name"] == tool.SHARD_STEP else step for step in item["steps"]])
                                                                                                         if item["name"].endswith("midchain-3") else item for item in hub.jobs[(8, 1)]]))
    said = hub.decide()
    check((said["reuse"], said["rule"], said["newest"], said["source"]["run_id"]) == (False, "red", "red", 8), "P2-B.1: with that setting, a shard's step that goes red between the first look and the second makes the answer red")
    check(waited.decide()["reuse"] is True, "and a run that has waited 24 days without a job does not switch the reuse off")
    hub = one_green().run(8, 1, [], status="in_progress", workflow="ci.yml", on="f5").when(RUNS_OF + C["f5"], 2, lambda hub: hub.runs[-1].update(status="completed", conclusion="failure"))
    said = hub.decide()
    check((said["reuse"], said["rule"]) == (False, "unsettled"), "P2-B: with that setting, an open run that ends while the history is read (the same attempt, another state) is a change, and a no")
finally:
    tool.OPEN_ATTEMPTS_BLOCK = True
print("   -- nothing may move while it is read --")
for label, part, action in (
    ("a new run appears for a commit with these inputs", RUNS_OF + C["f5"], lambda hub: hub.run(9, 0.01, [], status="queued", workflow="ci.yml", on="f5")),
    ("the green run is started again", RUNS_OF + C["f6"], lambda hub: hub.runs[0].update(run_attempt=2, status="queued", conclusion=None)),
    ("the green run has been started again and has ended again", RUNS_OF + C["f6"], lambda hub: hub.runs[0].update(run_attempt=2)),
    ("a release build of main's tip appears", RUNS_OF + C["f6"], lambda hub: hub.run(9, 0.01, [], status="queued", workflow="build-and-release.yml", branch="v9")),
    ("main moves", "git/ref/heads/main", lambda hub: setattr(hub, "main", "9" * 40)),
):
    hub = one_green().when(part, 2, action)
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == "unsettled" and "changed while it was read" in said["source"]["why"], f"P2-B: {label} while the history is read: the second reading differs from the first, and that is a no")

# ---------------------------------------------------------------------------
print("== the environment report: whole, and bound to its job (P2-C) ==")

check(rule(GitHub().run(7, 6, [nine()], environment=OTHER_ENV)) == (False, "environment", 7) and rule(one_green(), environment=OTHER_ENV) == (False, "environment", 7), "P2.3: the chain ran in another environment than the runner that asks: no")
for odd in (OTHER_ENV, "ubuntu27-py3.13.0"):
    check(rule(GitHub().run(7, 6, [nine()], environment={"stage-b-downstream-3": odd})) == (False, "environment", 7), f"P2.3: one shard in another environment ({odd}): no")
noise = [{"title": "stage-b-chain-shadow", "annotation_level": "notice", "message": ENV}, {"title": "", "annotation_level": "warning", "message": "Restore cache failed: Dependencies file is not found"}]
check(rule(GitHub().run(7, 6, [nine()], other_notes=noise)) == (True, None, 7), "other annotations on a job (as the real admission job has) are not its environment report and do not disturb it")
check(rule(GitHub().run(7, 6, [nine()], environment=None, other_notes=noise)) == (False, "environment", 7), "and cannot stand in for one, whatever they say")
check(rule(GitHub().run(7, 6, [nine()], other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": ENV}])) == (False, "environment", 7), "a job that reports its environment twice has not reported one")
check(rule(GitHub().run(7, 6, [nine()], environment=None, other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "warning", "message": ENV}])) == (False, "environment", 7), "a warning with that title is not the report")
check(rule(GitHub().run(7, 6, [nine()], environment={"stage-b-midchain-1": None})) == (False, "environment", 7) and rule(GitHub().run(7, 6, [nine()], environment=None)) == (False, "environment", 7),
      "P2.3: a job that reported no environment: no; the asking runner's own is never taken instead")
odd = GitHub().run(7, 6, [nine()], environment="not a key!").decide()
check((odd["rule"], odd["source"]["environment"], odd["source"]["why"]) == ("environment", None, "stage-b-admission reported no single environment"), "a report that is not a plain key is no report, and its text does not travel into the answer")
check(rule(GitHub().run(6, 12, [nine(began=11, ended=10)], on="f5").run(7, 6, [nine()], environment=OTHER_ENV)) == (False, "environment", 7), "the newest green decides also here: an older run in the right environment does not stand in")
for bad in (None, "", "not a key!", 7, ["x"]):
    hub = one_green()
    said = hub.decide(environment=bad)
    check(said["reuse"] is False and said["rule"] == "unreadable" and not hub.calls, f"P2-C: a decision asked without a usable environment ({bad!r}) is refused before anything is read: there is no way to leave the environment unjudged")
far = GitHub().run(7, 6, [nine()], other_notes=[{"title": "", "annotation_level": "warning", "message": f"warning {index}"} for index in range(130)])
check(rule(far) == (True, None, 7) and sum("/annotations" in call and "page=2" in call for call in far.calls) == 9, "P2-C: a job with 131 annotations has them on two pages; the report on the second page is found")
first_job = 7 * 1000 + 100
for label, part, change, want in (
    ("fewer notices came than the check run counts", f"check-runs/{first_job}/annotations", lambda notes: notes[:-1], "incomplete"),
    ("more notices came than the check run counts", f"check-runs/{first_job}/annotations", lambda notes: notes * 2, "incomplete"),
    ("the check run counts none though the job reported", f"check-runs/{first_job}", lambda body: dict(body, output={"annotations_count": 0}) if isinstance(body, dict) else body, "environment"),
    ("the check run is of another commit", f"check-runs/{first_job}", lambda body: dict(body, head_sha="b" * 40) if isinstance(body, dict) else body, "unreadable"),
    ("the check run is of another job", f"check-runs/{first_job}", lambda body: dict(body, id=5) if isinstance(body, dict) else body, "unreadable"),
    ("the check run has another name", f"check-runs/{first_job}", lambda body: dict(body, name="stage-b-slices / stage-b-midchain-1") if isinstance(body, dict) else body, "unreadable"),
    ("the check run belongs to another run", f"check-runs/{first_job}", lambda body: dict(body, details_url=body["details_url"].replace("/runs/7/", "/runs/8/")) if isinstance(body, dict) else body, "unreadable"),
    ("the check run is another app's", f"check-runs/{first_job}", lambda body: dict(body, app={"id": 1}) if isinstance(body, dict) else body, "unreadable"),
    ("the check run has not ended", f"check-runs/{first_job}", lambda body: dict(body, status="in_progress") if isinstance(body, dict) else body, "unreadable"),
    ("a notice has no text", f"check-runs/{first_job}/annotations", lambda notes: [dict(note, message=None) for note in notes], "unreadable"),
    ("a notice's level is a word GitHub does not use", f"check-runs/{first_job}/annotations", lambda notes: [dict(note, annotation_level="info") for note in notes], "unreadable"),
):
    hub = one_green()
    hub.spoil.append((part, change))
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == want, f"P2-C: {label}: {want}")
shadow = REAL["shadow_notice"]
real_api = {f"repos/{REPO}/check-runs/{shadow['check_run']['id']}": shadow["check_run"], f"repos/{REPO}/check-runs/{shadow['check_run']['id']}/annotations?per_page=100&page=1": shadow["annotations"]}.__getitem__
notes = tool.notices_of(real_api, REPO, shadow["check_run"]["id"], run_id=shadow["run_id"], git_sha=shadow["check_run"]["head_sha"], name="stage-b-chain-shadow")
check(notes == [{"title": "stage-b-chain-shadow", "level": "notice", "message": "agree lookup=reusable rule=- actual=success"}], "GitHub's own check run and annotations for a real job that reported with a notice pass the boundary, bound to that job")
admission_api = {f"repos/{REPO}/check-runs/{REAL['check_run']['id']}": REAL["check_run"], f"repos/{REPO}/check-runs/{REAL['check_run']['id']}/annotations?per_page=100&page=1": REAL["annotations"]}.__getitem__
real_green = {**real, "run_id": real_run["id"], "git_sha": real_run["head_sha"], "caller": MAIN.caller}
refused(lambda: tool.environment_of(admission_api, REPO, {**real_green, "git_sha": "b" * 40}), "the real admission job's check run does not pass as the job of another commit")
check(tool.environment_of(admission_api, REPO, real_green) == (None, "stage-b-admission reported no single environment"), "the real admission job of 30/12 (one warning, no report: the jobs do not report yet) gives no environment, and so no reuse")
check(tool.github_main({f"repos/{REPO}/git/ref/heads/main": REAL["ref"]}.__getitem__, REPO) == REAL["ref"]["object"]["sha"], "GitHub's own answer for main's ref passes the boundary")

# ---------------------------------------------------------------------------
print("== every answer that cannot be used is a no, in one form (P2-D) ==")

clean = one_green()
yes = clean.decide()
KEYS = sorted(tool.FIELDS)
check(yes["reuse"] is True and sorted(yes) == KEYS and len(KEYS) == 11 and yes["error"] is None, "a yes and a no have the same eleven fields")
kinds = {}
for call in clean.calls:
    kind = ("main's ref" if "/git/ref/" in call else "runs of a commit" if RUNS_OF in call else "runs of a workflow" if "/actions/workflows/" in call else "jobs" if "/jobs" in call else "tree" if "/git/trees/" in call
            else "blob" if "/git/blobs/" in call else "compare" if "/compare/" in call else "notices" if "/annotations" in call else "check run")
    kinds[kind] = kinds.get(kind, 0) + 1
check(kinds == {"main's ref": 2, "runs of a commit": 10, "runs of a workflow": 8, "jobs": 1, "compare": 1, "check run": 9, "notices": 9},
      f"the clean decision reads every kind of answer the tool knows, in {len(clean.calls)} calls")
junk = (None, [], {}, "text", 7, True, 1.5, [None], {"total_count": "1"}, {"total_count": 1}, {"workflow_runs": [], "jobs": [], "tree": []}, [[]], {"ref": "refs/heads/main"}, {"object": {"sha": C["f6"]}})
bad = [(number, value) for number in range(1, len(clean.calls) + 1) for value in junk]
wrong = []
for number, value in bad:
    hub = one_green()
    hub.corrupt = (number, value)
    said = hub.decide()
    if said["reuse"] is not False or said["rule"] not in ("unreadable", "incomplete") or sorted(said) != KEYS or not said["error"] or said["newest"] != "unknown" or said["source"] is not None or said["history"] is not None or said["pending"] != []:
        wrong.append((clean.calls[number - 1], value, said["rule"]))
check(not wrong, f"each of the {len(clean.calls)} answers replaced in turn by {len(junk)} things that are not that answer: {len(bad)} decisions, every one a no in the same form {wrong[:2] or ''}")
errors = (KeyError("x"), TypeError("x"), ValueError("x"), RuntimeError("x"), OSError("x"), json.JSONDecodeError("x", "y", 0), RecursionError("x"), tool.AuthorityError("x"), subprocess.TimeoutExpired("gh", 1))
wrong = []
for number in range(1, len(clean.calls) + 1):
    for error in errors:
        hub = one_green()
        hub.corrupt = (number, error)
        said = hub.decide()
        if said["reuse"] is not False or said["rule"] != "unreadable" or said["newest"] != "unknown" or sorted(said) != KEYS or type(error).__name__ not in said["error"]:
            wrong.append((clean.calls[number - 1], type(error).__name__, said["rule"]))
check(not wrong, f"each of the {len(clean.calls)} calls failing in turn in {len(errors)} ways (a transport error, a time-out, and failures the tool does not name): always unreadable, never an exception {wrong[:2] or ''}")


def without(path_part: str, where, key: str, value: object = KeyError) -> dict:
    """The verdict when one field of one answer is missing or of another kind."""
    def change(answer: object) -> object:
        target = where(answer)
        for item in target if isinstance(target, list) else [target]:
            if value is KeyError:
                item.pop(key, None)
            else:
                item[key] = value
        return answer
    hub = one_green()
    hub.spoil.append((path_part, change))
    return hub.decide()


fields = (
    ("a run in a commit's listing", RUNS_OF, lambda body: body["workflow_runs"], ("id", "run_attempt", "status", "event", "head_sha", "created_at", "path", "repository", "workflow_id", "run_started_at", "updated_at", "referenced_workflows"),
     {"id": "7", "run_attempt": 0, "status": 5, "conclusion": 7, "event": None, "head_branch": 3, "head_sha": "abc", "created_at": "yesterday", "path": 5, "head_repository": "owner/repo", "repository": "owner/repo", "workflow_id": "9",
      "run_started_at": 5, "updated_at": "now", "referenced_workflows": "none"}),
    ("a run in a workflow's listing", "/actions/workflows/", lambda body: body["workflow_runs"], ("id", "run_attempt", "status", "event", "head_sha", "created_at", "path", "repository", "workflow_id", "run_started_at", "updated_at", "referenced_workflows"),
     {"status": "finished", "conclusion": "passed", "path": ".github/workflows/other.yml", "referenced_workflows": [5], "workflow_id": 0}),
    ("main's ref", "/git/ref/", lambda body: body, ("ref", "object"), {"ref": "refs/heads/other", "object": {"sha": C["f6"], "type": "tag"}}),
    ("a job", "/attempts/1/jobs", lambda body: body["jobs"], ("id", "run_id", "head_sha", "name", "run_attempt", "status", "steps", "created_at", "started_at"),
     {"id": True, "run_id": 8, "head_sha": "b" * 40, "name": "", "run_attempt": "1", "status": None, "conclusion": 1, "created_at": "soon", "started_at": "soon", "completed_at": "2026-12-31 09:00", "steps": "none"}),
    ("a step", "/attempts/1/jobs", lambda body: [step for item in body["jobs"] for step in item["steps"]], ("name", "status", "started_at", "completed_at"), {"name": None, "conclusion": 0, "started_at": 5, "completed_at": 5, "status": "done"}),
    ("the comparison", "/compare/", lambda body: body, ("status", "base_commit", "merge_base_commit"), {"status": "somewhere", "base_commit": "x", "merge_base_commit": None}),
    ("a check run", "check-runs/7100", lambda body: body if isinstance(body, dict) else {}, ("id", "head_sha", "name", "status", "details_url", "app", "output"), {"details_url": 5, "app": "x", "output": {"annotations_count": "1"}}),
    ("a notice", "check-runs/7100/annotations", lambda body: body, ("annotation_level", "message"), {"annotation_level": 3, "title": 5, "message": 5}),
)
count = 0
wrong = []
for what, part, where, mandatory, kinds_ in fields:
    for key in mandatory:
        count += 1
        said = without(part, where, key)
        if said["reuse"] is not False or said["rule"] != "unreadable":
            wrong.append((what, key, "missing", said["rule"]))
    for key, value in kinds_.items():
        count += 1
        said = without(part, where, key, value)
        if said["reuse"] is not False or said["rule"] != "unreadable":
            wrong.append((what, key, value, said["rule"]))
check(not wrong, f"P2-D.2: {count} single fields of the eight kinds of record missing or of another kind: each is unreadable {wrong[:3] or ''}")
for label, where, key, value in (
    ("a shard said to be completed without an end", lambda body: body["jobs"][3], "completed_at", None),
    ("a job of attempt 2 in the listing of attempt 1", lambda body: body["jobs"][3], "run_attempt", 2),
    ("a shard that says success while its own step is red", lambda body: next(step for step in body["jobs"][3]["steps"] if step["name"] == tool.SHARD_STEP), "conclusion", "failure"),
    ("a shard whose conclusion is not one GitHub documents", lambda body: body["jobs"][3], "conclusion", "passed"),
    ("a shard that ended as stale", lambda body: body["jobs"][3], "conclusion", "stale"),
):
    check(without("/attempts/1/jobs", where, key, value)["rule"] == "unreadable", f"P2-D.2: {label}: unreadable, not a run without evidence")
for label, key, value in (("a run that has ended without a conclusion", "conclusion", None), ("a run whose status is not one GitHub documents", "status", "done")):
    check(without(RUNS_OF, lambda body: body["workflow_runs"], key, value)["rule"] == "unreadable", f"P2-D.2: {label}: unreadable")
twice = one_green()
twice.spoil.append(("/attempts/1/jobs", lambda body: dict(body, jobs=body["jobs"] + body["jobs"][:1], total_count=body["total_count"] + 1)))
check(twice.decide()["rule"] == "incomplete", "one job listed twice, with a count to match: the listing is not whole")
half_said = without(RUNS_OF, lambda body: body["workflow_runs"], "head_repository", None)
check(half_said["reuse"] is False and half_said["rule"] in ("none", "incomplete"), "a run whose repository GitHub no longer names (a deleted fork) is nobody's evidence")

# ---------------------------------------------------------------------------
print("== the form of a verdict, held by its maker and by its reader (P2-D.1) ==")


def well_formed(said: object) -> bool:
    try:
        tool.check_verdict(said)
        return True
    except tool.AuthorityError:
        return False


def accepts(said: object, **more: object) -> bool:
    text = said if isinstance(said, (str, bytes)) or said is None else json.dumps(said)
    return tool.accept(text, fingerprint=more.pop("fingerprint", FP["F"]), environment=more.pop("environment", ENV), now=more.pop("now", NOW), **more)[0]


no = one_green().decide(environment=OTHER_ENV)
samples = {"a yes": yes, "a no for the environment": no, "a no for a red run": also_red(one_green(), 1.5, 1).decide(), "a no for an open run": waiting().decide(), "a no for nothing": GitHub().decide(), "a no for age": edge(1).decide(),
           "a no for an open order": red_at(7, 4).run(7, 6, [nine(began=5, ended=3)]).decide(), "a no for the ref": GitHub().run(7, 6, [nine()], behind_main=False).decide(), "an incomplete history": behind.decide(), "an unreadable answer": GitHub().decide(environment=None)}
check([said["rule"] for said in samples.values()] == [None, "environment", "red", "pending", "none", "age", "unsettled", "ref", "incomplete", "unreadable"] and all(well_formed(said) for said in samples.values()) and not malformed,
      f"the maker holds every answer it gives to the form: ten kinds of answer here, and none of the {passed} decisions made so far left it {malformed[:1] or ''}")
count, wrong = 0, []
for label, said in samples.items():
    for field in tool.FIELDS:
        count += 1
        if well_formed({key: value for key, value in said.items() if key != field}):
            wrong.append((label, field, "missing"))
        for value in ([], {}, "x", 7, 1.5, True, None, "kaliv-stage-b-chain-authority/v2", "2026-12-31 12:00"):
            if value == said[field] or (value is None and said[field] is None):
                continue
            count += 1
            changed = dict(said, **{field: value})
            if well_formed(changed) and accepts(changed):
                wrong.append((label, field, value, "accepted"))
            if well_formed(changed) and not (field in ("environment", "chain_fingerprint", "error", "read_at") and said["rule"] in ("unreadable", "incomplete") and isinstance(value, (str, type(None)))) \
                    and not (field == "environment" and isinstance(value, str) and value == "x") and not (field == "pending" and value == [] and said["rule"] != "pending" and said["pending"] == []):
                wrong.append((label, field, value, "well formed"))
    count += 1
    if well_formed(dict(said, extra=1)):
        wrong.append((label, "an extra field"))
check(not wrong, f"P2-D.1: in each of the ten answers, each of the eleven fields missing, an extra field, and each field of another kind ({count} changed answers): none is a verdict any more {wrong[:3] or ''}")
count, wrong = 0, []
for part, fields_ in (("source", tool.SOURCE_FIELDS), ("history", tool.HISTORY_FIELDS)):
    for field in fields_:
        count += 2
        if well_formed(dict(yes, **{part: {key: value for key, value in yes[part].items() if key != field}})) or well_formed(dict(yes, **{part: dict(yes[part], extra=1)})):
            wrong.append((part, field, "missing or extra"))
        for value in ([], {}, "x", -1, 1.5, True, None):
            if value == yes[part][field]:
                continue
            count += 1
            changed = dict(yes, **{part: dict(yes[part], **{field: value})})
            if accepts(changed) and not (field == "why" and value == "x"):
                wrong.append((part, field, value))
check(not wrong, f"P2-D.1: in a yes, each field of the source and of the history missing, extra or of another kind ({count} changed answers): none is accepted {wrong[:3] or ''}")
for label, changed in (
    ("reuse without a yes", dict(no, reuse=True)), ("a yes that names a rule", dict(yes, rule="age")), ("a yes that says no", dict(yes, reuse=False)), ("a yes whose newest evidence is red", dict(yes, newest="red")),
    ("a rule this schema does not have", dict(no, rule="maybe")), ("a yes with an error", dict(yes, error="x")), ("a no for the environment that names the same environment", dict(no, source=dict(no["source"], environment=OTHER_ENV))),
    ("a yes whose source ran in another environment", dict(yes, source=dict(yes["source"], environment=OTHER_ENV))), ("a yes whose source is a second attempt", dict(yes, source=dict(yes["source"], run_attempt=2))),
    ("a yes whose source is of another workflow", dict(yes, source=dict(yes["source"], workflow="ci.yml"))), ("a yes whose source came from a pull request", dict(yes, source=dict(yes["source"], event="pull_request"))),
    ("a yes whose source has no end", dict(yes, source=dict(yes["source"], end=None))), ("a yes whose source ended before it began", dict(yes, source=dict(yes["source"], start=at(1), end=at(2)))),
    ("a yes whose source ended after the answer was made", dict(yes, source=dict(yes["source"], end=at(-1)))), ("a yes for a green older than its own age limit", dict(yes, source=dict(yes["source"], start=at(24 * 20), end=at(24 * 19)))),
    ("a yes read from no commit", dict(yes, history=dict(yes["history"], same_input_commits=0))), ("a yes read from no run", dict(yes, history=dict(yes["history"], runs=0))), ("a yes for which no attempt was read", dict(yes, history=dict(yes["history"], attempts_read=0))),
    ("a yes with more commits of these inputs than main has commits", dict(yes, history=dict(yes["history"], same_input_commits=99))), ("a yes with an age limit of 90 days", dict(yes, history=dict(yes["history"], max_age_days=90))),
    ("a yes that names an open attempt, while open attempts are a no", dict(yes, pending=[{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}])), ("an open attempt with an extra field", dict(samples["a no for an open run"], pending=[{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow, "x": 1}])),
    ("an open attempt of a workflow that is no source", dict(samples["a no for an open run"], pending=[{"run_id": 8, "run_attempt": 1, "workflow": "codeql.yml"}])), ("a no for an open attempt that names none", dict(samples["a no for an open run"], pending=[])),
    ("an unreadable answer that still names a source", dict(samples["an unreadable answer"], source=yes["source"])), ("an unreadable answer that still carries a history", dict(samples["an unreadable answer"], history=yes["history"])),
    ("an unreadable answer without a reason", dict(samples["an unreadable answer"], error="")), ("a no for nothing that names a source", dict(samples["a no for nothing"], source=yes["source"])),
    ("the look of the earlier schema", dict(yes, schema="kaliv-stage-b-chain-authority/v2")),
):
    check(not well_formed(changed) and not accepts(changed), f"P2-D.1: {label} is not a verdict")
red_no = samples["a no for a red run"]
for label, changed in (
    ("reuse as the number 1", dict(yes, reuse=1)), ("reuse as the number 0 in a no", dict(no, reuse=0)), ("a red source whose event is not text", dict(red_no, source=dict(red_no["source"], event=7))),
    ("a red source without a run", dict(red_no, source=dict(red_no["source"], run_id=None))), ("a source whose environment is not a plain key", dict(no, source=dict(no["source"], environment="not a key!"))),
    ("a red source with an extra field", dict(red_no, source=dict(red_no["source"], extra=1))), ("a red source whose start is not a time", dict(red_no, source=dict(red_no["source"], start="early"))),
):
    check(not well_formed(changed), f"P2-D.1: {label} is not a verdict")
print("   -- accept: the only reader --")
check(accepts(yes) is True, "a whole, fresh yes for these inputs and this environment is accepted")
for label, said in (("a no", no), ("an unreadable answer", samples["an unreadable answer"]), ("nothing", None), ("an empty text", ""), ("half a verdict", json.dumps(yes)[:200]), ("a list", [yes]), ("a text that says true", "true"),
                    ("reuse as the word true", dict(yes, reuse="true")), ("reuse as 1", dict(yes, reuse=1)), ("a yes without its time", dict(yes, read_at=None))):
    check(accepts(said) is False, f"P2-D: {label} is not accepted")
check(accepts(yes, fingerprint=FP["G"]) is False and accepts(yes, environment=OTHER_ENV) is False and accepts(yes, fingerprint=None) is False and accepts(yes, environment=None) is False,
      "a yes for other inputs, or for another environment, is not accepted for these; nor is one asked about without saying which")
check(accepts(dict(yes, environment=OTHER_ENV)) is False and accepts(dict(yes, chain_fingerprint=FP["G"])) is False, "nor is a yes that names another environment or other inputs than its own source does")
check(tool.accept(json.dumps(no), fingerprint=FP["F"], environment=OTHER_ENV, now=NOW) == (False, "the verdict says no (environment)") and tool.accept("{", fingerprint=FP["F"], environment=ENV, now=NOW)[1].startswith("not a usable verdict")
      and tool.accept(json.dumps({key: value for key, value in yes.items() if key != "history"}), fingerprint=FP["F"], environment=ENV, now=NOW)[1].startswith("not a usable verdict: the verdict does not have exactly the fields"), "accept says why it refused")
check(accepts(yes, now=NOW + timedelta(minutes=10)) is True and accepts(yes, now=NOW + timedelta(minutes=10, seconds=1)) is False and accepts(yes, now=NOW - timedelta(minutes=6)) is False,
      "P2-B: a yes is good for ten minutes from the moment its read began; older, or from the future, it must be asked again")
check(accepts(yes, now=NOW + timedelta(minutes=4), window=timedelta(minutes=5)) is True and accepts(yes, now=NOW + timedelta(minutes=6), window=timedelta(minutes=5)) is False, "P2-D.1: a caller may ask for a shorter window")
for wide in (timedelta(minutes=10, seconds=1), timedelta(minutes=45), timedelta(days=1), timedelta(0), timedelta(minutes=-5)):
    check(accepts(yes, window=wide) is False and tool.accept(json.dumps(yes), fingerprint=FP["F"], environment=ENV, now=NOW, window=wide)[1] == "a window longer than a yes is good for",
          f"P2-D.1: a window of {wide} is refused: nobody can ask for more than the ten minutes, or for no time at all")

# ---------------------------------------------------------------------------
print("== look-back is never a verdict (P2-C) ==")

hub = GitHub().run(7, 6, [nine(began=5, ended=3)], environment=None)
back = tool.look_back(hub.api, REPO, C["pr"], as_of=NOW, root=CLONE)
check(back["would_stand"] is True and back["schema"] == tool.LOOK_BACK_SCHEMA != tool.SCHEMA and back["authoritative"] is False and "reuse" not in back and "environment" not in back and back["chain_fingerprint"] == FP["F"],
      "looking back says what would have stood, in another schema, marked as not authoritative, and without the field a verdict is read by")
check(not any("check-runs" in call or "/compare/" in call for call in hub.calls) and sum(RUNS_OF in call for call in hub.calls) == 5, "it asks for no environment report and reads the history once")
check(not well_formed(back) and accepts(back) is False and accepts(dict(back, reuse=True)) is False and accepts({**yes, "schema": back["schema"]}) is False, "it is not a verdict, and accept refuses it, also when someone gives it the fields of a yes")
early = tool.look_back(hub.api, REPO, C["pr"], as_of=NOW - timedelta(hours=4), root=CLONE)
check((early["would_stand"], early["rule"], early["open_attempts"]) == (False, "none", 1) and early["pending"] == [{"run_id": 7, "run_attempt": 1, "workflow": MAIN.workflow}],
      "looking back to a moment at which the chain had begun and not ended: no evidence yet, and the run is open")
check(tool.look_back(hub.api, REPO, C["pr"], as_of=NOW - timedelta(hours=7), root=CLONE)["pending"] == [] and tool.look_back(hub.api, REPO, C["pr"], as_of=NOW - timedelta(hours=2), root=CLONE)["would_stand"] is True,
      "before the run was made it is not there at all; after the chain ended it would have stood")
late_red = also_red(GitHub().run(7, 9, [nine(began=8, ended=7)]), 3, 1)
then = tool.look_back(late_red.api, REPO, C["pr"], as_of=NOW - timedelta(hours=2), root=CLONE)
check((then["would_stand"], then["rule"], then["open_attempts"]) == (False, "pending", 1) and tool.look_back(late_red.api, REPO, C["pr"], as_of=NOW, root=CLONE)["rule"] == "red",
      "a shard that went red later is not red yet at the earlier moment: its run is open then, which is a no as the rule for open attempts stands")
tool.OPEN_ATTEMPTS_BLOCK = False
check(tool.look_back(late_red.api, REPO, C["pr"], as_of=NOW - timedelta(hours=2), root=CLONE)["would_stand"] is True, "and with the other setting for open attempts it would have stood")
tool.OPEN_ATTEMPTS_BLOCK = True
broken_hub = GitHub()
broken_hub.corrupt = (1, KeyError("x"))
check(tool.look_back(broken_hub.api, REPO, C["pr"], as_of=NOW, root=CLONE)["rule"] == "unreadable" and tool.look_back(one_green().api, REPO, C["pr"], as_of=NOW, root=shallow)["rule"] == "incomplete", "and it too says unreadable or incomplete instead of failing")

# ---------------------------------------------------------------------------
print("== the tool against this checkout ==")


def lines_of(workflow: str) -> list[str]:
    return (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8").splitlines()


def callers_of(workflow: str, called: str) -> list[str]:
    """The jobs of one workflow file that call another, by their own names."""
    found, current = [], None
    for text in lines_of(workflow):
        if text.startswith("  ") and not text.startswith("   ") and text.endswith(":"):
            current = text.strip()[:-1]
        if text == f"    uses: ./.github/workflows/{called}":
            found.append(current)
    return found


slices = lines_of("_stage_b_slices.yml")
for name in (tool.PREFIX_STEP, tool.CHAIN_STEP, tool.SHARD_STEP):
    check(slices.count(f"      - name: {name}") == 1, f"the step the tool reads by name is in the called workflow once: {name}")
check(not [text for text in slices if text.strip().startswith("continue-on-error")], "no job or step of the chain may fail without failing its run: that is what lets a run that says success be passed over")
inner = callers_of("_tests.yml", "_stage_b_slices.yml")
found = {}
for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
    if path.name == "_tests.yml":
        continue
    names = callers_of(path.name, "_stage_b_slices.yml") + [f"{caller} / {inside}" for caller in callers_of(path.name, "_tests.yml") for inside in inner]
    if names:
        found[path.name] = names
check(inner == ["stage-b-slices"] and found == {source.workflow: [source.caller] for source in tool.SOURCES},
      f"P2-A: the workflows that call the chain, directly or through _tests.yml, are exactly the tool's four sources, each under the job name the tool reads: {sorted(found)}")
check([source.workflow for source in tool.SOURCES if source.green] == ["exact-head-qualification.yml"] and [source.branch for source in tool.SOURCES] == ["main", "main", "main", None],
      "one of them may stand in; the others are read for red only; three name main in their runs on main, a release build names its tag")
triggers = lines_of(MAIN.workflow)
check(triggers.count("  push:") == 1 and triggers[triggers.index("  push:") + 1] == "    branches: [main]" and triggers.count("  workflow_dispatch:") == 1 and tool.GREEN_EVENTS == ("push", "workflow_dispatch"),
      "the qualification workflow runs on a push to main and on dispatch: the two events a green may come from")
import repository_authority  # noqa: E402
check(tool.ACTIONS_APP_ID == repository_authority.REQUIRED_STATUS_CHECK_APP_ID, "the app a job's check run must belong to is the one the required checks are bound to")
check("scripts/stage_b_authority.py" in chain.REQUIRED_SELF_INPUTS and ".github/workflows/_stage_b_slices.yml" in chain.REQUIRED_SELF_INPUTS,
      "the tool and the called workflow are among the chain's own inputs: commits with the same inputs have the same steps, and a change to the tool is a change of inputs")
check(chain.parse_inputs((ROOT / chain.INPUTS_FILE).read_text(encoding="utf-8")).count("scripts/stage_b_authority.py") == 1, "and the tracked list names it")
check((tool.MAX_AGE_DAYS, tool.LIST_CAP, tool.PAGE, tool.MAX_API_CALLS) == ((1, 30), 1000, 100, 400) and tool.ORDER_MARGIN == timedelta(minutes=2) and tool.LANDING_WINDOW == timedelta(minutes=10) and tool.MAIN_REF == "refs/remotes/origin/main",
      "the numbers the ADR states are the numbers the tool uses")


def run(arguments: list[str], stdin: str = "", **more: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    real_stdin, sys.stdin = sys.stdin, io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = tool.main(arguments, **more)
            except SystemExit as exit_:
                code = int(exit_.code or 0)
    finally:
        sys.stdin = real_stdin
    return code, out.getvalue(), err.getvalue()


none = GitHub()
check(run(["decide", "--environment", "not a key!", "--repo", REPO], api=none.api, root=CLONE)[0] == 2 and run(["decide", "--environment", ENV, "--repo", "norepo"], api=none.api, root=CLONE)[0] == 2 and run(["decide", "--repo", REPO], api=none.api, root=CLONE)[0] == 2
      and run(["decide", "--environment", ENV, "--repo", REPO, "--max-age-days", "0"], api=none.api, root=CLONE)[0] == 2 and run(["decide", "--environment", ENV, "--repo", REPO, "--max-age-days", "31"], api=none.api, root=CLONE)[0] == 2 and not none.calls,
      "decide called wrongly: exit 2, and nothing is read")
here_hub = one_green()
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO, C["pr"]], api=here_hub.api, root=CLONE, now=NOW)
answer = json.loads(text)
check(code == 0 and answer == yes and well_formed(answer) and answer["history"]["api_calls"] == len(here_hub.calls),
      "decide fingerprints the commit it is asked about (a pull request's head), finds main's commits with the same inputs in the clone, and prints the answer as JSON with exit 0")
code, text2, _ = run(["decide", "--environment", ENV, "--repo", REPO], api=one_green().api, root=CLONE, now=NOW)
check(code == 0 and json.loads(text2)["rule"] == "none" and json.loads(text2)["chain_fingerprint"] == FP["H"], "asked about nothing in particular it takes the clone's HEAD: here a commit whose inputs main never had")
code, word, why = run(["accept", "--fingerprint", answer["chain_fingerprint"], "--environment", ENV], stdin=text, now=NOW + timedelta(minutes=5))
check((code, word) == (0, "true\n") and why == "a whole, fresh yes\n", "accept reads that answer from standard input and prints true")
for label, arguments, stdin, moment in (("an answer that is eleven minutes old", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], text, NOW + timedelta(minutes=11)),
                                        ("an answer that is six minutes old, asked with a window of five", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV, "--window-minutes", "5"], text, NOW + timedelta(minutes=6)),
                                        ("the answer cut short", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], text[:300], NOW), ("no answer at all", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], "", NOW),
                                        ("the answer for other inputs", ["--fingerprint", "0" * 64, "--environment", ENV], text, NOW), ("a file that is not there", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV, "/no/such/verdict.json"], "", NOW)):
    code, word, why = run(["accept", *arguments], stdin=stdin, now=moment)
    check((code, word) == (0, "false\n") and why.strip(), f"P2-D: accept given {label} prints false, with exit 0 and the reason")
check(run(["accept", "--fingerprint", "abc", "--environment", ENV])[0] == 2 and run(["accept", "--fingerprint", "0" * 64, "--environment", ENV, "--window-minutes", "0"])[0] == 2 and run(["accept", "--environment", ENV])[0] == 2
      and run(["accept", "--fingerprint", "0" * 64, "--environment", ENV, "--window-minutes", "11"], stdin=text)[0] == 2, "accept called wrongly, or with a window of more than ten minutes: exit 2")
down = lambda path: (_ for _ in ()).throw(tool.AuthorityError("no network"))  # noqa: E731
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO, C["pr"]], api=down, root=CLONE, now=NOW)
check(code == 0 and json.loads(text)["reuse"] is False and json.loads(text)["rule"] == "unreadable" and well_formed(json.loads(text)), "when GitHub cannot be reached decide still exits 0 and says no, in the same form")
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO, "no-such-commit"], api=here_hub.api, root=CLONE, now=NOW)
check(code == 0 and json.loads(text)["rule"] == "unreadable" and json.loads(text)["chain_fingerprint"] is None and well_formed(json.loads(text)) and not accepts(json.loads(text)),
      "P2-D: when this commit's own fingerprint cannot be made, the answer is still that form, and it is a no")
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO, "--main-ref", "refs/remotes/origin/nowhere", C["pr"]], api=here_hub.api, root=CLONE, now=NOW)
check(code == 0 and json.loads(text)["rule"] == "incomplete" and json.loads(text)["chain_fingerprint"] == FP["F"], "a clone without main gives an incomplete answer that still names the inputs it was asked about")
code, text, _ = run(["look-back", "--as-of", at(1), "--repo", REPO, C["pr"]], api=here_hub.api, root=CLONE)
check(code == 0 and json.loads(text)["schema"] == tool.LOOK_BACK_SCHEMA and json.loads(text)["would_stand"] is True and "reuse" not in json.loads(text), "look-back prints its own kind of answer")
check(run(["look-back", "--as-of", "yesterday", "--repo", REPO], api=here_hub.api, root=CLONE)[0] == 2, "look-back without a usable moment: exit 2")
check(run(["fingerprint-of", "e" * 40, "--repo", REPO], api=TREES["e" * 40].__getitem__)[:2] == (0, FP["F"] + "\n"), "fingerprint-of prints the fingerprint the API's tree gives, with exit 0")
check(run(["fingerprint-of", four, "--repo", REPO], api=tree_api(CLONE, four).__getitem__)[:2] == (1, "none\n"), "for a commit without an input list it prints the one word none, with exit 1")
code, text, why = run(["fingerprint-of", "e" * 40, "--repo", REPO], api=down)
check((code, text, why) == (1, "", "no network\n"), "and when GitHub does not answer it prints nothing but the reason, with exit 1")

print("== the wiring: one question, and the answer held against the run that happened (D15.16) ==")


def asks(hub: GitHub, ask: str = "pr", environment: object = ENV, clock=None, **more: object) -> dict:
    return tool.ask(hub.api, REPO, C[ask] if ask in C else ask, environment, clock=clock or (lambda: NOW), root=more.pop("root", CLONE), **more)


def instead_of_decide(answer):
    """Run ``ask`` with ``decide`` giving something else: what its answer is turned into, or the thing itself."""
    real = tool.decide
    tool.decide = lambda *a, **k: answer(real(*a, **k)) if callable(answer) else answer
    try:
        return asks(one_green())
    finally:
        tool.decide = real


hub = one_green()
asked = asks(hub)
check(sorted(asked) == ["environment", "lookup", "rule", "verdict", "why"] and (asked["lookup"], asked["rule"], asked["why"], asked["environment"]) == ("reusable", None, "a whole, fresh yes", ENV) and asked["verdict"] == yes,
      "D15.16: asked for inputs a green chain run on main may stand in for, the answer is the yes decide gives, accept takes it, and the asker's environment comes with the word: reusable")
check(asked["verdict"]["history"]["api_calls"] == len(hub.calls), "taking the answer reads nothing more from GitHub: every call was the decision's own")
kinds = []
for want, hub, more in (("environment", one_green(), {"environment": OTHER_ENV}), ("red", also_red(one_green(), 1.5, 1), {}), ("pending", waiting(), {}), ("none", GitHub(), {}), ("age", edge(1), {}),
                        ("unsettled", red_at(7, 4).run(7, 6, [nine(began=5, ended=3)]), {}), ("ref", GitHub().run(7, 6, [nine()], behind_main=False), {}), ("incomplete", behind, {}),
                        ("unreadable", GitHub(), {"environment": None}), ("unreadable", one_green(), {"ask": "no-such-commit"})):
    got = asks(hub, **more)
    kinds.append(want)
    check((got["lookup"], got["rule"]) == ("not-reusable", want) and got["verdict"]["reuse"] is False and got["verdict"]["rule"] == want and well_formed(got["verdict"]) and got["why"] != "a whole, fresh yes"
          and got["environment"] == (more.get("environment", ENV) if more.get("environment", ENV) is not None else None),
          f"D15.16: a whole no is not-reusable with its own rule: {want}{' (the asker cannot reckon its own inputs)' if more.get('ask') else ''}")
check(sorted(set(kinds)) == sorted(tool.RULES), "every rule the tool has was asked for here")
ticks = iter((NOW, NOW + tool.LANDING_WINDOW + timedelta(seconds=1)))
late = asks(one_green(), clock=lambda: next(ticks))
check((late["lookup"], late["rule"]) == ("unreadable", None) and late["verdict"] == yes and "seconds old" in late["why"],
      "D15.16: a yes that took longer to make than a yes is good for is not taken: the clock is read again after the decision, not carried over from before it")
ticks = iter((NOW, NOW + tool.LANDING_WINDOW))
check(asks(one_green(), clock=lambda: next(ticks))["lookup"] == "reusable", "(a yes exactly as old as a yes may be is taken)")
for label, answer in (("a yes that names other inputs than the asker reckons for the commit", lambda said: {**said, "chain_fingerprint": FP["G"]}), ("a whole yes for another environment than the asker's", lambda said: {**said, "environment": OTHER_ENV, "source": {**said["source"], "environment": OTHER_ENV}}),
                      ("a yes whose source ran in another environment than it names", lambda said: {**said, "environment": OTHER_ENV}),
                      ("a yes with a field too many", lambda said: {**said, "note": "trust me"}), ("a yes of another schema", lambda said: {**said, "schema": "kaliv-stage-b-chain-authority/v2"}),
                      ("a yes without its source", lambda said: {**said, "source": None}), ("a bare yes", {"reuse": True, "rule": None}), ("the word yes", "yes"), ("nothing", None), ("a list", [yes]),
                      ("a no without a rule", lambda said: {**said, "reuse": False}), ("a no with a rule the tool does not have", lambda said: {**said, "reuse": False, "rule": "probably"})):
    got = instead_of_decide(answer)
    check((got["lookup"], got["rule"]) == ("unreadable", None) and got["why"] != "a whole, fresh yes", f"D15.16: {label} in place of the decision is unreadable, never reusable and never a no with a rule")
check(instead_of_decide(lambda said: said)["lookup"] == "reusable" and tool.decide.__name__ == "decide", "(the same route with the decision left as it was gives the yes, and the tool is as it was afterwards)")
check(well_formed({**yes, "environment": OTHER_ENV, "source": {**yes["source"], "environment": OTHER_ENV}}) and well_formed({**yes, "chain_fingerprint": FP["G"]}),
      "(a yes for another environment, and one for other inputs, each have the form of a verdict: what refuses them is that they are not for what the asker asked)")
refused(lambda: tool.ask(one_green().api, REPO, C["pr"], ENV, clock=None, root=CLONE), "ask without a clock does not guess the time", TypeError)

print("   -- an environment that was identified (review 6579505844, P2.2) --")
for key in (ENV, OTHER_ENV, "win25-py3.13.1", "ubuntu-24.04-py3.12.3", "ubuntu26-py3.13.0rc1"):
    check(tool.known_environment(key), f"P2.2: {key} names an identified environment: a runner image and a whole Python version")
for key in ("unknown-py3.12.16", "-py3.12.16", "ubuntu26-py", "ubuntu26-py3.12", "ubuntu26", "ubuntu26-py3.12.16 ", "ubuntu26-pyx.y.z", "py3.12.16", "ubuntu26-python3.12.16", "", None, 7, ["x"], "a" * 81 + "-py3.12.16", "ubuntu26-py3.12.16\n"):
    check(not tool.known_environment(key), f"P2.2: {key!r} is not an identified environment")
for bad in ("unknown-py3.12.16", "-py3.12.16", "ubuntu26-py3.12"):
    hub = one_green()
    said = hub.decide(environment=bad)
    check(said["reuse"] is False and said["rule"] == "unreadable" and not hub.calls, f"P2.2: a decision asked for an environment that is a plain key but not an identified one ({bad}) is refused before anything is read")
said = GitHub().run(7, 6, [nine()], environment="unknown-py3.12.16").decide()
check((said["rule"], said["source"]["environment"], said["source"]["why"]) == ("environment", None, "stage-b-admission reported no single environment"),
      "P2.2: nine jobs that all report an image nobody could name have not reported one environment: two that could not say where they ran did not run in the same place")

print("   -- where the chain that ran next to the question says it ran (P2.2) --")


def ran_in(hub: GitHub, run_id: object = 7, attempt: object = 1, sha: object = None, **more: object) -> tuple:
    return tool.chain_environment(hub.api, REPO, run_id, attempt, C["f6"] if sha is None else sha, **more)


hub = one_green()
check(ran_in(hub) == (ENV, "one environment") and len(hub.calls) == 19, "P2.2: the nine chain jobs of one attempt of one run are found by their names, and their reports are read from their own check runs: one environment, in 19 calls")
check(ran_in(GitHub().run(7, 6, [nine()], environment=OTHER_ENV)) == (OTHER_ENV, "one environment"), "P2.2: a chain that ran elsewhere says so")
check(ran_in(GitHub().run(7, 6, [nine(**RED_SHARD)])) == (ENV, "one environment"), "P2.2: a red chain has reported too: the report is written before the chain runs")
for label, hub, more in (
    ("one shard ran elsewhere", GitHub().run(7, 6, [nine()], environment={"stage-b-downstream-3": OTHER_ENV}), {}),
    ("one job reported nothing", GitHub().run(7, 6, [nine()], environment={"stage-b-midchain-1": None}), {}),
    ("no job reported", GitHub().run(7, 6, [nine()], environment=None), {}),
    ("the nine name an image nobody could name", GitHub().run(7, 6, [nine()], environment="unknown-py3.12.16"), {}),
    ("one job reported twice", GitHub().run(7, 6, [nine()], other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": ENV}]), {}),
    ("a shard is still running", GitHub().run(7, 6, [nine(began=0.9, ended=0.5, **going)], status="in_progress"), {}),
    ("a chain job is listed twice under one name", GitHub().run(7, 6, [nine() + [job("stage-b-midchain-1")]]), {}),
    ("a chain job is not listed", GitHub().run(7, 6, [[item for item in nine() if not item["name"].endswith("stage-b-downstream-4")]]), {}),
    ("the run is of another commit than the one named", one_green(), {"sha": C["f5"]}),
    ("the attempt named is not there", one_green(), {"attempt": 2}),
    ("no run is named", one_green(), {"run_id": None}),
    ("the run is named by a word", one_green(), {"run_id": "seven"}),
    ("no commit is named", one_green(), {"sha": ""}),
    ("the chain was called by another job than the qualification workflow's", GitHub().run(7, 6, [nine(caller="test / stage-b-slices")], workflow="ci.yml", event="workflow_dispatch"), {}),
):
    got = ran_in(hub, **more)
    check(got[0] is None and isinstance(got[1], str) and got[1], f"P2.2: {label}: the chain's environment is not known ({got[1][:70]})")
check(tool.chain_environment(down, REPO, 7, 1, C["f6"])[0] is None, "P2.2: when GitHub cannot be reached the chain's environment is not known, and nothing is raised")
check(ran_in(GitHub().run(7, 6, [nine(caller="test / stage-b-slices")], workflow="ci.yml", event="workflow_dispatch"), caller="test / stage-b-slices") == (ENV, "one environment"), "(the same run read under its own caller's name has one)")

print("   -- the answer held against the run, and the environments against each other (P2.2) --")
KEYS = ["actual", "asked_in", "authority", "environment", "lookup", "ok", "outcome", "ran_in", "rule"]
words, held = [], 0
for lookup, rule_, actual, asked_in, ran, want in (
    ("reusable", "", "success", ENV, ENV, ("agree", "reusable", None, "same")),
    ("reusable", None, "success", ENV, ENV, ("agree", "reusable", None, "same")),
    ("reusable", "", "success", ENV, OTHER_ENV, ("not-comparable", "reusable", None, "differs")),
    ("reusable", "", "success", ENV, None, ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", "", ENV, ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", None, None, ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", "unknown-py3.12.16", "unknown-py3.12.16", ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", ENV, "unknown-py3.12.16", ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", "not a key!", ENV, ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "success", 7, 7, ("not-comparable", "reusable", None, "unknown")),
    ("reusable", "", "failure", ENV, ENV, ("disagree", "reusable", None, "same")),
    ("reusable", "", "failure", ENV, OTHER_ENV, ("disagree", "reusable", None, "differs")),
    ("reusable", "", "failure", ENV, None, ("disagree", "reusable", None, "unknown")),
    ("reusable", "", "failure", "", "", ("disagree", "reusable", None, "unknown")),
    ("reusable", "", "cancelled", ENV, ENV, ("not-comparable", "reusable", None, None)),
    ("reusable", "", "skipped", ENV, OTHER_ENV, ("not-comparable", "reusable", None, None)),
    ("none", "", "success", ENV, ENV, ("would-miss", "none", None, None)),
    ("", "", "failure", ENV, OTHER_ENV, ("would-miss", "none", None, None)),
    ("unreadable", "", "success", ENV, ENV, ("would-miss", "unreadable", None, None)),
    ("unreadable", "", "failure", "", "", ("would-miss", "unreadable", None, None)),
    *((("not-reusable", name, actual, ENV, ENV, ("would-miss", "not-reusable", name, None))) for name in tool.RULES for actual in chain.ACTUAL_RESULTS),
):
    report = tool.shadow(lookup, rule_, actual, asked_in=asked_in, ran_in=ran)
    words.append(report["lookup"])
    line = chain.shadow_notice(report)
    held += chain.parse_shadow_notice(line) is None
    check((report["outcome"], report["lookup"], report["rule"], report["environment"]) == want and report["actual"] == actual and report["ok"] is True and report["authority"] == "run-history" and sorted(report) == KEYS
          and chain.parse_shadow_statement(line) == {"outcome": want[0], "lookup": want[1], "rule": want[2], "actual": actual, "authority": "run-history", "environment": want[3]},
          f"P2.2: the asking job said {lookup or 'nothing'!s}{' ' + rule_ if rule_ else ''} for {asked_in!r}, the chain ended {actual} in {ran!r}: {want[0]}{', environment ' + want[3] if want[3] else ''}; the notice carries it and is read back")
check(sorted(set(words)) == sorted(chain.SHADOW_LOOKUPS) and held == len(words), "the four words of the notice are the four the wiring can say, and no line of the run-history authority is read as a line of the record mechanism (P2.3)")
check(tool.shadow("reusable", "", "success")["outcome"] == "not-comparable" and tool.shadow("reusable", "", "success")["environment"] == "unknown" and tool.shadow("reusable", "", "failure")["outcome"] == "disagree",
      "P2.2: a yes with no word on either environment agrees with nothing; next to a red chain it is still a disagreement: that is never dropped for want of evidence")
for label, lookup, rule_ in (("a yes with a rule", "reusable", "red"), ("a no without a rule", "not-reusable", ""), ("a no with a rule the tool does not have", "not-reusable", "probably"), ("nothing asked, with a rule", "none", "red"),
                             ("an unreadable answer with a rule", "unreadable", "age"), ("a word the wiring does not have", "maybe", ""), ("the right word in capitals", "REUSABLE", ""), ("a yes with a space after it", "reusable ", ""),
                             ("a number", 1, ""), ("a rule that is a number", "not-reusable", 7), ("a rule that is a list", "not-reusable", ["red"]),
                             ("no word at all (not text)", None, ""), ("a zero for a word", 0, ""), ("false for a word", False, ""), ("an empty list for a word", [], ""),
                             ("a yes with a zero for a rule", "reusable", 0), ("a yes with false for a rule", "reusable", False), ("a yes with an empty list for a rule", "reusable", [])):
    for actual in chain.ACTUAL_RESULTS:
        report = tool.shadow(lookup, rule_, actual, asked_in=ENV, ran_in=ENV)
        check((report["outcome"], report["lookup"], report["rule"], report["environment"]) == ("would-miss", "unreadable", None, None) and chain.parse_shadow_statement(chain.shadow_notice(report)) is not None,
              f"D15.16: {label}, next to a chain that ended {actual}, is unreadable: it is never a yes, so it can neither agree nor disagree")
for actual in ("", "green", "SUCCESS", None, "neutral", "timed_out"):
    refused(lambda: tool.shadow("reusable", "", actual), f"D15.16: a chain result GitHub does not give a called workflow ({actual!r}) is refused, not compared")

code, text, _ = run(["ask", "--environment", ENV, "--repo", REPO, C["pr"]], api=one_green().api, root=CLONE, now=NOW)
check(code == 0 and json.loads(text)["lookup"] == "reusable" and json.loads(text)["verdict"] == yes, "ask prints the word and the answer as JSON, with exit 0")
code, text, _ = run(["ask", "--environment", ENV, "--repo", REPO, C["pr"]], api=down, root=CLONE, now=NOW)
check(code == 0 and (json.loads(text)["lookup"], json.loads(text)["rule"]) == ("not-reusable", "unreadable"), "when GitHub cannot be reached ask still exits 0, and the word is a no")
none = GitHub()
check(run(["ask", "--environment", "not a key!", "--repo", REPO], api=none.api, root=CLONE)[0] == 2 and run(["ask", "--environment", ENV, "--repo", "norepo"], api=none.api, root=CLONE)[0] == 2 and run(["ask", "--repo", REPO], api=none.api, root=CLONE)[0] == 2
      and run(["ask", "--environment", ENV, "--repo", REPO, "--max-age-days", "31"], api=none.api, root=CLONE)[0] == 2 and not none.calls, "ask called wrongly: exit 2, and nothing is read")
written = WORK / "outputs.txt"
for label, hub, key, want in (("a yes", one_green(), ENV, f"lookup=reusable\nrule=\nenvironment={ENV}\n"), ("a no", waiting(), ENV, f"lookup=not-reusable\nrule=pending\nenvironment={ENV}\n"),
                              ("an answer that could not be read", None, ENV, f"lookup=not-reusable\nrule=unreadable\nenvironment={ENV}\n"),
                              ("a question for an environment nobody could name", one_green(), "unknown-py3.12.16", "lookup=not-reusable\nrule=unreadable\nenvironment=\n")):
    written.write_text("earlier=kept\n", encoding="utf-8")
    code, text, _ = run(["ask", "--environment", key, "--repo", REPO, "--outputs", str(written), C["pr"]], api=down if hub is None else hub.api, root=CLONE, now=NOW)
    check(code == 0 and written.read_text(encoding="utf-8") == "earlier=kept\n" + want and json.loads(text)["lookup"] == want.split("\n")[0].split("=")[1],
          f"D15.16: asked to, ask adds its words to the job's outputs after what is there: {label} is {want.strip().replace(chr(10), ', ')!r}; an environment is written only when it is an identified one")
check(run(["ask", "--environment", "not a key!", "--repo", REPO, "--outputs", str(written)], api=none.api, root=CLONE)[0] == 2 and written.read_text(encoding="utf-8").count("lookup=") == 1, "called wrongly it writes no word")

here = ["--run-id", "7", "--run-attempt", "1", "--sha", C["f6"], "--repo", REPO]
for label, arguments, hub, want, calls in (
    ("a yes, a green chain, the asker's environment", ["--lookup", "reusable", "--actual", "success", "--asked-in", ENV, *here], one_green(), (0, "agree", "same", ENV), 19),
    ("a yes, a green chain that ran elsewhere", ["--lookup", "reusable", "--actual", "success", "--asked-in", OTHER_ENV, *here], one_green(), (0, "not-comparable", "differs", ENV), 19),
    ("a yes, a green chain, one job without a report", ["--lookup", "reusable", "--actual", "success", "--asked-in", ENV, *here], GitHub().run(7, 6, [nine()], environment={"stage-b-midchain-3": None}), (0, "not-comparable", "unknown", None), None),
    ("a yes, a green chain, no asker's environment", ["--lookup", "reusable", "--actual", "success", *here], one_green(), (0, "not-comparable", "unknown", ENV), 19),
    ("a yes, a green chain, no run named", ["--lookup", "reusable", "--actual", "success", "--asked-in", ENV, "--repo", REPO], one_green(), (0, "not-comparable", "unknown", None), 0),
    ("a yes, a green chain, no repository named", ["--lookup", "reusable", "--actual", "success", "--asked-in", ENV, *here[:-2], "--repo", "norepo"], one_green(), (0, "not-comparable", "unknown", None), 0),
    ("a yes, a green chain, GitHub cannot be reached", ["--lookup", "reusable", "--actual", "success", "--asked-in", ENV, *here], None, (0, "not-comparable", "unknown", None), None),
    ("a yes, a red chain, the asker's environment", ["--lookup", "reusable", "--rule", "", "--actual", "failure", "--asked-in", ENV, *here], GitHub().run(7, 6, [nine(**RED_SHARD)]), (tool.chain.SHADOW_DISAGREE_EXIT, "disagree", "same", ENV), 19),
    ("a yes, a red chain, GitHub cannot be reached", ["--lookup", "reusable", "--actual", "failure", "--asked-in", ENV, *here], None, (tool.chain.SHADOW_DISAGREE_EXIT, "disagree", "unknown", None), None),
    ("a yes, a chain that was cancelled", ["--lookup", "reusable", "--actual", "cancelled", "--asked-in", ENV, *here], one_green(), (0, "not-comparable", None, None), 0),
    ("a no", ["--lookup", "not-reusable", "--rule", "pending", "--actual", "failure", "--asked-in", ENV, *here], one_green(), (0, "would-miss", None, None), 0),
    ("nothing said", ["--lookup", "", "--rule", "", "--actual", "success", *here], one_green(), (0, "would-miss", None, None), 0),
    ("nothing at all but the result", ["--actual", "failure"], one_green(), (0, "would-miss", None, None), 0),
    ("words that do not hang together", ["--lookup", "reusable", "--rule", "red", "--actual", "failure", "--asked-in", ENV, *here], one_green(), (0, "would-miss", None, None), 0),
):
    code, text, _ = run(["shadow", *arguments], api=down if hub is None else hub.api)
    said = json.loads(text)
    check((code, said["outcome"], said["environment"], said["ran_in"]) == want and (calls is None or len(hub.calls) == calls) and chain.parse_shadow_statement(chain.shadow_notice(said)) is not None,
          f"P2.2: shadow for {label}: exit {want[0]}, {want[1]}{', environment ' + want[2] if want[2] else ''}{'' if calls is None else f', {calls} calls to GitHub'}")
check(chain.SHADOW_DISAGREE_EXIT == 3 and run(["shadow", "--lookup", "reusable", "--actual", "red"])[0] == 2 and run(["shadow", "--lookup", "reusable"])[0] == 2,
      "only a yes next to a red chain exits 3; a result that is not one, or none at all, is exit 2")

check(not malformed, f"every answer decide gave in this test passed its own form {malformed[:1] or ''}")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
