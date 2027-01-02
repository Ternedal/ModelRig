#!/usr/bin/env python3
"""ADR-SYS-006: may a landing go that was given before green be used now?

Anders may give the landing go before a pull request is green:
``Kør merge <full sha> når grøn``. He gives it on a review he has seen: the
go names the review. The lead who owns the landing then has to look up the
conditions on GitHub immediately before acting, never from memory. This
tool does the looking up and answers two questions.

``check``: may the go be used to land this commit now?

    LAND   every condition holds for exactly this SHA, right now
    WAIT   nothing has made the go invalid, but something is not there yet
    VOID   the go cannot be used any more; a new one is needed

``ready``: may the lead make this draft ready on the go, so that Stage B
runs (ADR-SYS-006 D13)?

    READY  the draft may be made ready now
    WAIT   not yet
    VOID   the go cannot be used any more; a new one is needed

A WAIT from ``check`` is no answer to the second question. Only READY is.

It reads GitHub and prints a report. It never merges, never makes anything
ready, never comments and never changes anything; the lead acts, and only
on LAND or READY.

The six conditions of ``check`` (ADR-SYS-006 D3):

1. The pull request is open and its head is the SHA of the go.
2. The go is on record for that SHA, in a comment that was not edited,
   names the one review it was given on and the fingerprint of that review's
   text, has not been stopped, and is at most 24 hours old; that review is
   still the verdict on the commit, still reads as it did, and the go is
   later than it.
3. The newest review of that SHA from the owner's account ends with the
   verdict ACCEPT for it, in the fixed form. A later review without such a
   line, also one with no text of its own, may be a refusal in other words
   or in comments on lines: nothing older counts until someone has read it.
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

The seven conditions of ``ready`` (ADR-SYS-006 D13): 1, 2, 3 and 6 as above;
4, the qualification run of the push exists on the commit, and no check and
no commit status on it is red so far; 5, it merges cleanly and contains
main's tip; 7, it is a draft. Green checks are not among them: Stage B has
not run on a draft.

``go-line`` prints the line a lead writes when the owner has given the go on
the newest review of the commit, with that review's id and the fingerprint
of its text. It prints; it does not post.

What is on record, and where. All are single lines, written by the
repository owner's account (anybody can comment on a public repository, so
lines from other accounts are ignored). That account is shared by the owner,
the leads and the reviewer: the tool cannot tell who wrote a line.

    LANDING-GO <full sha> review <id> <sha256>
                                            a comment on the pull request;
                                            its GitHub timestamp is the time
                                            of the go, <id> is the review the
                                            owner gave it on, and <sha256> is
                                            the fingerprint of that review's
                                            text as it read then. A go in a
                                            comment that was edited is no go
    LANDING-STOP                            a later comment there; ends every
                                            go given before it. A later
                                            comment that was edited counts as
                                            one: it may have been a stop
    LANDING-VERDICT ACCEPT <full sha>       in a review of the pull request,
    LANDING-VERDICT NO-ACCEPT <full sha>    submitted on that same commit: the
                                            review's only verdict line, and
                                            the last line of it that says
                                            anything

    python scripts/landing_go.py check --pr 2700 --sha <full sha> --no-standstill
    python scripts/landing_go.py ready --pr 2700 --sha <full sha> --no-standstill
    python scripts/landing_go.py go-line --pr 2700 --sha <full sha>

What the tool cannot see: who wrote a line, a comment that was deleted, and
whether a review was edited before the go was written on it. After the go,
an edit of the review changes its fingerprint, and the go is void.

Exit codes: 0 = LAND or READY, 10 = WAIT, 20 = VOID, 1 = GitHub gave no
usable answer, 2 = unusable arguments. Needs no token; GITHUB_TOKEN or
GH_TOKEN is used when present, only to raise the rate limit, and is never
printed. Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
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

LAND, READY, WAIT, VOID = "LAND", "READY", "WAIT", "VOID"
EXIT = {LAND: 0, READY: 0, WAIT: 10, VOID: 20}
OK = "ok"

_SHA = re.compile(r"^[0-9a-f]{40}$")
_REUSE_MESSAGE = re.compile(r"^main run ([1-9][0-9]*)$")
_GO = re.compile(r"^LANDING-GO ([0-9a-f]{40}) review ([1-9][0-9]*) ([0-9a-f]{64})\s*$", re.MULTILINE)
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


def body_hash(body: object) -> str:
    """The fingerprint of what a review says: sha256 of its text as GitHub returns it."""
    return hashlib.sha256((body if isinstance(body, str) else "").encode("utf-8")).hexdigest()


def _edited(comment: dict) -> bool:
    """Was this comment changed after it was written? GitHub moves updated_at when the text is edited."""
    return _time(comment.get("updated_at")) != _time(comment.get("created_at"))


def judge_go(comments: Sequence[dict], sha: str, now: datetime) -> tuple[str, str, dict]:
    """The newest go for this SHA, unless it was edited, a stop came after it or it is too old.

    A comment can be edited. A go in a comment that was edited is no go: what stands
    there now need not be what was written. A comment written after the go that was
    edited counts as a stop: it may have been one before the edit.
    """
    go_at: datetime | None = None
    go_id: object = None
    go_named: tuple[int, str] | None = None
    go_edited = False
    stopped_at: datetime | None = None
    for comment in sorted((c for c in comments if _owner(c)), key=lambda c: _time(c.get("created_at"))):
        body = comment.get("body") or ""
        created = _time(comment.get("created_at"))
        named = sorted({(int(on_review), digest) for commit, on_review, digest in _GO.findall(body) if commit == sha})
        if named:
            # a comment that names two reviews for one commit says nothing usable, and it is the newest word
            go_at, go_id, go_named, stopped_at = created, comment.get("id"), named[0] if len(named) == 1 else None, None
            go_edited = _edited(comment)
        elif go_at is not None and _edited(comment):
            stopped_at = created
        if _STOP.search(body) and go_at is not None:
            stopped_at = created  # also when the same comment carries both lines
    facts = {"go_comment_id": go_id, "go_at": go_at.isoformat() if go_at else None,
             "go_review_id": go_named[0] if go_named else None, "go_review_sha256": go_named[1] if go_named else None}
    if go_at is None:
        return VOID, "no LANDING-GO for this commit from the owner's account on the pull request", facts
    if go_named is None:
        return VOID, f"the newest go for this commit (comment {go_id}) names more than one review or more than one text", facts
    if go_edited:
        return VOID, f"the newest go for this commit (comment {go_id}) was edited after it was written", facts
    if stopped_at is not None:
        return VOID, f"the go of {go_at.isoformat()} was stopped at {stopped_at.isoformat()} (a stop, or a later comment that was edited)", facts
    age = now - go_at
    if age < -CLOCK_SKEW:
        raise GitHubError("the go is dated after the time of the check")
    age = max(age, timedelta(0))
    if age > MAX_GO_AGE:
        return VOID, f"the go of {go_at.isoformat()} is {age.total_seconds() / 3600:.1f} h old; the limit is 24 h", facts
    return OK, f"go of {go_at.isoformat()} (comment {go_id}), {age.total_seconds() / 3600:.1f} h old", facts


def _listed(names: Sequence[object]) -> str:
    """The first six of them, for a report line."""
    return ", ".join(str(name) for name in names[:6])


def verdict_line(body: str, sha: str) -> str | None:
    """What a review says about this commit in the fixed form, or None.

    The review must carry exactly one verdict line, that line must be the last
    line of the review that says anything, and it must name this commit. A
    verdict quoted higher up, two verdicts, or a verdict followed by more text
    is not a verdict in the fixed form: the review has to be read.
    """
    lines = [line for line in body.splitlines() if line.strip()]
    found = [match for match in map(_VERDICT.fullmatch, lines) if match]
    if len(found) != 1 or not _VERDICT.fullmatch(lines[-1]) or found[0].group(2) != sha:
        return None
    return found[0].group(1)


def judge_verdict(reviews: Sequence[dict], sha: str) -> tuple[str, str, dict]:
    """The newest review of this commit from the owner's account, and it must say ACCEPT for it.

    Every review counts, also one without a text of its own: it may carry its words as
    comments on lines, which are not read here. A later review that does not end with a
    verdict in the fixed form may be a refusal in other words, so nothing older counts
    until someone has read it.
    """
    said = [r for r in reviews if _owner(r) and r.get("commit_id") == sha and r.get("state") not in {"DISMISSED", "PENDING"}]
    if not said:
        return WAIT, "no LANDING-VERDICT for this commit in a review of this commit", {"review_id": None}
    newest_at = max(_time(r.get("submitted_at")) for r in said)
    newest = [r for r in said if _time(r.get("submitted_at")) == newest_at]  # at the same instant, every one counts
    words = [(r.get("id"), verdict_line(r.get("body") or "", sha)) for r in newest]
    texts = {r.get("id"): body_hash(r.get("body")) for r in newest}
    refused = [review_id for review_id, word in words if word == "NO-ACCEPT"]
    unread = [review_id for review_id, word in words if word is None]
    if refused:
        facts = {"review_id": refused[0], "review_verdict": "NO-ACCEPT", "verdict_at": newest_at.isoformat(), "review_sha256": texts[refused[0]]}
        return WAIT, f"the newest verdict on this commit is NO-ACCEPT (review {_listed(refused)})", facts
    if unread:
        return WAIT, (f"the newest review of this commit (review {_listed(unread)}) does not end with one LANDING-VERDICT line for it; "
                      "read it"), {"review_id": None}
    if len(words) != 1:
        return WAIT, f"{len(words)} reviews of this commit accept it at the same instant; a go names one review", {"review_id": None}
    review_id = words[0][0]
    facts = {"review_id": review_id, "review_verdict": "ACCEPT", "verdict_at": newest_at.isoformat(), "review_sha256": texts[review_id]}
    return OK, f"ACCEPT in review {review_id} of {newest_at.isoformat()}", facts


def bind_go(go: tuple[str, str, dict], verdict: tuple[str, str, dict]) -> tuple[str, str, dict]:
    """A go is given on one review that the owner has seen (D4). It holds only while that review is the verdict,
    reads as it did when the go was given on it, and is older than the go."""
    state, _, facts = go
    named, digest = facts.get("go_review_id"), facts.get("go_review_sha256")
    counted, judged, text = verdict[2].get("review_id"), verdict[2].get("verdict_at"), verdict[2].get("review_sha256")
    if state != OK or counted is None:
        return go
    if named != counted:
        return VOID, f"the go was given on review {named}; the verdict on this commit is now in review {counted}", facts
    if digest != text:
        return VOID, f"review {counted} does not read as it did when the go was given on it: it was edited, or the go names another text", facts
    if not _time(facts.get("go_at")) > _time(judged):
        return VOID, f"the go of {facts.get('go_at')} is not later than review {counted} of {judged}, which it names", facts
    return go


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
def _look_up(
    pr: int, sha: str, *, no_standstill: bool, fetch: Fetch, now: datetime, api_base: str, repository: str, coordination_issue: int,
) -> dict:
    """Everything both questions are answered from, read once."""
    root = f"{api_base}/repos/{repository}"
    pull = fetch(f"{root}/pulls/{pr}")
    if not isinstance(pull, dict):
        raise GitHubError("unexpected answer for the pull request")
    head = judge_head(pull, sha)
    go = judge_go(_pages(fetch, f"{root}/issues/{pr}/comments"), sha, now)
    verdict = judge_verdict(_pages(fetch, f"{root}/pulls/{pr}/reviews"), sha)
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
    checks = judge_checks(current, required, status if isinstance(status, dict) else {}, reused_run)
    tip = branch["commit"]["sha"]
    compare = fetch(f"{root}/compare/{tip}...{sha}")
    issue = fetch(f"{root}/issues/{coordination_issue}")
    if not isinstance(issue, dict) or not isinstance(issue.get("labels"), list):
        raise GitHubError("unexpected answer for the coordination issue")
    return {
        "pull": pull, "head": head, "go": bind_go(go, verdict), "verdict": verdict, "checks": checks,
        "behind": compare.get("behind_by") if isinstance(compare, dict) else None,
        "standstill": judge_standstill(runs, issue["labels"], no_standstill), "tip": tip, "run": judge_run(current, status),
    }


def _report(pr: int, sha: str, now: datetime, found: dict, named: Sequence[tuple[str, tuple]], all_hold: str) -> dict:
    """One report for one question: LAND answers "may it land", READY answers "may the draft be made ready"."""
    conditions: list[dict] = []
    facts: dict = {}
    for name, result in named:
        conditions.append({"condition": name, "state": result[0], "detail": result[1]})
        if len(result) > 2:
            facts.update(result[2])
    states = [c["state"] for c in conditions]
    verdict = VOID if VOID in states else WAIT if WAIT in states else all_hold
    return {
        "schema": SCHEMA,
        "question": "ready" if all_hold == READY else "land",
        "verdict": verdict,
        "pull_request": pr,
        "sha": sha,
        "base_tip": found["tip"],
        "checked_at": now.isoformat(),
        "conditions": conditions,
        **facts,
        "tool_merged": False,
        "tool_made_ready": False,
    }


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
    """May the go be used to land this commit now? The six conditions of D3."""
    now = now or datetime.now(timezone.utc)
    found = _look_up(pr, sha, no_standstill=no_standstill, fetch=fetch or http_fetch, now=now,
                     api_base=api_base, repository=repository, coordination_issue=coordination_issue)
    return _report(pr, sha, now, found, [
        ("1 head", found["head"]),
        ("2 go", found["go"]),
        ("3 verdict", found["verdict"]),
        ("4 checks", found["checks"]),
        ("5 mergeable", judge_mergeable(found["pull"], found["behind"])),
        ("6 standstill", found["standstill"]),
    ], LAND)


def judge_draft(pull: dict) -> tuple[str, str]:
    if pull.get("draft") is True:
        return OK, "the pull request is a draft"
    if pull.get("draft") is False:
        return WAIT, "the pull request is not a draft: there is nothing to make ready"
    return WAIT, "GitHub did not say whether the pull request is a draft"


def judge_run(current: Current, status: object) -> tuple[str, str]:
    """The run of the push is there, and nothing on the commit is red so far (HANDOFF, lesson 8)."""
    if current.qualification_suite is None:
        return WAIT, "no qualification run on this commit yet; a draft made ready before that run exists can lose Stage B"
    red = sorted({str(run.get("name")) for run in current.runs if run.get("status") == "completed" and run.get("conclusion") not in PASSING})
    if red:
        return WAIT, "red checks on this commit: " + _listed(red)
    if current.not_green:
        return WAIT, "workflow runs that did not end green: " + _listed(current.not_green)
    if isinstance(status, dict) and status.get("total_count") and status.get("state") not in {"success", "pending"}:
        return WAIT, f"commit statuses on this commit are {status.get('state')!r}"
    return OK, "the qualification run of the push exists on this commit, and no check or commit status is red so far"


def ready(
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
    """May the lead make this draft ready on the go, so that Stage B runs? The conditions of D13.

    Not the checks: Stage B has not run on a draft, which is why it is to be made ready.
    A WAIT from check() is no answer to this question; only READY from here is.
    """
    now = now or datetime.now(timezone.utc)
    found = _look_up(pr, sha, no_standstill=no_standstill, fetch=fetch or http_fetch, now=now,
                     api_base=api_base, repository=repository, coordination_issue=coordination_issue)
    mergeable = judge_mergeable(dict(found["pull"], draft=False), found["behind"])  # judged as it will be once it is ready
    if mergeable[0] == OK:
        mergeable = (OK, f"merges cleanly, contains {BASE_BRANCH}'s tip")
    return _report(pr, sha, now, found, [
        ("1 head", found["head"]),
        ("2 go", found["go"]),
        ("3 verdict", found["verdict"]),
        ("4 run", found["run"]),
        ("5 mergeable", mergeable),
        ("6 standstill", found["standstill"]),
        ("7 draft", judge_draft(found["pull"])),
    ], READY)


def go_line(pr: int, sha: str, *, fetch: Fetch | None = None, api_base: str = API_BASE, repository: str = REPOSITORY) -> tuple[str, str]:
    """The line a lead writes when the owner has given the go on the newest review of this commit.

    It is only put together here, from what GitHub says now: the commit, the id of the
    review that accepts it, and the fingerprint of that review's text. Nothing is posted,
    and the line is no go until it stands in a comment on the pull request.
    """
    fetch = fetch or http_fetch
    root = f"{api_base}/repos/{repository}"
    pull = fetch(f"{root}/pulls/{pr}")
    if not isinstance(pull, dict):
        raise GitHubError("unexpected answer for the pull request")
    state, detail = judge_head(pull, sha)
    if state != OK:
        return state, detail
    state, detail, facts = judge_verdict(_pages(fetch, f"{root}/pulls/{pr}/reviews"), sha)
    if state != OK:
        return state, detail
    return OK, f"LANDING-GO {sha} review {facts['review_id']} {facts['review_sha256']}"


def render(report: dict) -> str:
    lines = [f"{report['verdict']}  pull request #{report['pull_request']}  {report['sha']}",
             f"checked {report['checked_at']} against {BASE_BRANCH} {report['base_tip']}"]
    for condition in report["conditions"]:
        lines.append(f"  {condition['state']:<4}  {condition['condition']:<12} {condition['detail']}")
    nothing = "The draft stays a draft, and nothing lands." if report["question"] == "ready" else "Nothing lands."
    if report["verdict"] == LAND:
        lines.append("Every condition holds for this commit now. This tool does not merge.")
    elif report["verdict"] == READY:
        lines.append("The draft may be made ready on this go now. This tool does not make it ready, and nothing may land yet.")
    elif report["verdict"] == WAIT:
        lines.append(f"{nothing} The go stays as it is; look again later.")
    else:
        lines.append(f"{nothing} The go cannot be used; a new one is needed.")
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
    two = sub.add_parser("ready", help="may this draft be made ready on the go, so that Stage B runs? (D13)")
    two.add_argument("--pr", type=int, required=True)
    two.add_argument("--sha", required=True, help="the full commit of the go")
    two.add_argument("--no-standstill", action="store_true",
                     help="the lead confirms that no freeze or stand-still of main is announced")
    two.add_argument("--json", action="store_true", help="print the report as JSON")
    three = sub.add_parser("go-line", help="print the go line for the newest review of this commit; it is not posted")
    three.add_argument("--pr", type=int, required=True)
    three.add_argument("--sha", required=True, help="the full commit the owner gave the go for")
    args = parser.parse_args(argv)
    if args.pr <= 0 or not _SHA.match(args.sha):
        print("unusable arguments: --pr must be positive and --sha a full lower-case commit id", file=sys.stderr)
        return 2
    try:
        if args.command == "go-line":
            state, text = go_line(args.pr, args.sha)
            print(text if state == OK else f"{state}  no go line: {text}")
            return 0 if state == OK else EXIT[state]
        report = (ready if args.command == "ready" else check)(args.pr, args.sha, no_standstill=args.no_standstill)
    except GitHubError as exc:
        print(f"no verdict: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report))
    return EXIT[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
