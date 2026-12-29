#!/usr/bin/env python3
"""ADR-SYS-007 (draft): the dev worktree on the rig follows the newest green main.

The development channel (decided 02/09) runs the appliance straight from a
checkout. Until now somebody had to stand at the rig, pull and restart. This
tool does the first half of that unattended, and only the safe half:

1. Ask GitHub which commit on ``main`` is the newest one that is fully green:
   its exact-head qualification on the push to main succeeded; the newest run
   of every workflow on the commit has ended green; every check branch
   protection requires is there, from the app it names, and green; every
   other check-run has finished without a failure; and no commit status is
   red. Something missing or still running is not green.
2. Move one dedicated worktree forward to that commit, by full SHA.
3. Optionally run one command afterwards (the dev-appliance start script).
4. Optionally watch what was just started for a while, with the soak gate's
   own probe: backend and worker healthy, no tool-gate state error, and the
   worker reporting the commit that was checked out.

What it deliberately does not do:

* It does not produce evidence. Every receipt says ``channel: dev`` and
  ``evidence: false``. No gate reads its output.
* It never touches a worktree that was not opted in with ``init``, and
  ``init`` opts in a linked worktree only (``git worktree add``), never the
  primary checkout of a repository, which is what a campaign runs from. The
  marker in the worktree's own git directory names the worktree and the
  status directory it was opted in with; a pass with another one is refused.
* It never moves backwards and never touches a dirty tree or a branch.
* A pass stops where it finds ``PAUSE`` in the status directory. It looks at
  the start, again immediately before the checkout, again before the
  appliance is started, and in the watch before and after every probe and
  at least every two seconds of the wait between two probes. Between two
  looks it does not see the file: a ``PAUSE`` written by hand in the instant
  between the look and the checkout does not stop that one move, and a probe
  that is under way is not interrupted. A probe is waited for at most
  ``--watch-probe-limit-seconds`` (30 by default); one that has not answered
  by then is a red probe. Rig days therefore use ``pause --wait-seconds N``.
  It writes ``PAUSE`` and waits until no pass is running; once it answers 0,
  nothing is running and the next pass stops at its start.
* One pass at a time: a pass holds a lock in the status directory, and a
  second one that finds it held does nothing.
* It needs no token. The repository is public; GITHUB_TOKEN or GH_TOKEN is
  used when present, only to raise the rate limit, and is never printed.

    python scripts/dev_follow_main.py init --worktree <dir> --status-dir <dir>
    python scripts/dev_follow_main.py resolve
    python scripts/dev_follow_main.py pause --status-dir <dir> [--reason TEXT] [--wait-seconds N]
    python scripts/dev_follow_main.py run --worktree <dir> --status-dir <dir> \\
        [--dry-run] [--start-dev-appliance --appliance-dir <dir> [--skip-visionrig]] \\
        [--watch-seconds N [--watch-interval-seconds 300] [--watch-probe-limit-seconds 30]]

Exit codes for ``run``: 0 = moved, already current, paused, or another pass
is running; 1 = nothing was changed and a person should look (a guard
refused, or GitHub gave no usable answer); 2 = unusable arguments; 3 = moved,
but the command afterwards failed; 4 = moved and started, but the watch saw a
red probe or another commit. ``pause`` exits 0 when nothing is running and 3
when a pass still is. Stdlib only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

SCHEMA = "kaliv-dev-follow/v1"
REPOSITORY = "Ternedal/ModelRig"
API_BASE = "https://api.github.com"
BRANCH = "main"
QUALIFICATION_WORKFLOW = "exact-head-qualification.yml"
# The check-run that says the Stage B chain was judged green on the commit.
REQUIRED_CHECK = "stage-b-verdict"
ACCEPTED_CONCLUSIONS = frozenset({"success", "skipped", "neutral"})
# Required checks that only a pull request runs. On a push to main they are
# there and skipped; every other required check must have succeeded.
PULL_REQUEST_ONLY = frozenset({"legacy-merge-tree-equivalence"})
# How the newest run of a workflow may have ended: success, or skipped when
# every job in it was skipped. For "skipped" the run's own word is not taken:
# its jobs are asked (run_ended_green).
RUN_GREEN = frozenset({"success", "skipped"})
MARKER = "kaliv-dev-follow"
PAUSE_FILE = "PAUSE"
LOCK_FILE = "follow.lock"
MAX_PAUSE_WAIT_SECONDS = 24 * 60 * 60
MAX_CANDIDATES = 10
MAX_CHECK_PAGES = 5
HTTP_TIMEOUT_SECONDS = 20
RESTART_TIMEOUT_SECONDS = 900
# A watch can last an hour. Between two probes it looks for PAUSE at least
# this often, so that a pause is not kept waiting by a pass that is only
# watching.
WATCH_PAUSE_LOOK_SECONDS = 2.0
# A probe that is under way is not interrupted, so it gets a limit of its own.
# With the collector's timeouts a probe of an appliance that does not answer
# takes about fifteen seconds; one that has not come back by the limit is a
# red probe, and the watch goes on without it.
WATCH_PROBE_LIMIT_SECONDS = 30
MAX_WATCH_PROBE_LIMIT_SECONDS = 600
# What "healthy" means on the dev channel: the soak gate's fields, minus the
# supervisor heartbeat. The dev appliance stops the installed appliance's
# supervisor, so that file stands still by design.
DEV_HEALTH_FIELDS = ("backend_healthy", "worker_healthy", "state_error_absent")
MAX_WATCH_SECONDS = 24 * 60 * 60

_SHA40 = re.compile(r"^[0-9a-f]{40}$")


class FollowError(Exception):
    """Nothing usable: an argument, GitHub's answer, or git itself."""


class Refused(Exception):
    """A guard refused to move the worktree. Nothing was changed."""

    def __init__(self, guard: str, message: str) -> None:
        super().__init__(message)
        self.guard = guard


class Paused(Exception):
    """PAUSE is in the status directory. The message is its first line."""


# ----------------------------------------------------------------- github ---
def _get_json(url: str) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "kaliv-dev-follow",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token.strip()
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise FollowError(f"GitHub answered {exc.code} for {urllib.parse.urlsplit(url).path}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise FollowError(f"GitHub could not be reached: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise FollowError("GitHub's answer is not JSON") from exc


def _check_runs(api_base: str, repository: str, sha: str) -> list[dict]:
    runs: list[dict] = []
    total = None
    for page in range(1, MAX_CHECK_PAGES + 1):
        doc = _get_json(f"{api_base}/repos/{repository}/commits/{sha}/check-runs?per_page=100&page={page}")
        if not isinstance(doc, dict) or not isinstance(doc.get("check_runs"), list) or not isinstance(doc.get("total_count"), int):
            raise FollowError("GitHub's check-run answer has an unexpected shape")
        total = doc["total_count"]
        runs.extend(doc["check_runs"])
        if len(runs) >= total or not doc["check_runs"]:
            break
    if total is None or len(runs) != total:
        raise FollowError("GitHub's check-run list is incomplete")
    return runs


def required_contexts(api_base: str, repository: str) -> list[tuple[str, object]]:
    """(context, app id) for every check branch protection requires on main."""
    doc = _get_json(f"{api_base}/repos/{repository}/branches/{BRANCH}")
    protection = ((doc.get("protection") or {}).get("required_status_checks") or {}) if isinstance(doc, dict) else None
    if not isinstance(protection, dict):
        raise FollowError("GitHub's answer for the branch has no required checks")
    required: list[tuple[str, object]] = []
    for item in protection.get("checks") or []:
        if not isinstance(item, dict) or not isinstance(item.get("context"), str):
            raise FollowError("branch protection lists a required check that cannot be read")
        app = item.get("app_id")
        required.append((item["context"], app if isinstance(app, int) and not isinstance(app, bool) and app > 0 else None))
    named = {context for context, _app in required}
    required += [(str(name), None) for name in protection.get("contexts") or [] if str(name) not in named]
    if not required:
        raise FollowError("branch protection lists no required checks; refusing to call anything green")
    return required


def judge_check_runs(runs: Sequence[object], required: Sequence[tuple[str, object]] = ()) -> tuple[bool, str, dict]:
    """Is a commit fully green by its check-runs? Returns (green, why not, counts).

    Every check-run has finished without a failure, the Stage B verdict
    succeeded, and each required check is there from the app protection names
    for it and succeeded. A required check may be skipped only when it is one
    that a pull request alone runs.
    """
    counts: dict[str, int] = {}
    verdict = False
    for run in runs:
        if not isinstance(run, dict) or not isinstance(run.get("name"), str):
            return False, "a check-run has an unexpected shape", counts
        if run.get("status") != "completed":
            return False, f"check-run {run['name']!r} has not finished", counts
        conclusion = run.get("conclusion")
        if conclusion not in ACCEPTED_CONCLUSIONS:
            return False, f"check-run {run['name']!r} ended {conclusion!r}", counts
        counts[conclusion] = counts.get(conclusion, 0) + 1
        if run["name"] == REQUIRED_CHECK:
            if conclusion != "success":
                return False, f"check-run {REQUIRED_CHECK!r} ended {conclusion!r}", counts
            verdict = True
    if not verdict:
        return False, f"check-run {REQUIRED_CHECK!r} is missing", counts
    for context, app in required:
        found = [run for run in runs if run["name"] == context and (app is None or (run.get("app") or {}).get("id") == app)]
        if not found:
            return False, f"required check {context!r} is missing", counts
        allowed = {"success", "skipped"} if context in PULL_REQUEST_ONLY else {"success"}
        for run in found:
            if run.get("conclusion") not in allowed:
                return False, f"required check {context!r} ended {run.get('conclusion')!r}", counts
    return True, "", counts


def run_ended_green(run: dict, check_runs: Sequence[object]) -> tuple[bool, str]:
    """Did this finished workflow run end green, and if not, how it ended.

    ``success`` is green. ``skipped`` is green only where the run's jobs say
    the same: at least one check-run of the run's own check suite is listed,
    and every one of them was skipped. The run's own word is not taken for it.
    """
    conclusion = run.get("conclusion")
    if conclusion not in RUN_GREEN:
        return False, f"ended {conclusion!r}"
    if conclusion != "skipped":
        return True, ""
    suite = run.get("check_suite_id")
    jobs = [job for job in check_runs
            if suite is not None and isinstance(job, dict) and isinstance(job.get("check_suite"), dict) and job["check_suite"].get("id") == suite]
    if not jobs:
        return False, "ended 'skipped', with none of its jobs listed"
    ran = [job for job in jobs if not (job.get("status") == "completed" and job.get("conclusion") == "skipped")]
    if ran:
        return False, f"ended 'skipped', but {len(ran)} of its {len(jobs)} jobs were not skipped"
    return True, ""


def judge_workflow_runs(runs: object, check_runs: Sequence[object] = ()) -> tuple[bool, str]:
    """Has the newest run of every workflow on the commit ended green?

    ``check_runs`` are the commit's check-runs: a run that ended skipped is
    held against its own jobs among them (run_ended_green).
    """
    if not isinstance(runs, list) or not runs:
        return False, "GitHub lists no workflow run for the commit"
    newest: dict[object, dict] = {}
    for run in runs:
        if not isinstance(run, dict) or not isinstance(run.get("id"), int) or run.get("workflow_id") is None:
            return False, "a workflow run has an unexpected shape"
        stamp = (str(run.get("run_started_at") or run.get("created_at") or ""), run["id"])
        if run["workflow_id"] not in newest or stamp > newest[run["workflow_id"]]["_stamp"]:
            newest[run["workflow_id"]] = {**run, "_stamp": stamp}
    for run in sorted(newest.values(), key=lambda r: str(r.get("name"))):
        name = run.get("name") or run.get("path") or run["workflow_id"]
        if run.get("status") != "completed":
            return False, f"workflow run {name!r} has not finished"
        green, how = run_ended_green(run, check_runs)
        if not green:
            return False, f"workflow run {name!r} {how}"
    return True, ""


def judge_statuses(doc: object) -> tuple[bool, str]:
    """No commit status is red or pending. A commit without statuses passes."""
    if not isinstance(doc, dict) or not isinstance(doc.get("total_count"), int) or isinstance(doc.get("total_count"), bool):
        return False, "GitHub's commit-status answer has an unexpected shape"
    if doc["total_count"] and doc.get("state") != "success":
        return False, f"commit statuses are {doc.get('state')!r}"
    return True, ""


def judge_commit(api_base: str, repository: str, sha: str, required: Sequence[tuple[str, object]]) -> tuple[bool, str, dict]:
    """Everything GitHub knows about one commit, asked and judged. Missing or running is not green."""
    checks = _check_runs(api_base, repository, sha)
    green, why, counts = judge_check_runs(checks, required)
    if not green:
        return False, why, counts
    doc = _get_json(f"{api_base}/repos/{repository}/actions/runs?" + urllib.parse.urlencode({"head_sha": sha, "per_page": 100}))
    if not isinstance(doc, dict) or not isinstance(doc.get("workflow_runs"), list) or not isinstance(doc.get("total_count"), int):
        raise FollowError("GitHub's workflow-run answer for the commit has an unexpected shape")
    if doc["total_count"] != len(doc["workflow_runs"]):
        return False, "GitHub's list of workflow runs for the commit is incomplete", counts
    green, why = judge_workflow_runs(doc["workflow_runs"], checks)
    if not green:
        return False, why, counts
    green, why = judge_statuses(_get_json(f"{api_base}/repos/{repository}/commits/{sha}/status"))
    return green, why, counts


def resolve_green(api_base: str = API_BASE, repository: str = REPOSITORY) -> dict:
    """The newest commit on main that is fully green, with what was asked."""
    query = urllib.parse.urlencode({"branch": BRANCH, "event": "push", "status": "completed", "per_page": 30})
    doc = _get_json(f"{api_base}/repos/{repository}/actions/workflows/{QUALIFICATION_WORKFLOW}/runs?{query}")
    if not isinstance(doc, dict) or not isinstance(doc.get("workflow_runs"), list):
        raise FollowError("GitHub's workflow-run answer has an unexpected shape")
    rejected: list[dict] = []
    seen: set[str] = set()
    required: list[tuple[str, object]] | None = None
    for run in doc["workflow_runs"]:
        if not isinstance(run, dict):
            raise FollowError("GitHub's workflow-run answer has an unexpected shape")
        sha = run.get("head_sha")
        # The query asks for pushes to main; the answer is checked all the same.
        if run.get("head_branch") != BRANCH or run.get("event") != "push" or run.get("status") != "completed":
            continue
        if run.get("conclusion") != "success" or not isinstance(sha, str) or not _SHA40.match(sha) or sha in seen:
            continue
        seen.add(sha)
        if required is None:
            required = required_contexts(api_base, repository)
        green, why, counts = judge_commit(api_base, repository, sha, required)
        if green:
            return {
                "sha": sha,
                "qualification_run_id": run.get("id"),
                "check_runs": counts,
                "required_checks": len(required),
                "rejected": rejected,
            }
        rejected.append({"sha": sha, "reason": why})
        if len(seen) >= MAX_CANDIDATES:
            break
    raise FollowError(
        f"no fully green commit on {BRANCH} among the {len(seen)} newest qualified pushes"
        + ("" if not rejected else f"; newest was refused because {rejected[0]['reason']}")
    )


# -------------------------------------------------------------------- git ---
def _git(worktree: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(["git", *args], cwd=str(worktree), capture_output=True, text=True)
    return proc.returncode, (proc.stdout if proc.returncode == 0 else proc.stderr).strip()


def _git_ok(worktree: Path, *args: str) -> str:
    code, out = _git(worktree, *args)
    if code != 0:
        raise FollowError(f"git {args[0]} failed: {out.splitlines()[-1] if out else code}")
    return out


def _same_remote(actual: str, expected: str) -> bool:
    """Compare two remotes as repositories. Credentials in a URL are ignored and never shown."""

    def norm(url: str) -> str:
        url = url.strip().rstrip("/")
        if url.startswith("git@github.com:"):
            url = "https://github.com/" + url[len("git@github.com:"):]
        if url.endswith(".git"):
            url = url[: -len(".git")]
        if url.startswith("https://"):
            split = urllib.parse.urlsplit(url)
            host = (split.hostname or "").lower()
            if host == "github.com":
                return "https://github.com" + split.path.lower()
        return url

    return norm(actual) == norm(expected)


def marker_path(worktree: Path) -> Path:
    """The opt-in marker lives in the worktree's own git directory, not in the tree."""
    git_dir = Path(_git_ok(worktree, "rev-parse", "--absolute-git-dir"))
    return git_dir / MARKER


def is_linked_worktree(worktree: Path) -> bool:
    """True for a worktree made with ``git worktree add``; False for a repository's primary checkout.

    A linked worktree has a git directory of its own beside the repository's
    common one. The primary checkout, which is what a clone is and what a
    campaign runs from, has only the common one.
    """
    own = Path(_git_ok(worktree, "rev-parse", "--absolute-git-dir")).resolve()
    common = (worktree / _git_ok(worktree, "rev-parse", "--git-common-dir")).resolve()
    return own != common


def marker_identity(worktree: Path, status_dir: Path) -> dict:
    return {"worktree": str(worktree.resolve()), "status_dir": str(status_dir.resolve())}


def check_worktree(worktree: Path, expected_remote: str, status_dir: Path) -> str:
    """Every guard that does not need GitHub. Returns the current HEAD."""
    if not worktree.is_dir():
        raise FollowError(f"{worktree} is not a directory")
    top = Path(_git_ok(worktree, "rev-parse", "--show-toplevel")).resolve()
    if top != worktree.resolve():
        raise Refused("worktree", f"{worktree} is not the top of a worktree")
    if not is_linked_worktree(worktree):
        raise Refused("linked-worktree", "this is the primary checkout of a repository; the dev channel follows a dedicated linked worktree only")
    marker = marker_path(worktree)
    if not marker.is_file():
        raise Refused("marker", "this worktree was never opted in; run init on the dedicated dev worktree, never on the campaign checkout")
    try:
        recorded = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        recorded = None
    wanted = marker_identity(worktree, status_dir)
    if not isinstance(recorded, dict) or {key: recorded.get(key) for key in wanted} != wanted:
        raise Refused("marker-identity", "the marker was not written for this worktree and this status directory; run init again if they are the right ones")
    remote = _git_ok(worktree, "remote", "get-url", "origin")
    if not _same_remote(remote, expected_remote):
        raise Refused("remote", "origin is not the expected repository")
    code, _ = _git(worktree, "symbolic-ref", "-q", "HEAD")
    if code == 0:
        raise Refused("branch", "HEAD is on a branch; the dev worktree must be a detached commit")
    if _git_ok(worktree, "status", "--porcelain"):
        raise Refused("dirty", "the worktree has local changes or untracked files")
    head = _git_ok(worktree, "rev-parse", "HEAD")
    if not _SHA40.match(head):
        raise FollowError("git gave no commit for HEAD")
    return head


def _is_ancestor(worktree: Path, older: str, newer: str) -> bool:
    code, _ = _git(worktree, "merge-base", "--is-ancestor", older, newer)
    if code not in (0, 1):
        raise FollowError("git could not compare the two commits")
    return code == 0


def move_to(worktree: Path, head: str, target: str, *, dry_run: bool, before_checkout: Callable[[], None] | None = None) -> None:
    """Fetch main and the target by full SHA, check the direction, check out.

    ``before_checkout`` runs after the fetches and immediately before the
    checkout: the last moment at which the pass can still be stopped.
    """
    if not _SHA40.match(target):
        raise FollowError("the target is not a full commit SHA")
    _git_ok(worktree, "fetch", "--no-tags", "origin", BRANCH)
    main_tip = _git_ok(worktree, "rev-parse", "FETCH_HEAD")
    _git_ok(worktree, "fetch", "--no-tags", "origin", target)
    if _git_ok(worktree, "rev-parse", "FETCH_HEAD") != target:
        raise FollowError("the fetch did not return the commit that was asked for")
    if not _is_ancestor(worktree, target, main_tip):
        raise Refused("not-on-main", f"the green commit is not on {BRANCH}")
    if not _is_ancestor(worktree, head, target):
        raise Refused("direction", "the worktree is not behind the green commit; this tool only moves forward")
    if before_checkout is not None:
        before_checkout()
    if dry_run:
        return
    _git_ok(worktree, "checkout", "--detach", target)
    if _git_ok(worktree, "rev-parse", "HEAD") != target:
        raise FollowError("HEAD is not the green commit after checkout")
    if _git_ok(worktree, "status", "--porcelain"):
        raise FollowError("the worktree is not clean after checkout")


def dev_appliance_command(worktree: Path, appliance_dir: str, skip_visionrig: bool) -> list[str]:
    """The same invocation START_DEV_APPLIANCE.cmd makes, from the worktree that just moved."""
    command = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(worktree / "scripts" / "start-dev-appliance.ps1"),
        "-ApplianceDir",
        appliance_dir,
    ]
    if skip_visionrig:
        command.append("-SkipVisionRig")
    return command


# ------------------------------------------------------------------ watch ---
def load_collector():
    """The soak gate's collector, from beside this file. Its probe is the definition of healthy."""
    path = Path(__file__).resolve().with_name("kaliv_recovery_soak_collector.py")
    spec = importlib.util.spec_from_file_location("kaliv_recovery_soak_collector", path)
    if spec is None or spec.loader is None:
        raise FollowError("the soak collector cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError, ImportError) as exc:
        raise FollowError(f"the soak collector cannot be loaded: {type(exc).__name__}") from exc
    return module


def same_commit(reported: object, expected: str) -> bool | None:
    """True or False when the worker reports a commit id; None when it reports none."""
    if not isinstance(reported, str) or not re.fullmatch(r"[0-9a-f]{7,40}", reported):
        return None
    return expected.startswith(reported)


def bounded_probe(probe: Callable[..., dict], limit: float, **kwargs) -> dict | None:
    """One probe, waited for at most ``limit`` seconds. None when it has not answered by then.

    The probe runs in a helper thread, because nothing else can put a limit
    on a call that is stuck. A probe that is given up on is left to end by
    itself; its answer is never used. What the probe raises is raised here.
    """
    box: dict = {}

    def work() -> None:
        try:
            box["record"] = probe(**kwargs)
        except BaseException as exc:  # handed to the caller, not swallowed
            box["error"] = exc

    worker = threading.Thread(target=work, name="dev-follow-probe", daemon=True)
    worker.start()
    worker.join(limit)
    if worker.is_alive():
        return None
    if "error" in box:
        raise box["error"]
    return box["record"]


def watch(
    probe: Callable[..., dict],
    *,
    backend_url: str,
    worker_url: str,
    seconds: int,
    interval: int,
    expected_sha: str,
    journal: Path,
    paused: Callable[[], str | None] | None = None,
    probe_limit: float = WATCH_PROBE_LIMIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Probe what was just started until ``seconds`` have passed. Every probe is journalled.

    A probe is waited for at most ``probe_limit`` seconds. One that has not
    answered by then is journalled as such and is red in every field.

    ``paused`` answers the reason in ``PAUSE``, or None. Where it is given,
    the watch asks before its first probe, after every probe (the last one
    too) and at least every WATCH_PAUSE_LOOK_SECONDS of the wait between two
    probes, and ends when there is one. It does not ask while a probe is
    under way: a probe is never cut short, so a red probe is never lost to a
    pause. A watch that ended at PAUSE is ``unhealthy`` if a probe was red
    and ``paused`` otherwise: it never says ``healthy`` about time it did not
    watch.
    """
    absent = journal.with_name("no-supervisor-on-the-dev-channel")
    started = clock()
    report: dict = {
        "seconds": seconds,
        "interval_seconds": interval,
        "probes": 0,
        "healthy_probes": 0,
        "first_red": None,
        "worker_commit": "not reported",
        "supervisor_looping": "not judged on the dev channel",
        "journal": str(journal),
        "ended": "time",
        "pause_reason": None,
        "probe_limit_seconds": probe_limit,
        "unanswered_probes": 0,
    }
    journal.parent.mkdir(parents=True, exist_ok=True)
    # One look before the first probe, then one after every piece of every wait.
    # A PAUSE that was seen once ends the watch, also if it is gone a moment later.
    reason = paused() if paused is not None else None
    with journal.open("a", encoding="utf-8") as handle:
        while reason is None:
            record = bounded_probe(probe, probe_limit, backend_url=backend_url, worker_url=worker_url, heartbeat=absent, heartbeat_settle_seconds=0.0)
            if record is None:
                report["unanswered_probes"] += 1
                record = {"observed_at": _utc_now(), "probe_unanswered": True,
                          "detail": f"the probe had not answered after {probe_limit} seconds and was not waited for"}
            handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
            handle.flush()
            report["probes"] += 1
            red = [field for field in DEV_HEALTH_FIELDS if record.get(field) is not True]
            detail = record.get("detail")
            match = same_commit(detail.get("worker_commit_sha") if isinstance(detail, dict) else None, expected_sha)
            if match is False:
                red.append("worker_commit")
                report["worker_commit"] = "differs"
            elif match is True and report["worker_commit"] != "differs":
                report["worker_commit"] = "matches"
            if not red:
                report["healthy_probes"] += 1
            elif report["first_red"] is None:
                report["first_red"] = {"observed_at": record.get("observed_at"), "red": red}
            if paused is not None:
                # After every probe, the last one too: a PAUSE that came while it was under way is seen here.
                reason = paused()
                if reason is not None:
                    break
            remaining = seconds - (clock() - started)
            if remaining <= 0:
                break
            nap = min(interval, remaining)
            if paused is None:
                sleep(nap)
                continue
            # The same wait in short pieces, with a look for PAUSE after each.
            napping_from = clock()
            while True:
                reason = paused()
                left = nap - (clock() - napping_from)
                if reason is not None or left <= 0:
                    break
                sleep(min(WATCH_PAUSE_LOOK_SECONDS, left))
    if reason is not None:
        report.update(ended="paused", pause_reason=reason)
    if report["healthy_probes"] != report["probes"]:
        report["verdict"] = "unhealthy"
    elif report["ended"] == "paused":
        report["verdict"] = "paused"
    else:
        report["verdict"] = "healthy"
    return report


# ----------------------------------------------------------------- status ---
def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pause_reason(status_dir: Path) -> str | None:
    """None when nothing pauses the pass; otherwise the first line of PAUSE, or a stand-in for an empty one."""
    pause = status_dir / PAUSE_FILE
    if not pause.exists():
        return None
    try:
        first = pause.read_text(encoding="utf-8", errors="replace").strip().splitlines()[:1] if pause.is_file() else []
    except OSError:
        # It is there and cannot be read (being written, or just removed): that is a pause, not an error.
        first = []
    return first[0][:200] if first else "PAUSE exists in the status directory"


def take_lock(status_dir: Path):
    """The pass lock, or None when another pass holds it. The system drops it when the process ends."""
    status_dir.mkdir(parents=True, exist_ok=True)
    handle = (status_dir / LOCK_FILE).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def release_lock(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        handle.close()


def pause(status_dir: Path, reason: str, wait_seconds: int, *, clock: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep) -> tuple[int, dict]:
    """Write PAUSE, then wait until no pass is running. Exit 0 when idle, 3 when a pass still runs."""
    status_dir.mkdir(parents=True, exist_ok=True)
    marker = status_dir / PAUSE_FILE
    if not marker.exists():
        marker.write_text((reason.strip() or "paused") + "\n", encoding="utf-8")
    started = clock()
    while True:
        handle = take_lock(status_dir)
        if handle is not None:
            release_lock(handle)
            return 0, {"paused": True, "idle": True, "reason": pause_reason(status_dir), "status_dir": str(status_dir)}
        if clock() - started >= wait_seconds:
            return 3, {"paused": True, "idle": False, "reason": pause_reason(status_dir), "status_dir": str(status_dir),
                       "note": "a pass is still running; it ends at its next look for PAUSE (before a checkout, before the start, "
                               "and in a watch after every probe and every two seconds between probes). A start command "
                               "or a probe that is under way is waited out"}
        sleep(min(1.0, max(0.0, wait_seconds - (clock() - started))))


def write_receipt(status_dir: Path, receipt: dict) -> None:
    status_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    (status_dir / "last-run.json").write_text(text, encoding="utf-8")
    with (status_dir / "history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(receipt, sort_keys=True) + "\n")


def run(
    worktree: Path,
    status_dir: Path,
    *,
    api_base: str = API_BASE,
    repository: str = REPOSITORY,
    expected_remote: str | None = None,
    dry_run: bool = False,
    restart: Sequence[str] | None = None,
    watch_plan: dict | None = None,
) -> tuple[int, dict]:
    """One pass. Returns (exit code, receipt). The receipt is written unless dry_run."""
    receipt: dict = {
        "schema": SCHEMA,
        "time_utc": _utc_now(),
        "channel": "dev",
        "evidence": False,
        "repository": repository,
        "worktree": str(worktree),
        "dry_run": dry_run,
        "outcome": "error",
        "reason": None,
        "guard": None,
        "from_sha": None,
        "to_sha": None,
        "qualification_run_id": None,
        "check_runs": None,
        "restart": None,
        "watch": None,
    }
    code = 1
    remote = expected_remote or f"https://github.com/{repository}"
    lock = take_lock(status_dir)
    if lock is None:
        # The running pass owns the status directory; this one leaves no trace in it.
        receipt.update(outcome="busy", reason="another pass holds the lock in the status directory")
        return 0, receipt
    try:
        reason = pause_reason(status_dir)
        if reason is not None:
            raise Paused(reason)
        head = check_worktree(worktree, remote, status_dir)
        receipt["from_sha"] = head
        green = resolve_green(api_base, repository)
        receipt.update(to_sha=green["sha"], qualification_run_id=green["qualification_run_id"], check_runs=green["check_runs"])
        if green["sha"] == head:
            receipt.update(outcome="current", reason="the worktree is already at the newest green commit")
            code = 0
        else:

            def still_clear() -> None:
                # Asking GitHub and fetching take time. What held at the start is asked again.
                again = pause_reason(status_dir)
                if again is not None:
                    raise Paused(again)
                if check_worktree(worktree, remote, status_dir) != head:
                    raise Refused("moved-meanwhile", "HEAD changed while GitHub was being asked")

            move_to(worktree, head, green["sha"], dry_run=dry_run, before_checkout=still_clear)
            receipt.update(outcome="would-move" if dry_run else "moved")
            code = 0
            if restart and not dry_run:
                again = pause_reason(status_dir)
                if again is not None:
                    receipt.update(outcome="moved-paused", reason="the worktree moved; PAUSE appeared before the command afterwards, which was not run: " + again)
                    restart = None
            if restart and not dry_run:
                try:
                    done = subprocess.run(list(restart), cwd=str(worktree), timeout=RESTART_TIMEOUT_SECONDS)
                    receipt["restart"] = {"ran": True, "exit_code": done.returncode}
                except subprocess.TimeoutExpired:
                    receipt["restart"] = {"ran": True, "exit_code": None, "timed_out": True}
                except OSError as exc:
                    receipt["restart"] = {"ran": False, "error": type(exc).__name__}
                if receipt["restart"].get("exit_code") != 0:
                    receipt.update(outcome="moved-restart-failed", reason="the worktree moved, but the command afterwards did not succeed")
                    code = 3
                elif watch_plan is not None:
                    receipt["watch"] = watch(
                        watch_plan["probe"],
                        backend_url=watch_plan["backend_url"],
                        worker_url=watch_plan["worker_url"],
                        seconds=watch_plan["seconds"],
                        interval=watch_plan["interval"],
                        probe_limit=watch_plan.get("probe_limit", WATCH_PROBE_LIMIT_SECONDS),
                        expected_sha=green["sha"],
                        journal=status_dir / f"watch-{green['sha'][:12]}.jsonl",
                        paused=lambda: pause_reason(status_dir),
                    )
                    if receipt["watch"]["verdict"] == "paused":
                        receipt.update(outcome="moved-watch-paused",
                                       reason=f"the appliance started; PAUSE ended the watch after {receipt['watch']['probes']} probes, none of them red: "
                                              + str(receipt["watch"]["pause_reason"]))
                    elif receipt["watch"]["verdict"] != "healthy":
                        receipt.update(outcome="moved-unhealthy", reason="the appliance started, but the watch saw a red probe or another commit")
                        code = 4
    except Paused as exc:
        receipt.update(outcome="paused", reason=str(exc))
        code = 0
    except Refused as exc:
        receipt.update(outcome="blocked", reason=str(exc), guard=exc.guard)
        code = 1
    except FollowError as exc:
        receipt.update(outcome="error", reason=str(exc))
        code = 1
    finally:
        try:
            if not dry_run:
                write_receipt(status_dir, receipt)
        finally:
            release_lock(lock)
    return code, receipt


def init(worktree: Path, status_dir: Path, expected_remote: str) -> dict:
    """Opt one worktree in. Refuses anything that is not a clean, detached, linked worktree of the repository."""
    if not worktree.is_dir():
        raise FollowError(f"{worktree} is not a directory")
    top = Path(_git_ok(worktree, "rev-parse", "--show-toplevel")).resolve()
    if top != worktree.resolve():
        raise FollowError(f"{worktree} is not the top of a worktree")
    if not _same_remote(_git_ok(worktree, "remote", "get-url", "origin"), expected_remote):
        raise FollowError("origin is not the expected repository")
    if _git(worktree, "symbolic-ref", "-q", "HEAD")[0] == 0:
        raise FollowError("HEAD is on a branch; check out a detached commit first")
    if _git_ok(worktree, "status", "--porcelain"):
        raise FollowError("the worktree has local changes or untracked files")
    if not is_linked_worktree(worktree):
        raise FollowError("this is the primary checkout of a repository, which is what a campaign runs from; "
                          "make a dedicated worktree with 'git worktree add --detach <dir>' and opt that in")
    marker = marker_path(worktree)
    marker.write_text(json.dumps({"schema": SCHEMA, "opted_in_utc": _utc_now(), **marker_identity(worktree, status_dir)}) + "\n", encoding="utf-8")
    status_dir.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "worktree": str(worktree), "marker": str(marker), "status_dir": str(status_dir), "head": _git_ok(worktree, "rev-parse", "HEAD")}


# -------------------------------------------------------------------- cli ---
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The dev worktree follows the newest green main (ADR-SYS-007 draft).")
    parser.add_argument("--api-base", default=API_BASE)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--expected-remote")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("resolve")
    p = sub.add_parser("pause", help="write PAUSE in the status directory and wait until no pass is running")
    p.add_argument("--status-dir", required=True)
    p.add_argument("--reason", default="")
    p.add_argument("--wait-seconds", type=int, default=0)
    for name in ("init", "run"):
        p = sub.add_parser(name)
        p.add_argument("--worktree", required=True)
        p.add_argument("--status-dir", required=True)
        if name == "run":
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--restart-json", help="a JSON list: the command to run in the worktree after a move")
            p.add_argument("--start-dev-appliance", action="store_true", help="after a move, start the dev appliance from the worktree")
            p.add_argument("--appliance-dir", help="-ApplianceDir for the dev-appliance start script (absolute)")
            p.add_argument("--skip-visionrig", action="store_true", help="pass -SkipVisionRig to the start script")
            p.add_argument("--watch-seconds", type=int, help="after a start, probe the appliance for this long; PAUSE ends the watch")
            p.add_argument("--watch-interval-seconds", type=int, default=300)
            p.add_argument("--watch-probe-limit-seconds", type=int, default=WATCH_PROBE_LIMIT_SECONDS,
                           help="how long one probe is waited for; one that has not answered by then is red")
            p.add_argument("--backend-url", default="http://127.0.0.1:8080")
            p.add_argument("--worker-url", default="http://127.0.0.1:8099")
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    expected_remote = args.expected_remote or f"https://github.com/{args.repository}"
    api_base = args.api_base.rstrip("/")
    restart = None
    watch_plan = None
    try:
        if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", args.repository):
            raise FollowError("--repository must be owner/name")
        if args.command == "pause":
            if not Path(args.status_dir).is_absolute() or not 0 <= args.wait_seconds <= MAX_PAUSE_WAIT_SECONDS:
                raise FollowError("--status-dir must be an absolute path and --wait-seconds 0 to 86400")
        elif args.command != "resolve":
            worktree = Path(args.worktree)
            status_dir = Path(args.status_dir)
            if not worktree.is_absolute() or not status_dir.is_absolute():
                raise FollowError("--worktree and --status-dir must be absolute paths")
            if status_dir.resolve() == worktree.resolve() or worktree.resolve() in status_dir.resolve().parents:
                raise FollowError("--status-dir must be outside the worktree, or its files would make the tree dirty")
        if args.command == "run" and args.restart_json is not None:
            try:
                restart = json.loads(args.restart_json)
            except ValueError as exc:
                raise FollowError("--restart-json is not JSON") from exc
            if not isinstance(restart, list) or not restart or not all(isinstance(part, str) and part for part in restart):
                raise FollowError("--restart-json must be a non-empty JSON list of strings")
        if args.command == "run" and (args.start_dev_appliance or args.appliance_dir or args.skip_visionrig):
            if restart is not None:
                raise FollowError("--restart-json and --start-dev-appliance cannot be combined")
            if not args.start_dev_appliance:
                raise FollowError("--appliance-dir and --skip-visionrig belong to --start-dev-appliance")
            if not args.appliance_dir or not Path(args.appliance_dir).is_absolute():
                raise FollowError("--start-dev-appliance needs --appliance-dir as an absolute path")
            restart = dev_appliance_command(worktree, args.appliance_dir, args.skip_visionrig)
        if args.command == "run" and args.watch_seconds is not None:
            if restart is None:
                raise FollowError("--watch-seconds needs a start command: there is nothing new to watch otherwise")
            if not 1 <= args.watch_seconds <= MAX_WATCH_SECONDS or not 1 <= args.watch_interval_seconds <= args.watch_seconds:
                raise FollowError("--watch-seconds must be 1 to 86400, and the interval between 1 and that")
            if not 1 <= args.watch_probe_limit_seconds <= MAX_WATCH_PROBE_LIMIT_SECONDS:
                raise FollowError(f"--watch-probe-limit-seconds must be 1 to {MAX_WATCH_PROBE_LIMIT_SECONDS}")
            # Loaded before anything moves, so this file and the collector are from the same commit.
            collector = load_collector()
            try:
                watch_plan = {
                    "probe": collector.probe,
                    "backend_url": collector.loopback_url(args.backend_url, "--backend-url"),
                    "worker_url": collector.loopback_url(args.worker_url, "--worker-url"),
                    "seconds": args.watch_seconds,
                    "interval": args.watch_interval_seconds,
                    "probe_limit": args.watch_probe_limit_seconds,
                }
            except collector.CollectorError as exc:
                raise FollowError(str(exc)) from exc
    except FollowError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, sort_keys=True))
        return 2
    if args.command == "pause":
        code, answer = pause(Path(args.status_dir), args.reason, args.wait_seconds)
        print(json.dumps(answer, indent=2, sort_keys=True))
        return code
    if args.command in ("resolve", "init"):
        try:
            answer = resolve_green(api_base, args.repository) if args.command == "resolve" else init(worktree, status_dir, expected_remote)
        except FollowError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, sort_keys=True))
            return 1
        print(json.dumps(answer, indent=2, sort_keys=True))
        return 0
    code, receipt = run(
        worktree,
        status_dir,
        api_base=api_base,
        repository=args.repository,
        expected_remote=expected_remote,
        dry_run=args.dry_run,
        restart=restart,
        watch_plan=watch_plan,
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
