#!/usr/bin/env python3
"""ADR-SYS-006 (draft): may a landing go that was given before green be used now?

Anders may give the landing go before a pull request is green:
``Kør merge <full sha> når grøn``. The lead who owns the landing then has to
look up six conditions on GitHub immediately before merging, never from
memory. This tool does the looking up and says one of three things:

    LAND   every condition holds for exactly this SHA, right now
    WAIT   nothing has made the go invalid, but something is not there yet
    VOID   the go cannot be used any more; a new one is needed

It reads GitHub and prints a report. It never merges, never comments and
never changes anything; the lead merges, and only on LAND.

The six conditions (ADR-SYS-006 D3):

1. The pull request is open and its head is the SHA of the go.
2. The go is on record for that SHA, has not been stopped, and is at most
   24 hours old.
3. The newest review verdict on that SHA is ACCEPT.
4. Every check on that SHA is green: the newest run of every workflow ended
   green, all contexts that branch protection requires are green from the app
   it names, every other check-run is green, and Stage B has RUN on this
   head: the admission job and each of the eight shards, by name, once, in
   the newest qualification run. A skipped Stage B (a draft, or documentation
   only) is outside this ADR: such a pull request lands by the ordinary rule.
   One case counts as run: the admission job is green, the shards were
   skipped, and the ``stage-b-verdict`` check carries the notice that a chain
   verdict of a named main run stood in (ADR-SYS-005 step 3; it does not
   exist until that step is on main and switched on).
5. The pull request is not a draft, merges cleanly and contains main's tip.
6. No freeze and no stand-still: ``freeze-guard`` is green on the SHA, the
   coordination issue does not carry the stand-still label, and the lead
   confirms it with ``--no-standstill``.

What is on record, and where. All three are single lines, written by the
repository owner's account (anybody can comment on a public repository, so
lines from other accounts are ignored):

    LANDING-GO <full sha>                   a comment on the pull request;
                                            its GitHub timestamp is the time
                                            of the go
    LANDING-STOP                            a later comment there; ends every
                                            go given before it
    LANDING-VERDICT ACCEPT <full sha>       in a review of the pull request,
    LANDING-VERDICT NO-ACCEPT <full sha>    submitted on that same commit

    python scripts/landing_go.py check --pr 2700 --sha <full sha> --no-standstill

Exit codes: 0 = LAND, 10 = WAIT, 20 = VOID, 1 = GitHub gave no usable
answer, 2 = unusable arguments. Needs no token; GITHUB_TOKEN or GH_TOKEN is
used when present, only to raise the rate limit, and is never printed.
Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable, NamedTuple, Sequence

SCHEMA = "kaliv-landing-go/v1"
REPOSITORY = "Ternedal/ModelRig"
API_BASE = "https://api.github.com"
BASE_BRANCH = "main"
COORDINATION_ISSUE = 2275
STANDSTILL_LABEL = "main-standstill"
MAX_GO_AGE = timedelta(hours=24)
CLOCK_SKEW = timedelta(minutes=5)
HTTP_TIMEOUT_SECONDS = 20
MAX_PAGES = 20
OWNER_ASSOCIATION = "OWNER"
STAGE_B_VERDICT = "stage-b-verdict"
STAGE_B_SLICE_PREFIX = "stage-b-slices / "
STAGE_B_ADMISSION = "stage-b-slices / stage-b-admission"
# The shard matrix of _stage_b_slices.yml. A Stage B that ran is these eight
# and the admission job; tests/workflow_landing_go.py holds the names to the
# workflow file.
STAGE_B_SHARDS = ("midchain-1", "midchain-2", "midchain-2b", "midchain-3", "downstream-1", "downstream-2", "downstream-3", "downstream-4")
STAGE_B_SHARD_CHECKS = frozenset(f"{STAGE_B_SLICE_PREFIX}stage-b-{name}" for name in STAGE_B_SHARDS)
# Stage B is judged in the newest run of this workflow and nowhere else.
QUALIFICATION_WORKFLOW = ".github/workflows/exact-head-qualification.yml"
# How the newest run of a workflow may have ended. A run whose every job was
# skipped ends "skipped"; that is not red, and what it leaves undone shows as
# a required check that is not green. The run's own word "skipped" is not
# taken for it: its jobs are asked (run_ended_green).
RUN_GREEN = frozenset({"success", "skipped"})
# Written by scripts/stage_b_verdict.sh when a verified chain verdict stood in
# for the chain (ADR-SYS-005 step 3): one notice annotation on stage-b-verdict.
REUSE_NOTICE_TITLE = "stage-b-chain-verdict-reused"
FREEZE_GUARD = "freeze-guard"
PASSING = frozenset({"success", "skipped", "neutral"})

LAND, WAIT, VOID = "LAND", "WAIT", "VOID"
EXIT = {LAND: 0, WAIT: 10, VOID: 20}
OK = "ok"

_SHA = re.compile(r"^[0-9a-f]{40}$")
_REUSE_MESSAGE = re.compile(r"^main run ([1-9][0-9]*)$")
_GO = re.compile(r"^LANDING-GO ([0-9a-f]{40})\s*$", re.MULTILINE)
_STOP = re.compile(r"^LANDING-STOP\s*$", re.MULTILINE)
_VERDICT = re.compile(r"^LANDING-VERDICT (ACCEPT|NO-ACCEPT) ([0-9a-f]{40})\s*$", re.MULTILINE)


class GitHubError(Exception):
    """GitHub gave no usable answer; nothing can be concluded."""


Fetch = Callable[[str], object]


def http_fetch(url: str) -> object:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "kaliv-landing-go"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token.strip()
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GitHubError(f"GitHub answered {exc.code} for {urllib.parse.urlsplit(url).path}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise GitHubError(f"GitHub could not be read: {type(exc).__name__}") from exc


def _pages(fetch: Fetch, url: str, key: str | None = None) -> list[dict]:
    """Every item of a paginated listing. A listing that never ends is an error."""
    items: list[dict] = []
    joiner = "&" if "?" in url else "?"
    for page in range(1, MAX_PAGES + 1):
        answer = fetch(f"{url}{joiner}per_page=100&page={page}")
        if key is not None and not isinstance(answer, dict):
            raise GitHubError(f"unexpected answer for {urllib.parse.urlsplit(url).path}")
        batch = answer.get(key) if key is not None else answer
        if not isinstance(batch, list):
            raise GitHubError(f"unexpected answer for {urllib.parse.urlsplit(url).path}")
        items.extend(item for item in batch if isinstance(item, dict))
        if len(batch) < 100:
            return items
    raise GitHubError(f"more than {MAX_PAGES} pages for {urllib.parse.urlsplit(url).path}")


def _time(text: object) -> datetime:
    if not isinstance(text, str):
        raise GitHubError("a timestamp is missing in GitHub's answer")
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise GitHubError(f"unreadable timestamp {text!r}") from exc
    if moment.tzinfo is None:
        raise GitHubError(f"timestamp without a zone {text!r}")
    return moment


def _owner(item: dict) -> bool:
    return item.get("author_association") == OWNER_ASSOCIATION


# ------------------------------------------------------------ conditions ---
def judge_head(pull: dict, sha: str) -> tuple[str, str]:
    if pull.get("merged") is True:
        return VOID, "the pull request is already merged"
    if pull.get("state") != "open":
        return VOID, f"the pull request is {pull.get('state')!r}, not open"
    head = (pull.get("head") or {}).get("sha")
    if head != sha:
        return VOID, f"the head has moved to {head}; the go was for another commit"
    return OK, f"open, head is {sha}"


def judge_go(comments: Sequence[dict], sha: str, now: datetime) -> tuple[str, str, dict]:
    """The newest go for this SHA, unless a stop came after it or it is too old."""
    go_at: datetime | None = None
    go_id: object = None
    stopped_at: datetime | None = None
    for comment in sorted((c for c in comments if _owner(c)), key=lambda c: _time(c.get("created_at"))):
        body = comment.get("body") or ""
        created = _time(comment.get("created_at"))
        if any(found == sha for found in _GO.findall(body)):
            go_at, go_id, stopped_at = created, comment.get("id"), None
        if _STOP.search(body) and go_at is not None:
            stopped_at = created  # also when the same comment carries both lines
    facts = {"go_comment_id": go_id, "go_at": go_at.isoformat() if go_at else None}
    if go_at is None:
        return VOID, "no LANDING-GO for this commit from the owner's account on the pull request", facts
    if stopped_at is not None:
        return VOID, f"the go of {go_at.isoformat()} was stopped at {stopped_at.isoformat()}", facts
    age = now - go_at
    if age < -CLOCK_SKEW:
        raise GitHubError("the go is dated after the time of the check")
    age = max(age, timedelta(0))
    if age > MAX_GO_AGE:
        return VOID, f"the go of {go_at.isoformat()} is {age.total_seconds() / 3600:.1f} h old; the limit is 24 h", facts
    return OK, f"go of {go_at.isoformat()} (comment {go_id}), {age.total_seconds() / 3600:.1f} h old", facts


def judge_verdict(reviews: Sequence[dict], sha: str) -> tuple[str, str, dict]:
    """The newest verdict line for this SHA in a review submitted on this SHA."""
    newest: tuple[datetime, bool, object] | None = None  # at the same instant, NO-ACCEPT is the newer
    for review in reviews:
        if not _owner(review) or review.get("commit_id") != sha or review.get("state") in {"DISMISSED", "PENDING"}:
            continue
        found = [word for word, commit in _VERDICT.findall(review.get("body") or "") if commit == sha]
        if not found:
            continue
        candidate = (_time(review.get("submitted_at")), "NO-ACCEPT" in found, review.get("id"))
        if newest is None or candidate[:2] > newest[:2]:
            newest = candidate
    if newest is None:
        return WAIT, "no LANDING-VERDICT for this commit in a review of this commit", {"review_id": None}
    submitted, refused, review_id = newest
    word = "NO-ACCEPT" if refused else "ACCEPT"
    facts = {"review_id": review_id, "review_verdict": word, "verdict_at": submitted.isoformat()}
    if word != "ACCEPT":
        return WAIT, f"the newest verdict on this commit is NO-ACCEPT (review {review_id})", facts
    return OK, f"ACCEPT in review {review_id} of {submitted.isoformat()}", facts


class Current(NamedTuple):
    """What counts on the commit now."""
    runs: list[dict]              # check-runs of the newest run of each workflow, and those from outside workflows
    unfinished: int               # newest workflow runs that have not finished
    not_green: list[str]          # newest workflow runs that finished as anything but green
    qualification_suite: object   # the check suite of the newest qualification run, or None


def current_runs(check_runs: Sequence[dict], workflow_runs: Sequence[dict]) -> Current:
    """The check-runs that count now, and how the newest workflow runs stand.

    One commit collects several generations of the same checks: a draft that
    was made ready is qualified again, and closing a pull request runs every
    workflow once more with all jobs skipped. Only the newest run of each
    workflow counts. Check-runs that do not come from a workflow run (code
    scanning, for one) are kept as they are.

    A workflow run is judged by its own conclusion as well as by its jobs: a
    run that failed before any job came up has no red check-run to show.
    """
    newest: dict[object, dict] = {}
    for run in workflow_runs:
        key = run.get("workflow_id")
        stamp = (_time(run.get("run_started_at") or run.get("created_at")), int(run.get("id") or 0))
        if key not in newest or stamp > newest[key]["_stamp"]:
            newest[key] = {**run, "_stamp": stamp}
    every_suite = {run.get("check_suite_id") for run in workflow_runs}
    current_suites = {run.get("check_suite_id") for run in newest.values()}
    unfinished = sum(1 for run in newest.values() if run.get("status") != "completed")
    not_green = sorted(f"{run.get('name') or run.get('path') or run.get('workflow_id')} ({how})"
                       for run in newest.values() if run.get("status") == "completed"
                       for green, how in [run_ended_green(run, check_runs)] if not green)
    qualification = [run for run in newest.values() if run.get("path") == QUALIFICATION_WORKFLOW]
    suite = qualification[0].get("check_suite_id") if len(qualification) == 1 else None
    kept = []
    for run in check_runs:
        if _suite(run) in current_suites or _suite(run) not in every_suite:
            kept.append(run)
    return Current(kept, unfinished, not_green, suite)


def _suite(run: dict) -> object:
    return (run.get("check_suite") or {}).get("id")


def run_ended_green(run: dict, check_runs: Sequence[dict]) -> tuple[bool, str]:
    """Did this finished workflow run end green, and if not, how it ended.

    ``success`` is green. ``skipped`` is green only where the run's jobs say
    the same: at least one check-run of the run's own check suite is listed,
    and every one of them was skipped. A run that calls itself skipped while
    a job of it ran, or with no job of it to be seen, is not green.
    """
    conclusion = run.get("conclusion")
    if conclusion not in RUN_GREEN:
        return False, str(conclusion)
    if conclusion != "skipped":
        return True, ""
    suite = run.get("check_suite_id")
    jobs = [job for job in check_runs if suite is not None and _suite(job) == suite]
    if not jobs:
        return False, "skipped, with none of its jobs listed"
    ran = [job for job in jobs if not (job.get("status") == "completed" and job.get("conclusion") == "skipped")]
    if ran:
        return False, f"skipped, but {len(ran)} of its {len(jobs)} jobs were not"
    return True, ""


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _by_name(runs: Sequence[dict]) -> dict[str, list[dict]]:
    by_name: dict[str, list[dict]] = {}
    for run in runs:
        by_name.setdefault(str(run.get("name")), []).append(run)
    return by_name


def _all(found: Sequence[dict], conclusion: str) -> bool:
    return bool(found) and all(r.get("status") == "completed" and r.get("conclusion") == conclusion for r in found)


def stage_b_shape(runs: Sequence[dict], suite: object) -> str:
    """How Stage B looks in the qualification run ``suite``: none, full, reused or incomplete.

    ``full`` is the admission job and each of the eight shards, by name, once,
    all green: nothing missing and nothing more. ``reused`` is only the shape:
    a green admission job next to shards that were skipped, listed either as
    the eight by name or as the one job of a matrix that was never expanded.
    Whether a verdict really stood in is the notice's to say. Check-runs of
    other runs do not count, whatever they are called.
    """
    if suite is None:
        return "none"
    by_name = _by_name([run for run in runs if _suite(run) == suite])
    slices = {name for name in by_name if name.startswith(STAGE_B_SLICE_PREFIX)}
    if not slices:
        return "none"
    others = slices - {STAGE_B_ADMISSION}
    if STAGE_B_ADMISSION not in slices or not others or len(by_name[STAGE_B_ADMISSION]) != 1 or not _all(by_name[STAGE_B_ADMISSION], "success"):
        return "incomplete"
    if any(len(by_name[name]) != 1 for name in others):
        return "incomplete"
    if others == STAGE_B_SHARD_CHECKS and all(_all(by_name[name], "success") for name in others):
        return "full"
    unexpanded = len(others) == 1 and not (others & STAGE_B_SHARD_CHECKS)
    if (others == STAGE_B_SHARD_CHECKS or unexpanded) and all(_all(by_name[name], "skipped") for name in others):
        return "reused"
    return "incomplete"


def required_contexts(protection: object) -> list[tuple[str, object]]:
    """(context, app id) for each check branch protection requires.

    Protection binds a required check to the app that must report it. A
    check-run of that name from another app does not satisfy it. The app id
    is None where protection names no app.
    """
    if not isinstance(protection, dict):
        return []
    required: list[tuple[str, object]] = []
    for item in protection.get("checks") or []:
        if not isinstance(item, dict) or not isinstance(item.get("context"), str):
            raise GitHubError("branch protection lists a required check that cannot be read")
        app = item.get("app_id")
        required.append((item["context"], app if _positive_int(app) else None))
    named = {context for context, _app in required}
    required += [(str(name), None) for name in protection.get("contexts") or [] if str(name) not in named]
    return required


def reused_verdict_run(annotations: Sequence[object]) -> int | None:
    """The main run named by the reuse notice on ``stage-b-verdict``, or None.

    Exactly one notice with the pinned title, naming one run. None, two,
    another level or another message is not a statement that a verdict stood in.
    """
    found = [item for item in annotations
             if isinstance(item, dict) and item.get("annotation_level") == "notice" and item.get("title") == REUSE_NOTICE_TITLE]
    if len(found) != 1:
        return None
    match = _REUSE_MESSAGE.fullmatch(str(found[0].get("message")))
    return int(match.group(1)) if match else None


def judge_checks(current: Current, required: Sequence[tuple[str, object]], status: dict,
                 reused_run: int | None = None) -> tuple[str, str, dict]:
    runs, unfinished, suite = current.runs, current.unfinished, current.qualification_suite
    counts = {"success": 0, "skipped": 0, "failed": 0, "pending": 0}
    by_name = _by_name(runs)
    for run in runs:
        if run.get("status") != "completed":
            counts["pending"] += 1
        elif run.get("conclusion") == "success":
            counts["success"] += 1
        elif run.get("conclusion") in PASSING:
            counts["skipped"] += 1
        else:
            counts["failed"] += 1
    facts = {"checks": counts, "required_contexts": len(required)}

    def green(name: str, app: object = None) -> bool:
        return _all([run for run in by_name.get(name, []) if app is None or (run.get("app") or {}).get("id") == app], "success")

    if not required:
        raise GitHubError("branch protection lists no required checks; refusing to judge")
    if unfinished:
        return WAIT, f"{unfinished} workflow runs on this commit have not finished", facts
    if counts["pending"]:
        return WAIT, f"{counts['pending']} check-runs have not finished", facts
    if counts["failed"]:
        names = sorted({str(r.get("name")) for r in runs if r.get("status") == "completed" and r.get("conclusion") not in PASSING})
        return WAIT, "red checks: " + ", ".join(names[:6]), facts
    if current.not_green:
        return WAIT, "workflow runs that did not end green: " + ", ".join(current.not_green[:6]), facts
    missing = [name for name, app in required if not green(name, app)]
    if missing:
        return WAIT, "required checks not green on this commit: " + ", ".join(missing[:6]), facts
    if isinstance(status, dict) and status.get("total_count") and status.get("state") != "success":
        return WAIT, f"commit statuses are {status.get('state')!r}", facts
    verdict = [run for run in by_name.get(STAGE_B_VERDICT, []) if suite is not None and _suite(run) == suite]
    if len(verdict) != 1 or not _all(verdict, "success"):
        return WAIT, f"{STAGE_B_VERDICT} is not green in the newest qualification run on this commit", facts
    slices = sorted({str(run.get("name")) for run in runs if _suite(run) == suite and str(run.get("name")).startswith(STAGE_B_SLICE_PREFIX)})
    facts["stage_b_jobs"] = len(slices)
    if not slices:
        return WAIT, ("Stage B did not run on this commit (a draft, or documentation only). "
                      "ADR-SYS-006 does not cover that; it lands by the ordinary rule"), facts
    shape = stage_b_shape(runs, suite)
    summary = f"{counts['success']} success, {counts['skipped']} skipped, 0 failed; {len(required)} required contexts green"
    if shape == "full":
        return OK, f"{summary}; Stage B ran ({len(slices)} jobs)", facts
    if shape == "reused":
        if reused_run is None:
            return WAIT, ("the Stage B shards were skipped, and stage-b-verdict does not state that a chain verdict "
                          "stood in; it lands by the ordinary rule"), facts
        facts["stage_b_chain_verdict_run"] = reused_run
        return OK, (f"{summary}; Stage B prefix ran on this commit, and the chain verdict of main run {reused_run} "
                    "stood in (ADR-SYS-005)"), facts
    return WAIT, "Stage B is not complete and green on this commit", facts


def judge_mergeable(pull: dict, behind_by: object) -> tuple[str, str]:
    if (pull.get("base") or {}).get("ref") != BASE_BRANCH:
        return VOID, f"the pull request targets {(pull.get('base') or {}).get('ref')!r}, not {BASE_BRANCH}"
    if not isinstance(behind_by, int) or isinstance(behind_by, bool):
        raise GitHubError("the comparison with main gave no usable answer")
    if behind_by != 0:
        return VOID, f"{behind_by} commits behind {BASE_BRANCH}; syncing moves the head, and the go with it"
    if pull.get("mergeable") is False:
        return VOID, "the pull request conflicts with main; resolving it moves the head"
    if pull.get("draft") is not False:
        return WAIT, "the pull request is a draft"
    if pull.get("mergeable") is not True:
        return WAIT, "GitHub has not worked out yet whether it merges cleanly"
    return OK, f"not a draft, merges cleanly, contains {BASE_BRANCH}'s tip"


def judge_standstill(runs: Sequence[dict], labels: Sequence[object], confirmed: bool) -> tuple[str, str]:
    guard = [r for r in runs if r.get("name") == FREEZE_GUARD]
    if not guard or not all(r.get("status") == "completed" and r.get("conclusion") == "success" for r in guard):
        return WAIT, f"{FREEZE_GUARD} is not green on this commit"
    names = {label.get("name") if isinstance(label, dict) else label for label in labels}
    if STANDSTILL_LABEL in names:
        return WAIT, f"the coordination issue carries {STANDSTILL_LABEL!r}: main stands still"
    if not confirmed:
        return WAIT, "the lead has not confirmed that no freeze or stand-still is announced (--no-standstill)"
    return OK, f"{FREEZE_GUARD} green, no {STANDSTILL_LABEL!r} label, confirmed by the lead"


# ----------------------------------------------------------------- check ---
def check(
    pr: int,
    sha: str,
    *,
    no_standstill: bool,
    fetch: Fetch | None = None,
    now: datetime | None = None,
    api_base: str = API_BASE,
    repository: str = REPOSITORY,
    coordination_issue: int = COORDINATION_ISSUE,
) -> dict:
    now = now or datetime.now(timezone.utc)
    fetch = fetch or http_fetch
    root = f"{api_base}/repos/{repository}"
    pull = fetch(f"{root}/pulls/{pr}")
    if not isinstance(pull, dict):
        raise GitHubError("unexpected answer for the pull request")
    conditions: list[dict] = []
    facts: dict = {}

    def add(name: str, result: tuple) -> None:
        conditions.append({"condition": name, "state": result[0], "detail": result[1]})
        if len(result) > 2:
            facts.update(result[2])

    add("1 head", judge_head(pull, sha))
    add("2 go", judge_go(_pages(fetch, f"{root}/issues/{pr}/comments"), sha, now))
    add("3 verdict", judge_verdict(_pages(fetch, f"{root}/pulls/{pr}/reviews"), sha))
    branch = fetch(f"{root}/branches/{BASE_BRANCH}")
    if not isinstance(branch, dict) or not _SHA.match(str((branch.get("commit") or {}).get("sha"))):
        raise GitHubError("unexpected answer for the base branch")
    required = required_contexts((branch.get("protection") or {}).get("required_status_checks"))
    current = current_runs(
        _pages(fetch, f"{root}/commits/{sha}/check-runs?filter=latest", "check_runs"),
        _pages(fetch, f"{root}/actions/runs?head_sha={sha}", "workflow_runs"),
    )
    runs, suite = current.runs, current.qualification_suite
    status = fetch(f"{root}/commits/{sha}/status")
    reused_run = None
    verdict_checks = [run for run in runs if run.get("name") == STAGE_B_VERDICT and suite is not None and _suite(run) == suite]
    if stage_b_shape(runs, suite) == "reused" and len(verdict_checks) == 1 and _positive_int(verdict_checks[0].get("id")):
        reused_run = reused_verdict_run(_pages(fetch, f"{root}/check-runs/{verdict_checks[0]['id']}/annotations"))
    add("4 checks", judge_checks(current, required, status if isinstance(status, dict) else {}, reused_run))
    tip = branch["commit"]["sha"]
    compare = fetch(f"{root}/compare/{tip}...{sha}")
    add("5 mergeable", judge_mergeable(pull, compare.get("behind_by") if isinstance(compare, dict) else None))
    issue = fetch(f"{root}/issues/{coordination_issue}")
    if not isinstance(issue, dict) or not isinstance(issue.get("labels"), list):
        raise GitHubError("unexpected answer for the coordination issue")
    add("6 standstill", judge_standstill(runs, issue["labels"], no_standstill))

    states = [c["state"] for c in conditions]
    verdict = VOID if VOID in states else WAIT if WAIT in states else LAND
    return {
        "schema": SCHEMA,
        "verdict": verdict,
        "pull_request": pr,
        "sha": sha,
        "base_tip": tip,
        "checked_at": now.isoformat(),
        "conditions": conditions,
        **facts,
        "tool_merged": False,
    }


def render(report: dict) -> str:
    lines = [f"{report['verdict']}  pull request #{report['pull_request']}  {report['sha']}",
             f"checked {report['checked_at']} against {BASE_BRANCH} {report['base_tip']}"]
    for condition in report["conditions"]:
        lines.append(f"  {condition['state']:<4}  {condition['condition']:<12} {condition['detail']}")
    if report["verdict"] == LAND:
        lines.append("Every condition holds for this commit now. This tool does not merge.")
    elif report["verdict"] == WAIT:
        lines.append("Nothing lands. The go stays as it is; look again later.")
    else:
        lines.append("Nothing lands. The go cannot be used; a new one is needed.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADR-SYS-006: may this landing go be used now? Reads only.")
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("check", help="judge one pull request and one commit")
    one.add_argument("--pr", type=int, required=True)
    one.add_argument("--sha", required=True, help="the full commit of the go")
    one.add_argument("--no-standstill", action="store_true",
                     help="the lead confirms that no freeze or stand-still of main is announced")
    one.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    if args.pr <= 0 or not _SHA.match(args.sha):
        print("unusable arguments: --pr must be positive and --sha a full lower-case commit id", file=sys.stderr)
        return 2
    try:
        report = check(args.pr, args.sha, no_standstill=args.no_standstill)
    except GitHubError as exc:
        print(f"no verdict: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
