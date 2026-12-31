#!/usr/bin/env python3
"""Who may vouch for the Stage B chain: GitHub's own run history (ADR-SYS-005, draft).

A commit may skip the Stage B chain when the chain has already run, in full
and green, on ``main`` for byte-identical chain inputs. Until 31/12/2026 that
was decided from a record in the Actions cache which said of itself where it
came from, when, and from which attempt. Review 6562614488 showed five ways in
which such a record can say more than was measured.

This tool keeps no record. Every fact it uses is read at the moment of the
decision, and a yes needs every one of them (review 6573711101):

* **The whole history.** Every run of every workflow that calls the chain
  (``SOURCES``) is listed as far back as a run can still matter: the age a
  green may have, plus the 30 days in which GitHub lets a run be started
  again, plus a day. The listing is read page by page and must add up to the
  count GitHub gives. A history that cannot be shown whole is a no.
* **Which inputs.** The chain fingerprint of the commit being qualified is
  compared with the fingerprint of the commit each run was made for, computed
  here from that commit's tree. Nothing a run or a file says about its own
  fingerprint is believed.
* **What ran.** For each attempt of each such run, GitHub's list of jobs and
  steps says whether the nine chain jobs ran and how they ended.

  - *green*: a finished first attempt of the qualification workflow on main,
    all nine jobs green in it, the admission prefix and the admission chain
    run in it (not taken from a cache), every shard's own step green;
  - *red*: in any attempt of any source, finished or not, a shard red, or the
    admission chain red behind a green prefix;
  - *pending*: an attempt that has not finished and shows no red. It is not
    evidence, and it is named in the answer;
  - anything else is no evidence. A red prefix is product code, not the chain.

* **Which is newest.** A green stands only when every red ended clearly
  before that green began. A red that ended later, or has not ended, decides
  (``red``). A red that overlaps the green, or two greens ending in the same
  second, leave the order open (``unsettled``). Open is a no.
* **Where and in what.** The green's commit must be on main, and each of its
  nine jobs must have reported, once, the environment of the runner that asks.
* **Nothing moved meanwhile.** The history is listed again at the end. A run
  that appeared, was started again or changed state while it was read is a no.

A started-again run can end a reuse (its red counts) but cannot begin one (only
a first attempt is green). Nothing can be written that makes old evidence new.

Usage::

    python scripts/stage_b_authority.py decide --environment <key> [<sha>]
    python scripts/stage_b_authority.py accept --fingerprint <f> --environment <key> [<file>]
    python scripts/stage_b_authority.py look-back --as-of <UTC> [<sha>]   # never a verdict
    python scripts/stage_b_authority.py fingerprint-of <sha>              # via the API

``decide`` prints one JSON object and exits 0 whatever happened: "no" is an
answer, and so is every answer GitHub gave that could not be used. ``accept``
is the only reader a workflow or the landing tool may use: it prints ``true``
for a whole, fresh yes for exactly these inputs and this environment, and
``false`` for everything else. Both exit 2 only when called wrongly. Read-only.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, NamedTuple

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_b_chain as chain  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "kaliv-stage-b-chain-authority/v2"
LOOK_BACK_SCHEMA = "kaliv-stage-b-chain-look-back/v1"


class Source(NamedTuple):
    """One workflow that calls the Stage B chain, and what its runs may show."""

    workflow: str  # file name under .github/workflows
    caller: str  # GitHub names the chain's jobs "<caller> / <job>"
    branch: str | None  # the listing's branch filter; None reads every ref
    green: bool  # may a green run of it stand in? A red one always counts.


#: Every workflow that calls the chain. tests/workflow_stage_b_authority.py
#: holds this list against the workflow files: a new caller fails there until
#: it is named here.
SOURCES: tuple[Source, ...] = (
    Source("exact-head-qualification.yml", "stage-b-slices", "main", True),
    Source("ci.yml", "test / stage-b-slices", "main", False),
    Source("agent3-full-diagnostics.yml", "stage-b-slices", "main", False),
    Source("build-and-release.yml", "server-tests / stage-b-slices", None, False),
)
GREEN_EVENTS: tuple[str, ...] = ("push", "workflow_dispatch")
PREFIX_STEP = "Run Stage-B admission prefix"
CHAIN_STEP = "Run Stage-B admission chain and publish canonical cache root"
SHARD_STEP = "Run bounded Stage-B shard"
ENVIRONMENT_NOTICE_TITLE = "stage-b-environment"
ACTIONS_APP_ID = 15368
RED = ("failure", "timed_out")
#: GitHub lets a run be started again for 30 days after it was first made
#: ("Re-running workflows and jobs"). A run older than the age a green may
#: have plus this, plus a day for the attempt to end, cannot hold anything
#: newer than a green that is still young enough.
RERUN_DAYS = 30
MARGIN_DAYS = 1
PAGE = 100
#: "This endpoint will return up to 1,000 results for each search" when the
#: listing is filtered. A count at the cap may be a count that was cut.
LIST_CAP = 1000
#: One decision may not use up the token every other step shares.
MAX_API_CALLS = 400
#: A red and a green closer than this are not told apart by their times.
ORDER_MARGIN = timedelta(minutes=2)
#: How old a yes may be when something is landed on it.
LANDING_WINDOW = timedelta(minutes=10)
MAX_AGE_DAYS = (1, 30)

Api = Callable[[str], Any]
_OID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_REPO = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


class AuthorityError(RuntimeError):
    """GitHub did not give a usable answer. Nothing is concluded from it."""


class Incomplete(AuthorityError):
    """The history could not be shown to be whole."""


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


# ------------------------------------------------- answers, at the boundary ---
def _object(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise AuthorityError(f"{what} did not come as an object")
    return value


def _array(value: object, what: str) -> list:
    if not isinstance(value, list):
        raise AuthorityError(f"{what} did not come as a list")
    return value


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise AuthorityError(f"{what} is not text: {value!r}")
    return value


def _maybe_text(value: object, what: str) -> str | None:
    return None if value is None else _text(value, what)


def _number(value: object, what: str, least: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise AuthorityError(f"{what} is not a number from {least}: {value!r}")
    return value


def _oid(value: object, what: str) -> str:
    if not isinstance(value, str) or not _OID.match(value):
        raise AuthorityError(f"{what} is not an object id: {value!r}")
    return value


def _time(value: object, what: str) -> datetime:
    try:
        return datetime.strptime(_text(value, what), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise AuthorityError(f"{what} is not a UTC time: {value!r}") from exc


def _maybe_time(value: object, what: str) -> datetime | None:
    return None if value is None else _time(value, what)


def _stamp(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pages(api: Api, base: str, key: str, what: str) -> list:
    """Every entry of a counted listing, or an error: never a part of it."""
    joint = "&" if "?" in base else "?"
    entries: list = []
    total = None
    page = 0
    while total is None or len(entries) < total:
        page += 1
        body = _object(api(f"{base}{joint}per_page={PAGE}&page={page}"), what)
        count = _number(body.get("total_count"), f"the count of {what}", 0)
        if total is None:
            total = count
            if total >= LIST_CAP:
                raise Incomplete(f"{what}: {total} entries, and a listing holds at most {LIST_CAP}")
        elif count != total:
            raise Incomplete(f"{what} changed while it was read")
        more = _array(body.get(key), what)
        if not more and len(entries) < total:
            raise Incomplete(f"{what}: {len(entries)} of {total} came")
        entries.extend(more)
    if len(entries) != total:
        raise Incomplete(f"{what}: {len(entries)} came, {total} counted")
    return entries


# ------------------------------------------------------------ fingerprint ---
def _tree_from_api(api: Api, repo: str, sha: str) -> list[tuple[str, str, str]]:
    tree = _object(api(f"repos/{repo}/git/trees/{sha}?recursive=1"), f"the tree of {sha}")
    listed = _array(tree.get("tree"), f"the tree of {sha}")
    if tree.get("truncated") is not False:
        raise AuthorityError(f"GitHub cut the tree of {sha} short")
    entries: list[tuple[str, str, str]] = []
    for entry in listed:
        entry = _object(entry, f"an entry in the tree of {sha}")
        kind = entry.get("type")
        if kind == "tree":
            continue
        if kind not in ("blob", "commit"):
            raise AuthorityError(f"unexpected entry in the tree of {sha}: {kind!r}")
        entries.append((_text(entry.get("path"), "a path"), _text(entry.get("mode"), "a mode"), _oid(entry.get("sha"), "an object id")))
    if len({path for path, _mode, _obj in entries}) != len(entries):
        raise AuthorityError(f"the tree of {sha} lists a path twice")
    return entries  # in GitHub's order: stage_b_chain.select_entries sorts, for both ways of reading


class Inputs:
    """Chain fingerprints of commits: from git objects in this clone where they are, else from GitHub.

    Both ways give ``(path, mode, object id)`` to the same selection, which
    sorts them, and the same hash as ``stage_b_chain.compute``; tests hold the
    three against each other. The input list is the one committed in that
    commit, and its bytes are checked against the object id the tree gives. A
    commit without a usable list has no fingerprint (None): its inputs are not
    these. An answer that did not come whole is an error, never None.

    Git objects are named by their content, so a clone cannot hold another
    tree under a commit's id, except through a replace ref. Those are switched
    off for every git call this process makes.
    """

    def __init__(self, api: Api, repo: str, root: Path | None = None, known: dict[str, str | None] | None = None) -> None:
        os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
        self.api, self.repo, self.root = api, repo, root
        self.known: dict[str, str | None] = {} if known is None else known
        self.lists: dict[str, bytes] = {}
        self.local = self.remote = 0

    def of(self, sha: str) -> str | None:
        if sha not in self.known:
            self.known[sha] = self._compute(sha)
        return self.known[sha]

    def _entries(self, sha: str) -> list[tuple[str, str, str]]:
        if self.root is not None:
            try:
                entries = chain.rf.tracked_entries(self.root, sha)
                self.local += 1
                return entries
            except chain.rf.FingerprintError:
                pass  # not in this clone: ask GitHub
        self.remote += 1
        return _tree_from_api(self.api, self.repo, sha)

    def _blob(self, oid: str) -> bytes:
        if oid not in self.lists:
            data = None
            if self.root is not None:
                code, raw = chain._git_bytes(self.root, "cat-file", "blob", oid)
                if code == 0 and chain._blob_id(raw, oid) == oid:
                    data = raw
            if data is None:
                blob = _object(self.api(f"repos/{self.repo}/git/blobs/{oid}"), f"blob {oid}")
                if blob.get("encoding") != "base64":
                    raise AuthorityError(f"blob {oid} did not come as base64")
                try:
                    data = base64.b64decode(_text(blob.get("content"), f"blob {oid}"), validate=False)
                except (binascii.Error, ValueError) as exc:
                    raise AuthorityError(f"blob {oid} is not base64") from exc
                if chain._blob_id(data, oid) != oid:
                    raise AuthorityError(f"blob {oid} came with other bytes than its id names")
            self.lists[oid] = data
        return self.lists[oid]

    def _compute(self, sha: str) -> str | None:
        entries = self._entries(sha)
        listed = [(mode, obj) for path, mode, obj in entries if path == chain.INPUTS_FILE]
        if not listed or listed[0][0] not in chain.REGULAR_FILE_MODES:
            return None
        raw = self._blob(listed[0][1])  # outside the try: a list that did not come is an error, not "no list"
        try:
            selected = chain.select_entries(entries, sha, chain.parse_inputs(raw.decode("utf-8")))
        except (UnicodeDecodeError, chain.ChainError):
            return None
        return chain._fingerprint_of(selected)


def fingerprint_of_commit(api: Api, repo: str, sha: str) -> str | None:
    """The chain fingerprint of a commit, from its tree as GitHub holds it."""
    return Inputs(api, repo).of(_oid(sha, "the commit"))


# ---------------------------------------------------------------- history ---
def _run(entry: object, source: Source) -> dict:
    entry = _object(entry, "a run")
    home = entry.get("head_repository")
    if _text(entry.get("path"), "a run's workflow") != f".github/workflows/{source.workflow}":
        raise AuthorityError(f"a run of {entry.get('path')!r} came in the listing of {source.workflow}")
    run = {
        "id": _number(entry.get("id"), "a run's id"),
        "run_attempt": _number(entry.get("run_attempt"), "a run's attempt"),
        "status": _text(entry.get("status"), "a run's status"),
        "conclusion": _maybe_text(entry.get("conclusion"), "a run's conclusion"),
        "event": _text(entry.get("event"), "a run's event"),
        "head_branch": _maybe_text(entry.get("head_branch"), "a run's branch"),
        "head_sha": _oid(entry.get("head_sha"), "a run's commit"),
        "created_at": _time(entry.get("created_at"), "a run's creation"),
        "home": None if home is None else _text(_object(home, "a run's repository").get("full_name"), "a run's repository"),
        "workflow": source.workflow,
    }
    return run


def list_history(api: Api, repo: str, since: datetime) -> dict[str, list[dict]]:
    """Every run of every source created since then, whole, or an error."""
    listed: dict[str, list[dict]] = {}
    for source in SOURCES:
        base = f"repos/{repo}/actions/workflows/{source.workflow}/runs?created=%3E%3D{_stamp(since)}" + (f"&branch={source.branch}" if source.branch else "")
        runs = [_run(entry, source) for entry in _pages(api, base, "workflow_runs", f"the runs of {source.workflow}")]
        if len({run["id"] for run in runs}) != len(runs):
            raise Incomplete(f"the runs of {source.workflow} came with one run twice")
        listed[source.workflow] = runs
    return listed


def _marks(listed: Mapping[str, list[dict]]) -> dict[int, tuple]:
    return {run["id"]: (run["run_attempt"], run["status"], run["conclusion"]) for runs in listed.values() for run in runs}


def _job(entry: object, run: Mapping[str, Any]) -> dict:
    entry = _object(entry, "a job")
    if entry.get("run_id") != run["id"] or entry.get("head_sha") != run["head_sha"]:
        raise AuthorityError(f"a job of another run or commit came with run {run['id']}")
    steps = []
    for step in _array(entry.get("steps") or [], "a job's steps"):
        step = _object(step, "a step")
        steps.append({"name": _text(step.get("name"), "a step's name"), "conclusion": _maybe_text(step.get("conclusion"), "a step's conclusion"), "completed_at": _maybe_time(step.get("completed_at"), "a step's end")})
    job = {
        "id": _number(entry.get("id"), "a job's id"),
        "name": _text(entry.get("name"), "a job's name"),
        "run_attempt": _number(entry.get("run_attempt"), "a job's attempt"),
        "status": _text(entry.get("status"), "a job's status"),
        "conclusion": _maybe_text(entry.get("conclusion"), "a job's conclusion"),
        "started_at": _maybe_time(entry.get("started_at"), "a job's start"),
        "completed_at": _maybe_time(entry.get("completed_at"), "a job's end"),
        "steps": steps,
    }
    if (job["status"] == "completed") != (job["conclusion"] is not None and job["completed_at"] is not None):
        raise AuthorityError(f"job {job['id']} is {job['status']} with conclusion {job['conclusion']!r}")
    return job


def jobs_of(api: Api, repo: str, run: Mapping[str, Any], attempt: int) -> list[dict]:
    """Every job GitHub lists for one attempt of one run, whole, or an error."""
    what = f"the jobs of run {run['id']} attempt {attempt}"
    jobs = [_job(entry, run) for entry in _pages(api, f"repos/{repo}/actions/runs/{run['id']}/attempts/{attempt}/jobs", "jobs", what)]
    if len({job["id"] for job in jobs}) != len(jobs):
        raise Incomplete(f"{what} came with one job twice")
    if any(job["run_attempt"] > attempt for job in jobs):
        raise AuthorityError(f"{what} hold a job of a later attempt")
    return jobs


def _as_of(jobs: list[dict], attempt: int, when: datetime) -> tuple[list[dict], bool, bool]:
    """The jobs as they stood at an earlier moment, whether the attempt had begun, and whether it had ended."""
    mine = [job for job in jobs if job["run_attempt"] == attempt]
    begun = any(job["started_at"] is not None and job["started_at"] <= when for job in mine)
    then = []
    for job in jobs:
        if job["completed_at"] is not None and job["completed_at"] <= when:
            then.append(job)
        elif job["started_at"] is not None and job["started_at"] <= when:
            steps = [step if step["completed_at"] is not None and step["completed_at"] <= when else dict(step, conclusion=None, completed_at=None) for step in job["steps"]]
            then.append(dict(job, status="in_progress", conclusion=None, completed_at=None, steps=steps))
    ended = begun and all(job["completed_at"] is not None and job["completed_at"] <= when for job in mine)
    return then, begun, ended


# --------------------------------------------------------------- evidence ---
def _step(job: Mapping[str, Any], name: str) -> str | None:
    hits = [step["conclusion"] for step in job["steps"] if step["name"] == name]
    return hits[0] if len(hits) == 1 else None


def classify(jobs: Iterable[Mapping[str, Any]], attempt: int, *, caller: str, finished: bool) -> dict:
    """What one attempt of one run shows about the chain: green, red, pending or nothing.

    ``jobs`` are jobs as ``jobs_of`` gives them. ``finished`` says whether the
    attempt has ended. A red has no end (None) until its attempt has one: an
    unfinished red is newer than everything. The environment is not judged
    here: a green still has to show one for all nine jobs (``environment_of``).
    """
    ran: dict[str, Mapping[str, Any]] = {}
    for job in jobs:
        prefix, _, name = job["name"].rpartition(" / ")
        if name not in chain.REQUIRED_CHAIN_JOBS:
            continue
        if prefix != caller:
            raise AuthorityError(f"a chain job came under another name than {caller!r}: {job['name']!r}")
        if job["run_attempt"] != attempt:
            continue  # carried over from an earlier attempt: it did not run in this one
        if name in ran:
            raise AuthorityError(f"{job['name']} is listed twice in attempt {attempt}")
        ran[name] = job
    still = sorted(name for name, job in ran.items() if job["status"] != "completed")
    if finished and still:
        raise AuthorityError(f"the attempt has ended, and {still[0]} has not")
    began = [job["started_at"] for job in ran.values() if job["started_at"] is not None]
    ended = [job["completed_at"] for job in ran.values() if job["completed_at"] is not None]
    admission = ran.get("stage-b-admission")
    prefix_step = _step(admission, PREFIX_STEP) if admission else None
    red = sorted(name for name, job in ran.items() if name != "stage-b-admission" and job["conclusion"] in RED)
    if admission is not None and prefix_step == "success" and _step(admission, CHAIN_STEP) in RED:
        red.insert(0, "stage-b-admission")
    if red:
        return {"state": "red", "why": f"{', '.join(red)} red", "start": min(began, default=None), "end": max(ended) if finished and ended else None}
    if not finished:
        return {"state": "pending", "why": "the attempt has not finished"}
    missing = [name for name in chain.REQUIRED_CHAIN_JOBS if name not in ran]
    if missing:
        return {"state": "none", "why": f"{missing[0]} did not run in this attempt"}
    not_green = [name for name in chain.REQUIRED_CHAIN_JOBS if ran[name]["conclusion"] != "success"]
    if not_green:
        return {"state": "none", "why": f"{not_green[0]} is {ran[not_green[0]]['conclusion']}"}
    if prefix_step != "success" or _step(admission, CHAIN_STEP) != "success":
        return {"state": "none", "why": "the admission prefix or chain did not run in this job (taken from a cache)"}
    lazy = [name for name in chain.REQUIRED_CHAIN_JOBS[1:] if _step(ran[name], SHARD_STEP) != "success"]
    if lazy:
        return {"state": "none", "why": f"{lazy[0]} did not run its shard step"}
    if attempt != 1:
        return {"state": "none", "why": "green, but not in the first attempt"}
    if len(began) != len(ran) or min(began) > max(ended):
        raise AuthorityError("a green chain job has no usable start and end")
    return {"state": "green", "why": "nine jobs green in the first attempt", "start": min(began), "end": max(ended), "job_ids": {name: ran[name]["id"] for name in chain.REQUIRED_CHAIN_JOBS}}


def survey(api: Api, repo: str, fingerprint: str, listed: Mapping[str, list[dict]], inputs: Inputs, *, as_of: datetime | None = None) -> tuple[list[dict], list[dict], dict]:
    """Every piece of chain evidence for these inputs, the attempts still open, and what was looked at."""
    evidence: list[dict] = []
    pending: list[dict] = []
    looked = {"listed": {name: len(runs) for name, runs in listed.items()}, "ours": 0, "same_inputs": 0, "attempts_read": 0}
    for source in SOURCES:
        for run in listed[source.workflow]:
            if run["home"] != repo or (as_of is not None and run["created_at"] > as_of):
                continue  # another repository's run (a fork's branch can be called main), or not yet made
            looked["ours"] += 1
            if inputs.of(run["head_sha"]) != fingerprint:
                continue
            looked["same_inputs"] += 1
            for attempt in range(1, run["run_attempt"] + 1):
                jobs = jobs_of(api, repo, run, attempt)
                finished = attempt < run["run_attempt"] or run["status"] == "completed"
                if as_of is not None:
                    jobs, begun, finished = _as_of(jobs, attempt, as_of)
                    if not begun and attempt > 1:
                        break
                looked["attempts_read"] += 1
                found = classify(jobs, attempt, caller=source.caller, finished=finished)
                where = {"run_id": run["id"], "run_attempt": attempt, "workflow": source.workflow}
                if found["state"] == "pending":
                    pending.append(where)
                elif found["state"] == "red" or (found["state"] == "green" and source.green and run["event"] in GREEN_EVENTS and run["head_branch"] == "main"):
                    evidence.append({**found, **where, "git_sha": run["head_sha"], "event": run["event"], "caller": source.caller})
    return evidence, pending, looked


def weigh(evidence: Iterable[Mapping[str, Any]], *, now: datetime, max_age_days: int) -> tuple[str | None, str, Mapping[str, Any] | None, str]:
    """The rule that says no (None: a green stands), what the newest evidence is, the evidence that decided, and why."""
    evidence = list(evidence)
    for item in evidence:
        if any(moment is not None and moment > now + chain.CLOCK_SKEW for moment in (item.get("start"), item.get("end"))):
            raise AuthorityError(f"run {item['run_id']} has a time that has not been yet")
    greens = sorted((item for item in evidence if item["state"] == "green"), key=lambda item: item["end"], reverse=True)
    reds = sorted((item for item in evidence if item["state"] == "red"), key=lambda item: (item["end"] is None, item["end"] or now), reverse=True)
    if not greens:
        return ("red", "red", reds[0], reds[0]["why"]) if reds else ("none", "none", None, "no chain run on main for these inputs")
    top = greens[0]
    if reds and (reds[0]["end"] is None or reds[0]["end"] > top["end"]):
        return "red", "red", reds[0], reds[0]["why"]
    if len(greens) > 1 and greens[1]["end"] == top["end"]:
        return "unsettled", "green", top, f"run {greens[1]['run_id']} ended green in the same second"
    for red in reds:
        if red["end"] + ORDER_MARGIN >= top["start"]:
            return "unsettled", "green", top, f"red run {red['run_id']} attempt {red['run_attempt']} had not clearly ended when this one began"
    if now - top["end"] > timedelta(days=max_age_days):
        return "age", "green", top, f"older than {max_age_days} days"
    return None, "green", top, top["why"]


def on_main(api: Api, repo: str, sha: str) -> bool:
    """Is the commit main's tip or behind it? A run that says "main" proves nothing about its commit."""
    body = _object(api(f"repos/{repo}/compare/{sha}...main"), "the comparison with main")
    status = _text(body.get("status"), "the comparison's status")
    if status not in ("ahead", "behind", "identical", "diverged"):
        raise AuthorityError(f"the comparison with main says {status!r}")
    if _object(body.get("base_commit"), "the comparison's base").get("sha") != sha:
        raise AuthorityError("the comparison with main is of another commit")
    return status in ("ahead", "identical") and _object(body.get("merge_base_commit"), "the comparison's merge base").get("sha") == sha


def notices_of(api: Api, repo: str, job_id: int, *, run_id: int, git_sha: str, name: str) -> list[dict]:
    """Every annotation of one job, whole and bound to that job, or an error."""
    run = _object(api(f"repos/{repo}/check-runs/{job_id}"), f"the check run of {name}")
    if (run.get("id") != job_id or run.get("head_sha") != git_sha or run.get("name") != name or _object(run.get("app"), "the check run's app").get("id") != ACTIONS_APP_ID
            or not _text(run.get("details_url"), "the check run's address").endswith(f"/actions/runs/{run_id}/job/{job_id}")):
        raise AuthorityError(f"the check run of {name} is not that job's")
    if run.get("status") != "completed":
        raise AuthorityError(f"the check run of {name} has not ended")
    count = _number(_object(run.get("output"), "the check run's output").get("annotations_count"), f"the notice count of {name}", 0)
    notes: list[dict] = []
    page = 0
    while len(notes) < count:
        page += 1
        more = _array(api(f"repos/{repo}/check-runs/{job_id}/annotations?per_page={PAGE}&page={page}"), f"the notices of {name}")
        if not more:
            raise Incomplete(f"the notices of {name}: {len(notes)} of {count} came")
        for note in more:
            note = _object(note, "a notice")
            if not isinstance(note.get("message"), str):
                raise AuthorityError(f"a notice of {name} has no text")
            notes.append({"title": _maybe_text(note.get("title") or None, "a notice's title"), "level": _text(note.get("annotation_level"), "a notice's level"), "message": note["message"]})
    if len(notes) != count:
        raise Incomplete(f"the notices of {name}: {len(notes)} came, {count} counted")
    return notes


def environment_of(api: Api, repo: str, green: Mapping[str, Any]) -> tuple[str | None, str]:
    """The one environment all nine jobs of a green attempt reported, or None and why not."""
    seen: dict[str, str] = {}
    for name in chain.REQUIRED_CHAIN_JOBS:
        notes = notices_of(api, repo, green["job_ids"][name], run_id=green["run_id"], git_sha=green["git_sha"], name=f"{green['caller']} / {name}")
        said = [note["message"].strip() for note in notes if note["title"] == ENVIRONMENT_NOTICE_TITLE and note["level"] == "notice"]
        if len(said) != 1 or not chain._ENVIRONMENT.match(said[0]):
            return None, f"{name} reported no single environment"
        seen[name] = said[0]
    kinds = sorted(set(seen.values()))
    if len(kinds) != 1:
        return None, f"the jobs ran in {len(kinds)} environments: {', '.join(kinds)}"
    return kinds[0], "one environment"


# --------------------------------------------------------------- verdicts ---
class _Counted:
    def __init__(self, api: Api) -> None:
        self.api, self.calls = api, 0

    def __call__(self, path: str) -> Any:
        self.calls += 1
        if self.calls > MAX_API_CALLS:
            raise AuthorityError(f"more than {MAX_API_CALLS} calls for one decision")
        return self.api(path)


def _source(item: Mapping[str, Any] | None, why: str) -> dict | None:
    if item is None:
        return None
    return {**{key: item[key] for key in ("run_id", "run_attempt", "git_sha", "event", "workflow")}, "start": _stamp(item.get("start")), "end": _stamp(item.get("end")), "why": why}


def _since(now: datetime, max_age_days: int) -> datetime:
    return now - timedelta(days=max_age_days + RERUN_DAYS + MARGIN_DAYS)


def decide(api: Api, repo: str, fingerprint: str, environment: str, *, now: datetime, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS, root: Path | None = None) -> dict:
    """May a green chain run on main stand in for these inputs in this environment? Always an answer, never an exception."""
    report: dict[str, Any] = {"schema": SCHEMA, "chain_fingerprint": fingerprint, "environment": environment, "reuse": False, "rule": "unreadable", "newest": "unknown", "source": None, "pending": [],
                              "history": None, "read_at": _stamp(now), "error": None}
    counted = _Counted(api)
    try:
        if not isinstance(repo, str) or not _REPO.match(repo) or not isinstance(fingerprint, str) or not _HEX64.match(fingerprint):
            raise AuthorityError("called without a repository or a chain fingerprint")
        if not isinstance(environment, str) or not chain._ENVIRONMENT.match(environment):
            raise AuthorityError("called without the environment of the runner that asks")
        if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or not MAX_AGE_DAYS[0] <= max_age_days <= MAX_AGE_DAYS[1]:
            raise AuthorityError(f"the age limit must be {MAX_AGE_DAYS[0]} to {MAX_AGE_DAYS[1]} days")
        since = _since(now, max_age_days)
        inputs = Inputs(counted, repo, root)
        listed = list_history(counted, repo, since)
        evidence, pending, looked = survey(counted, repo, fingerprint, listed, inputs)
        rule, newest, decisive, why = weigh(evidence, now=now, max_age_days=max_age_days)
        report.update(newest=newest, source=_source(decisive, why), pending=pending)
        if rule is None and not on_main(counted, repo, decisive["git_sha"]):
            rule = "ref"
        if rule is None:
            ran_in, said = environment_of(counted, repo, decisive)
            report["source"]["environment"] = ran_in
            if ran_in != environment:
                rule = "environment"
                report["source"]["why"] = said if ran_in is None else f"the chain ran in {ran_in}"
        if rule is None:
            # Nothing may have moved while it was read: list again, and look once more at what was open.
            if _marks(list_history(counted, repo, since)) != _marks(listed):
                rule = "unsettled"
                report["source"]["why"] = "the history changed while it was read"
            for open_ in pending if rule is None else ():
                run = next(run for run in listed[open_["workflow"]] if run["id"] == open_["run_id"])
                again = classify(jobs_of(counted, repo, run, open_["run_attempt"]), open_["run_attempt"], caller=next(source.caller for source in SOURCES if source.workflow == open_["workflow"]), finished=False)
                if again["state"] == "red":
                    rule, report["newest"] = "red", "red"
                    report["source"] = {**open_, "git_sha": run["head_sha"], "event": run["event"], "start": _stamp(again["start"]), "end": None, "why": again["why"]}
                    break
        report["history"] = {"since": _stamp(since), "days": max_age_days + RERUN_DAYS + MARGIN_DAYS, **looked, "fingerprints_from_git": inputs.local, "fingerprints_from_api": inputs.remote, "api_calls": counted.calls}
        report.update(reuse=rule is None, rule=rule)
        return report
    except Incomplete as exc:
        report.update(reuse=False, rule="incomplete", newest="unknown", source=None, error=str(exc)[:300])
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the answer is no (D15.7)
        report.update(reuse=False, rule="unreadable", newest="unknown", source=None, error=f"{type(exc).__name__}: {exc}"[:300])
    return report


def look_back(api: Api, repo: str, fingerprint: str, *, as_of: datetime, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS, root: Path | None = None, known: dict[str, str | None] | None = None) -> dict:
    """What the history showed at an earlier moment. For measuring the rule on old runs, never for a decision.

    The environment is not judged, nothing is read twice, and today's main
    stands in for main as it was. The answer has another schema than a verdict
    and no ``reuse``: ``accept`` refuses it, and so does anything that reads
    ``reuse``.
    """
    report: dict[str, Any] = {"schema": LOOK_BACK_SCHEMA, "authoritative": False, "chain_fingerprint": fingerprint, "as_of": _stamp(as_of), "would_stand": False, "rule": "unreadable", "newest": "unknown", "source": None, "pending": []}
    try:
        inputs = Inputs(api, repo, root, known)
        evidence, pending, looked = survey(api, repo, fingerprint, list_history(api, repo, _since(as_of, max_age_days)), inputs, as_of=as_of)
        rule, newest, decisive, why = weigh(evidence, now=as_of, max_age_days=max_age_days)
        if rule is None and not on_main(api, repo, decisive["git_sha"]):
            rule = "ref"
        report.update(would_stand=rule is None, rule=rule, newest=newest, source=_source(decisive, why), pending=pending, history=looked)
    except Incomplete as exc:
        report.update(rule="incomplete", error=str(exc)[:300])
    except Exception as exc:  # noqa: BLE001
        report.update(rule="unreadable", error=f"{type(exc).__name__}: {exc}"[:300])
    return report


def accept(text: object, *, fingerprint: str, environment: str, now: datetime, window: timedelta = LANDING_WINDOW) -> tuple[bool, str]:
    """Is this text a whole, fresh yes for exactly these inputs and this environment? Anything else is a no."""
    try:
        said = json.loads(text) if isinstance(text, (str, bytes)) else None
        if not isinstance(said, dict):
            return False, "not a verdict"
        if said.get("schema") != SCHEMA:
            return False, "another schema"
        if said.get("reuse") is not True or said.get("rule") is not None or said.get("newest") != "green" or said.get("error") is not None:
            return False, f"the verdict says no ({said.get('rule')})"
        if said.get("chain_fingerprint") != fingerprint or not _HEX64.match(str(fingerprint)):
            return False, "a verdict for other inputs"
        if said.get("environment") != environment or not chain._ENVIRONMENT.match(str(environment)):
            return False, "a verdict for another environment"
        source, history = said.get("source"), said.get("history")
        if not isinstance(source, dict) or not isinstance(history, dict):
            return False, "a verdict without its source or its history"
        _number(source.get("run_id"), "the source's run")
        _oid(source.get("git_sha"), "the source's commit")
        _time(source.get("start"), "the source's start")
        _time(source.get("end"), "the source's end")
        _time(history.get("since"), "the history's start")
        if (source.get("run_attempt") != 1 or source.get("event") not in GREEN_EVENTS or source.get("environment") != environment
                or source.get("workflow") not in [item.workflow for item in SOURCES if item.green]):
            return False, "a verdict whose source may not stand in"
        age = now - _time(said.get("read_at"), "the verdict's time")
        if not -chain.CLOCK_SKEW <= age <= window:
            return False, f"the verdict is {int(age.total_seconds())} seconds old"
        return True, "a whole, fresh yes"
    except Exception as exc:  # noqa: BLE001
        return False, f"not a usable verdict: {exc}"[:200]


def main(argv: Iterable[str] | None = None, *, api: Api | None = None, root: Path | None = None, now: datetime | None = None) -> int:
    api = gh_api if api is None else api
    root = ROOT if root is None else root
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("decide")
    one.add_argument("sha", nargs="?", default="HEAD")
    one.add_argument("--environment", required=True)
    one.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    one.add_argument("--max-age-days", type=int, default=chain.DEFAULT_MAX_AGE_DAYS)
    two = sub.add_parser("accept")
    two.add_argument("file", nargs="?", default="-")
    two.add_argument("--fingerprint", required=True)
    two.add_argument("--environment", required=True)
    two.add_argument("--window-minutes", type=int, default=int(LANDING_WINDOW.total_seconds() // 60))
    three = sub.add_parser("look-back")
    three.add_argument("sha", nargs="?", default="HEAD")
    three.add_argument("--as-of", required=True)
    three.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    three.add_argument("--max-age-days", type=int, default=chain.DEFAULT_MAX_AGE_DAYS)
    four = sub.add_parser("fingerprint-of")
    four.add_argument("sha")
    four.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(list(argv) if argv is not None else None)
    now = datetime.now(timezone.utc).replace(microsecond=0) if now is None else now
    if args.command == "accept":
        if not _HEX64.match(args.fingerprint) or not chain._ENVIRONMENT.match(args.environment) or not 1 <= args.window_minutes <= 60:
            print("--fingerprint must be 64 hex digits, --environment a plain key and --window-minutes 1 to 60", file=sys.stderr)
            return 2
        try:
            text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            text = None
            print(f"the verdict could not be read: {exc}", file=sys.stderr)
        ok, why = accept(text, fingerprint=args.fingerprint, environment=args.environment, now=now, window=timedelta(minutes=args.window_minutes))
        print(why, file=sys.stderr)
        print("true" if ok else "false")
        return 0
    if not _REPO.match(args.repo):
        print("--repo owner/name is needed (or GITHUB_REPOSITORY)", file=sys.stderr)
        return 2
    if args.command == "fingerprint-of":
        try:
            found = fingerprint_of_commit(api, args.repo, args.sha)
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            return 1
        print(found or "none")
        return 0 if found else 1
    if not MAX_AGE_DAYS[0] <= args.max_age_days <= MAX_AGE_DAYS[1]:
        print(f"--max-age-days must be {MAX_AGE_DAYS[0]} to {MAX_AGE_DAYS[1]}", file=sys.stderr)
        return 2
    if args.command == "look-back":
        try:
            as_of = _time(args.as_of, "--as-of")
        except AuthorityError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            said = look_back(api, args.repo, chain.compute(root, args.sha)["chain_fingerprint"], as_of=as_of, max_age_days=args.max_age_days, root=root)
        except Exception as exc:  # noqa: BLE001
            said = {"schema": LOOK_BACK_SCHEMA, "authoritative": False, "would_stand": False, "rule": "unreadable", "error": f"{type(exc).__name__}: {exc}"[:300]}
        print(json.dumps(said, indent=2, sort_keys=True))
        return 0
    if not chain._ENVIRONMENT.match(args.environment):
        print("--environment must be a plain key", file=sys.stderr)
        return 2
    try:
        said = decide(api, args.repo, chain.compute(root, args.sha)["chain_fingerprint"], args.environment, now=now, max_age_days=args.max_age_days, root=root)
    except Exception as exc:  # noqa: BLE001 - also when this commit's own fingerprint cannot be made
        said = {"schema": SCHEMA, "chain_fingerprint": None, "environment": args.environment, "reuse": False, "rule": "unreadable", "newest": "unknown", "source": None, "pending": [], "history": None,
                "read_at": _stamp(now), "error": f"{type(exc).__name__}: {exc}"[:300]}
    print(json.dumps(said, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
