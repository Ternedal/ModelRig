#!/usr/bin/env python3
"""Contract for scripts/stage_b_shadow_report.py (ADR-SYS-005 contract test 6).

GitHub is replaced by an in-memory API with the same paths and paging. The
report counts what the shadow jobs stated; the tests pin that a disagreement
is never lost, that nothing is concluded from a listing GitHub cut short, and
that the tool only reads.

Run: python3 tests/workflow_stage_b_shadow_report.py
"""
from __future__ import annotations

import ast
import contextlib
import copy
import io
import json
import re
import subprocess
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import stage_b_chain as chain  # noqa: E402
import stage_b_shadow_report as tool  # noqa: E402
from support.source_code import code_of  # noqa: E402

passed = failed = 0
REPO = tool.REPOSITORY
START = datetime(2027, 1, 4, 8, 0, 0, tzinfo=timezone.utc)
SINCE, UNTIL = date(2027, 1, 4), date(2027, 1, 13)


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {label}")


def notice(message: str, title: str | None = None, level: str = "notice") -> dict[str, Any]:
    return {"annotation_level": level, "title": chain.SHADOW_NOTICE_TITLE if title is None else title, "message": message, "path": ".github", "start_line": 1}


# The run-history authority's statements (ADR-SYS-005 D15.16): the ones the criterion is held against.
V2 = " authority=run-history environment="
AGREE = "agree lookup=reusable rule=- actual=success" + V2 + "same"
DISAGREE = "disagree lookup=reusable rule=- actual=failure" + V2 + "same"
MISS_NONE = "would-miss lookup=none rule=- actual=success" + V2 + "-"
MISS_INPUTS = "would-miss lookup=not-reusable rule=pending actual=success" + V2 + "-"
MISS_AGE = "would-miss lookup=not-reusable rule=age actual=failure" + V2 + "-"
NOT_COMPARABLE = "not-comparable lookup=reusable rule=- actual=skipped" + V2 + "-"
ELSEWHERE = "not-comparable lookup=reusable rule=- actual=success" + V2 + "differs"
NOT_KNOWN = "not-comparable lookup=reusable rule=- actual=success" + V2 + "unknown"
WARNING = notice("run-history: the run history said a green chain run on main could stand in for these chain inputs, but this full run did not succeed.", tool.SHADOW_WARNING_TITLE, "warning")
# The record mechanism's (retired): the same lines without an authority's name, and its warning.
OLD_AGREE = "agree lookup=reusable rule=- actual=success"
OLD_DISAGREE = "disagree lookup=reusable rule=- actual=failure"
OLD_MISS = "would-miss lookup=not-reusable rule=fingerprint actual=success"
OLD_NOT_COMPARABLE = "not-comparable lookup=reusable rule=- actual=skipped"
OLD_WARNING = notice("A reusable verdict exists for these chain inputs, but this full run did not succeed.", tool.SHADOW_WARNING_TITLE, "warning")


class World:
    """Runs of the qualification workflow, their jobs and the shadow job's annotations."""

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self.jobs: dict[tuple[int, int], Any] = {}
        self.annotations: dict[int, Any] = {}
        self.calls: list[str] = []
        self.total_count: int | None = None
        self._next = 1000

    def add(self, annotations: Any = None, *, hours: float = 0.0, conclusion: str = "success", status: str = "completed",
            event: str = "pull_request", attempt: int = 1, shadow: str | None = "success", other_jobs: int = 3) -> dict[str, Any]:
        self._next += 1
        rid = self._next
        created = (START + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        run = {"id": rid, "run_attempt": attempt, "name": "exact-head-qualification", "event": event, "head_sha": f"{rid:040x}",
               "status": status, "conclusion": conclusion, "created_at": created, "html_url": f"https://example.invalid/runs/{rid}"}
        self.runs.append(run)
        jobs = [{"id": rid * 100 + n, "name": f"job-{n}", "conclusion": "success"} for n in range(other_jobs)]
        if shadow is not None:
            jobs.append({"id": rid * 100 + 99, "name": tool.SHADOW_JOB, "conclusion": shadow})
            self.annotations[rid * 100 + 99] = [] if annotations is None else annotations
        self.jobs[(rid, attempt)] = jobs
        return run

    def __call__(self, path: str) -> Any:
        self.calls.append(path)
        parsed = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        parts = parsed.path.split("/")
        page, per = int(query["page"]), int(query["per_page"])
        assert "/".join(parts[:3]) == f"repos/{REPO}", path
        rest = parts[3:]
        if rest[:2] == ["actions", "workflows"] and rest[2] == tool.WORKFLOW_FILE and rest[3:] == ["runs"]:
            low, high = query["created"].split("..")
            items = [r for r in self.runs if isinstance(r.get("created_at"), str) and low <= r["created_at"] <= high]
            total = len(items) if self.total_count is None else self.total_count
            return {"total_count": total, "workflow_runs": copy.deepcopy(items[(page - 1) * per: page * per])}
        if rest[:2] == ["actions", "runs"] and rest[3] == "attempts" and rest[5:] == ["jobs"]:
            items = self.jobs.get((int(rest[2]), int(rest[4])))
            if items is None:
                raise tool.ReportError(f"gh api {path} failed: HTTP 404")
            if not isinstance(items, list):
                return items
            return {"total_count": len(items), "jobs": copy.deepcopy(items[(page - 1) * per: page * per])}
        if rest[0] == "check-runs" and rest[2:] == ["annotations"]:
            items = self.annotations.get(int(rest[1]), [])
            return copy.deepcopy(items[(page - 1) * per: page * per]) if isinstance(items, list) else items
        raise tool.ReportError(f"unexpected read: {path}")


def result_of(world: World, **kwargs) -> dict[str, Any]:
    return tool.report(SINCE, UNTIL, api=world, **kwargs)


def refused(world: World, needle: str, label: str, **kwargs) -> None:
    try:
        result_of(world, **kwargs)
    except tool.ReportError as exc:
        check(needle in str(exc), f"{label}: {exc}")
    else:
        check(False, f"{label}: a report was made")


def cli(world: World, *args: str, today: date = UNTIL) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = tool.main(list(args), api=world, today=lambda: today)
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


def period(agree: int, *, spread_hours: float = 48.0) -> World:
    world = World()
    for n in range(agree):
        world.add([notice(AGREE)], hours=spread_hours * n / max(agree - 1, 1))
    return world


# --- 1. a shadow period as it will look ----------------------------------------------------
world = period(35)
for _ in range(3):
    world.add([notice(MISS_NONE)], hours=1, event="push")
for _ in range(2):
    world.add([notice(MISS_INPUTS)], hours=2)
world.add([notice(MISS_AGE)], hours=3)
world.add([notice(NOT_COMPARABLE)], hours=4)
for _ in range(6):
    world.add(hours=5, conclusion="skipped", shadow=None)          # a closed pull request: every job skipped
for _ in range(4):
    world.add(hours=6, shadow="skipped")                            # a draft, or documentation only
world.add(hours=7, shadow=None)                                     # a branch from before the shadow job
world.add(hours=8, status="in_progress", conclusion=None)           # still running
result = result_of(world)
check(result["runs_seen"] == 54 and result["runs_unfinished"] == 1 and result["statements"] == 42,
      f"every run is seen once; unfinished runs are counted, not read ({result['runs_seen']}, {result['runs_unfinished']}, {result['statements']})")
check(result["outcomes"] == {"agree": 35, "disagree": 0, "would-miss": 6, "not-comparable": 1}, f"the four outcomes are counted: {result['outcomes']}")
check(result["would_miss_by"] == {"none": 3, "not-reusable:age": 1, "not-reusable:pending": 2} and list(result["would_miss_by"]) == sorted(result["would_miss_by"]),
      f"would-miss is split by why, in a fixed order: {result['would_miss_by']}")
check(result["without_statement"] == {"run-skipped": 6, "no-shadow-job": 1, "shadow-skipped": 4, "shadow-cancelled": 0, "no-notice": 0, "unreadable-notice": 0},
      f"runs without a statement are counted by why: {result['without_statement']}")
check(result["criterion"] == {"authority": "run-history", "min_agree": 30, "min_days": 7, "state": "met", "reason": "35 agreeing runs (at least 30) and no disagreement"},
      f"35 agreeing runs and no disagreement meet the criterion: {result['criterion']}")
check(result["first_statement_at"] == "2027-01-04T08:00:00Z" and result["last_statement_at"] == "2027-01-06T08:00:00Z" and result["covered_days"] == 2.0,
      "the covered time runs from the first to the last statement")
check(result["schema"] == tool.SCHEMA and result["repository"] == REPO and result["since"] == "2027-01-04" and result["until"] == "2027-01-13"
      and result["disagreements"] == [] and result["reuse_switched_on_by_this_tool"] is False, "the report names what it covers and that it switched nothing on")
skipped_ids = {r["id"] for r in world.runs if r["conclusion"] == "skipped"}
running_ids = {r["id"] for r in world.runs if r["status"] != "completed"}
read_jobs = {int(c.split("/")[5]) for c in world.calls if "/attempts/" in c}
check(not (read_jobs & skipped_ids) and not (read_jobs & running_ids) and len(read_jobs) == 54 - 6 - 1, "the jobs of a skipped or unfinished run are not read")
check(sum("/annotations" in c for c in world.calls) == 42, "annotations are read for a shadow job that ran, and for nothing else")

# --- 2. a disagreement is never lost --------------------------------------------------------
world = period(100)
bad = world.add([notice(DISAGREE), WARNING], hours=10, event="push")
result = result_of(world)
check(result["criterion"]["state"] == "disagreement" and result["outcomes"]["disagree"] == 1 and result["outcomes"]["agree"] == 100,
      f"one disagreement decides, whatever the number of agreeing runs: {result['criterion']}")
check(result["disagreements"] == [{"run_id": bad["id"], "run_attempt": 1, "event": "push", "head_sha": bad["head_sha"], "created_at": bad["created_at"], "html_url": bad["html_url"],
                                   "authority": "run-history", "environment": "same"}],
      "the disagreement is listed with its run, commit and address, whose it is, and what is known of the environment the chain ran in")
check("1 run(s) where a yes stood next to a red chain" in result["criterion"]["reason"], "the reason says what a disagreement is")
for label, annotations in (
    ("the notice alone", [notice(DISAGREE)]),
    ("the warning alone (an older workflow version)", [WARNING]),
    ("the warning next to an agreeing notice", [notice(AGREE), WARNING]),
    ("the warning next to a would-miss notice", [notice(MISS_NONE), WARNING]),
    ("the warning next to two notices", [notice(AGREE), notice(AGREE), WARNING]),
    ("the warning next to a notice that cannot be read", [notice("something else"), WARNING]),
    ("the warning behind 120 other annotations", [notice(f"n{n}", "other") for n in range(120)] + [WARNING]),
):
    world = period(40)
    world.add(annotations, hours=3)
    result = result_of(world)
    check(result["criterion"]["state"] == "disagreement" and result["outcomes"] == {"agree": 40, "disagree": 1, "would-miss": 0, "not-comparable": 0}
          and len(result["disagreements"]) == 1, f"a disagreement from {label} is counted once: {result['outcomes']}")
world = period(40)
world.add([notice(AGREE), notice("A reusable verdict exists", tool.SHADOW_WARNING_TITLE, "notice"), notice("x", "Another warning", "warning")], hours=3)
check(result_of(world)["outcomes"] == {"agree": 41, "disagree": 0, "would-miss": 0, "not-comparable": 0},
      "only a warning with the shadow job's own title is the disagreement warning")

# --- 3. the criterion ------------------------------------------------------------------------
check(result_of(period(29))["criterion"]["state"] == "not-yet" and result_of(period(30))["criterion"]["state"] == "met", "29 agreeing runs are not yet enough; 30 are")
check(result_of(period(29))["criterion"]["reason"] == "29 agreeing run(s) of 30, 2.0 days of 7 covered, no disagreement", "not yet says how far it is")
check(result_of(period(5, spread_hours=7 * 24))["criterion"]["state"] == "met"
      and result_of(period(5, spread_hours=7 * 24))["criterion"]["reason"] == "7.0 days covered (at least 7) with 5 agreeing run(s) and no disagreement",
      "a week covered with agreeing runs meets it too")
check(result_of(period(5, spread_hours=7 * 24 - 1))["criterion"]["state"] == "not-yet", "an hour short of a week is not a week")
check(result_of(period(5, spread_hours=7 * 24 - 2 / 3600))["criterion"]["state"] == "not-yet", "two seconds short of a week is not a week either")
check(result_of(period(2, spread_hours=29.6))["covered_days"] == 1.23, "the covered time is given in days with two decimals")
check(result_of(period(1), min_agree=1)["criterion"]["state"] == "met" and result_of(period(2, spread_hours=24), min_agree=5, min_days=1)["criterion"]["state"] == "met",
      "one agreeing run and one day are the smallest limits that can be asked for")
world = World()
for n in range(12):
    world.add([notice(MISS_NONE)], hours=20 * n)
check(result_of(world)["criterion"]["state"] == "not-yet" and result_of(world)["covered_days"] > 9, "nine days without one agreeing run prove nothing")
world = period(1, spread_hours=0)
world.add([notice(MISS_NONE)], hours=8 * 24)
check(result_of(world)["criterion"]["state"] == "met", "the covered time is between statements of any kind; one agreeing run is the least")
check(result_of(period(3), min_agree=3)["criterion"]["state"] == "met" and result_of(period(3), min_agree=4)["criterion"]["state"] == "not-yet", "--min-agree is the number asked for")
check(result_of(period(2, spread_hours=48), min_days=2)["criterion"]["state"] == "met" and result_of(period(2, spread_hours=48), min_days=3)["criterion"]["state"] == "not-yet",
      "--min-days is the number asked for")
check(result_of(World())["criterion"]["state"] == "not-yet" and result_of(World())["first_statement_at"] is None and result_of(World())["covered_days"] == 0.0,
      "a period without runs is an answer: not yet")
check(tool.EXIT == {"met": 0, "not-yet": 10, "disagreement": 20}, "the exit codes are pinned")

# --- 3b. the two mechanisms are counted apart (review 6579505844, P2.3) ----------------------
EMPTY = {"agree": 0, "disagree": 0, "would-miss": 0, "not-comparable": 0}


def old_period(agree: int, *, spread_hours: float = 48.0, into: World | None = None) -> World:
    world = World() if into is None else into
    for n in range(agree):
        world.add([notice(OLD_AGREE)], hours=spread_hours * n / max(agree - 1, 1))
    return world


result = result_of(old_period(35))
check(result["criterion"]["state"] == "not-yet" and result["statements"] == 0 and result["outcomes"] == EMPTY and result["first_statement_at"] is None and result["covered_days"] == 0.0,
      f"P2.3: 35 agreeing statements of the record mechanism, and none of the run-history authority: nothing is counted towards the criterion ({result['criterion']})")
check(result["record"] == {"statements": 35, "outcomes": {**EMPTY, "agree": 35}, "would_miss_by": {}, "first_statement_at": "2027-01-04T08:00:00Z", "last_statement_at": "2027-01-06T08:00:00Z"}
      and result["criterion"]["reason"] == "0 agreeing run(s) of 30, 0.0 days of 7 covered, no disagreement; 35 statement(s) of the record mechanism in the period are not counted",
      "P2.3: they are listed as what they are, and the reason says they are not counted")
check(result_of(old_period(5, spread_hours=8 * 24))["criterion"]["state"] == "not-yet", "P2.3: nor do nine days of the record mechanism's agreements make a week of the run-history authority's")
world = old_period(40, spread_hours=8 * 24, into=period(29))
result = result_of(world)
check(result["criterion"]["state"] == "not-yet" and result["outcomes"]["agree"] == 29 and result["record"]["outcomes"]["agree"] == 40 and result["covered_days"] == 2.0 and result["statements"] == 29
      and result["criterion"]["reason"] == "29 agreeing run(s) of 30, 2.0 days of 7 covered, no disagreement; 40 statement(s) of the record mechanism in the period are not counted",
      f"P2.3: a mixed period, 29 agreeing statements of the run-history authority over two days and 40 of the record mechanism over eight: not yet, on the count and on the days ({result['criterion']['reason']})")
world = old_period(40, spread_hours=8 * 24, into=period(1, spread_hours=0))
check(result_of(world)["criterion"]["state"] == "not-yet" and result_of(world)["covered_days"] == 0.0, "P2.3: one agreeing statement of the run-history authority in a week of the record mechanism's: the covered time is the run-history authority's own")
world = old_period(5, into=period(30))
result = result_of(world)
check(result["criterion"]["state"] == "met" and result["criterion"]["reason"] == "30 agreeing runs (at least 30) and no disagreement; 5 statement(s) of the record mechanism in the period are not counted",
      "P2.3: 30 agreeing statements of the run-history authority meet the criterion by themselves; what the record mechanism said beside them is named and not counted")
world = period(40)
bad = world.add([notice(OLD_DISAGREE), OLD_WARNING], hours=3)
result = result_of(world)
check(result["criterion"]["state"] == "disagreement" and result["criterion"]["reason"] == "1 run(s) where a yes of the record mechanism stood next to a red chain; step 3 waits until each is explained"
      and result["outcomes"] == {**EMPTY, "agree": 40} and result["record"]["outcomes"] == {**EMPTY, "disagree": 1}
      and result["disagreements"] == [{"run_id": bad["id"], "run_attempt": 1, "event": "pull_request", "head_sha": bad["head_sha"], "created_at": bad["created_at"], "html_url": bad["html_url"], "authority": "record", "environment": None}],
      "P2.3: a disagreement of the record mechanism is kept, listed as its own, and stops the criterion until it is explained: it is about what both mechanisms rest on")
for label, annotations, authority, environment in (
    ("the record mechanism's warning alone (an older workflow version)", [OLD_WARNING], "record", None),
    ("the run-history authority's warning alone", [WARNING], "run-history", "unknown"),
    ("the record mechanism's notice and warning", [notice(OLD_DISAGREE), OLD_WARNING], "record", None),
    ("the run-history authority's notice, where the chain ran elsewhere, and its warning", [notice(DISAGREE.replace("=same", "=differs")), WARNING], "run-history", "differs"),
    ("a notice of the record mechanism next to a warning: the notice says whose it is", [notice(OLD_AGREE), WARNING], "record", None),
    ("a notice of the run-history authority next to the record mechanism's warning", [notice(AGREE), OLD_WARNING], "run-history", "unknown"),
):
    world = World()
    world.add(annotations, hours=1)
    result = result_of(world)
    check(len(result["disagreements"]) == 1 and (result["disagreements"][0]["authority"], result["disagreements"][0]["environment"]) == (authority, environment)
          and result["criterion"]["state"] == "disagreement" and (result["outcomes"]["disagree"], result["record"]["outcomes"]["disagree"]) == ((1, 0) if authority == "run-history" else (0, 1)),
          f"P2.3: a disagreement from {label} is counted once, for {authority}")
world = World()
for message in (MISS_NONE, OLD_MISS, OLD_MISS, OLD_NOT_COMPARABLE, NOT_COMPARABLE, ELSEWHERE, ELSEWHERE, NOT_KNOWN):
    world.add([notice(message)], hours=1)
result = result_of(world)
check(result["would_miss_by"] == {"none": 1} and result["record"]["would_miss_by"] == {"not-reusable:fingerprint": 2} and result["outcomes"] == {**EMPTY, "would-miss": 1, "not-comparable": 4}
      and result["record"]["outcomes"] == {**EMPTY, "would-miss": 2, "not-comparable": 1} and result["statements"] == 5 and result["record"]["statements"] == 3,
      "P2.3: what would have been missed, and what could not be compared, is counted for each mechanism by itself")
check(result["not_comparable_by"] == {"chain:skipped": 1, "environment:differs": 2, "environment:unknown": 1},
      "P2.2: a yes that could not be compared says why: the chain did not finish, ran in another environment than was asked for, or in one that is not known")
world = period(29)
for message in (ELSEWHERE,) * 5 + (NOT_KNOWN,) * 5:
    world.add([notice(message)], hours=2)
check(result_of(world)["criterion"]["state"] == "not-yet" and result_of(world)["outcomes"]["agree"] == 29, "P2.2: a yes next to a green chain that ran elsewhere, or nobody knows where, is not an agreeing run")
world = period(3)
for message in ("agree lookup=reusable rule=- actual=success authority=cache environment=same", "agree lookup=reusable rule=- actual=success authority=record environment=-",
                "agree lookup=reusable rule=- actual=success authority=run-history", "agree lookup=reusable rule=- actual=success authority=run-history environment=differs"):
    world.add([notice(message)], hours=2)
result = result_of(world)
check(result["without_statement"]["unreadable-notice"] == 4 and result["outcomes"]["agree"] == 3 and result["record"]["statements"] == 0,
      "P2.3: a line that names another authority, names the record mechanism, names no environment or agrees where the chain ran elsewhere is no statement of either mechanism")
code, out, err = cli(old_period(4, into=period(35)), "--since", "2027-01-04")
check(code == 0 and "with a statement of the run-history authority 35" in out and "  the record mechanism (retired), not counted: 4 statement(s): agree 4   disagree 0   would-miss 0   not-comparable 0" in out,
      "P2.3: the printed report says which mechanism its numbers are of, and shows the record mechanism's on a line of their own")
check(tool.judge({**EMPTY, "agree": 30}, 2.0, 30, 7, {**EMPTY, "agree": 99})[0] == "met" and tool.judge({**EMPTY, "agree": 29}, 9.0, 30, 7, {**EMPTY, "agree": 99})[0] == "met"
      and tool.judge({**EMPTY, "agree": 0}, 0.0, 30, 7, {**EMPTY, "agree": 99})[0] == "not-yet" and tool.judge({**EMPTY, "agree": 99}, 9.0, 30, 7, {**EMPTY, "disagree": 1})[0] == "disagreement"
      and tool.SCHEMA == "kaliv-stage-b-shadow-report/v2" and (tool.AUTHORITY, tool.RETIRED) == ("run-history", "record") == tuple(reversed(chain_authorities := __import__("stage_b_chain").SHADOW_AUTHORITIES)),
      "P2.3: the criterion is judged on the run-history authority's own outcomes; the record mechanism's agreements move nothing, its disagreement stops it; the schema says the report changed")

# --- 4. runs without a readable statement ---------------------------------------------------
for label, annotations, bucket in (
    ("no annotation at all", [], "no-notice"),
    ("only other annotations", [notice("Restore cache failed", "", "warning"), notice(AGREE, "another title")], "no-notice"),
    ("the shadow title on a warning", [notice(AGREE, level="warning")], "no-notice"),
    ("two shadow notices", [notice(AGREE), notice(MISS_NONE)], "unreadable-notice"),
    ("the same shadow notice twice", [notice(AGREE), notice(AGREE)], "unreadable-notice"),
    ("a shadow notice that is not a report", [notice("agree")], "unreadable-notice"),
    ("a shadow notice that does not hang together", [notice("agree lookup=none rule=- actual=success")], "unreadable-notice"),
    ("a shadow notice without a message", [{"annotation_level": "notice", "title": chain.SHADOW_NOTICE_TITLE}], "unreadable-notice"),
):
    world = period(30)
    world.add(annotations, hours=2)
    result = result_of(world)
    check(result["without_statement"][bucket] == 1 and sum(result["without_statement"].values()) == 1 and result["statements"] == 30,
          f"{label} is counted as {bucket}, not as an outcome: {result['without_statement']}")
# A run that was cancelled took its shadow job with it. Seen on the first day of the shadow period, 29/12:
# five such runs stood as "no-notice", beside the one real statement.
for label, annotations, shadow, bucket in (
    ("a cancelled shadow job with no annotation", [], "cancelled", "shadow-cancelled"),
    ("a cancelled shadow job with only other annotations", [notice("Restore cache failed", "", "warning")], "cancelled", "shadow-cancelled"),
    ("a cancelled shadow job with two shadow notices", [notice(AGREE), notice(MISS_NONE)], "cancelled", "unreadable-notice"),
    ("a failed shadow job with no annotation", [], "failure", "no-notice"),
    ("a shadow job that timed out with no annotation", [], "timed_out", "no-notice"),
):
    world = period(30)
    world.add(annotations, hours=2, conclusion="cancelled" if shadow == "cancelled" else "success", shadow=shadow)
    result = result_of(world)
    check(result["without_statement"][bucket] == 1 and sum(result["without_statement"].values()) == 1 and result["statements"] == 30,
          f"{label} is counted as {bucket}: {result['without_statement']}")
world = period(30)
world.add([notice(MISS_NONE)], hours=2, conclusion="cancelled", shadow="cancelled")
result = result_of(world)
check(result["statements"] == 31 and sum(result["without_statement"].values()) == 0 and result["would_miss_by"] == {"none": 1},
      "a shadow job that had stated before it was cancelled has stated: the notice counts")
world = period(30)
world.add([WARNING], hours=2, conclusion="cancelled", shadow="cancelled")
result = result_of(world)
check(result["criterion"]["state"] == "disagreement" and result["outcomes"]["disagree"] == 1 and result["without_statement"]["shadow-cancelled"] == 0,
      "a disagreement warning from a shadow job that was then cancelled is still a disagreement")
world = period(30)
world.add([notice(f"n{n}", "other") for n in range(130)] + [notice(MISS_INPUTS)], hours=2)
check(result_of(world)["would_miss_by"] == {"not-reusable:pending": 1}, "a notice on the second page of annotations is read")
world = period(30)
late = world.add([notice(DISAGREE)], hours=2, attempt=2)
world.jobs[(late["id"], 1)] = [{"id": 7, "name": tool.SHADOW_JOB, "conclusion": "success"}]
world.annotations[7] = [notice(AGREE)]
result = result_of(world)
check(result["outcomes"]["disagree"] == 1 and result["disagreements"][0]["run_attempt"] == 2
      and any(f"/runs/{late['id']}/attempts/2/jobs" in c for c in world.calls) and not any(f"/runs/{late['id']}/attempts/1/" in c for c in world.calls),
      "a re-run is read in its newest attempt")
world = period(30)
many = world.add([notice(MISS_NONE)], hours=2, other_jobs=215)
check(result_of(world)["would_miss_by"] == {"none": 1} and sum(f"/runs/{many['id']}/" in c for c in world.calls) == 3, "a shadow job on the third page of jobs is found")

# --- 5. paging, and listings GitHub cuts short ----------------------------------------------
world = World()
for n in range(250):
    world.add([notice(AGREE)] if n % 5 == 0 else [notice(MISS_NONE)], hours=n * 0.05, shadow="success")
result = result_of(world)
first_day = [c for c in world.calls if "created=2027-01-04T00:00:00Z..2027-01-04T23:59:59Z" in c]
check(result["runs_seen"] == 250 and result["outcomes"]["agree"] == 50 and len(first_day) == 3, f"250 runs on one day are read over three pages ({len(first_day)})")
windows = sorted({urllib.parse.parse_qs(urllib.parse.urlsplit(c).query)["created"][0] for c in world.calls if "/workflows/" in c})
check(len(windows) == 10 and windows[0] == "2027-01-04T00:00:00Z..2027-01-04T23:59:59Z" and windows[-1] == "2027-01-13T00:00:00Z..2027-01-13T23:59:59Z",
      "the period is read one UTC day at a time, first and last day included")
for total in (1000, 1001, 5000):
    world = period(30)
    world.total_count = total
    refused(world, "GitHub cuts a listing short at 1000", f"a day with {total} runs")
world = period(30)
world.total_count = 999
check(result_of(world)["statements"] == 30, "999 runs on a day are within what GitHub lists in full")
world = World()
for n in range(1001):
    world.add(hours=0.001 * n, conclusion="skipped", shadow=None)
world.total_count = 5
refused(world, "has more than 1000 entries", "a listing that never ends")
world = period(30)
world.runs.append(copy.deepcopy(world.runs[0]))
check(result_of(world)["runs_seen"] == 30, "a run GitHub lists twice is one run")
world = World()
for n in range(950):
    world.add(hours=0.001 * n, conclusion="skipped", shadow=None)
world.total_count = 5
check(result_of(world)["runs_seen"] == 950 and result_of(world)["without_statement"]["run-skipped"] == 950, "ten full pages are read to the end")

# --- 6. no answer is no report ----------------------------------------------------------------
def broken(change) -> World:
    world = period(30)
    change(world)
    return world


refused(broken(lambda w: w.jobs.pop((w.runs[3]["id"], 1))), "HTTP 404", "a run whose jobs cannot be read")
refused(broken(lambda w: w.jobs.__setitem__((w.runs[3]["id"], 1), "jobs")), "did not return an object", "a jobs answer that is not an object")
refused(broken(lambda w: w.jobs.__setitem__((w.runs[3]["id"], 1), {"total_count": 1, "jobs": "one"})), "did not return a list", "a jobs answer without a list")
refused(broken(lambda w: w.annotations.__setitem__(w.runs[3]["id"] * 100 + 99, {"message": AGREE})), "did not return a list", "an annotations answer that is not a list")
refused(broken(lambda w: w.jobs[(w.runs[3]["id"], 1)].append({"id": 5, "name": tool.SHADOW_JOB, "conclusion": "success"})), "has 2 jobs named stage-b-chain-shadow", "two shadow jobs in one run")
for bad_id in (None, 0, -4, True, "77"):
    refused(broken(lambda w, bad_id=bad_id: w.jobs[(w.runs[3]["id"], 1)][-1].update(id=bad_id)), "has no usable id", f"a shadow job with id {bad_id!r}")
for field, value in (("id", None), ("id", 0), ("id", True), ("id", "9"), ("run_attempt", None), ("run_attempt", 0), ("run_attempt", False)):
    refused(broken(lambda w, field=field, value=value: w.runs[3].update({field: value})), "no usable id and attempt", f"a run with {field}={value!r}")
world = period(30)
world.runs[3]["created_at"] = "2027-01-04T09:00:00"
world.runs[2]["created_at"] = "2027-01-04T09:00:00+00:00"
try:
    tool.runs_of(lambda path: {"total_count": 2, "workflow_runs": world.runs[2:4]} if "page=1" in path else {"total_count": 2, "workflow_runs": []}, REPO, [SINCE])
except tool.ReportError as exc:
    check("without a zone" in str(exc), "a creation time without a zone is not guessed")
else:
    check(False, "a creation time without a zone is not guessed")
for value, needle in ((None, "no creation time"), ("yesterday", "unreadable creation time")):
    try:
        tool.runs_of(lambda path, value=value: {"total_count": 1, "workflow_runs": [{"id": 1, "run_attempt": 1, "created_at": value}] if "page=1" in path else []}, REPO, [SINCE])
    except tool.ReportError as exc:
        check(needle in str(exc), f"a run with creation time {value!r} gives no report")
    else:
        check(False, f"a run with creation time {value!r} gives no report")
check(tool.runs_of(lambda path: {"total_count": 2, "workflow_runs": [{"id": 2, "run_attempt": 1, "created_at": "2027-01-04T10:00:00+01:00"},
                                                                    {"id": 1, "run_attempt": 1, "created_at": "2027-01-04T09:30:00Z"}] if "page=1" in path else []}, REPO, [SINCE])[0]["id"] == 2,
      "runs are ordered by the moment they were created, whatever zone it is written in")

# --- 7. the command line ----------------------------------------------------------------------
code, out, err = cli(period(35), "--since", "2027-01-04", "--until", "2027-01-13")
check(code == 0 and out.splitlines()[0] == f"Stage B shadow period 2027-01-04 to 2027-01-13 ({REPO})" and "agree 35   disagree 0   would-miss 0   not-comparable 0" in out
      and out.rstrip().endswith("MET: 35 agreeing runs (at least 30) and no disagreement\nThis is a count. Switching reuse on is the owner's decision.") and err == "",
      f"met: exit 0 and a readable count ({code})")
code, out, err = cli(period(3), "--since", "2027-01-04")
check(code == 10 and "NOT-YET: 3 agreeing run(s) of 30" in out, f"not yet: exit 10; --until defaults to today ({code})")
world = period(40)
world.add([WARNING], hours=4)
world.add([notice(MISS_INPUTS)], hours=5)
code, out, err = cli(world, "--since", "2027-01-04")
check(code == 20 and "  DISAGREE (run-history) run " in out and "DISAGREEMENT: 1 run(s)" in out and "    would-miss because not-reusable:pending: 1" in out, f"a disagreement: exit 20, and the run is named, with the mechanism it is of ({code})")
code, out, err = cli(period(35), "--since", "2027-01-04", "--json")
check(code == 0 and json.loads(out)["schema"] == tool.SCHEMA and json.loads(out)["criterion"]["state"] == "met" and out.startswith('{\n  "authority": "run-history",\n  "covered_days": 2.0,\n'),
      "--json prints the report itself, sorted and indented")
code, out, err = cli(period(2), "--since", "2027-01-04", "--min-agree", "2")
check(code == 0, "--min-agree reaches the criterion")
code, out, err = cli(period(2, spread_hours=48), "--since", "2027-01-04", "--min-days", "2")
check(code == 0, "--min-days reaches the criterion")
world = period(30)
world.total_count = 2000
code, out, err = cli(world, "--since", "2027-01-04")
check(code == 1 and out == "" and err.startswith("no report: "), f"no usable answer: exit 1 and nothing on stdout ({code})")
for args, needle in (
    (("--since", "2027-01-14", "--until", "2027-01-13"), "--until is before --since"),
    (("--since", "2026-11-01", "--until", "2027-01-13"), "at most 62 are read"),
    (("--since", "2027-01-04", "--min-agree", "0"), "must be at least 1"),
    (("--since", "2027-01-04", "--min-days", "0"), "must be at least 1"),
    (("--since", "4/1-2027"), "is not a date"),
    ((), "--since"),
):
    world = period(30)
    code, out, err = cli(world, *args)
    check(code == 2 and needle in err and out == "" and world.calls == [], f"unusable arguments {args}: exit 2 before anything is read ({code})")
check(len(tool.days_between(date(2026, 11, 13), date(2027, 1, 13))) == 62 and tool.days_between(SINCE, SINCE) == [SINCE], "62 days are the most; one day is a period")
proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_shadow_report.py"), "--help"], capture_output=True, text=True, cwd=ROOT, timeout=60)
check(proc.returncode == 0 and "--since" in proc.stdout and "--min-agree" in proc.stdout and "Count the Stage B shadow period (ADR-SYS-005 step 2, contract test 6)." in proc.stdout,
      "--help runs as a program and says what the tool is")

# --- 7b. the one place it reaches outside: gh, replaced by a program of the same name ---------
import os  # noqa: E402
import tempfile  # noqa: E402

with tempfile.TemporaryDirectory(prefix="shadow-report-gh-") as tmp:
    fake_gh = Path(tmp) / "gh"
    fake_gh.write_text("""#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_GH_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\\n")
mode = os.environ.get("FAKE_GH_MODE", "ok")
if mode == "fail":
    sys.stderr.write("HTTP 403: API rate limit exceeded " + "x" * 400)
    sys.exit(1)
if mode == "fail-quiet":
    sys.stdout.write("gh: not logged in")
    sys.exit(4)
if mode == "text":
    sys.stdout.write("<html>not json</html>")
    sys.exit(0)
path = sys.argv[-1]
if "/workflows/" in path:
    print(json.dumps({"total_count": 0, "workflow_runs": []}))
else:
    print(json.dumps({"path": path}))
""", encoding="utf-8")
    fake_gh.chmod(0o755)
    log = Path(tmp) / "gh.log"
    old_env = dict(os.environ)
    os.environ.update(PATH=f"{tmp}{os.pathsep}{old_env.get('PATH', '')}", FAKE_GH_LOG=str(log), FAKE_GH_MODE="ok")
    try:
        answer = tool.gh_api("repos/x/y/check-runs/7/annotations?per_page=100&page=1")
        seen = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        check(answer == {"path": "repos/x/y/check-runs/7/annotations?per_page=100&page=1"}
              and seen == [["api", "-H", "Accept: application/vnd.github+json", "repos/x/y/check-runs/7/annotations?per_page=100&page=1"]],
              f"gh is asked for exactly the path, as a read, and its JSON is the answer ({seen})")
        for mode, needle in (("fail", "gh api repos/x failed: HTTP 403: API rate limit exceeded"), ("fail-quiet", "gh api repos/x failed: gh: not logged in"), ("text", "gh api repos/x did not return JSON")):
            os.environ["FAKE_GH_MODE"] = mode
            try:
                tool.gh_api("repos/x")
            except tool.ReportError as exc:
                check(needle in str(exc) and len(str(exc)) <= len("gh api repos/x failed: ") + 300, f"gh {mode}: no answer is an error that says why, cut at 300 characters ({len(str(exc))})")
            else:
                check(False, f"gh {mode}: an answer was made up")
        os.environ["FAKE_GH_MODE"] = "ok"
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_shadow_report.py"), "--since", "2027-01-04", "--until", "2027-01-05"],
                              capture_output=True, text=True, cwd=ROOT, timeout=60, env=dict(os.environ))
        check(proc.returncode == 10 and "runs seen 0" in proc.stdout and "NOT-YET" in proc.stdout, f"as a program it reads through gh and answers ({proc.returncode})")
        os.environ["FAKE_GH_MODE"] = "fail"
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_shadow_report.py"), "--since", "2027-01-04", "--until", "2027-01-05"],
                              capture_output=True, text=True, cwd=ROOT, timeout=60, env=dict(os.environ))
        check(proc.returncode == 1 and proc.stdout == "" and "no report: gh api" in proc.stderr, f"as a program, no answer from gh is exit 1 and no report ({proc.returncode})")
    finally:
        os.environ.clear()
        os.environ.update(old_env)
check(not list((ROOT / "scripts" / "__pycache__").glob("stage_b_shadow_report*")), "no bytecode for the tool")

# --- 8. it only reads, and it asks for the repository's own names ----------------------------
world = period(31)
world.add([WARNING], hours=1)
result_of(world)
kinds = {re.sub(r"\d+", "N", urllib.parse.urlsplit(c).path) for c in world.calls}
check(kinds == {f"repos/{REPO}/actions/workflows/exact-head-qualification.yml/runs", f"repos/{REPO}/actions/runs/N/attempts/N/jobs", f"repos/{REPO}/check-runs/N/annotations"},
      f"three kinds of read and nothing else: {sorted(kinds)}")
check(all(not c.startswith("/") and "://" not in c for c in world.calls), "relative REST paths only")
source = code_of(ROOT / "scripts" / "stage_b_shadow_report.py")
tree = ast.parse(source)
started = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.run"]
command = ast.unparse(started[0].args[0]) if len(started) == 1 and started[0].args else ""
texts = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
check(command == "['gh', 'api', '-H', 'Accept: application/vnd.github+json', path]"
      and not texts & {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input", "POST", "PATCH", "PUT", "DELETE"},
      f"the one program it starts is gh api, with no method and no body ({command})")
check("urllib" not in source and "open(" not in source and "write_text" not in source and "os.environ" not in source, "it opens no connection of its own and writes no file")
qualification = code_of(ROOT / ".github" / "workflows" / tool.WORKFLOW_FILE)
check(qualification.startswith("name: exact-head-qualification\n") and f"\n  {tool.SHADOW_JOB}:\n" in qualification, "the workflow and the shadow job are the repository's own")
check(f'echo "::warning title={tool.SHADOW_WARNING_TITLE}::' in qualification and qualification.count("::warning title=") == 1,
      "the warning it counts is the one warning the shadow job writes")
check('shadow-notice --report "$RUNNER_TEMP/stage-b-chain-shadow.json"' in qualification and chain.SHADOW_NOTICE_TITLE == "stage-b-chain-shadow",
      "the notice it reads is the one the shadow job writes")
check(tool.DEFAULT_MIN_AGREE == 30 and tool.DEFAULT_MIN_DAYS == 7 and tool.LISTING_LIMIT == 1000 and tool.PER_PAGE == 100 and tool.MAX_PAGES == 10 and tool.MAX_DAYS == 62
      and tool.WITHOUT == ("run-skipped", "no-shadow-job", "shadow-skipped", "shadow-cancelled", "no-notice", "unreadable-notice"), "the limits are the ADR's and GitHub's")
stage_b_inputs = (ROOT / "stage_b_chain_inputs.txt").read_text(encoding="utf-8").split()
check("scripts/stage_b_shadow_report.py" not in stage_b_inputs and "scripts/stage_b_chain.py" in stage_b_inputs,
      "the report is not a chain input: changing it does not make a verdict stale")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
