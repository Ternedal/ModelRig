#!/usr/bin/env python3
"""Who may vouch for the Stage B chain: GitHub's own run history (ADR-SYS-005, draft).

A commit may skip the Stage B chain when the chain has already run, in full
and green, on ``main`` for byte-identical chain inputs. Until 31/12/2026 that
was decided from a record in the Actions cache which said of itself where it
came from, when, and from which attempt. Review 6562614488 showed five ways in
which such a record can say more than was measured.

This tool keeps no record. Every fact it uses is read at the moment of the
decision:

* **Which inputs.** The chain fingerprint of the commit being qualified is
  compared with the fingerprint of the commit each run on ``main`` was made
  for, computed here from that commit's tree. Nothing a run or a file says
  about its own fingerprint is believed.
* **What ran.** For each attempt of each such run, GitHub's list of jobs and
  steps says whether the nine chain jobs ran and how they ended.

  - *green*: the first attempt, all nine jobs green in that attempt, the
    admission prefix and the admission chain run in it (not taken from a
    cache), every shard's own step green, and all nine jobs in one reported
    environment;
  - *red*: in any attempt, a shard red, or the admission chain red behind a
    green prefix;
  - anything else is no evidence. A red prefix is product code, not the chain.

* **Which is newest.** Evidence is ordered by when its chain jobs finished,
  as GitHub recorded it. The newest evidence for these inputs decides: red
  means the chain runs; green may stand in when it is from ``main``, in the
  environment of the runner that asks, and not older than the limit.

A started-again run can end a reuse (its red counts) but cannot begin one (only
a first attempt is green). Nothing can be written that makes old evidence new.

Usage::

    python scripts/stage_b_authority.py decide --environment <key> [<sha>]
    python scripts/stage_b_authority.py fingerprint-of <sha>     # via the API

``decide`` prints one JSON object and exits 0 whatever it found: "no" is an
answer. It exits 2 only when it was called wrongly. Read-only.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_b_chain as chain  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "kaliv-stage-b-chain-authority/v1"
#: The workflows whose runs on main are full chain runs.
WORKFLOWS: tuple[str, ...] = ("exact-head-qualification.yml",)
#: The job that calls the chain in those workflows; GitHub names its jobs "<caller> / <job>".
CALLER_JOB = "stage-b-slices"
EVENTS: tuple[str, ...] = ("push", "schedule", "workflow_dispatch")
PREFIX_STEP = "Run Stage-B admission prefix"
CHAIN_STEP = "Run Stage-B admission chain and publish canonical cache root"
SHARD_STEP = "Run bounded Stage-B shard"
ENVIRONMENT_NOTICE_TITLE = "stage-b-environment"
MAX_RUNS = 40
#: A run created this long before the newest evidence can still have finished after it.
OVERLAP = timedelta(hours=8)
RED = ("failure", "timed_out")

Api = Callable[[str], Any]


class AuthorityError(RuntimeError):
    """GitHub did not give a usable answer. Nothing is concluded from it."""


def gh_api(path: str) -> Any:
    """Read one GitHub REST path with the caller's ``gh`` login (``GH_TOKEN`` in a workflow)."""
    try:
        proc = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github+json", path], capture_output=True, text=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AuthorityError(f"gh api {path}: {exc}") from exc
    if proc.returncode != 0:
        raise AuthorityError(f"gh api {path} failed: {(proc.stderr or proc.stdout).strip()[:200]}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AuthorityError(f"gh api {path} did not return JSON") from exc


def _time(value: object, what: str) -> datetime:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise AuthorityError(f"{what} is not a UTC time: {value!r}") from exc


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------ fingerprint ---
def fingerprint_of_commit(api: Api, repo: str, sha: str) -> str | None:
    """The chain fingerprint of a commit, from its tree as GitHub holds it.

    The same selection and the same hash as ``stage_b_chain.compute``, which
    reads the tree with ``git ls-tree -r``; tests hold the two against each
    other. The input list is the one committed in that commit. A commit
    without a usable list has no fingerprint (None): its inputs are not these.
    Only an answer GitHub did not give whole is an error.
    """
    tree = api(f"repos/{repo}/git/trees/{sha}?recursive=1")
    if not isinstance(tree, Mapping) or not isinstance(tree.get("tree"), list):
        raise AuthorityError(f"the tree of {sha} did not come as a list")
    if tree.get("truncated"):
        raise AuthorityError(f"GitHub cut the tree of {sha} short")
    entries: list[tuple[str, str, str]] = []
    list_blob = None
    for entry in tree["tree"]:
        kind, path, mode, obj = entry.get("type"), entry.get("path"), entry.get("mode"), entry.get("sha")
        if kind == "tree":
            continue
        if kind not in ("blob", "commit") or not all(isinstance(value, str) for value in (path, mode, obj)):
            raise AuthorityError(f"unexpected entry in the tree of {sha}: {entry!r}")
        entries.append((path, mode, obj))
        if path == chain.INPUTS_FILE and kind == "blob":
            list_blob = obj
    if list_blob is None:
        return None
    blob = api(f"repos/{repo}/git/blobs/{list_blob}")
    if not isinstance(blob, Mapping) or blob.get("encoding") != "base64" or not isinstance(blob.get("content"), str):
        raise AuthorityError(f"the input list of {sha} did not come as base64")
    try:
        text = base64.b64decode(blob["content"], validate=False).decode("utf-8")
        selected = chain.select_entries(entries, sha, chain.parse_inputs(text))
    except (ValueError, chain.ChainError):
        return None
    return chain._fingerprint_of(selected)


# --------------------------------------------------------------- evidence ---
def _chain_jobs(jobs: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Mapping[str, Any]], str | None]:
    """The nine chain jobs of one attempt by their own name, or why they cannot be told apart."""
    found: dict[str, Mapping[str, Any]] = {}
    for job in jobs:
        caller, _, name = str(job.get("name", "")).rpartition(" / ")
        if caller != CALLER_JOB or name not in chain.REQUIRED_CHAIN_JOBS:
            continue
        if name in found:
            return {}, f"{name} is listed twice"
        found[name] = job
    return found, None


def _step(job: Mapping[str, Any], name: str) -> str | None:
    hits = [step.get("conclusion") for step in job.get("steps") or [] if step.get("name") == name]
    return hits[0] if len(hits) == 1 else None


def classify(jobs: Iterable[Mapping[str, Any]], attempt: int) -> dict:
    """What one attempt of one run shows about the chain: green, red or nothing.

    ``environment`` is not judged here: a green attempt still has to show one
    environment for all nine jobs (``environment_of``).
    """
    found, problem = _chain_jobs(jobs)
    if problem:
        return {"state": "none", "why": problem}
    ran_here = {name: job for name, job in found.items() if job.get("run_attempt") == attempt}
    done = [job for job in ran_here.values() if job.get("completed_at")]
    at = max((str(job["completed_at"]) for job in done), default=None)
    admission = ran_here.get("stage-b-admission")
    prefix = _step(admission, PREFIX_STEP) if admission else None
    red = sorted(name for name, job in ran_here.items() if name != "stage-b-admission" and job.get("conclusion") in RED)
    if admission is not None and prefix == "success" and _step(admission, CHAIN_STEP) in RED:
        red.insert(0, "stage-b-admission")
    if red:
        return {"state": "red", "why": f"{', '.join(red)} red", "at": at}
    missing = [name for name in chain.REQUIRED_CHAIN_JOBS if name not in ran_here]
    if missing:
        return {"state": "none", "why": f"{missing[0]} did not run in this attempt"}
    not_green = [name for name in chain.REQUIRED_CHAIN_JOBS if ran_here[name].get("conclusion") != "success"]
    if not_green:
        return {"state": "none", "why": f"{not_green[0]} is {ran_here[not_green[0]].get('conclusion') or ran_here[not_green[0]].get('status')}"}
    if prefix != "success" or _step(admission, CHAIN_STEP) != "success":
        return {"state": "none", "why": "the admission prefix or chain did not run in this job (taken from a cache)"}
    lazy = [name for name in chain.REQUIRED_CHAIN_JOBS[1:] if _step(ran_here[name], SHARD_STEP) != "success"]
    if lazy:
        return {"state": "none", "why": f"{lazy[0]} did not run its shard step"}
    if attempt != 1:
        return {"state": "none", "why": "green, but not in the first attempt"}
    return {"state": "green", "why": "nine jobs green in the first attempt", "at": at, "job_ids": {name: ran_here[name].get("id") for name in chain.REQUIRED_CHAIN_JOBS}}


def environment_of(api: Api, repo: str, job_ids: Mapping[str, Any]) -> tuple[str | None, str]:
    """The one environment all nine jobs reported, or None and why not."""
    seen: dict[str, str] = {}
    for name, job_id in job_ids.items():
        notes = api(f"repos/{repo}/check-runs/{job_id}/annotations")
        said = [str(note.get("message", "")).strip() for note in notes if isinstance(note, Mapping) and note.get("title") == ENVIRONMENT_NOTICE_TITLE and note.get("annotation_level") == "notice"]
        if len(said) != 1 or not chain._ENVIRONMENT.match(said[0]):
            return None, f"{name} reported no single environment"
        seen[name] = said[0]
    kinds = sorted(set(seen.values()))
    if len(kinds) != 1:
        return None, f"the jobs ran in {len(kinds)} environments: {', '.join(kinds)}"
    return kinds[0], "one environment"


def gather(api: Api, repo: str, fingerprint: str, *, now: datetime, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS,
           as_of: datetime | None = None, fingerprints: dict[str, str | None] | None = None) -> tuple[list[dict], dict]:
    """Every piece of chain evidence on main for these inputs, newest first, and what was looked at."""
    since = now - timedelta(days=max_age_days)
    runs: list[Mapping[str, Any]] = []
    for workflow in WORKFLOWS:
        body = api(f"repos/{repo}/actions/workflows/{workflow}/runs?branch=main&per_page={MAX_RUNS}&created=%3E%3D{_stamp(since)}")
        listed = body.get("workflow_runs") if isinstance(body, Mapping) else None
        if not isinstance(listed, list):
            raise AuthorityError(f"the runs of {workflow} did not come as a list")
        runs.extend(run for run in listed if isinstance(run, Mapping))
    runs.sort(key=lambda run: str(run.get("created_at")), reverse=True)
    fingerprints = {} if fingerprints is None else fingerprints
    evidence: list[dict] = []
    looked = {"runs_listed": len(runs), "runs_read": 0, "same_inputs": 0}
    newest_created: datetime | None = None
    for run in runs[:MAX_RUNS]:
        created = _time(run.get("created_at"), "a run's creation time")
        if as_of is not None and created > as_of:
            continue
        if newest_created is not None and created < newest_created - OVERLAP:
            break
        if run.get("event") not in EVENTS or run.get("head_branch") != "main" or (run.get("head_repository") or {}).get("full_name") != repo:
            continue
        if not str(run.get("path", "")).endswith(tuple(f"/{workflow}" for workflow in WORKFLOWS)):
            continue
        sha = str(run.get("head_sha"))
        looked["runs_read"] += 1
        if sha not in fingerprints:
            fingerprints[sha] = fingerprint_of_commit(api, repo, sha)
        if fingerprints[sha] is None or fingerprints[sha] != fingerprint:
            continue
        looked["same_inputs"] += 1
        for attempt in range(1, int(run.get("run_attempt") or 1) + 1):
            body = api(f"repos/{repo}/actions/runs/{run['id']}/attempts/{attempt}/jobs?per_page=100")
            jobs = body.get("jobs") if isinstance(body, Mapping) else None
            if not isinstance(jobs, list):
                raise AuthorityError(f"the jobs of run {run.get('id')} attempt {attempt} did not come as a list")
            if as_of is not None:
                jobs = [job for job in jobs if job.get("completed_at") and _time(job["completed_at"], "a job's end") <= as_of]
            found = classify(jobs, attempt)
            if found["state"] == "none" or not found.get("at"):
                continue
            evidence.append({**found, "run_id": run["id"], "run_attempt": attempt, "git_sha": sha, "event": run.get("event"), "workflow": str(run.get("path")).rsplit("/", 1)[-1], "created_at": run.get("created_at")})
            if newest_created is None or created > newest_created:
                newest_created = created
    evidence.sort(key=lambda item: (str(item["at"]), int(item["run_id"]), int(item["run_attempt"])), reverse=True)
    return evidence, looked


def on_main(api: Api, repo: str, sha: str) -> bool:
    """Is the commit main's tip or behind it? A run that says "main" proves nothing about its commit."""
    body = api(f"repos/{repo}/compare/{sha}...main")
    return isinstance(body, Mapping) and body.get("status") in ("ahead", "identical")


def decide(api: Api, repo: str, fingerprint: str, environment: str | None, *, now: datetime, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS,
           as_of: datetime | None = None, fingerprints: dict[str, str | None] | None = None) -> dict:
    """May a green chain run on main stand in for these inputs in this environment?

    ``environment=None`` leaves the environment unjudged. It is for looking
    back over runs from before the jobs reported one, never for a decision.
    """
    report: dict[str, Any] = {"schema": SCHEMA, "chain_fingerprint": fingerprint, "environment": environment, "reuse": False, "rule": None, "source": None, "newest": "none"}
    try:
        evidence, looked = gather(api, repo, fingerprint, now=now, max_age_days=max_age_days, as_of=as_of, fingerprints=fingerprints)
        report["looked"] = looked
        if not evidence:
            report["rule"] = "none"
            return report
        newest = evidence[0]
        report["newest"] = newest["state"]
        report["source"] = {key: newest[key] for key in ("run_id", "run_attempt", "git_sha", "event", "workflow", "at", "why")}
        if newest["state"] == "red":
            report["rule"] = "red"
            return report
        if (as_of or now) - _time(newest["at"], "the evidence's time") > timedelta(days=max_age_days):
            report["rule"] = "age"
            return report
        if not on_main(api, repo, newest["git_sha"]):
            report["rule"] = "ref"
            return report
        if environment is not None:
            ran_in, why = environment_of(api, repo, newest["job_ids"])
            report["source"]["environment"] = ran_in
            if ran_in != environment:
                report["rule"] = "environment"
                report["source"]["why"] = why if ran_in is None else f"the chain ran in {ran_in}"
                return report
        report["reuse"] = True
        return report
    except AuthorityError as exc:
        report.update(reuse=False, rule="unreadable", newest="unknown", error=str(exc)[:300])
        return report


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("decide")
    one.add_argument("sha", nargs="?", default="HEAD")
    one.add_argument("--environment", required=True)
    one.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    one.add_argument("--max-age-days", type=int, default=chain.DEFAULT_MAX_AGE_DAYS)
    two = sub.add_parser("fingerprint-of")
    two.add_argument("sha")
    two.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not args.repo or args.repo.count("/") != 1:
        print("--repo owner/name is needed (or GITHUB_REPOSITORY)", file=sys.stderr)
        return 2
    if args.command == "fingerprint-of":
        try:
            found = fingerprint_of_commit(gh_api, args.repo, args.sha)
        except AuthorityError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(found or "none")
        return 0 if found else 1
    if not chain._ENVIRONMENT.match(args.environment) or not 1 <= args.max_age_days <= 90:
        print("--environment must be a plain key and --max-age-days 1 to 90", file=sys.stderr)
        return 2
    try:
        fingerprint = chain.compute(ROOT, args.sha)["chain_fingerprint"]
    except chain.ChainError as exc:
        print(json.dumps({"schema": SCHEMA, "reuse": False, "rule": "unreadable", "newest": "unknown", "error": str(exc)[:300]}, indent=2, sort_keys=True))
        return 0
    print(json.dumps(decide(gh_api, args.repo, fingerprint, args.environment, now=datetime.now(timezone.utc), max_age_days=args.max_age_days), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
