#!/usr/bin/env python3
"""ADR-SYS-007 (draft): the dev worktree on the rig follows the newest green main.

The development channel (decided 02/09) runs the appliance straight from a
checkout. Until now somebody had to stand at the rig, pull and restart. This
tool does the first half of that unattended, and only the safe half:

1. Ask GitHub which commit on ``main`` is the newest one that is fully green:
   its exact-head qualification on the push to main succeeded, and every
   check-run on the commit has finished without a failure. Workflow runs and
   check-runs are both asked, because one can be green while the other is red.
2. Move one dedicated worktree forward to that commit, by full SHA.
3. Optionally run one command afterwards (the dev-appliance start script).
4. Optionally watch what was just started for a while, with the soak gate's
   own probe: backend and worker healthy, no tool-gate state error, and the
   worker reporting the commit that was checked out.

What it deliberately does not do:

* It does not produce evidence. Every receipt says ``channel: dev`` and
  ``evidence: false``. No gate reads its output.
* It never touches a worktree that was not opted in with ``init``. The
  campaign checkout on the rig is a clean, detached commit on main too; the
  marker in the worktree's own git directory is what tells them apart.
* It never moves backwards, never touches a dirty tree or a branch, and does
  nothing while ``PAUSE`` exists in the status directory. Rig days pause it.
* It needs no token. The repository is public; GITHUB_TOKEN or GH_TOKEN is
  used when present, only to raise the rate limit, and is never printed.

    python scripts/dev_follow_main.py init --worktree <dir> --status-dir <dir>
    python scripts/dev_follow_main.py resolve
    python scripts/dev_follow_main.py run --worktree <dir> --status-dir <dir> \\
        [--dry-run] [--start-dev-appliance --appliance-dir <dir> [--skip-visionrig]] \\
        [--watch-seconds N [--watch-interval-seconds 300]]

Exit codes for ``run``: 0 = moved, already current, or paused; 1 = nothing
was changed and a person should look (a guard refused, or GitHub gave no
usable answer); 2 = unusable arguments; 3 = moved, but the command afterwards
failed; 4 = moved and started, but the watch saw a red probe or another
commit. Stdlib only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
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
MARKER = "kaliv-dev-follow"
PAUSE_FILE = "PAUSE"
MAX_CANDIDATES = 10
MAX_CHECK_PAGES = 5
HTTP_TIMEOUT_SECONDS = 20
RESTART_TIMEOUT_SECONDS = 900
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


def judge_check_runs(runs: Sequence[object]) -> tuple[bool, str, dict]:
    """Is a commit fully green by its check-runs? Returns (green, why not, counts)."""
    counts: dict[str, int] = {}
    required = False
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
            required = True
    if not required:
        return False, f"check-run {REQUIRED_CHECK!r} is missing", counts
    return True, "", counts


def resolve_green(api_base: str = API_BASE, repository: str = REPOSITORY) -> dict:
    """The newest commit on main that is fully green, with what was asked."""
    query = urllib.parse.urlencode({"branch": BRANCH, "event": "push", "status": "completed", "per_page": 30})
    doc = _get_json(f"{api_base}/repos/{repository}/actions/workflows/{QUALIFICATION_WORKFLOW}/runs?{query}")
    if not isinstance(doc, dict) or not isinstance(doc.get("workflow_runs"), list):
        raise FollowError("GitHub's workflow-run answer has an unexpected shape")
    rejected: list[dict] = []
    seen: set[str] = set()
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
        green, why, counts = judge_check_runs(_check_runs(api_base, repository, sha))
        if green:
            return {
                "sha": sha,
                "qualification_run_id": run.get("id"),
                "check_runs": counts,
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


def check_worktree(worktree: Path, expected_remote: str) -> str:
    """Every guard that does not need GitHub. Returns the current HEAD."""
    if not worktree.is_dir():
        raise FollowError(f"{worktree} is not a directory")
    top = Path(_git_ok(worktree, "rev-parse", "--show-toplevel")).resolve()
    if top != worktree.resolve():
        raise Refused("worktree", f"{worktree} is not the top of a worktree")
    if not marker_path(worktree).is_file():
        raise Refused("marker", "this worktree was never opted in; run init on the dedicated dev worktree, never on the campaign checkout")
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


def move_to(worktree: Path, head: str, target: str, *, dry_run: bool) -> None:
    """Fetch main and the target by full SHA, check the direction, check out."""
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


def watch(
    probe: Callable[..., dict],
    *,
    backend_url: str,
    worker_url: str,
    seconds: int,
    interval: int,
    expected_sha: str,
    journal: Path,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Probe what was just started until ``seconds`` have passed. Every probe is journalled."""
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
    }
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a", encoding="utf-8") as handle:
        while True:
            record = probe(backend_url=backend_url, worker_url=worker_url, heartbeat=absent, heartbeat_settle_seconds=0.0)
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
            remaining = seconds - (clock() - started)
            if remaining <= 0:
                break
            sleep(min(interval, remaining))
    report["verdict"] = "healthy" if report["healthy_probes"] == report["probes"] else "unhealthy"
    return report


# ----------------------------------------------------------------- status ---
def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    try:
        pause = status_dir / PAUSE_FILE
        if pause.exists():
            first = pause.read_text(encoding="utf-8", errors="replace").strip().splitlines()[:1] if pause.is_file() else []
            receipt.update(outcome="paused", reason=(first[0][:200] if first else "PAUSE exists in the status directory"))
            code = 0
        else:
            head = check_worktree(worktree, expected_remote or f"https://github.com/{repository}")
            receipt["from_sha"] = head
            green = resolve_green(api_base, repository)
            receipt.update(to_sha=green["sha"], qualification_run_id=green["qualification_run_id"], check_runs=green["check_runs"])
            if green["sha"] == head:
                receipt.update(outcome="current", reason="the worktree is already at the newest green commit")
                code = 0
            else:
                move_to(worktree, head, green["sha"], dry_run=dry_run)
                receipt.update(outcome="would-move" if dry_run else "moved")
                code = 0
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
                            expected_sha=green["sha"],
                            journal=status_dir / f"watch-{green['sha'][:12]}.jsonl",
                        )
                        if receipt["watch"]["verdict"] != "healthy":
                            receipt.update(outcome="moved-unhealthy", reason="the appliance started, but the watch saw a red probe or another commit")
                            code = 4
    except Refused as exc:
        receipt.update(outcome="blocked", reason=str(exc), guard=exc.guard)
        code = 1
    except FollowError as exc:
        receipt.update(outcome="error", reason=str(exc))
        code = 1
    if not dry_run:
        write_receipt(status_dir, receipt)
    return code, receipt


def init(worktree: Path, status_dir: Path, expected_remote: str) -> dict:
    """Opt one worktree in. Refuses anything that is not a clean, detached checkout of the repository."""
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
    marker = marker_path(worktree)
    marker.write_text(json.dumps({"schema": SCHEMA, "opted_in_utc": _utc_now()}) + "\n", encoding="utf-8")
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
            p.add_argument("--watch-seconds", type=int, help="after a start, probe the appliance for this long")
            p.add_argument("--watch-interval-seconds", type=int, default=300)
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
        if args.command != "resolve":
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
            # Loaded before anything moves, so this file and the collector are from the same commit.
            collector = load_collector()
            try:
                watch_plan = {
                    "probe": collector.probe,
                    "backend_url": collector.loopback_url(args.backend_url, "--backend-url"),
                    "worker_url": collector.loopback_url(args.worker_url, "--worker-url"),
                    "seconds": args.watch_seconds,
                    "interval": args.watch_interval_seconds,
                }
            except collector.CollectorError as exc:
                raise FollowError(str(exc)) from exc
    except FollowError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, sort_keys=True))
        return 2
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
