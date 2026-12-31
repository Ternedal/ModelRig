#!/usr/bin/env python3
"""Count the Stage B shadow period (ADR-SYS-005 step 2, contract test 6).

During the shadow period the chain still runs in full on every head, and the
job ``stage-b-chain-shadow`` states, in one notice on its own check run, what
the run-history authority answered at the start of that run next to how the
chain ended (ADR-SYS-005 D15.16; until that wiring landed, what reusing a
stored verdict would have decided). This tool reads those notices for a period
and counts them. It reads only: it changes nothing on GitHub and switches
nothing on.

What it reads (read-only ``gh api``)
------------------------------------
- ``actions/workflows/exact-head-qualification.yml/runs?created=<day>``: one
  listing per UTC day, because GitHub answers a filtered listing with at most
  1000 runs.
- ``actions/runs/<id>/attempts/<n>/jobs``: the jobs of each finished run, in
  its newest attempt.
- ``check-runs/<job id>/annotations``: the notice of the shadow job.

What it counts
--------------
- ``agree``: the answer was a yes, and the full run was green. Reuse would have
  been right.
- ``disagree``: the answer was a yes, and the full run was red. Reuse would have
  passed a red chain. One of these stops step 3 until it is explained. The
  shadow job's warning annotation counts as a disagreement too, whatever the
  notice says and also when there is none.
- ``would-miss``: no yes; the chain would have run anyway. Split by why
  (``none``: nothing was asked, as when the commit's own copy of the deciding
  code is not main's; ``unreadable``: an answer that could not be used; or
  ``not-reusable`` with the rule of the no).
- ``not-comparable``: the answer was a yes, but the full run did not finish, or
  its red was in the prefix.
- Runs without a statement, and why: the run was skipped, it has no shadow
  job, the shadow job was skipped (a draft, documentation only), the shadow
  job was cancelled with its run (a newer push replaced the run), or the job
  left no readable notice. The last one is the one to look into: a shadow
  job that ran to its end and said nothing.

The criterion
-------------
ADR-SYS-005 Q1 proposes a shadow period of one week or 30 runs where reuse
would have happened. Held here as: no disagreement, and either ``--min-agree``
agreeing runs (30), or ``--min-days`` days (7) between the first and the last
statement with at least one agreeing run. It is a count held against that
proposal. Switching reuse on is the owner's decision, not this tool's.

Run
---
    python scripts/stage_b_shadow_report.py --since 2027-01-04 [--until 2027-01-10] [--json]

Exit code 0: the criterion is met. 10: not met yet. 20: at least one
disagreement. 1: no usable answer from GitHub. 2: unusable arguments.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_b_chain as chain  # noqa: E402

SCHEMA = "kaliv-stage-b-shadow-report/v1"
REPOSITORY = "Ternedal/ModelRig"
WORKFLOW_FILE = "exact-head-qualification.yml"
SHADOW_JOB = "stage-b-chain-shadow"
PER_PAGE = 100
MAX_PAGES = 10
LISTING_LIMIT = 1000
MAX_DAYS = 62
DEFAULT_MIN_AGREE = 30
DEFAULT_MIN_DAYS = 7
MET, NOT_YET, DISAGREEMENT = "met", "not-yet", "disagreement"
EXIT = {MET: 0, NOT_YET: 10, DISAGREEMENT: 20}
WITHOUT = ("run-skipped", "no-shadow-job", "shadow-skipped", "shadow-cancelled", "no-notice", "unreadable-notice")


SHADOW_WARNING_TITLE = "Stage B chain shadow"


class ReportError(RuntimeError):
    """No usable answer; nothing is concluded."""


class UnusableArguments(ReportError):
    """The period or the limits asked for cannot be used."""


def gh_api(path: str) -> Any:
    """Read one GitHub REST path with the caller's ``gh`` login."""
    proc = subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github+json", path],
        capture_output=True, text=True, check=False, timeout=120,
    )
    if proc.returncode != 0:
        raise ReportError(f"gh api {path} failed: {(proc.stderr or proc.stdout).strip()[:300]}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ReportError(f"gh api {path} did not return JSON") from exc


def _pages(api: Callable[[str], Any], path: str, key: str | None) -> list[Mapping[str, Any]]:
    """Every object of a paged listing. A listing GitHub cuts short is an error."""
    items: list[Mapping[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        body = api(f"{path}{'&' if '?' in path else '?'}per_page={PER_PAGE}&page={page}")
        batch = body
        if key is not None:
            if not isinstance(body, Mapping):
                raise ReportError(f"{path} did not return an object")
            total = body.get("total_count")
            if isinstance(total, int) and total >= LISTING_LIMIT:
                raise ReportError(f"{path} has {total} entries; GitHub cuts a listing short at {LISTING_LIMIT}")
            batch = body.get(key)
        if not isinstance(batch, list):
            raise ReportError(f"{path} did not return a list")
        items.extend(item for item in batch if isinstance(item, Mapping))
        if len(batch) < PER_PAGE:
            return items
    raise ReportError(f"{path} has more than {MAX_PAGES * PER_PAGE} entries")


def _time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ReportError("a run has no creation time")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReportError(f"a run has an unreadable creation time: {value!r}") from exc
    if moment.tzinfo is None:
        raise ReportError(f"a run has a creation time without a zone: {value!r}")
    return moment.astimezone(timezone.utc)


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def days_between(since: date, until: date) -> list[date]:
    if until < since:
        raise UnusableArguments("--until is before --since")
    count = (until - since).days + 1
    if count > MAX_DAYS:
        raise UnusableArguments(f"the period is {count} days; at most {MAX_DAYS} are read in one report")
    return [since + timedelta(days=offset) for offset in range(count)]


def runs_of(api: Callable[[str], Any], repository: str, days: Sequence[date]) -> list[Mapping[str, Any]]:
    """Every run of the qualification workflow created on those UTC days, once."""
    seen: dict[int, Mapping[str, Any]] = {}
    for day in days:
        window = f"{day.isoformat()}T00:00:00Z..{day.isoformat()}T23:59:59Z"
        for run in _pages(api, f"repos/{repository}/actions/workflows/{WORKFLOW_FILE}/runs?created={window}", "workflow_runs"):
            if not _positive_int(run.get("id")) or not _positive_int(run.get("run_attempt")):
                raise ReportError("a run in the listing has no usable id and attempt")
            seen[run["id"]] = run
    return sorted(seen.values(), key=lambda run: (_time(run.get("created_at")), run["id"]))


def statement_of(api: Callable[[str], Any], repository: str, run: Mapping[str, Any]) -> tuple[dict | None, str | None]:
    """What the shadow job of one finished run stated: (statement, None) or (None, why not)."""
    if run.get("conclusion") == "skipped":
        return None, "run-skipped"
    jobs = _pages(api, f"repos/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", "jobs")
    shadow = [job for job in jobs if job.get("name") == SHADOW_JOB]
    if not shadow:
        return None, "no-shadow-job"
    if len(shadow) != 1:
        raise ReportError(f"run {run['id']} has {len(shadow)} jobs named {SHADOW_JOB}")
    job = shadow[0]
    if job.get("conclusion") == "skipped":
        return None, "shadow-skipped"
    if not _positive_int(job.get("id")):
        raise ReportError(f"the shadow job of run {run['id']} has no usable id")
    annotations = _pages(api, f"repos/{repository}/check-runs/{job['id']}/annotations", None)
    notices = [a for a in annotations if a.get("annotation_level") == "notice" and a.get("title") == chain.SHADOW_NOTICE_TITLE]
    statement = chain.parse_shadow_notice(notices[0].get("message")) if len(notices) == 1 else None
    if any(a.get("annotation_level") == "warning" and a.get("title") == SHADOW_WARNING_TITLE for a in annotations):
        # The warning is written for a disagreement only. It decides, with or
        # without a notice: an older workflow version writes no notice at all.
        return {"outcome": "disagree", "lookup": "reusable", "rule": None, "actual": "failure"}, None
    if statement is not None:
        return statement, None
    if not notices and job.get("conclusion") == "cancelled":
        # The run was cancelled, as a rule because a newer push replaced it,
        # and took the shadow job with it. That is not a shadow job that ran
        # and said nothing, so it is counted apart from "no-notice". A warning
        # or a notice that the job wrote before it was cancelled still counts.
        return None, "shadow-cancelled"
    return None, "unreadable-notice" if notices else "no-notice"


def _where(run: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run.get("id"),
        "run_attempt": run.get("run_attempt"),
        "event": run.get("event"),
        "head_sha": run.get("head_sha"),
        "created_at": run.get("created_at"),
        "html_url": run.get("html_url"),
    }


def judge(outcomes: Mapping[str, int], covered_days: float, min_agree: int, min_days: int) -> tuple[str, str]:
    agree, disagree = outcomes["agree"], outcomes["disagree"]
    if disagree:
        return DISAGREEMENT, f"{disagree} run(s) where a yes stood next to a red chain; step 3 waits until each is explained"
    if agree >= min_agree:
        return MET, f"{agree} agreeing runs (at least {min_agree}) and no disagreement"
    if agree >= 1 and covered_days >= min_days:
        return MET, f"{covered_days:.1f} days covered (at least {min_days}) with {agree} agreeing run(s) and no disagreement"
    return NOT_YET, f"{agree} agreeing run(s) of {min_agree}, {covered_days:.1f} days of {min_days} covered, no disagreement"


def report(
    since: date,
    until: date,
    *,
    api: Callable[[str], Any] = gh_api,
    repository: str = REPOSITORY,
    min_agree: int = DEFAULT_MIN_AGREE,
    min_days: int = DEFAULT_MIN_DAYS,
) -> dict[str, Any]:
    if min_agree < 1 or min_days < 1:
        raise UnusableArguments("--min-agree and --min-days must be at least 1")
    runs = runs_of(api, repository, days_between(since, until))
    outcomes = {name: 0 for name in chain.SHADOW_OUTCOMES}
    would_miss_by: dict[str, int] = {}
    without = {name: 0 for name in WITHOUT}
    disagreements: list[dict[str, Any]] = []
    stated_at: list[datetime] = []
    unfinished = 0
    for run in runs:
        if run.get("status") != "completed":
            unfinished += 1
            continue
        statement, why_not = statement_of(api, repository, run)
        if statement is None:
            without[str(why_not)] += 1
            continue
        outcomes[statement["outcome"]] += 1
        stated_at.append(_time(run.get("created_at")))
        if statement["outcome"] == "would-miss":
            reason = statement["lookup"] if statement["rule"] is None else f"{statement['lookup']}:{statement['rule']}"
            would_miss_by[reason] = would_miss_by.get(reason, 0) + 1
        if statement["outcome"] == "disagree":
            disagreements.append(_where(run))
    covered = (max(stated_at) - min(stated_at)).total_seconds() / 86400 if stated_at else 0.0
    state, reason = judge(outcomes, covered, min_agree, min_days)
    return {
        "schema": SCHEMA,
        "repository": repository,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "runs_seen": len(runs),
        "runs_unfinished": unfinished,
        "statements": sum(outcomes.values()),
        "outcomes": outcomes,
        "would_miss_by": dict(sorted(would_miss_by.items())),
        "without_statement": without,
        "disagreements": disagreements,
        "first_statement_at": min(stated_at).strftime("%Y-%m-%dT%H:%M:%SZ") if stated_at else None,
        "last_statement_at": max(stated_at).strftime("%Y-%m-%dT%H:%M:%SZ") if stated_at else None,
        "covered_days": round(covered, 2),
        "criterion": {"min_agree": min_agree, "min_days": min_days, "state": state, "reason": reason},
        "reuse_switched_on_by_this_tool": False,
    }


def render(result: Mapping[str, Any]) -> str:
    outcomes, without = result["outcomes"], result["without_statement"]
    lines = [
        f"Stage B shadow period {result['since']} to {result['until']} ({result['repository']})",
        f"  runs seen {result['runs_seen']}, unfinished {result['runs_unfinished']}, with a shadow statement {result['statements']}",
        f"  agree {outcomes['agree']}   disagree {outcomes['disagree']}   would-miss {outcomes['would-miss']}   not-comparable {outcomes['not-comparable']}",
    ]
    for reason, count in result["would_miss_by"].items():
        lines.append(f"    would-miss because {reason}: {count}")
    lines.append("  without a statement: " + ", ".join(f"{name} {without[name]}" for name in WITHOUT))
    for item in result["disagreements"]:
        lines.append(f"  DISAGREE run {item['run_id']}/{item['run_attempt']} {item['event']} {item['head_sha']} {item['html_url']}")
    lines.append(f"{result['criterion']['state'].upper()}: {result['criterion']['reason']}")
    lines.append("This is a count. Switching reuse on is the owner's decision.")
    return "\n".join(lines)


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2027-01-04") from exc


def main(argv: Sequence[str] | None = None, *, api: Callable[[str], Any] = gh_api, today: Callable[[], date] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--since", type=_day, required=True, help="first UTC day, YYYY-MM-DD")
    parser.add_argument("--until", type=_day, help="last UTC day, YYYY-MM-DD (default: today)")
    parser.add_argument("--min-agree", type=int, default=DEFAULT_MIN_AGREE)
    parser.add_argument("--min-days", type=int, default=DEFAULT_MIN_DAYS)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    until = args.until or (today or (lambda: datetime.now(timezone.utc).date()))()
    try:
        result = report(args.since, until, api=api, min_agree=args.min_agree, min_days=args.min_days)
    except UnusableArguments as exc:
        print(f"unusable arguments: {exc}", file=sys.stderr)
        return 2
    except ReportError as exc:
        print(f"no report: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else render(result))
    return EXIT[result["criterion"]["state"]]


if __name__ == "__main__":
    raise SystemExit(main())
