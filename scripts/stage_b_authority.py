#!/usr/bin/env python3
"""Who may vouch for the Stage B chain: GitHub's own run history (ADR-SYS-005, draft).

A commit may skip the Stage B chain when the chain has already run, in full
and green, on ``main`` for byte-identical chain inputs. Until 31/12/2026 that
was decided from a record in the Actions cache which said of itself where it
came from, when, and from which attempt. Review 6562614488 showed five ways in
which such a record can say more than was measured.

This tool keeps no record. Every fact it uses is read at the moment of the
decision, and a yes needs every one of them (reviews 6573711101, 6574597588,
6577070441):

* **Which commits.** Main's whole first-parent line is read from git objects
  in the job's own clone, back to the first commit, and its tip must be
  GitHub's main right now. Every commit on it whose chain fingerprint is the
  asked one is found there. Nothing a run or a file says about its own
  fingerprint is believed. That line is main's history as it stands, not a
  log of every commit the ref has pointed at: a commit that a rewrite of main
  removed is not on it, and its runs are not read (ADR D15.9, the limits).
* **Which runs.** For each such commit GitHub lists every run it has, however
  old the run, whenever it ran and whatever ref it names (a release build
  names a tag): no span of time is assumed. A listing must add up to the
  count GitHub gives. Each workflow's recent runs are listed the other way,
  and the two listings are held to one contract: a run both can show is in
  both, and both say the same of it in every fact a decision rests on
  (``RUN_FACTS``); a run only its commit's listing can show is read by
  itself too. A run says itself whether it calls the chain: one that
  does, in a workflow that is not a known caller, is never passed by. A
  history that cannot be shown whole is a no. A run for a commit that main's
  line does not hold is not evidence, green or red.
* **What ran.** For each attempt, GitHub's list of jobs and steps:

  - *green*: a finished first attempt of the qualification workflow on main,
    all nine chain jobs green in it, the admission prefix and the admission
    chain run in it (not taken from a cache), every shard's own step green;
  - *red*: in any attempt of any source, finished or not: a shard job red, a
    shard's own step red or broken off while it ran, or the admission chain
    red or broken off behind a green prefix. What a step has shown counts at
    once, whatever its job says later;
  - *pending*: an attempt that has not finished and shows no red;
  - anything else is no evidence. A red prefix is product code, not the chain.

* **Which is newest.** A green stands only when every red ended clearly
  before that green began. A red that ended later, or has not ended, decides
  (``red``). A red that overlaps the green, or two greens ending in the same
  second, leave the order open (``unsettled``). An attempt for the same
  inputs that has not finished is a no as well (``pending``; ADR Q19).
* **Whose times.** The times are the chain jobs' own, under one contract
  (``_usable_times``, ADR D15.15): a job that began ended no earlier than it
  began, its steps lie inside it, it did not begin before its run was made or
  end after an ended run last changed, and nothing lies in the future. A job
  that breaks it makes the answer unreadable. A job that never began (skipped,
  or cancelled before its first step) carries times in no order, as GitHub
  lists them; only the latest of them is read.
* **Where and in what.** The green's commit must be on main, and each of its
  nine jobs must have reported, once, the environment of the runner that asks.
* **Nothing moved meanwhile.** Main and every listing are read again at the
  end, and every run is held to every one of its facts. Anything that differs
  is a no.

A started-again run can end a reuse (its red counts) but cannot begin one (only
a first attempt is green). Nothing can be written that makes old evidence new.

Usage::

    python scripts/stage_b_authority.py decide --environment <key> [<sha>]
    python scripts/stage_b_authority.py accept --fingerprint <f> --environment <key> [<file>]
    python scripts/stage_b_authority.py look-back --as-of <UTC> [<sha>]   # never a verdict
    python scripts/stage_b_authority.py fingerprint-of <sha>              # via the API
    python scripts/stage_b_authority.py ask --environment <key> [--outputs <file>] [<sha>]   # the wiring: decide, then accept
    python scripts/stage_b_authority.py shadow --lookup <word> --rule <rule> --actual <result> \\
        [--asked-in <key> --run-id <n> --run-attempt <n> --sha <sha>]

``decide`` prints one JSON object and exits 0 whatever happened: "no" is an
answer, and so is every answer GitHub gave that could not be used. ``accept``
is the only reader a workflow or the landing tool may use: it prints ``true``
for a whole, fresh yes for exactly these inputs and this environment, and
``false`` for everything else. It checks the form and the age of an answer,
not where the answer came from: the caller must hand it an answer that a
trusted step of the same job has just made. Both exit 2 only when called
wrongly. Read-only.

``ask`` is how the workflow asks (ADR D15.16): it decides and hands the answer
to ``accept`` in the same process, and prints the answer with one word for
what a job that may reuse would do with it; with ``--outputs`` it also writes
the word, the rule of a no and the asker's environment as lines for the job's
outputs. ``shadow`` holds that word against the full run that happened and
exits 3 when a yes stood next to a red chain. For a yes it reads where the
nine jobs of that run say they ran, and a green chain agrees only when that is
the asker's environment. Neither gates anything.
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
SCHEMA = "kaliv-stage-b-chain-authority/v3"
LOOK_BACK_SCHEMA = "kaliv-stage-b-chain-look-back/v2"
MAIN_REF = "refs/remotes/origin/main"


class Source(NamedTuple):
    """One workflow that calls the Stage B chain, and what its runs may show."""

    workflow: str  # file name under .github/workflows
    caller: str  # GitHub names the chain's jobs "<caller> / <job>"
    green: bool  # may a green run of it stand in? A red one always counts.
    branch: str | None  # the branch its runs on main name; None when they name something else (a release build names its tag)


#: Every workflow that calls the chain. tests/workflow_stage_b_authority.py
#: holds this list against the workflow files: a new caller fails there until
#: it is named here.
SOURCES: tuple[Source, ...] = (
    Source("exact-head-qualification.yml", "stage-b-slices", True, "main"),
    Source("ci.yml", "test / stage-b-slices", False, "main"),
    Source("agent3-full-diagnostics.yml", "stage-b-slices", False, "main"),
    Source("build-and-release.yml", "server-tests / stage-b-slices", False, None),
)
GREEN_EVENTS: tuple[str, ...] = ("push", "workflow_dispatch")
#: The chain itself. GitHub says of every run which reusable workflows it references, so a run says itself whether it
#: calls the chain: a workflow that does and is not named above is never passed by in silence.
CHAIN_WORKFLOW = ".github/workflows/_stage_b_slices.yml"
PREFIX_STEP = "Run Stage-B admission prefix"
CHAIN_STEP = "Run Stage-B admission chain and publish canonical cache root"
SHARD_STEP = "Run bounded Stage-B shard"
ENVIRONMENT_NOTICE_TITLE = "stage-b-environment"
ACTIONS_APP_ID = 15368
#: The values GitHub documents. Anything else is an answer the tool does not know how to read.
RUN_STATUSES = ("queued", "in_progress", "completed", "waiting", "requested", "pending")
CONCLUSIONS = ("success", "failure", "neutral", "cancelled", "skipped", "timed_out", "action_required", "stale", "startup_failure")
STEP_STATUSES = ("queued", "in_progress", "completed", "pending")
STEP_CONCLUSIONS = ("success", "failure", "cancelled", "skipped", "neutral", "timed_out")
#: How a chain job can end and still be one the rules below know.
CHAIN_JOB_CONCLUSIONS = ("success", "failure", "timed_out", "cancelled", "skipped")
#: A job that ended like this is red.
RED = ("failure", "timed_out")
#: A job that ended like this ran to an end of its own: it began, whatever its steps say.
RAN = ("success", "failure", "timed_out")
#: A chain step that ended like this began the chain's work and did not end it well: red, or broken off while it ran.
BROKEN = ("failure", "timed_out", "cancelled")
RULES = ("none", "red", "unsettled", "pending", "age", "ref", "environment", "incomplete", "unreadable")
#: ADR Q19, the owner's choice. True: an attempt for the same inputs that has
#: not finished is a no. False: it is named in the answer, looked at once more
#: at the end, and the finished green stands.
OPEN_ATTEMPTS_BLOCK = True
PAGE = 100
#: "This endpoint will return up to 1,000 results for each search" when the
#: listing is filtered. A count at the cap may be a count that was cut.
LIST_CAP = 1000
#: One decision may not use up the token every other step shares.
MAX_API_CALLS = 400
#: A red and a green closer than this are not told apart by their times.
ORDER_MARGIN = timedelta(minutes=2)
#: How old a yes may be when something is landed on it. A caller can ask for less, never for more.
LANDING_WINDOW = timedelta(minutes=10)
MAX_AGE_DAYS = (1, 30)

#: What a run's record says that a decision rests on. One form for both listings: they must say the same of every run
#: both can show, and the reading at the end must find every run as the first reading left it.
RUN_FACTS = ("id", "run_attempt", "status", "conclusion", "event", "head_branch", "head_sha", "home", "workflow", "workflow_id", "calls_chain", "created_at", "started_at")

FIELDS = ("schema", "chain_fingerprint", "environment", "reuse", "rule", "newest", "source", "pending", "history", "read_at", "error")
SOURCE_FIELDS = ("run_id", "run_attempt", "git_sha", "event", "workflow", "start", "end", "why", "environment")
PENDING_FIELDS = ("run_id", "run_attempt", "workflow")
HISTORY_FIELDS = ("main", "first_parent_commits", "same_input_commits", "runs", "attempts_read", "passed_over", "commits_fingerprinted", "api_calls", "max_age_days")

Api = Callable[[str], Any]
_OID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_REPO = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


# An environment that was identified: a runner image and a whole Python version (D15.6). A key whose image is
# not known ("unknown-py3.12.1", "-py3.12.1") or whose Python is not whole is a plain key and names no environment.
_KNOWN_ENVIRONMENT = re.compile(r"^(?!unknown-)[A-Za-z0-9][A-Za-z0-9._-]*-py[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.]*$")


def known_environment(key: object) -> bool:
    """Does this key name an identified environment? Two jobs that both could not say where they ran did not run in the same place."""
    return isinstance(key, str) and bool(chain._ENVIRONMENT.fullmatch(key)) and bool(_KNOWN_ENVIRONMENT.fullmatch(key))  # fullmatch: "$" alone lets a trailing newline by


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


def _one_of(value: object, known: Iterable[str], what: str) -> str:
    if not isinstance(value, str) or value not in known:
        raise AuthorityError(f"{what} is not a value this tool knows: {value!r}")
    return value


def _maybe_one_of(value: object, known: Iterable[str], what: str) -> str | None:
    return None if value is None else _one_of(value, known, what)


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


def _exactly(value: object, fields: Iterable[str], what: str) -> dict:
    fields = tuple(fields)
    if not isinstance(value, dict) or sorted(value) != sorted(fields):
        raise AuthorityError(f"{what} does not have exactly the fields {', '.join(fields)}")
    return value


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


# ------------------------------------------------------------------- main ---
class Mainline:
    """Main's first-parent line as this clone holds it: every commit main has pointed at, back to the first.

    A run on main is a run for a commit main pointed at. Which of those
    commits have the asked inputs is a question for git, not for a listing
    with a span of time: a run can wait for months and still run (runs of this
    repository have stood ``queued`` since 15/9 and 7/12/2026), and a run can
    be started again long after it was made. So the line must be whole: it
    ends at the repository's first commit and not at a place where a shallow
    clone was cut, and no grafts file rewrites it.
    """

    def __init__(self, root: Path, ref: str) -> None:
        os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
        self.root, self.ref = root, ref
        code, out = chain.rf._git(root, "rev-list", "--first-parent", ref)
        self.commits = out.split()
        if code != 0 or not self.commits or not all(_OID.match(sha) for sha in self.commits):
            raise Incomplete(f"this clone has no {ref}")
        self.tip = self.commits[0]
        self.on_line = frozenset(self.commits)
        if self.commits[-1] in self._first_words("shallow"):  # the walk ends where git sees no parent: at the first commit, or where a shallow clone was cut
            raise Incomplete(f"this clone holds main's history only back to {self.commits[-1]}, not to its first commit")
        if self._first_words("info/grafts"):
            raise Incomplete("this clone rewrites history with a grafts file")

    def _first_words(self, name: str) -> set[str]:
        code, where = chain.rf._git(self.root, "rev-parse", "--git-path", name)
        if code != 0 or not where.strip():
            raise AuthorityError(f"git does not say where its {name} file is")
        path = Path(where.strip())
        try:
            return {line.split()[0] for line in (path if path.is_absolute() else self.root / path).read_text(encoding="utf-8").splitlines() if line.strip()}
        except FileNotFoundError:
            return set()
        except (OSError, ValueError) as exc:
            raise AuthorityError(f"the {name} file of this clone cannot be read: {exc}") from exc

    def list_oid(self, sha: str) -> str | None:
        """The object id of the input list in one commit, or None when the commit has none."""
        code, out = chain.rf._git(self.root, "ls-tree", sha, "--", chain.INPUTS_FILE)
        if code != 0:
            raise Incomplete(f"this clone cannot show the tree of {sha}")
        for record in out.splitlines():
            meta, _, path = record.partition("\t")
            if path == chain.INPUTS_FILE and len(meta.split()) == 3:
                return meta.split()[2]
        return None

    def with_inputs(self, fingerprint: str, list_oid: str | None, inputs: Inputs) -> list[str]:
        """Every commit on the line with this fingerprint. The list is itself an input, so only a commit with the same list can have it."""
        return [sha for sha in self.commits if self.list_oid(sha) == list_oid and inputs.of(sha) == fingerprint]


def github_main(api: Api, repo: str) -> str:
    """The commit GitHub's main points at now."""
    body = _object(api(f"repos/{repo}/git/ref/heads/main"), "main's ref")
    target = _object(body.get("object"), "main's ref")
    if body.get("ref") != "refs/heads/main" or target.get("type") != "commit":
        raise AuthorityError("GitHub answered with another ref than main")
    return _oid(target.get("sha"), "main's commit")


# ---------------------------------------------------------------- history ---
def _run(entry: object, repo: str, late: datetime | None) -> dict:
    """One observation of a run, in the one form every way of reading a run is held to.

    ``late`` is the latest moment a time may show (now, and the clock skew).
    Only a look back, which is never a decision, passes None: it looks at an
    earlier moment and reads runs that have changed since.
    """
    entry = _object(entry, "a run")
    if _object(entry.get("repository"), "a run's repository").get("full_name") != repo:
        raise AuthorityError("a run of another repository's Actions came in a listing of this one")
    home = entry.get("head_repository")
    path = _text(entry.get("path"), "a run's workflow")
    called = [_text(_object(item, "a referenced workflow").get("path"), "a referenced workflow's path") for item in _array(entry.get("referenced_workflows"), "the workflows a run references")]
    run = {
        "id": _number(entry.get("id"), "a run's id"),
        "run_attempt": _number(entry.get("run_attempt"), "a run's attempt"),
        "status": _one_of(entry.get("status"), RUN_STATUSES, "a run's status"),
        "conclusion": _maybe_one_of(entry.get("conclusion"), CONCLUSIONS, "a run's conclusion"),
        "event": _text(entry.get("event"), "a run's event"),
        "head_branch": _maybe_text(entry.get("head_branch"), "a run's branch"),
        "head_sha": _oid(entry.get("head_sha"), "a run's commit"),
        "home": None if home is None else _text(_object(home, "a run's repository").get("full_name"), "a run's repository"),
        "workflow": path,
        "workflow_id": _number(entry.get("workflow_id"), "a run's workflow id"),
        "calls_chain": any(item.partition("@")[0].endswith("/" + CHAIN_WORKFLOW) for item in called),
        "created_at": _time(entry.get("created_at"), "a run's creation"),
        "started_at": _time(entry.get("run_started_at"), "a run's start"),
        "updated_at": _time(entry.get("updated_at"), "a run's last change"),
        "source": next((source for source in SOURCES if path == f".github/workflows/{source.workflow}"), None),
    }
    if (run["status"] == "completed") != (run["conclusion"] is not None):
        raise AuthorityError(f"run {run['id']} is {run['status']} with conclusion {run['conclusion']!r}")
    if not run["created_at"] <= run["started_at"] <= run["updated_at"]:
        raise AuthorityError(f"run {run['id']} was made, started and last changed in another order than that")
    if late is not None and run["updated_at"] > late:
        raise AuthorityError(f"run {run['id']} last changed at a time that has not been yet")
    return run


def _differ(one: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    """The facts on which two observations of one run do not agree. The one rule for every comparison of two.

    A run that has ended is held to the time of its last change as well: that
    time bounds the ends of its jobs (``_usable_times``), so it is part of
    what a decision rests on. A run that is going changes all the time; it is
    held to the rest, and an open attempt is a no in any case (ADR Q19).
    """
    ended = one["status"] == "completed" and other["status"] == "completed"
    return [field for field in RUN_FACTS + (("updated_at",) if ended else ()) if one[field] != other[field]]


def read_runs(api: Api, repo: str, line: Mainline, same: list[str], *, recent: datetime, late: datetime | None) -> dict[int, dict]:
    """Every run that calls the chain, in this repository, for a commit of main with these inputs. Whole, or an error.

    Two ways to every run, held to one contract (D15.9). By commit: every run
    of each commit with these inputs, whatever its age, ref and workflow. By
    workflow: each source's runs made since ``recent``, on the source's branch
    when it has one. A run that both listings can show must be in both, and
    both must say the same of it (``_differ``: every field of ``RUN_FACTS``,
    and the time of the last change of a run that has ended). A run that only
    its commit's listing can show is read by itself as well, and must say the
    same there. Every observation, in whichever way it came, is held to the
    form and the order of a run's own times and to ``late`` where it is read.
    """
    runs: dict[int, dict] = {}
    seen: set[int] = set()
    for sha in same:
        for entry in _pages(api, f"repos/{repo}/actions/runs?head_sha={sha}", "workflow_runs", f"the runs of commit {sha}"):
            run = _run(entry, repo, late)
            if run["head_sha"] != sha:
                raise AuthorityError(f"a run of another commit came in the listing of {sha}")
            if run["id"] in seen:
                raise Incomplete(f"the runs of commit {sha} came with run {run['id']} twice")
            seen.add(run["id"])
            if run["home"] != repo:
                continue
            if run["source"] is None:
                if run["calls_chain"]:
                    raise AuthorityError(f"run {run['id']} of {run['workflow']} calls the chain, and that workflow is not one of the known callers")
                continue
            runs[run["id"]] = run
    other: dict[int, dict] = {}
    listed: set[int] = set()
    for source in SOURCES:
        base = f"repos/{repo}/actions/workflows/{source.workflow}/runs?created=%3E%3D{_stamp(recent)}" + (f"&branch={source.branch}" if source.branch else "")
        for entry in _pages(api, base, "workflow_runs", f"the recent runs of {source.workflow}"):
            run = _run(entry, repo, late)
            if run["source"] is not source or run["created_at"] < recent or (source.branch and run["head_branch"] != source.branch):
                raise AuthorityError(f"run {run['id']} came in a listing of {source.workflow} that did not ask for it")
            if run["id"] in listed:
                raise Incomplete(f"the recent runs of {source.workflow} came with run {run['id']} twice")
            listed.add(run["id"])
            if run["home"] != repo:
                continue
            if source.branch and run["head_sha"] not in line.on_line:
                raise Incomplete(f"run {run['id']} says {source.branch}, and its commit {run['head_sha']} is not on main's first-parent line in this clone")
            if run["head_sha"] in same:
                other[run["id"]] = run
    # The runs both listings can show: made since ``recent``, and on the source's branch when its listing is by branch.
    due = {run_id for run_id, run in runs.items() if run["created_at"] >= recent and run["source"].branch in (None, run["head_branch"])}
    for run_id in sorted(due | set(other)):
        if run_id not in runs or run_id not in other:
            here, there = ("workflow", "commit") if run_id in other else ("commit", "workflow")
            raise Incomplete(f"run {run_id} is in the listing of its {here} and not in the listing of its {there}")
        differ = _differ(runs[run_id], other[run_id])
        if differ:
            raise Incomplete(f"the two listings do not say the same of run {run_id}: {', '.join(differ)}")
    # A run no workflow's listing can show (made before ``recent``, or on another branch than the listing is by) is
    # read once more by itself: nothing a decision rests on comes from one listing alone.
    for run_id in sorted(set(runs) - due):
        differ = _differ(runs[run_id], _run(api(f"repos/{repo}/actions/runs/{run_id}"), repo, late))
        if differ:
            raise Incomplete(f"run {run_id} does not say of itself what the listing of its commit says of it: {', '.join(differ)}")
    return runs


def _moved(first: Mapping[int, Mapping[str, Any]], second: Mapping[int, Mapping[str, Any]]) -> bool:
    """Do two readings of the history differ? A run that came or went, or one of which they do not say the same (``_differ``)."""
    return first.keys() != second.keys() or any(_differ(first[run_id], second[run_id]) for run_id in first)


def _job(entry: object, run: Mapping[str, Any]) -> dict:
    entry = _object(entry, "a job")
    if entry.get("run_id") != run["id"] or entry.get("head_sha") != run["head_sha"]:
        raise AuthorityError(f"a job of another run or commit came with run {run['id']}")
    steps = []
    for step in _array(entry.get("steps"), "a job's steps"):
        step = _object(step, "a step")
        said = {"name": _text(step.get("name"), "a step's name"), "status": _one_of(step.get("status"), STEP_STATUSES, "a step's status"), "conclusion": _maybe_one_of(step.get("conclusion"), STEP_CONCLUSIONS, "a step's conclusion"),
                "started_at": _maybe_time(step.get("started_at"), "a step's start"), "completed_at": _maybe_time(step.get("completed_at"), "a step's end")}
        if (said["status"] == "completed") != (said["conclusion"] is not None):
            raise AuthorityError(f"step {said['name']!r} is {said['status']} with conclusion {said['conclusion']!r}")
        # D15.15: a step that has ended has a start and an end, in that order; one that runs has a start and no end; one that waits has neither.
        times = (said["started_at"] is not None, said["completed_at"] is not None)
        if times != {"completed": (True, True), "in_progress": (True, False)}.get(said["status"], (False, False)) or (times == (True, True) and said["started_at"] > said["completed_at"]):
            raise AuthorityError(f"step {said['name']!r} is {said['status']} with start {step.get('started_at')!r} and end {step.get('completed_at')!r}")
        steps.append(said)
    job = {
        "id": _number(entry.get("id"), "a job's id"),
        "name": _text(entry.get("name"), "a job's name"),
        "run_attempt": _number(entry.get("run_attempt"), "a job's attempt"),
        "status": _one_of(entry.get("status"), RUN_STATUSES, "a job's status"),
        "conclusion": _maybe_one_of(entry.get("conclusion"), CONCLUSIONS, "a job's conclusion"),
        "created_at": _time(entry.get("created_at"), "a job's creation"),
        "started_at": _maybe_time(entry.get("started_at"), "a job's start"),
        "completed_at": _maybe_time(entry.get("completed_at"), "a job's end"),
        "steps": steps,
    }
    done = job["status"] == "completed"
    if done != (job["conclusion"] is not None) or done != (job["completed_at"] is not None):
        raise AuthorityError(f"job {job['id']} is {job['status']} with conclusion {job['conclusion']!r} and end {entry.get('completed_at')!r}")
    return job  # a job that has ended can still list a step as running: GitHub leaves it so when the job is cancelled under it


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
    jobs = [job for job in jobs if job["created_at"] <= when]  # a job whose record was made later was not there to see: a later attempt lists an earlier one's jobs with their old times
    mine = [job for job in jobs if job["run_attempt"] == attempt]
    begun = any(job["started_at"] is not None and job["started_at"] <= when for job in mine)
    then = []
    for job in jobs:
        if job["completed_at"] is not None and job["completed_at"] <= when:
            then.append(job)
        elif job["started_at"] is not None and job["started_at"] <= when:
            steps = [step if step["completed_at"] is not None and step["completed_at"] <= when
                     else dict(step, status="in_progress", conclusion=None, completed_at=None) if step["started_at"] is not None and step["started_at"] <= when
                     else dict(step, status="pending", conclusion=None, started_at=None, completed_at=None) for step in job["steps"]]
            then.append(dict(job, status="in_progress", conclusion=None, completed_at=None, steps=steps))
    ended = begun and all(job["completed_at"] is not None and job["completed_at"] <= when for job in mine)
    return then, begun, ended


# --------------------------------------------------------------- evidence ---
def _step(job: Mapping[str, Any], name: str) -> str | None:
    """How the job's one step of that name stands: its conclusion when it has ended, "running" when it has begun and not ended, None when it is not listed or has not begun."""
    hits = [step for step in job["steps"] if step["name"] == name]
    if len(hits) > 1:
        raise AuthorityError(f"{job['name']} lists the step {name!r} {len(hits)} times")
    if not hits or hits[0]["status"] not in ("completed", "in_progress"):
        return None
    return hits[0]["conclusion"] if hits[0]["status"] == "completed" else "running"


def _broken(job: Mapping[str, Any], name: str) -> bool:
    """Did the job's step of that name begin the chain's work and not end it well?

    A step that ended red, timed out or cancelled did. So did a step that
    still says it runs in a job that has ended: GitHub leaves a step so when
    the job is cancelled under it (seen in run 52540083473, 29/12/2026).
    """
    how = _step(job, name)
    return how in BROKEN or (how == "running" and job["status"] == "completed")


def _began(job: Mapping[str, Any]) -> bool:
    """Did the job begin its work? It ran to an end of its own, or it lists a step that began."""
    return job["conclusion"] in RAN or any(step["status"] in ("in_progress", "completed") for step in job["steps"])


def _usable_times(job: Mapping[str, Any], run: Mapping[str, Any], attempt: int, now: datetime) -> None:
    """The one contract for the times of a chain job (D15.15). A job that breaks it is unusable, never "no evidence".

    Every time a job shows is under it: when its record was made, when it
    began and ended, and when each of its steps began and ended.

    * Plausible. None of them lies after now (beyond the clock skew), and
      none of the job's own lies before its run was made.
    * In keeping with its state. A job that waits lists no step that began. A
      job that has begun or ended, or that lists a step that began, has a
      start.
    * Inside its run. No job of a run that has ended ended after that run last
      changed, and the record of none that began was made after it.
    * In order, for a job that began its work (it ran to an end of its own, or
      it lists a step that began): it ended no earlier than it began, and
      every time of every step, start and end, lies inside the job's own time.
      In a first attempt its record was made before it began. A later attempt
      lists the jobs it did not run again with a record made after they ended
      (seen in run 50254210477): the time a record was made is held to what is
      plausible and never makes work that was done earlier new.

    What GitHub is seen to do with a job that never began is kept: a skipped
    job, and a job cancelled before its first step, carry a start and an end
    in no order (seen: the start up to minutes after the end, and after the
    run last changed). Nothing is read from such a job's times but the latest
    of them (``classify``).
    """
    name, end = job["name"], job["completed_at"]
    own = [moment for moment in (job["created_at"], job["started_at"], end) if moment is not None]
    of_steps = [(step["name"], step[key]) for step in job["steps"] for key in ("started_at", "completed_at") if step[key] is not None]
    if any(moment > now + chain.CLOCK_SKEW for moment in (*own, *(moment for _, moment in of_steps))):
        raise AuthorityError(f"{name} has a time that has not been yet")
    if any(moment < run["created_at"] for moment in own):
        raise AuthorityError(f"{name} has a time from before its run was made")
    waits = job["status"] not in ("in_progress", "completed")
    if waits and of_steps:
        raise AuthorityError(f"{name} is {job['status']}, and lists a step that began")
    if job["started_at"] is None:
        if not waits:
            raise AuthorityError(f"{name} is {job['status']}, and has no start")
        return
    if end is not None and run["status"] == "completed" and end > run["updated_at"]:
        raise AuthorityError(f"{name} ended after its run last changed")
    if not _began(job):
        return
    if run["status"] == "completed" and job["created_at"] > run["updated_at"]:
        raise AuthorityError(f"{name} began its work, and its record was made after its run last changed")
    if end is not None and job["started_at"] > end:
        raise AuthorityError(f"{name} ran, and ended before it began")
    for step, moment in of_steps:
        if moment < job["started_at"] or (end is not None and moment > end):
            raise AuthorityError(f"{name}: the step {step!r} lies outside the job's own time")
    if attempt == 1 and job["created_at"] > job["started_at"]:
        raise AuthorityError(f"{name} began before its record was made, in a first attempt")


def _known_chain_job(name: str, job: Mapping[str, Any], run: Mapping[str, Any], attempt: int, now: datetime) -> None:
    """A chain job in a state the rules know and with times that can be used, or an error: an odd state is never read as "nothing happened"."""
    if job["conclusion"] is not None and job["conclusion"] not in CHAIN_JOB_CONCLUSIONS:
        raise AuthorityError(f"{job['name']} ended as {job['conclusion']}")
    for step in (PREFIX_STEP, CHAIN_STEP) if name == "stage-b-admission" else (SHARD_STEP,):
        if job["conclusion"] == "success" and _step(job, step) not in ("success", "skipped"):
            raise AuthorityError(f"{job['name']} says success, and its step {step!r} is {_step(job, step)}")
    _usable_times(job, run, attempt, now)


def classify(jobs: Iterable[Mapping[str, Any]], attempt: int, *, caller: str, finished: bool, run: Mapping[str, Any], now: datetime) -> dict:
    """What one attempt of one run shows about the chain: green, red, pending or nothing.

    ``jobs`` are jobs as ``jobs_of`` gives them, ``run`` the run's record as a
    listing gave it. ``finished`` says whether the attempt has ended. The
    environment is not judged here: a green still has to show one for all
    nine jobs (``environment_of``).

    The attempt's time (D15.4, D15.15). A green began when the first of its
    nine jobs began and ended when the last of them ended. A red that has
    ended ended at the latest time any of its chain jobs shows, start or end:
    a job that never began can carry a start later than its end. A red has no
    end (None) until its attempt has one: an unfinished red is newer than
    everything.

    A job that a partial re-run did not run again is listed in the new
    attempt with that attempt's number and its old times (seen in run
    50254210477). It counts as it stands: a red job is red in every attempt
    that lists it, and nothing but a first attempt is green.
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
        _known_chain_job(name, job, run, attempt, now)
        ran[name] = job
    if ran and not run["calls_chain"]:
        raise AuthorityError(f"run {run['id']} lists the chain's jobs, and does not say that it calls the chain")
    still = sorted(name for name, job in ran.items() if job["status"] != "completed")
    if finished and still:
        raise AuthorityError(f"the attempt has ended, and {still[0]} has not")
    began = [job["started_at"] for job in ran.values() if _began(job)]
    latest = [max(job["started_at"], job["completed_at"]) for job in ran.values() if job["completed_at"] is not None]
    admission = ran.get("stage-b-admission")
    prefix_step = _step(admission, PREFIX_STEP) if admission else None
    # What a step has shown counts at once: a job that is still clearing up, or that was cancelled after its step went red, does not take it back.
    red = sorted(name for name, job in ran.items() if name != "stage-b-admission" and (job["conclusion"] in RED or _broken(job, SHARD_STEP)))
    # The admission job is red when its chain went red or was broken off behind a green prefix. It is red too when it
    # ended red and lists no step at all (GitHub lists a job so when its runner was lost; seen for shards in main runs
    # 50130794873 and 50983464823): it cannot be shown that it was the prefix that failed.
    if admission is not None and ((prefix_step == "success" and _broken(admission, CHAIN_STEP)) or (admission["conclusion"] in RED and not admission["steps"])):
        red.insert(0, "stage-b-admission")
    if red:
        return {"state": "red", "why": f"{', '.join(red)} red or broken off", "start": min(began, default=None), "end": max(latest) if finished else None}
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
    return {"state": "green", "why": "nine jobs green in the first attempt", "start": min(began), "end": max(job["completed_at"] for job in ran.values()), "job_ids": {name: ran[name]["id"] for name in chain.REQUIRED_CHAIN_JOBS}}


def survey(api: Api, repo: str, runs: Mapping[int, Mapping[str, Any]], line: Mainline, *, now: datetime, as_of: datetime | None = None) -> tuple[list[dict], list[dict], dict]:
    """Every piece of chain evidence in these runs, the attempts still open, and what was looked at."""
    evidence: list[dict] = []
    pending: list[dict] = []
    looked = {"attempts_read": 0, "passed_over": 0}
    for run_id in sorted(runs):
        run = runs[run_id]
        source = run["source"]
        if as_of is not None and run["created_at"] > as_of:
            continue
        may_stand = source.green and run["event"] in GREEN_EVENTS and run["head_branch"] == "main" and run["head_sha"] in line.on_line
        plain = run["status"] == "completed" and run["conclusion"] == "success" and run["run_attempt"] == 1
        if plain and not may_stand and as_of is None:
            looked["passed_over"] += 1  # it cannot be green (it is not a run that may stand in) and it is not red (the run says success)
            continue
        for attempt in range(1, run["run_attempt"] + 1):
            jobs = jobs_of(api, repo, run, attempt)
            finished = attempt < run["run_attempt"] or run["status"] == "completed"
            if as_of is not None:
                jobs, begun, finished = _as_of(jobs, attempt, as_of)
                if not begun and attempt > 1:
                    break
            looked["attempts_read"] += 1
            found = classify(jobs, attempt, caller=source.caller, finished=finished, run=run, now=now)
            where = {"run_id": run["id"], "run_attempt": attempt, "workflow": source.workflow}
            if found["state"] == "red" and plain and as_of is None:
                raise AuthorityError(f"run {run['id']} says success, and a chain job of it is red")
            if found["state"] == "pending":
                pending.append(where)
            elif found["state"] == "red" or (found["state"] == "green" and may_stand):
                evidence.append({**found, **where, "git_sha": run["head_sha"], "event": run["event"], "caller": source.caller})
    return evidence, pending, looked


def weigh(evidence: Iterable[Mapping[str, Any]], *, now: datetime, max_age_days: int) -> tuple[str | None, str, Mapping[str, Any] | None, str]:
    """The rule that says no (None: a green stands), what the newest evidence is, the evidence that decided, and why."""
    evidence = list(evidence)
    for item in evidence:
        if any(moment is not None and moment > now + chain.CLOCK_SKEW for moment in (item.get("start"), item.get("end"))):
            raise AuthorityError(f"run {item['run_id']} has a time that has not been yet")
        if item.get("start") is not None and item.get("end") is not None and item["start"] > item["end"]:
            raise AuthorityError(f"run {item['run_id']} attempt {item.get('run_attempt')} ended before it began")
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
    """Is the commit main's tip or behind it, as GitHub compares them? A run that says "main" proves nothing about its commit."""
    body = _object(api(f"repos/{repo}/compare/{sha}...main"), "the comparison with main")
    status = _one_of(body.get("status"), ("ahead", "behind", "identical", "diverged"), "the comparison's status")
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
            notes.append({"title": _maybe_text(note.get("title") or None, "a notice's title"), "level": _one_of(note.get("annotation_level"), ("notice", "warning", "failure"), "a notice's level"), "message": note["message"]})
    if len(notes) != count:
        raise Incomplete(f"the notices of {name}: {len(notes)} came, {count} counted")
    return notes


def environment_of(api: Api, repo: str, green: Mapping[str, Any]) -> tuple[str | None, str]:
    """The one environment all nine jobs of a green attempt reported, or None and why not."""
    seen: dict[str, str] = {}
    for name in chain.REQUIRED_CHAIN_JOBS:
        notes = notices_of(api, repo, green["job_ids"][name], run_id=green["run_id"], git_sha=green["git_sha"], name=f"{green['caller']} / {name}")
        said = [note["message"].strip() for note in notes if note["title"] == ENVIRONMENT_NOTICE_TITLE and note["level"] == "notice"]
        if len(said) != 1 or not known_environment(said[0]):
            return None, f"{name} reported no single environment"
        seen[name] = said[0]
    kinds = sorted(set(seen.values()))
    if len(kinds) != 1:
        return None, f"the jobs ran in {len(kinds)} environments: {', '.join(kinds)}"
    return kinds[0], "one environment"


def chain_environment(api: Api, repo: str, run_id: object, attempt: object, sha: object, *, caller: str = SOURCES[0].caller) -> tuple[str | None, str]:
    """The one environment the nine chain jobs of one attempt of one run reported, or None and why not. Never an exception.

    For the shadow (D15.16): a yes is held against the chain that ran next to
    it, and that chain says itself where it ran. The reports are read the way
    a source's are (``environment_of``): one notice from each of the nine check
    runs, bound to its job.
    """
    try:
        run = {"id": _number(run_id, "the run"), "head_sha": _oid(sha, "the commit")}
        jobs = jobs_of(api, repo, run, _number(attempt, "the attempt"))
        ids = {}
        for name in chain.REQUIRED_CHAIN_JOBS:
            mine = [job for job in jobs if job["name"] == f"{caller} / {name}"]
            if len(mine) != 1:  # whether it has ended, its check run says (notices_of)
                return None, f"{name} is not one job of this attempt"
            ids[name] = mine[0]["id"]
        return environment_of(api, repo, {"job_ids": ids, "run_id": run["id"], "git_sha": run["head_sha"], "caller": caller})
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the environment is not known
        return None, f"not readable: {exc}"[:200]


# --------------------------------------------------------------- verdicts ---
def check_verdict(said: object) -> dict:
    """The one form a verdict has, yes or no. The maker checks its own answer with this, and so does ``accept``."""
    said = _exactly(said, FIELDS, "the verdict")
    rule = said["rule"]
    if said["schema"] != SCHEMA:
        raise AuthorityError("another schema")
    if rule is not None and (not isinstance(rule, str) or rule not in RULES):
        raise AuthorityError(f"a rule this schema does not have: {rule!r}")
    if not isinstance(said["reuse"], bool) or said["reuse"] != (rule is None):
        raise AuthorityError("reuse and rule do not say the same")
    read_at = _time(said["read_at"], "the verdict's time")
    if said["chain_fingerprint"] is not None and (not isinstance(said["chain_fingerprint"], str) or not _HEX64.match(said["chain_fingerprint"])):
        raise AuthorityError("the verdict's fingerprint is not one")
    workflows = [source.workflow for source in SOURCES]
    for item in _array(said["pending"], "the verdict's open attempts"):
        item = _exactly(item, PENDING_FIELDS, "an open attempt")
        _number(item["run_id"], "an open attempt's run")
        _number(item["run_attempt"], "an open attempt's number")
        _one_of(item["workflow"], workflows, "an open attempt's workflow")
    if rule in ("unreadable", "incomplete"):
        if said["newest"] != "unknown" or said["source"] is not None or said["pending"] != [] or said["history"] is not None or not isinstance(said["error"], str) or not said["error"]:
            raise AuthorityError("an answer that could not be read says more than that")
        if said["environment"] is not None and not isinstance(said["environment"], str):
            raise AuthorityError("the verdict's environment is not text")
        return said
    if said["error"] is not None or said["chain_fingerprint"] is None or not isinstance(said["environment"], str) or not chain._ENVIRONMENT.match(said["environment"]):
        raise AuthorityError("a judged verdict without its fingerprint or environment, or with an error")
    history = _exactly(said["history"], HISTORY_FIELDS, "the verdict's history")
    _oid(history["main"], "the history's main")
    for field in HISTORY_FIELDS[1:-1]:
        _number(history[field], f"the history's {field}", 0)
    max_age = _number(history["max_age_days"], "the history's age limit", MAX_AGE_DAYS[0])
    if max_age > MAX_AGE_DAYS[1] or history["first_parent_commits"] < 1 or history["same_input_commits"] > history["first_parent_commits"]:
        raise AuthorityError("the verdict's history does not hold together")
    newest = {None: "green", "none": "none", "red": "red"}.get(rule, "green")
    if said["newest"] != newest or (said["source"] is None) != (rule == "none"):
        raise AuthorityError("rule, newest evidence and source do not say the same")
    if rule == "none":
        return said
    source = _exactly(said["source"], SOURCE_FIELDS, "the verdict's source")
    _number(source["run_id"], "the source's run")
    _number(source["run_attempt"], "the source's attempt")
    _oid(source["git_sha"], "the source's commit")
    _text(source["event"], "the source's event")
    _one_of(source["workflow"], workflows, "the source's workflow")
    _text(source["why"], "the source's reason")
    start, end = _maybe_time(source["start"], "the source's start"), _maybe_time(source["end"], "the source's end")
    if source["environment"] is not None and (not isinstance(source["environment"], str) or not chain._ENVIRONMENT.match(source["environment"])):
        raise AuthorityError("the source's environment is not a plain key")
    if newest == "green":
        if (source["run_attempt"] != 1 or source["event"] not in GREEN_EVENTS or source["workflow"] not in [item.workflow for item in SOURCES if item.green]
                or start is None or end is None or not start <= end <= read_at + chain.CLOCK_SKEW):
            raise AuthorityError("the source is not a green that may stand in")
        if history["same_input_commits"] < 1 or history["runs"] < 1 or history["attempts_read"] < 1:
            raise AuthorityError("a green without the history it was read from")
    if rule is None:
        if source["environment"] != said["environment"] or read_at - end > timedelta(days=max_age) or (OPEN_ATTEMPTS_BLOCK and said["pending"]):
            raise AuthorityError("a yes that its own source, age or open attempts do not allow")
    if rule == "environment" and source["environment"] == said["environment"]:
        raise AuthorityError("a no for the environment, with the same environment")
    if rule == "pending" and not said["pending"]:
        raise AuthorityError("a no for an open attempt, with none named")
    return said


def _no(rule: str, error: object, *, fingerprint: object, environment: object, now: datetime) -> dict:
    return {"schema": SCHEMA, "chain_fingerprint": fingerprint if isinstance(fingerprint, str) and _HEX64.match(fingerprint) else None, "environment": environment if isinstance(environment, str) else None,
            "reuse": False, "rule": rule, "newest": "unknown", "source": None, "pending": [], "history": None, "read_at": _stamp(now), "error": str(error)[:300] or "no reason given"}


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
    return {**{key: item[key] for key in ("run_id", "run_attempt", "git_sha", "event", "workflow")}, "start": _stamp(item.get("start")), "end": _stamp(item.get("end")), "why": why, "environment": None}


def _not_here(path: str) -> Any:
    raise Incomplete("a commit of main's line is not whole in this clone, and its inputs are never asked of GitHub")


def _read(api: Api, repo: str, root: Path, main_ref: str, asked: Mapping[str, Any], inputs: Inputs, recent: datetime, late: datetime | None) -> tuple[Mainline, list[str], dict[int, dict]]:
    """Main's line, the commits on it with the asked commit's inputs, and their runs."""
    line = Mainline(root, main_ref)
    theirs = github_main(api, repo)
    if theirs != line.tip:
        raise Incomplete(f"this clone's main is {line.tip}, and GitHub's is {theirs}")
    same = line.with_inputs(asked["chain_fingerprint"], line.list_oid(asked["git_sha"]), inputs)
    return line, same, read_runs(api, repo, line, same, recent=recent, late=late)


def decide(api: Api, repo: str, sha: str, environment: str, *, now: datetime, root: Path, main_ref: str = MAIN_REF, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS) -> dict:
    """May a green chain run on main stand in for this commit in this environment? Always an answer, never an exception."""
    fingerprint = None
    counted = _Counted(api)
    try:
        if not isinstance(repo, str) or not _REPO.match(repo) or not isinstance(sha, str) or not sha or not isinstance(root, Path):
            raise AuthorityError("called without a repository, a commit or a clone")
        if not known_environment(environment):
            raise AuthorityError("called without the environment of the runner that asks")
        if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or not MAX_AGE_DAYS[0] <= max_age_days <= MAX_AGE_DAYS[1]:
            raise AuthorityError(f"the age limit must be {MAX_AGE_DAYS[0]} to {MAX_AGE_DAYS[1]} days")
        recent, late = (now - timedelta(days=max_age_days + 1)).replace(microsecond=0), now + chain.CLOCK_SKEW
        inputs = Inputs(_not_here, repo, root)  # main's commits are fingerprinted from this clone's git objects, never through the API
        asked = chain.compute(root, sha)
        fingerprint = asked["chain_fingerprint"]
        line, same, runs = _read(counted, repo, root, main_ref, asked, inputs, recent, late)
        evidence, pending, looked = survey(counted, repo, runs, line, now=now)
        rule, newest, decisive, why = weigh(evidence, now=now, max_age_days=max_age_days)
        source = _source(decisive, why)
        if rule is None and OPEN_ATTEMPTS_BLOCK and pending:
            rule, source["why"] = "pending", f"run {pending[0]['run_id']} attempt {pending[0]['run_attempt']} for the same inputs has not finished"
        if rule is None and not on_main(counted, repo, decisive["git_sha"]):
            rule = "ref"
        if rule is None:
            ran_in, said = environment_of(counted, repo, decisive)
            source["environment"] = ran_in
            if ran_in != environment:
                rule, source["why"] = "environment", said if ran_in is None else f"the chain ran in {ran_in}"
        if rule is None:
            # Nothing may have moved while it was read: main and every listing once more, and a second look at what was open.
            if github_main(counted, repo) != line.tip or _moved(runs, read_runs(counted, repo, line, same, recent=recent, late=late)):
                rule, source["why"] = "unsettled", "the history changed while it was read"
            for open_ in pending if rule is None else ():
                run = runs[open_["run_id"]]
                again = classify(jobs_of(counted, repo, run, open_["run_attempt"]), open_["run_attempt"], caller=run["source"].caller, finished=False, run=run, now=now)
                if again["state"] == "red":
                    rule, newest = "red", "red"
                    source = {**open_, "git_sha": run["head_sha"], "event": run["event"], "start": _stamp(again["start"]), "end": None, "why": again["why"], "environment": None}
                    break
        history = {"main": line.tip, "first_parent_commits": len(line.commits), "same_input_commits": len(same), "runs": len(runs), **looked, "commits_fingerprinted": inputs.local, "api_calls": counted.calls, "max_age_days": max_age_days}
        return check_verdict({"schema": SCHEMA, "chain_fingerprint": fingerprint, "environment": environment, "reuse": rule is None, "rule": rule, "newest": newest, "source": source, "pending": pending, "history": history,
                              "read_at": _stamp(now), "error": None})
    except Incomplete as exc:
        return _no("incomplete", exc, fingerprint=fingerprint, environment=environment, now=now)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the answer is no (D15.7)
        return _no("unreadable", f"{type(exc).__name__}: {exc}", fingerprint=fingerprint, environment=environment, now=now)


def look_back(api: Api, repo: str, sha: str, *, as_of: datetime, root: Path, main_ref: str = MAIN_REF, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS, known: dict[str, str | None] | None = None) -> dict:
    """What the history showed at an earlier moment. For measuring the rule on old runs, never for a decision.

    The environment is not judged, nothing is read twice, and today's main
    stands in for main as it was. The answer has another schema than a verdict
    and no ``reuse``: ``accept`` refuses it, and so does anything that reads
    ``reuse``. ``would_stand`` is the answer under the rule for open attempts
    as it is set; ``open_attempts`` says how many there were at that moment.
    """
    report: dict[str, Any] = {"schema": LOOK_BACK_SCHEMA, "authoritative": False, "chain_fingerprint": None, "as_of": _stamp(as_of), "would_stand": False, "rule": "unreadable", "newest": "unknown", "source": None, "pending": [], "open_attempts": 0}
    try:
        asked = chain.compute(root, sha)
        fingerprint = report["chain_fingerprint"] = asked["chain_fingerprint"]
        line, same, runs = _read(api, repo, root, main_ref, asked, Inputs(_not_here, repo, root, known), (as_of - timedelta(days=max_age_days + 1)).replace(microsecond=0), None)
        evidence, pending, looked = survey(api, repo, runs, line, now=as_of, as_of=as_of)
        rule, newest, decisive, why = weigh(evidence, now=as_of, max_age_days=max_age_days)
        if rule is None and OPEN_ATTEMPTS_BLOCK and pending:
            rule = "pending"
        report.update(would_stand=rule is None, rule=rule, newest=newest, source=_source(decisive, why), pending=pending, open_attempts=len(pending),
                      history={"same_input_commits": len(same), "runs": len(runs), **looked})
    except Incomplete as exc:
        report.update(rule="incomplete", error=str(exc)[:300])
    except Exception as exc:  # noqa: BLE001
        report.update(rule="unreadable", error=f"{type(exc).__name__}: {exc}"[:300])
    return report


def accept(text: object, *, fingerprint: str, environment: str, now: datetime, window: timedelta | None = None) -> tuple[bool, str]:
    """Is this text a whole, fresh yes for exactly these inputs and this environment? Anything else is a no.

    The form is ``check_verdict``'s, the same the maker holds its own answer
    to. The window is ``LANDING_WINDOW``; a caller may ask for a shorter one.
    """
    try:
        if window is not None and not timedelta(0) < window <= LANDING_WINDOW:
            return False, "a window longer than a yes is good for"
        said = json.loads(text) if isinstance(text, (str, bytes)) else None
        if not isinstance(said, dict):
            return False, "not a verdict"
        check_verdict(said)
        if said["reuse"] is not True:
            return False, f"the verdict says no ({said['rule']})"
        if said["chain_fingerprint"] != fingerprint:
            return False, "a verdict for other inputs"
        if said["environment"] != environment:
            return False, "a verdict for another environment"
        age = now - _time(said["read_at"], "the verdict's time")
        if not -chain.CLOCK_SKEW <= age <= (LANDING_WINDOW if window is None else window):
            return False, f"the verdict is {int(age.total_seconds())} seconds old"
        return True, "a whole, fresh yes"
    except Exception as exc:  # noqa: BLE001
        return False, f"not a usable verdict: {exc}"[:200]


# ----------------------------------------------------------------- wiring ---
def ask(api: Api, repo: str, sha: str, environment: str, *, clock: Callable[[], datetime], root: Path, main_ref: str = MAIN_REF, max_age_days: int = chain.DEFAULT_MAX_AGE_DAYS) -> dict:
    """One question, and what a job that may reuse would do with the answer: ``decide``, then ``accept`` on the answer just made.

    For the wiring (ADR-SYS-005 D15.16). The answer does not leave this
    process between the two: it is read from no file, cache or output. The
    inputs ``accept`` binds the answer to are the asker's own reckoning, not
    the answer's word for them. What comes out is the answer and one of three
    words for it, the ones the shadow notice already has:

    * ``reusable``: a whole, fresh yes for exactly these inputs and this
      environment;
    * ``not-reusable``: a whole no, with its rule;
    * ``unreadable``: not a verdict, or a yes that ``accept`` does not take.

    The fourth word, ``none``, is the wiring's own: nothing was asked. With the
    word comes the environment the asker named, when it is an identified one:
    the shadow holds it against the chain that ran.
    """
    said = decide(api, repo, sha, environment, now=clock(), root=root, main_ref=main_ref, max_age_days=max_age_days)
    try:
        mine = chain.compute(root, sha)["chain_fingerprint"]
        taken, why = accept(json.dumps(said, sort_keys=True), fingerprint=mine, environment=environment, now=clock())
    except Exception as exc:  # noqa: BLE001 - the asker cannot say what it asks about: nothing is taken
        taken, why = False, f"not a usable verdict: {exc}"[:200]
    asked_in = environment if known_environment(environment) else None
    if taken:
        return {"lookup": "reusable", "rule": None, "why": why, "environment": asked_in, "verdict": said}
    try:
        no = check_verdict(said)["reuse"] is False
    except Exception:  # noqa: BLE001
        no = False
    return {"lookup": "not-reusable" if no else "unreadable", "rule": said["rule"] if no else None, "why": why, "environment": asked_in, "verdict": said}


def shadow(lookup: object, rule: object, actual: object, *, asked_in: object = None, ran_in: object = None) -> dict:
    """What the asking job said, held against the full chain run that happened: the report ``chain.shadow_notice`` writes as one line.

    The two words come through a job output, as text. Empty text is nothing
    said: ``none`` (the asking job did not ask, or did not get that far).
    Anything else that is not one of the words, or does not hang together, is
    ``unreadable``. Neither is ever a yes.

    A yes is compared with the chain that ran, and that comparison is only of
    the same thing when the chain ran where the asker asked for (P2.2 of
    review 6579505844). ``asked_in`` is the asker's environment and ``ran_in``
    the one the chain's nine jobs reported (``chain_environment``):

    * ``same``: both identified, and equal;
    * ``differs``: both identified, and not equal;
    * ``unknown``: either is missing or is not an identified environment.

    A green chain agrees with a yes only when they are the same. A red chain
    next to a yes is a disagreement whatever is known of the environment: it
    is never dropped for want of evidence, and the environment is part of its
    explanation.
    """
    if actual not in chain.ACTUAL_RESULTS:
        raise AuthorityError("actual must be one of " + ", ".join(chain.ACTUAL_RESULTS))
    lookup, rule = "none" if lookup == "" else lookup, None if rule == "" else rule
    if not isinstance(lookup, str) or lookup not in chain.SHADOW_LOOKUPS or ((isinstance(rule, str) and rule in RULES) if lookup == "not-reusable" else rule is None) is not True:
        lookup, rule = "unreadable", None
    environment = None
    if lookup == "reusable" and actual in ("success", "failure"):
        known = known_environment(asked_in) and known_environment(ran_in)
        environment = "unknown" if not known else "same" if asked_in == ran_in else "differs"
    return {"ok": True, "actual": actual, "lookup": lookup, "rule": rule, "outcome": chain.run_history_outcome(lookup, actual, environment), "authority": "run-history", "environment": environment,
            "asked_in": asked_in if isinstance(asked_in, str) and asked_in else None, "ran_in": ran_in if isinstance(ran_in, str) and ran_in else None}


def main(argv: Iterable[str] | None = None, *, api: Api | None = None, root: Path | None = None, now: datetime | None = None) -> int:
    api = gh_api if api is None else api
    root = ROOT if root is None else root
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("decide")
    one.add_argument("sha", nargs="?", default="HEAD")
    one.add_argument("--environment", required=True)
    one.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    one.add_argument("--main-ref", default=MAIN_REF)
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
    three.add_argument("--main-ref", default=MAIN_REF)
    three.add_argument("--max-age-days", type=int, default=chain.DEFAULT_MAX_AGE_DAYS)
    four = sub.add_parser("fingerprint-of")
    four.add_argument("sha")
    four.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    five = sub.add_parser("ask")
    five.add_argument("sha", nargs="?", default="HEAD")
    five.add_argument("--environment", required=True)
    five.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    five.add_argument("--main-ref", default=MAIN_REF)
    five.add_argument("--max-age-days", type=int, default=chain.DEFAULT_MAX_AGE_DAYS)
    five.add_argument("--outputs")
    six = sub.add_parser("shadow")
    six.add_argument("--lookup", default="")
    six.add_argument("--rule", default="")
    six.add_argument("--actual", required=True)
    six.add_argument("--asked-in", default="")
    six.add_argument("--run-id", type=int)
    six.add_argument("--run-attempt", type=int)
    six.add_argument("--sha", default="")
    six.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(list(argv) if argv is not None else None)
    clock = (lambda: datetime.now(timezone.utc).replace(microsecond=0)) if now is None else (lambda: now)
    now = clock()
    if args.command == "shadow":
        try:
            report = shadow(args.lookup, args.rule, args.actual)
            if report["environment"] is not None:
                # A yes next to a chain that ended: read where that chain's nine jobs say they ran. Only then is GitHub asked.
                ran_in, why = chain_environment(api, args.repo, args.run_id, args.run_attempt, args.sha) if _REPO.match(args.repo) else (None, "no repository named")
                report = {**shadow(args.lookup, args.rule, args.actual, asked_in=args.asked_in, ran_in=ran_in), "ran_in_why": why}
        except AuthorityError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(report, indent=2, sort_keys=True))
        return chain.SHADOW_DISAGREE_EXIT if report["outcome"] == "disagree" else 0
    if args.command == "accept":
        if not _HEX64.match(args.fingerprint) or not chain._ENVIRONMENT.match(args.environment) or not 1 <= args.window_minutes <= LANDING_WINDOW.total_seconds() // 60:
            print(f"--fingerprint must be 64 hex digits, --environment a plain key and --window-minutes 1 to {int(LANDING_WINDOW.total_seconds() // 60)}", file=sys.stderr)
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
        print(json.dumps(look_back(api, args.repo, args.sha, as_of=as_of, root=root, main_ref=args.main_ref, max_age_days=args.max_age_days), indent=2, sort_keys=True))
        return 0
    if not chain._ENVIRONMENT.match(args.environment):
        print("--environment must be a plain key", file=sys.stderr)
        return 2
    if args.command == "ask":
        asked = ask(api, args.repo, args.sha, args.environment, clock=clock, root=root, main_ref=args.main_ref, max_age_days=args.max_age_days)
        print(json.dumps(asked, indent=2, sort_keys=True))
        if args.outputs:
            # The two words and the asker's environment as a job's outputs (GITHUB_OUTPUT), written last: a question that did not get this far has said nothing.
            with open(args.outputs, "a", encoding="utf-8") as outputs:
                outputs.write(f"lookup={asked['lookup']}\nrule={asked['rule'] or ''}\nenvironment={asked['environment'] or ''}\n")
        return 0
    print(json.dumps(decide(api, args.repo, args.sha, args.environment, now=now, root=root, main_ref=args.main_ref, max_age_days=args.max_age_days), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
