#!/usr/bin/env python3
"""Stage B chain fingerprint and verdict (ADR-SYS-005 D2, D3, D5, D6, draft).

The Stage B *chain* (ADR-DC-023 and onward, including the exact-task chain) is
a contract test of the DevControl authority chain. Its verdict is a function
of a small, rarely changing set of files. This tool names that set, turns it
into a fingerprint, and decides whether an earlier full run's verdict may be
reused for another commit.

* **The input set is a tracked list** (``stage_b_chain_inputs.txt`` in the
  repository root, one root-anchored glob per line), read from the commit
  being fingerprinted, never from the working tree.
* **The chain fingerprint** is a SHA-256 over ``(mode, path, object id)`` for
  every tracked entry the list matches, computed from the Git objects
  (``git ls-tree -r <sha>``), with the same record layout as
  ``scripts/release_fingerprint.py``. Two commits with the same chain
  fingerprint give the chain byte-identical inputs.
* **``materialize``** writes exactly those files into an empty directory. The
  chain jobs run there, so a dependency outside the list is a red run.
* **A verdict** records one full chain run: the fingerprint, the environment
  it ran in, the commit and ref, and every chain job's conclusion.
  ``verdict-create`` refuses to write one unless every required job succeeded.
* **``verdict-verify``** recomputes the fingerprint for the commit being
  qualified and accepts the verdict only if every rule below holds. Anything
  else is "no reuse": the caller runs the chain in full.
* **``shadow``** is the same decision made next to a full run that happened
  anyway. It reports whether reuse would have agreed with the run. It gates
  nothing; it is how the shadow period collects its evidence.
* **``shadow-notice``** prints that report as one notice annotation, so the
  shadow period can be counted from the check runs
  (``scripts/stage_b_shadow_report.py``) instead of from job logs.

Since ADR-SYS-005 section 15 was wired in (D15.16), no workflow mints, stores
or looks up a verdict: the answer is read from GitHub's own run history at the
moment of the decision (``scripts/stage_b_authority.py``), and the shadow job
makes its report with that tool's ``shadow``. Of the commands here the
workflows use ``fingerprint``, ``materialize`` and ``shadow-notice``.
``verdict-create``, ``verdict-verify`` and ``shadow`` are what the record
mechanism was; nothing calls them, and they are to be taken out by themselves.

Usage::

    python scripts/stage_b_chain.py fingerprint [<sha>]
    python scripts/stage_b_chain.py inputs [<sha>]
    python scripts/stage_b_chain.py materialize --dest <empty dir> [<sha>]
    python scripts/stage_b_chain.py verdict-create --git-sha <sha> --ref <ref> \\
        --environment <key> --run-id <n> --run-attempt <n> \\
        --job stage-b-admission=success ... --out <file>
    python scripts/stage_b_chain.py verdict-verify --verdict <file> --git-sha <sha> \\
        --environment <key> --allowed-ref refs/heads/main [--max-age-days 14]
    python scripts/stage_b_chain.py shadow --verdict <file, may be absent> \\
        --git-sha <sha> --environment <key> --allowed-ref refs/heads/main \\
        --actual <success|failure|cancelled|skipped>

Exit codes: 0 = ok / reuse allowed, 1 = verdict not reusable (the JSON names
the rule), 2 = unusable input, 3 = ``shadow`` found a reusable verdict for a
chain run that did not succeed. Stdlib only. Nothing here reads the network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Mapping

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_fingerprint as rf  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FINGERPRINT_SCHEMA = "kaliv-stage-b-chain-fingerprint/v1"
VERDICT_SCHEMA = "kaliv-stage-b-chain-verdict/v1"
INPUTS_FILE = "stage_b_chain_inputs.txt"
MODE_FULL = "full"
DEFAULT_MAX_AGE_DAYS = 14
CLOCK_SKEW = timedelta(minutes=5)

# The list must cover the machinery that interprets it; otherwise a change to
# that machinery would keep reusing verdicts minted under the old rules.
REQUIRED_SELF_INPUTS: tuple[str, ...] = (
    INPUTS_FILE,
    "scripts/stage_b_chain.py",
    "scripts/stage_b_authority.py",
    "scripts/release_fingerprint.py",
    ".github/workflows/_stage_b_slices.yml",
    ".github/workflows/exact-head-qualification.yml",
)

# Every job of one full chain run. Pinned against the workflow matrix by
# tests/workflow_stage_b_chain_verdict.py.
REQUIRED_CHAIN_JOBS: tuple[str, ...] = (
    "stage-b-admission",
    "stage-b-midchain-1",
    "stage-b-midchain-2",
    "stage-b-midchain-2b",
    "stage-b-midchain-3",
    "stage-b-downstream-1",
    "stage-b-downstream-2",
    "stage-b-downstream-3",
    "stage-b-downstream-4",
)

VERDICT_KEYS: tuple[str, ...] = (
    "schema",
    "chain_fingerprint",
    "inputs_list_sha256",
    "environment",
    "mode",
    "git_sha",
    "ref",
    "run_id",
    "run_attempt",
    "jobs",
    "completed_at_utc",
    "verdict_sha256",
)

# What GitHub reports for a job or a called workflow that has finished.
ACTUAL_RESULTS: tuple[str, ...] = ("success", "failure", "cancelled", "skipped")
SHADOW_NOTICE_TITLE = "stage-b-chain-shadow"
SHADOW_OUTCOMES: tuple[str, ...] = ("agree", "disagree", "would-miss", "not-comparable")
SHADOW_LOOKUPS: tuple[str, ...] = ("reusable", "not-reusable", "none", "unreadable")
_SHADOW_NOTICE = re.compile(
    r"^(agree|disagree|would-miss|not-comparable) lookup=(reusable|not-reusable|none|unreadable) "
    r"rule=(-|[a-z-]{1,40}) actual=(success|failure|cancelled|skipped)$"
)
SHADOW_DISAGREE_EXIT = 3
# ADR-SYS-005 D15.16. A notice says which mechanism made it: a line without
# ``authority=`` is the record mechanism's (a stored verdict, retired), a line
# with ``authority=run-history`` is the run-history authority's. The second
# also says what is known of the environment the compared chain ran in, held
# against the asker's: a yes is compared with a green chain only when the two
# are the same.
SHADOW_AUTHORITIES: tuple[str, ...] = ("record", "run-history")
SHADOW_ENVIRONMENTS: tuple[str, ...] = ("same", "differs", "unknown")
_SHADOW_NOTICE_RUN_HISTORY = re.compile(
    r"^(agree|disagree|would-miss|not-comparable) lookup=(reusable|not-reusable|none|unreadable) "
    r"rule=(-|[a-z-]{1,40}) actual=(success|failure|cancelled|skipped) authority=run-history environment=(same|differs|unknown|-)$"
)

_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA64 = re.compile(r"^[0-9a-f]{64}$")
_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_REF = re.compile(r"^refs/(heads/[A-Za-z0-9._/-]+|pull/[1-9][0-9]*/merge)$")
_ENVIRONMENT = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


# Git modes of a regular file. Links and gitlinks are refused: see select_inputs.
REGULAR_FILE_MODES = frozenset({"100644", "100755"})


class ChainError(ValueError):
    """The input is not usable; the message names the rule."""


class VerdictRejected(Exception):
    """The verdict may not be reused; ``rule`` names why."""

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


# ------------------------------------------------------------------- list ---
def _anchored_regex(pattern: str) -> re.Pattern[str]:
    """Root-anchored form of the release-fingerprint glob dialect.

    ``release_fingerprint.glob_to_regex`` lets a slash-free pattern match in
    any directory, as .gitignore does. An input list must not: ``a.txt`` means
    the file in the repository root and nothing else.
    """
    floating = rf.glob_to_regex(pattern).pattern
    prefix = "^(?:.*/)?"
    if floating.startswith(prefix):
        return re.compile("^" + floating[len(prefix):])
    return re.compile(floating)


def parse_inputs(text: str) -> tuple[str, ...]:
    globs: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("/") or line.startswith("!") or "\\" in line:
            raise ChainError(f"line {lineno}: glob {line!r} must be a plain repository-relative pattern")
        if any(part in {"..", "."} for part in line.split("/")):
            raise ChainError(f"line {lineno}: glob {line!r} must not contain '.' or '..' segments")
        if line in {"*", "**", "**/*"} or line.endswith("/"):
            raise ChainError(f"line {lineno}: glob {line!r} is not a file pattern")
        if line in globs:
            raise ChainError(f"line {lineno}: glob {line!r} is listed twice")
        try:
            _anchored_regex(line)
        except rf.FingerprintError as exc:
            raise ChainError(f"line {lineno}: {exc}") from exc
        globs.append(line)
    if not globs:
        raise ChainError("input list is empty")
    return tuple(globs)


def _git_bytes(repo_root: Path, *args: str) -> tuple[int, bytes]:
    proc = subprocess.run(["git", *args], cwd=str(repo_root), capture_output=True)
    return proc.returncode, proc.stdout


def load_inputs(repo_root: Path, sha: str) -> tuple[tuple[str, ...], str]:
    """The list as committed in ``sha`` and the SHA-256 of its bytes."""
    code, raw = _git_bytes(repo_root, "show", f"{sha}:{INPUTS_FILE}")
    if code != 0:
        raise ChainError(f"{INPUTS_FILE} is not tracked in {sha}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ChainError(f"{INPUTS_FILE} is not UTF-8 in {sha}") from exc
    return parse_inputs(text), hashlib.sha256(raw).hexdigest()


def select_inputs(repo_root: Path, sha: str, globs: Iterable[str]) -> list[tuple[str, str, str]]:
    """(path, mode, object id) for every tracked entry the list matches."""
    return select_entries(rf.tracked_entries(repo_root, sha), sha, globs)


def select_entries(entries: Iterable[tuple[str, str, str]], sha: str, globs: Iterable[str]) -> list[tuple[str, str, str]]:
    """The same selection over a commit's entries, however they were read.

    ``entries`` is every blob and gitlink of the commit's tree as
    ``(path, mode, object id)``. They are put in sorted order here, so the
    fingerprint does not depend on the order a reader got them in:
    ``release_fingerprint.tracked_entries`` already sorts what ``git ls-tree``
    gives, and GitHub promises no order for a tree it lists.
    """
    globs = tuple(globs)
    patterns = [(_anchored_regex(g), g) for g in globs]
    matched_by: dict[str, int] = {g: 0 for g in globs}
    selected: list[tuple[str, str, str]] = []
    for path, mode, obj in sorted(entries):
        hit = False
        for regex, glob in patterns:
            if regex.match(path):
                matched_by[glob] += 1
                hit = True
        if hit:
            if mode == "160000":
                raise ChainError(f"input {path!r} is a submodule pointer; the chain reads files, not gitlinks")
            if mode not in REGULAR_FILE_MODES:
                # A symbolic link can point at a file outside the list.
                raise ChainError(f"input {path!r} has mode {mode}; the chain reads regular files only")
            selected.append((path, mode, obj))
    dead = [g for g, n in matched_by.items() if n == 0]
    if dead:
        raise ChainError(f"glob {dead[0]!r} matches no tracked file in {sha}")
    paths = {path for path, _mode, _obj in selected}
    missing = [p for p in REQUIRED_SELF_INPUTS if p not in paths]
    if missing:
        raise ChainError(f"the input list must cover {missing[0]!r}")
    return selected


# ------------------------------------------------------------ fingerprint ---
def _fingerprint_of(selected: Iterable[tuple[str, str, str]]) -> str:
    digest = hashlib.sha256()
    digest.update(FINGERPRINT_SCHEMA.encode("ascii"))
    digest.update(b"\n")
    for path, mode, obj in selected:
        digest.update(mode.encode("ascii"))
        digest.update(b"\0")
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(obj.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def compute(repo_root: Path, rev: str = "HEAD") -> dict:
    try:
        sha = rf.resolve_sha(repo_root, rev)
        globs, list_sha = load_inputs(repo_root, sha)
        selected = select_inputs(repo_root, sha, globs)
    except rf.FingerprintError as exc:
        raise ChainError(str(exc)) from exc
    return {
        "schema": FINGERPRINT_SCHEMA,
        "git_sha": sha,
        "chain_fingerprint": _fingerprint_of(selected),
        "inputs_list_sha256": list_sha,
        "input_files": len(selected),
        "globs": list(globs),
    }


def input_paths(repo_root: Path, rev: str = "HEAD") -> list[str]:
    try:
        sha = rf.resolve_sha(repo_root, rev)
        globs, _ = load_inputs(repo_root, sha)
        return [path for path, _mode, _obj in select_inputs(repo_root, sha, globs)]
    except rf.FingerprintError as exc:
        raise ChainError(str(exc)) from exc


def _blob_id(data: bytes, like: str) -> str:
    """The Git object id of ``data`` as a blob, in the hash the repository uses."""
    algorithm = {40: "sha1", 64: "sha256"}.get(len(like))
    if algorithm is None:
        raise ChainError(f"object id {like!r} is neither SHA-1 nor SHA-256")
    digest = hashlib.new(algorithm)
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest()


def _write_input(target: Path, mode: str, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    target.chmod(0o755 if mode == "100755" else 0o644)


def materialize(repo_root: Path, dest: Path, rev: str = "HEAD") -> dict:
    """Write exactly the chain inputs of ``rev`` into the empty directory ``dest``.

    Every file is the Git object the fingerprint names, unchanged. Nothing
    that Git does on checkout or export applies here: no .gitattributes, no
    line-ending conversion, no ``export-subst``, no ``export-ignore``. Those
    are decided by files outside the list, so two commits with one fingerprint
    could otherwise give the chain different bytes (ADR-SYS-005 D3).
    """
    summary = compute(repo_root, rev)
    sha = summary["git_sha"]
    try:
        globs, _ = load_inputs(repo_root, sha)
        selected = select_inputs(repo_root, sha, globs)
    except rf.FingerprintError as exc:
        raise ChainError(str(exc)) from exc
    if _fingerprint_of(selected) != summary["chain_fingerprint"]:
        raise ChainError("the inputs to write are not the inputs of the fingerprint")
    dest = dest.resolve()
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ChainError(f"destination {dest} must be an empty directory")
    blobs: list[tuple[str, str, bytes]] = []
    for path, mode, obj in selected:
        if any(part in {"", ".", "..", ".git"} for part in path.split("/")):
            raise ChainError(f"input {path!r} is not a path inside the destination")
        code, data = _git_bytes(repo_root, "cat-file", "blob", obj)
        if code != 0:
            raise ChainError(f"object {obj} of {path!r} could not be read")
        if _blob_id(data, obj) != obj:
            raise ChainError(f"object {obj} of {path!r} does not hash to its id")
        blobs.append((path, mode, data))
    # Nothing is written before every object has been read and checked.
    dest.mkdir(parents=True, exist_ok=True)
    for path, mode, data in blobs:
        _write_input(dest.joinpath(*path.split("/")), mode, data)
    # Two inputs whose names differ only in case are one file on some file
    # systems. What is on disk afterwards is compared with what was meant.
    written = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if not p.is_dir())
    if written != sorted(path for path, _mode, _data in blobs):
        raise ChainError("the destination does not hold exactly the listed inputs")
    summary["materialized_files"] = len(blobs)
    summary["destination"] = str(dest)
    return summary


# ---------------------------------------------------------------- verdict ---
def _canonical(payload: Mapping) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _verdict_digest(verdict: Mapping) -> str:
    body = {key: value for key, value in verdict.items() if key != "verdict_sha256"}
    return hashlib.sha256(_canonical(body)).hexdigest()


def _parse_utc(value: object, *, name: str) -> datetime:
    if not isinstance(value, str) or not _UTC.match(value):
        raise ChainError(f"{name} must be UTC in the form YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ChainError(f"{name} is not a real point in time") from exc


def _now(value: str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc).replace(microsecond=0)
    return _parse_utc(value, name="--now")


def _check_environment(value: object) -> str:
    if not isinstance(value, str) or not _ENVIRONMENT.match(value):
        raise ChainError("environment must be 1-80 characters of A-Z a-z 0-9 . _ -")
    return value


def _check_ref(value: object) -> str:
    if not isinstance(value, str) or not _REF.match(value):
        raise ChainError("ref must be refs/heads/<branch> or refs/pull/<n>/merge")
    return value


def create_verdict(
    repo_root: Path,
    *,
    git_sha: str,
    ref: str,
    environment: str,
    run_id: int,
    run_attempt: int,
    jobs: Mapping[str, str],
    completed_at_utc: str | None = None,
) -> dict:
    """Record one full chain run. Refuses unless every required job succeeded."""
    summary = compute(repo_root, git_sha)
    if summary["git_sha"] != git_sha:
        raise ChainError("--git-sha must be the full 40-character commit id")
    _check_ref(ref)
    _check_environment(environment)
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        raise ChainError("run id must be a positive integer")
    if not isinstance(run_attempt, int) or isinstance(run_attempt, bool) or run_attempt <= 0:
        raise ChainError("run attempt must be a positive integer")
    if sorted(jobs) != sorted(REQUIRED_CHAIN_JOBS):
        raise ChainError("jobs must be exactly the required chain jobs")
    failed = sorted(name for name, conclusion in jobs.items() if conclusion != "success")
    if failed:
        raise ChainError(f"chain job {failed[0]!r} did not succeed; no verdict is written")
    completed = completed_at_utc or _now(None).strftime("%Y-%m-%dT%H:%M:%SZ")
    _parse_utc(completed, name="completed_at_utc")
    verdict = {
        "schema": VERDICT_SCHEMA,
        "chain_fingerprint": summary["chain_fingerprint"],
        "inputs_list_sha256": summary["inputs_list_sha256"],
        "environment": environment,
        "mode": MODE_FULL,
        "git_sha": git_sha,
        "ref": ref,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "jobs": {name: jobs[name] for name in REQUIRED_CHAIN_JOBS},
        "completed_at_utc": completed,
    }
    verdict["verdict_sha256"] = _verdict_digest(verdict)
    return verdict


def verify_verdict(
    repo_root: Path,
    verdict: object,
    *,
    git_sha: str,
    environment: str,
    allowed_refs: Iterable[str],
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    now: datetime | None = None,
) -> dict:
    """Return the reuse receipt, or raise ``VerdictRejected`` naming the rule.

    ``git_sha`` is the commit being qualified now. Its chain fingerprint is
    recomputed here from the Git objects; nothing about it is taken from the
    verdict or from the caller.
    """
    expected = compute(repo_root, git_sha)
    if expected["git_sha"] != git_sha:
        raise ChainError("--git-sha must be the full 40-character commit id")
    _check_environment(environment)
    allowed = tuple(_check_ref(ref) for ref in allowed_refs)
    if not allowed:
        raise ChainError("at least one allowed ref is required")
    if not isinstance(max_age_days, int) or isinstance(max_age_days, bool) or not 1 <= max_age_days <= 60:
        raise ChainError("max age must be 1-60 days")
    now = now or _now(None)

    if not isinstance(verdict, dict):
        raise VerdictRejected("shape", "verdict is not a JSON object")
    if sorted(verdict) != sorted(VERDICT_KEYS):
        raise VerdictRejected("shape", "verdict does not have exactly the expected keys")
    if verdict["schema"] != VERDICT_SCHEMA:
        raise VerdictRejected("schema", "verdict schema is not the supported version")
    digest = verdict["verdict_sha256"]
    if not isinstance(digest, str) or not _SHA64.match(digest) or digest != _verdict_digest(verdict):
        raise VerdictRejected("digest", "verdict digest does not match its content")
    if verdict["mode"] != MODE_FULL:
        raise VerdictRejected("mode", "verdict does not come from a full chain run")
    fingerprint = verdict["chain_fingerprint"]
    if not isinstance(fingerprint, str) or not _SHA64.match(fingerprint) or fingerprint != expected["chain_fingerprint"]:
        raise VerdictRejected("fingerprint", "verdict was minted for different chain inputs")
    if verdict["inputs_list_sha256"] != expected["inputs_list_sha256"]:
        raise VerdictRejected("inputs-list", "verdict was minted under a different input list")
    if verdict["environment"] != environment:
        raise VerdictRejected("environment", "verdict was minted in a different environment")
    source_sha = verdict["git_sha"]
    if not isinstance(source_sha, str) or not _SHA40.match(source_sha):
        raise VerdictRejected("source-commit", "verdict does not name a full source commit")
    source_ref = verdict["ref"]
    if not isinstance(source_ref, str) or source_ref not in allowed:
        raise VerdictRejected("ref", "verdict was not minted on an allowed ref")
    for key in ("run_id", "run_attempt"):
        value = verdict[key]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise VerdictRejected("run", f"verdict {key} is not a positive integer")
    jobs = verdict["jobs"]
    if not isinstance(jobs, dict) or sorted(jobs) != sorted(REQUIRED_CHAIN_JOBS):
        raise VerdictRejected("jobs", "verdict does not cover exactly the required chain jobs")
    if any(conclusion != "success" for conclusion in jobs.values()):
        raise VerdictRejected("jobs", "a chain job in the verdict did not succeed")
    try:
        completed = _parse_utc(verdict["completed_at_utc"], name="completed_at_utc")
    except ChainError as exc:
        raise VerdictRejected("time", str(exc)) from exc
    if completed > now + CLOCK_SKEW:
        raise VerdictRejected("time", "verdict is dated in the future")
    if now - completed > timedelta(days=max_age_days):
        raise VerdictRejected("age", f"verdict is older than {max_age_days} days")
    return {
        "ok": True,
        "reuse": True,
        "git_sha": git_sha,
        "chain_fingerprint": expected["chain_fingerprint"],
        "source": {
            "git_sha": source_sha,
            "ref": source_ref,
            "run_id": verdict["run_id"],
            "run_attempt": verdict["run_attempt"],
            "completed_at_utc": verdict["completed_at_utc"],
        },
    }


def shadow(
    repo_root: Path,
    verdict_path: Path | None,
    *,
    git_sha: str,
    environment: str,
    allowed_refs: Iterable[str],
    actual: str,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    now: datetime | None = None,
) -> dict:
    """Compare what reuse would have decided with a full run that happened.

    ``lookup`` is what the verifier says about the stored verdict; ``outcome``
    is that answer held against ``actual``, the result of the full chain run
    for ``git_sha``:

    * ``agree``: a reusable verdict, and the full run succeeded.
    * ``disagree``: a reusable verdict, and the full run failed. Reuse would
      have passed a red chain; this is the finding the shadow period is for.
    * ``would-miss``: no reusable verdict; the chain would have run anyway.
    * ``not-comparable``: a reusable verdict, but the full run did not finish.
    """
    if actual not in ACTUAL_RESULTS:
        raise ChainError("actual must be one of " + ", ".join(ACTUAL_RESULTS))
    report: dict = {"ok": True, "git_sha": git_sha, "actual": actual, "rule": None, "source": None}
    stored: object = None
    state = "stored"
    if verdict_path is None or not verdict_path.is_file():
        state = "none"
    else:
        try:
            stored = json.loads(verdict_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = "unreadable"
    receipt = None
    rule = None
    try:
        # Verified even when nothing is stored, so the caller's own inputs are
        # checked on every path. ``None`` is rejected by the shape rule.
        receipt = verify_verdict(
            repo_root,
            stored,
            git_sha=git_sha,
            environment=environment,
            allowed_refs=allowed_refs,
            max_age_days=max_age_days,
            now=now,
        )
    except VerdictRejected as exc:
        rule = exc.rule
    if state != "stored":
        # Nothing readable was stored, so nothing can be reported as reusable.
        report["lookup"] = state
    elif receipt is None:
        report["lookup"] = "not-reusable"
        report["rule"] = rule
    else:
        report["lookup"] = "reusable"
        report["source"] = receipt["source"]
    report["chain_fingerprint"] = compute(repo_root, git_sha)["chain_fingerprint"]
    if report["lookup"] != "reusable":
        report["outcome"] = "would-miss"
    elif actual == "success":
        report["outcome"] = "agree"
    elif actual == "failure":
        report["outcome"] = "disagree"
    else:
        report["outcome"] = "not-comparable"
    return report


def _shadow_outcome(lookup: str, actual: str) -> str:
    if lookup != "reusable":
        return "would-miss"
    return {"success": "agree", "failure": "disagree"}.get(actual, "not-comparable")


def run_history_outcome(lookup: str, actual: str, environment: str | None) -> str | None:
    """What the run-history authority's answer amounts to next to a full chain run, or None when the three do not go together.

    * no yes: ``would-miss``, and nothing is said of the environment;
    * a yes and a red chain: ``disagree``, in whatever environment the chain
      ran. A yes says the chain need not run, so a red chain next to it is to
      be explained, and what is known of the environment is part of that;
    * a yes and a green chain: ``agree`` only when the chain's nine jobs each
      reported the asker's environment; else ``not-comparable``;
    * a yes and a chain that did not finish: ``not-comparable``.
    """
    compared = lookup == "reusable" and actual in ("success", "failure")
    if compared != (environment in SHADOW_ENVIRONMENTS) or (not compared and environment is not None):
        return None
    if lookup != "reusable":
        return "would-miss"
    if actual == "failure":
        return "disagree"
    return "agree" if actual == "success" and environment == "same" else "not-comparable"


def shadow_notice(report: object) -> str:
    """A shadow report as one line.

    The record mechanism's: ``<outcome> lookup=<lookup> rule=<rule or -> actual=<actual>``.
    The run-history authority's (a report that names it) adds
    `` authority=run-history environment=<same|differs|unknown|->``.

    Refuses a report that does not hang together, so a line that is read back
    later was a report this tool could have made.
    """
    if not isinstance(report, dict):
        raise ChainError("the shadow report is not a JSON object")
    stated = {key: report.get(key) for key in ("outcome", "lookup", "rule", "actual")}
    message = f"{stated['outcome']} lookup={stated['lookup']} rule={stated['rule'] or '-'} actual={stated['actual']}"
    if "authority" in report:
        stated.update(authority=report.get("authority"), environment=report.get("environment"))
        message += f" authority={stated['authority']} environment={stated['environment'] or '-'}"
        if parse_shadow_statement(message) != stated:
            raise ChainError("the shadow report does not hang together and is not written as a notice")
        return message
    # The reader decides: what it reads back must be exactly what was stated.
    if parse_shadow_notice(message) != stated:
        raise ChainError("the shadow report does not hang together and is not written as a notice")
    return message


def parse_shadow_notice(message: object) -> dict | None:
    """Read a line written by ``shadow_notice``; None for anything else."""
    match = _SHADOW_NOTICE.fullmatch(message) if isinstance(message, str) else None
    if match is None:
        return None
    outcome, lookup, rule, actual = match.groups()
    if outcome != _shadow_outcome(lookup, actual) or (lookup == "not-reusable") != (rule != "-"):
        return None
    return {"outcome": outcome, "lookup": lookup, "rule": None if rule == "-" else rule, "actual": actual}


def parse_shadow_statement(message: object) -> dict | None:
    """Read a notice of either mechanism, and say which it is; None for anything else.

    A line of the record mechanism comes back with ``authority`` "record" and
    no environment. The two are never read as each other: a count of one
    mechanism's agreements is not evidence for the other.
    """
    old = parse_shadow_notice(message)
    if old is not None:
        return {**old, "authority": "record", "environment": None}
    match = _SHADOW_NOTICE_RUN_HISTORY.fullmatch(message) if isinstance(message, str) else None
    if match is None:
        return None
    outcome, lookup, rule, actual, environment = match.groups()
    environment = None if environment == "-" else environment
    if outcome != run_history_outcome(lookup, actual, environment) or (lookup == "not-reusable") != (rule != "-"):
        return None
    return {"outcome": outcome, "lookup": lookup, "rule": None if rule == "-" else rule, "actual": actual, "authority": "run-history", "environment": environment}


# -------------------------------------------------------------------- cli ---
def _jobs_from_args(pairs: Iterable[str]) -> dict[str, str]:
    jobs: dict[str, str] = {}
    for pair in pairs:
        name, sep, conclusion = pair.partition("=")
        if not sep or not name or not conclusion:
            raise ChainError(f"--job expects name=conclusion, got {pair!r}")
        if name in jobs:
            raise ChainError(f"--job {name!r} is given twice")
        jobs[name] = conclusion
    return jobs


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--repository-root", default=str(ROOT))
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("fingerprint")
    p.add_argument("rev", nargs="?", default="HEAD")
    p = sub.add_parser("inputs")
    p.add_argument("rev", nargs="?", default="HEAD")
    p = sub.add_parser("materialize")
    p.add_argument("rev", nargs="?", default="HEAD")
    p.add_argument("--dest", required=True)
    p = sub.add_parser("verdict-create")
    p.add_argument("--git-sha", required=True)
    p.add_argument("--ref", required=True)
    p.add_argument("--environment", required=True)
    p.add_argument("--run-id", required=True, type=int)
    p.add_argument("--run-attempt", required=True, type=int)
    p.add_argument("--job", action="append", default=[])
    p.add_argument(
        "--all-jobs",
        help="one conclusion for every required chain job; for a caller that only has the "
        "result of the called workflow, which is 'success' only when each of its jobs succeeded",
    )
    p.add_argument("--completed-at-utc")
    p.add_argument("--out", required=True)
    p = sub.add_parser("verdict-verify")
    p.add_argument("--verdict", required=True)
    p.add_argument("--git-sha", required=True)
    p.add_argument("--environment", required=True)
    p.add_argument("--allowed-ref", action="append", default=[])
    p.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    p.add_argument("--now")
    p = sub.add_parser("shadow")
    p.add_argument("--verdict")
    p.add_argument("--git-sha", required=True)
    p.add_argument("--environment", required=True)
    p.add_argument("--allowed-ref", action="append", default=[])
    p.add_argument("--actual", required=True)
    p.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    p.add_argument("--now")
    p = sub.add_parser("shadow-notice")
    p.add_argument("--report", required=True)
    args = parser.parse_args(list(argv) if argv is not None else None)
    repo_root = Path(args.repository_root).resolve()
    try:
        if args.command == "fingerprint":
            print(json.dumps(compute(repo_root, args.rev), indent=2, sort_keys=True))
            return 0
        if args.command == "inputs":
            print("\n".join(input_paths(repo_root, args.rev)))
            return 0
        if args.command == "materialize":
            print(json.dumps(materialize(repo_root, Path(args.dest), args.rev), indent=2, sort_keys=True))
            return 0
        if args.command == "shadow":
            report = shadow(
                repo_root,
                Path(args.verdict) if args.verdict else None,
                git_sha=args.git_sha,
                environment=args.environment,
                allowed_refs=args.allowed_ref,
                actual=args.actual,
                max_age_days=args.max_age_days,
                now=_now(args.now),
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return SHADOW_DISAGREE_EXIT if report["outcome"] == "disagree" else 0
        if args.command == "shadow-notice":
            try:
                report = json.loads(Path(args.report).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ChainError(f"shadow report cannot be read as JSON: {exc}") from exc
            print(f"::notice title={SHADOW_NOTICE_TITLE}::{shadow_notice(report)}")
            return 0
        if args.command == "verdict-create":
            if args.all_jobs is not None and args.job:
                raise ChainError("--all-jobs and --job cannot be combined")
            if args.all_jobs is not None:
                jobs = {name: args.all_jobs for name in REQUIRED_CHAIN_JOBS}
            else:
                jobs = _jobs_from_args(args.job)
            verdict = create_verdict(
                repo_root,
                git_sha=args.git_sha,
                ref=args.ref,
                environment=args.environment,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                jobs=jobs,
                completed_at_utc=args.completed_at_utc,
            )
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(verdict, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(json.dumps({"ok": True, "verdict_sha256": verdict["verdict_sha256"], "out": str(out)}, sort_keys=True))
            return 0
        # The remaining command is verdict-verify; argparse admits no other.
        try:
            verdict = json.loads(Path(args.verdict).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ChainError(f"verdict file cannot be read as JSON: {exc}") from exc
        try:
            receipt = verify_verdict(
                repo_root,
                verdict,
                git_sha=args.git_sha,
                environment=args.environment,
                allowed_refs=args.allowed_ref,
                max_age_days=args.max_age_days,
                now=_now(args.now),
            )
        except VerdictRejected as exc:
            print(json.dumps({"ok": True, "reuse": False, "rule": exc.rule, "reason": str(exc)}, indent=2, sort_keys=True))
            return 1
        print(json.dumps(receipt, indent=2, sort_keys=True))
        return 0
    except (ChainError, rf.FingerprintError) as exc:
        print(json.dumps({"ok": False, "reuse": False, "error": str(exc)}, indent=2, sort_keys=True))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
