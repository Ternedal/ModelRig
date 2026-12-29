#!/usr/bin/env python3
"""ADR-SYS-007 (draft): the dev worktree follows the newest green main, and nothing else.

scripts/dev_follow_main.py runs unattended on the rig. A mistake there moves
a checkout nobody is watching, so every guard is driven here against a fake
GitHub and throwaway repositories:

1. "Green" needs both answers: the qualification run on the push to main
   succeeded, and every check-run on the commit finished without a failure.
2. Only an opted-in worktree is moved, only forward, only when it is a clean
   detached checkout of the repository, and never while PAUSE exists.
3. When GitHub gives no usable answer, nothing is moved.
4. The command afterwards runs only after a real move, and its failure is
   reported, not hidden.
5. A receipt never claims to be evidence.
6. The watch after a start judges health with the soak gate's own probe, minus
   the supervisor heartbeat, and a red probe or another commit is exit 4.

Run: python3 tests/workflow_dev_follow_main.py
"""
from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import dev_follow_main as follow  # noqa: E402
from support.source_code import code_of  # noqa: E402

passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: {label}")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=True)
    return proc.stdout.strip()


REPO = "Ternedal/ModelRig"
TOKEN = "t0ken-that-must-never-be-printed"


ACTIONS = 15368   # the GitHub Actions app, as branch protection names it
OTHER_APP = 57789


def green_checks() -> list[dict]:
    """What a green push to main carries: the pull-request-only required check is there, skipped."""
    return [
        {"name": "stage-b-verdict", "status": "completed", "conclusion": "success", "app": {"id": ACTIONS}},
        {"name": "exact-head-core", "status": "completed", "conclusion": "success", "app": {"id": ACTIONS}},
        {"name": "legacy-merge-tree-equivalence", "status": "completed", "conclusion": "skipped", "app": {"id": ACTIONS}},
    ]


def required_checks() -> list[dict]:
    return [{"context": "exact-head-core", "app_id": ACTIONS}, {"context": "legacy-merge-tree-equivalence", "app_id": ACTIONS}]


REQUIRED = [("exact-head-core", ACTIONS), ("legacy-merge-tree-equivalence", ACTIONS)]


def workflow_run(run_id: int, workflow_id: int, name: str, **changes) -> dict:
    run = {"id": run_id, "workflow_id": workflow_id, "name": name, "status": "completed", "conclusion": "success", "run_started_at": "2026-12-29T08:00:00Z"}
    run.update(changes)
    return run


def green_runs() -> list[dict]:
    return [workflow_run(1, 1, "exact-head-qualification"), workflow_run(2, 2, "ci")]


def qualified(sha: str, run_id: int, **changes) -> dict:
    run = {"id": run_id, "head_sha": sha, "head_branch": "main", "event": "push", "status": "completed", "conclusion": "success"}
    run.update(changes)
    return run


class FakeGitHub(BaseHTTPRequestHandler):
    """The endpoints the tool asks, answered from class state."""

    runs: list[dict] = []
    checks: dict[str, list[dict]] = {}
    required: object = None          # the required_status_checks object of the branch answer
    sha_runs: dict[str, object] = {}  # workflow runs per commit; a commit not named has the green pair
    statuses: dict[str, object] = {}  # combined status per commit; a commit not named has none
    during: object = None             # called while the candidate list is being answered
    mode = "ok"
    seen: list[dict] = []

    def log_message(self, *args) -> None:
        pass

    def _send(self, status: int, raw: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        split = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(split.query))
        FakeGitHub.seen.append({"path": split.path, "query": query, "authorization": self.headers.get("Authorization"), "agent": self.headers.get("User-Agent")})
        if FakeGitHub.mode == "http500":
            return self._send(500, b"{}")
        if FakeGitHub.mode == "notjson":
            return self._send(200, b"<html>")
        if split.path == f"/repos/{REPO}/actions/workflows/exact-head-qualification.yml/runs":
            if FakeGitHub.during is not None:
                FakeGitHub.during()
            doc = [] if FakeGitHub.mode == "shape" else {"workflow_runs": (["x"] if FakeGitHub.mode == "runshape" else []) + FakeGitHub.runs}
            return self._send(200, json.dumps(doc).encode())
        if split.path == f"/repos/{REPO}/branches/main":
            return self._send(200, json.dumps({"name": "main", "protection": {"enabled": True, "required_status_checks": FakeGitHub.required}}).encode())
        if split.path == f"/repos/{REPO}/actions/runs":
            listed = FakeGitHub.sha_runs.get(query.get("head_sha", ""), green_runs())
            doc = listed if not isinstance(listed, list) else {"total_count": len(listed) + (1 if FakeGitHub.mode == "shortruns" else 0), "workflow_runs": listed}
            return self._send(200, json.dumps(doc).encode())
        if split.path.startswith(f"/repos/{REPO}/commits/") and split.path.endswith("/status"):
            sha = split.path[len(f"/repos/{REPO}/commits/"): -len("/status")]
            return self._send(200, json.dumps(FakeGitHub.statuses.get(sha, {"state": "pending", "total_count": 0, "statuses": []})).encode())
        prefix, suffix = f"/repos/{REPO}/commits/", "/check-runs"
        if split.path.startswith(prefix) and split.path.endswith(suffix):
            runs = FakeGitHub.checks.get(split.path[len(prefix): -len(suffix)], [])
            if FakeGitHub.mode == "checkshape":
                return self._send(200, json.dumps({"total_count": "3", "check_runs": runs}).encode())
            page, size = int(query.get("page", "1")), 2 if FakeGitHub.mode == "paged" else 100
            total = len(runs) + (1 if FakeGitHub.mode == "short" else 0)
            return self._send(200, json.dumps({"total_count": total, "check_runs": runs[(page - 1) * size: page * size]}).encode())
        return self._send(404, b"{}")


class FakeAppliance(BaseHTTPRequestHandler):
    """Backend and worker health on one loopback origin."""

    full_ok = True
    tools_ok = True
    commit: str | None = None
    delay = 0.0   # seconds before every answer: a slow or stalled appliance
    hits = 0      # requests that have arrived, counted before the delay

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        FakeAppliance.hits += 1
        if FakeAppliance.delay:
            time.sleep(FakeAppliance.delay)
        try:
            self.answer()
        except (BrokenPipeError, ConnectionResetError):
            pass   # the prober gave up on a slow answer

    def answer(self) -> None:
        if self.path == "/healthz":
            doc = {"status": "ok", "version": "dev"}
        elif self.path == "/health/full":
            doc = {"ok": FakeAppliance.full_ok, "checks": {"tools": {"ok": FakeAppliance.tools_ok}}, "faults": [], "build": {"commit_sha": FakeAppliance.commit}}
        else:
            self.send_response(404)
            self.end_headers()
            return
        raw = json.dumps(doc).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


appliance = ThreadingHTTPServer(("127.0.0.1", 0), FakeAppliance)
threading.Thread(target=appliance.serve_forever, daemon=True).start()
APPLIANCE = f"http://127.0.0.1:{appliance.server_address[1]}"

server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
threading.Thread(target=server.serve_forever, daemon=True).start()
API = f"http://127.0.0.1:{server.server_address[1]}"

# --- 1a. the check-run verdict, rule by rule ------------------------------------------
green, why, counts = follow.judge_check_runs(green_checks())
check(green and why == "" and counts == {"success": 2, "skipped": 1}, "finished, none failed, the required check succeeded -> green, with counts")
for conclusion in ("failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale", None, ""):
    runs = green_checks() + [{"name": "CodeQL", "status": "completed", "conclusion": conclusion}]
    green, why, _ = follow.judge_check_runs(runs)
    check(not green and "CodeQL" in why, f"one check-run that ended {conclusion!r} -> not green")
for status in ("in_progress", "queued", "waiting", None):
    runs = green_checks() + [{"name": "ci", "status": status, "conclusion": None}]
    green, why, _ = follow.judge_check_runs(runs)
    check(not green and "has not finished" in why, f"a check-run that is {status!r} -> not green")
check(follow.judge_check_runs(green_checks()[1:])[1] == "check-run 'stage-b-verdict' is missing", "without the Stage B verdict -> not green")
check(not follow.judge_check_runs([])[0], "no check-runs at all -> not green")
for conclusion in ("skipped", "neutral"):
    runs = [{"name": "stage-b-verdict", "status": "completed", "conclusion": conclusion}] + green_checks()[1:]
    check(not follow.judge_check_runs(runs)[0], f"a Stage B verdict that was {conclusion} -> not green")
check(not follow.judge_check_runs(green_checks() + ["x"])[0] and not follow.judge_check_runs([{"status": "completed", "conclusion": "success"}])[0], "a malformed check-run -> not green")
check(follow.ACCEPTED_CONCLUSIONS == frozenset({"success", "skipped", "neutral"}) and follow.REQUIRED_CHECK == "stage-b-verdict", "the accepted conclusions and the required check are pinned")
check((follow.MAX_CANDIDATES, follow.MAX_CHECK_PAGES, follow.HTTP_TIMEOUT_SECONDS, follow.RESTART_TIMEOUT_SECONDS) == (10, 5, 20, 900), "the limits are pinned: ten candidates, five pages, 20 s per request, 15 min for the command afterwards")

with tempfile.TemporaryDirectory(prefix="dev-follow-") as tmp:
    base = Path(tmp)
    origin = base / "origin.git"
    seed = base / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    shas: list[str] = []
    for n in range(1, 5):
        (seed / "file.txt").write_text(f"commit {n}\n", encoding="utf-8")
        git(seed, "add", "-A")
        git(seed, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", f"c{n}")
        shas.append(git(seed, "rev-parse", "HEAD"))
    c1, c2, c3, c4 = shas
    git(seed, "checkout", "-q", "-b", "side", c2)
    (seed / "side.txt").write_text("not on main\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "side")
    off_main = git(seed, "rev-parse", "HEAD")
    git(base, "clone", "-q", "--bare", str(seed), str(origin))
    git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")

    status = base / "status"
    cli = [sys.executable, "-B", str(ROOT / "scripts" / "dev_follow_main.py"), "--api-base", API, "--expected-remote", str(origin)]

    clones = iter(range(1, 1000))

    def clone(name: str, at: str, *, opt_in: bool = True, linked: bool = True, status_dir: Path | None = None) -> Path:
        """A dedicated dev worktree: a linked worktree of a clone, opted in. ``linked=False`` gives the clone itself."""
        number = next(clones)
        primary = base / f"{name}-{number}" if not linked else base / f"{name}-{number}-campaign"
        git(base, "clone", "-q", str(origin), str(primary))
        git(primary, "checkout", "-q", "--detach", at)
        if not linked:
            return primary
        tree = base / f"{name}-{number}"
        git(primary, "worktree", "add", "-q", "--detach", str(tree), at)
        if opt_in:
            proc = subprocess.run([*cli, "init", "--worktree", str(tree), "--status-dir", str(status_dir or status)], capture_output=True, text=True)
            assert proc.returncode == 0, proc.stdout
        return tree

    def run(tree: Path, *extra: str, env: dict | None = None, status_dir: Path | None = None) -> tuple[int, dict, str]:
        clean = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")}
        clean.update(env or {})
        # The timeout is for a watch that does not stop: the child is killed and the test fails.
        proc = subprocess.run([*cli, "run", "--worktree", str(tree), "--status-dir", str(status_dir or status), *extra], capture_output=True, text=True, env=clean, timeout=120)
        doc = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
        return proc.returncode, doc, proc.stdout + proc.stderr

    def head(tree: Path) -> str:
        return git(tree, "rev-parse", "HEAD")

    def world(runs: list[dict], checks: dict[str, list[dict]] | None = None, mode: str = "ok", *, required: object = "default",
              sha_runs: dict[str, object] | None = None, statuses: dict[str, object] | None = None, during=None) -> None:
        FakeGitHub.runs, FakeGitHub.mode = runs, mode
        FakeGitHub.checks = checks if checks is not None else {run["head_sha"]: green_checks() for run in runs if isinstance(run.get("head_sha"), str)}
        FakeGitHub.required = {"contexts": [item["context"] for item in required_checks()], "checks": required_checks()} if required == "default" else required
        FakeGitHub.sha_runs, FakeGitHub.statuses, FakeGitHub.during = sha_runs or {}, statuses or {}, during
        FakeGitHub.seen.clear()

    # --- 1b. which commit is the newest green one ---------------------------------------
    dev = clone("dev", c1)
    world([qualified(c3, 30), qualified(c2, 20), qualified(c1, 10)])
    code, receipt, text = run(dev)
    check(code == 0 and receipt.get("outcome") == "moved" and head(dev) == c3, "the worktree moves to the newest green commit on main")
    check((receipt.get("from_sha"), receipt.get("to_sha"), receipt.get("qualification_run_id")) == (c1, c3, 30), "the receipt names where it came from, where it went and the run that qualified it")
    check(receipt.get("check_runs") == {"success": 2, "skipped": 1}, "the receipt counts the check-runs it accepted")
    check(receipt.get("schema") == follow.SCHEMA and receipt.get("channel") == "dev" and receipt.get("evidence") is False, "a receipt says dev channel and never evidence")
    asked = FakeGitHub.seen[0]
    check(asked["query"] == {"branch": "main", "event": "push", "status": "completed", "per_page": "30"} and asked["agent"] == "kaliv-dev-follow", "GitHub is asked for completed pushes to main")
    check(all(entry["authorization"] is None for entry in FakeGitHub.seen), "without a token no credential is sent")
    check([entry["path"].rsplit("/", 1)[-1] for entry in FakeGitHub.seen] == ["runs", "main", "check-runs", "runs", "status"],
          "one pass costs five requests when the newest qualified push is green: the pushes, the required checks, and the commit's check-runs, workflow runs and statuses")
    check(json.loads((status / "last-run.json").read_text(encoding="utf-8")) == receipt, "the receipt is written to the status directory")
    code, receipt, _ = run(dev)
    check(code == 0 and receipt.get("outcome") == "current" and head(dev) == c3, "a second pass finds the worktree current and changes nothing")
    lines = (status / "history.jsonl").read_text(encoding="utf-8").splitlines()
    check([json.loads(line)["outcome"] for line in lines] == ["moved", "current"], "every pass is appended to the history")
    check(git(dev, "status", "--porcelain") == "" and subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=str(dev), capture_output=True).returncode != 0, "after a move the worktree is clean and still a detached commit")

    FakeGitHub.seen.clear()
    code, receipt, text = run(dev, env={"GITHUB_TOKEN": TOKEN})
    check(code == 0 and FakeGitHub.seen and all(entry["authorization"] == "Bearer " + TOKEN for entry in FakeGitHub.seen) and TOKEN not in text, "a token in the environment is sent and never printed")
    check(TOKEN not in (status / "history.jsonl").read_text(encoding="utf-8"), "...and never written to the status directory")
    FakeGitHub.seen.clear()
    code, _, text = run(dev, env={"GH_TOKEN": TOKEN})
    check(code == 0 and FakeGitHub.seen and all(entry["authorization"] == "Bearer " + TOKEN for entry in FakeGitHub.seen) and TOKEN not in text, "GH_TOKEN is honoured the same way")

    # The newest qualified push is not fully green: fall back to the newest one that is.
    for label, bad in (
        ("a failed check-run beside a green qualification", green_checks() + [{"name": "CodeQL", "status": "completed", "conclusion": "failure"}]),
        ("a check-run still running", green_checks() + [{"name": "ci", "status": "in_progress", "conclusion": None}]),
        ("no Stage B verdict", green_checks()[1:]),
    ):
        tree = clone("fallback", c1)
        world([qualified(c4, 40), qualified(c3, 30)], {c4: bad, c3: green_checks()})
        code, receipt, _ = run(tree)
        check(code == 0 and head(tree) == c3 and receipt.get("to_sha") == c3, f"{label}: that commit is passed over for the newest fully green one")
    world([qualified(c4, 40), qualified(c3, 30), qualified(c2, 20)], {c4: green_checks() + [{"name": "CodeQL", "status": "completed", "conclusion": "failure"}], c3: green_checks()[1:], c2: green_checks()[1:]})
    code, receipt, _ = run(clone("why", c1))
    check(code == 1 and str(receipt.get("reason")).endswith("newest was refused because check-run 'CodeQL' ended 'failure'") and "3 newest" in str(receipt.get("reason")), "when nothing is green the reason says why the newest was refused, and how many were looked at")

    # At most ten candidates are looked at; an older green commit behind ten refused ones is not reached.
    fakes = [f"{n:040x}" for n in range(1, 12)]
    for refused_first, expect_code, expect_head in ((9, 0, c3), (10, 1, c1)):
        tree = clone("cap", c1)
        runs = [qualified(sha, 100 - i) for i, sha in enumerate(fakes[:refused_first])] + [qualified(c3, 30)]
        world(runs, {**{sha: green_checks()[1:] for sha in fakes}, c3: green_checks()})
        code, receipt, _ = run(tree)
        check(code == expect_code and head(tree) == expect_head, f"{refused_first} refused candidates before a green one: exit {expect_code}")

    tree = clone("none-green", c1)
    world([qualified(c4, 40), qualified(c3, 30)], {c4: green_checks()[1:], c3: green_checks()[1:]})
    code, receipt, _ = run(tree)
    check(code == 1 and receipt.get("outcome") == "error" and head(tree) == c1 and "no fully green commit" in str(receipt.get("reason")), "no fully green commit: nothing moves, exit 1")

    for label, runs in (
        ("the qualification failed", [qualified(c4, 40, conclusion="failure"), qualified(c2, 20)]),
        ("the qualification was cancelled", [qualified(c4, 40, conclusion="cancelled"), qualified(c2, 20)]),
        ("the run is on another branch", [qualified(c4, 40, head_branch="train/x"), qualified(c2, 20)]),
        ("the run is a pull request", [qualified(c4, 40, event="pull_request"), qualified(c2, 20)]),
        ("the run has not finished", [qualified(c4, 40, status="in_progress", conclusion=None), qualified(c2, 20)]),
        ("the run names an abbreviated commit", [qualified(c4[:12], 40), qualified(c2, 20)]),
    ):
        tree = clone("skip", c1)
        world(runs, {c4: green_checks(), c4[:12]: green_checks(), c2: green_checks()})
        code, receipt, _ = run(tree)
        check(code == 0 and head(tree) == c2, f"{label}: it is not a candidate")

    # Check-runs come in pages; a list GitHub says is longer than what it returned is refused.
    tree = clone("paged", c1)
    world([qualified(c3, 30)], mode="paged")
    code, receipt, _ = run(tree)
    check(code == 0 and head(tree) == c3 and receipt.get("check_runs") == {"success": 2, "skipped": 1}, "check-runs are read across pages")
    world([qualified(c3, 30)], {c3: green_checks()[:2] + [{"name": "late", "status": "completed", "conclusion": "failure"}]}, mode="paged")
    tree = clone("paged-red", c1)
    code, _, _ = run(tree)
    check(code == 1 and head(tree) == c1, "a failure on the second page is seen")
    many = green_checks() + [{"name": f"job-{n}", "status": "completed", "conclusion": "success"} for n in range(8)]
    for count, expect_code in ((10, 0), (11, 1)):
        tree = clone("pages", c1)
        world([qualified(c3, 30)], {c3: many[:count]}, mode="paged")
        code, receipt, _ = run(tree)
        check(code == expect_code and head(tree) == (c3 if expect_code == 0 else c1), f"{count} check-runs at two per page: {'five pages are read' if expect_code == 0 else 'a sixth page is not, and the list counts as incomplete'}")
    tree = clone("short", c1)
    world([qualified(c3, 30)], mode="short")
    code, receipt, _ = run(tree)
    check(code == 1 and head(tree) == c1 and "incomplete" in str(receipt.get("reason")), "an incomplete check-run list moves nothing")

    # --- 3. no usable answer from GitHub -------------------------------------------------
    for mode, needle in (("http500", "GitHub answered 500"), ("notjson", "not JSON"), ("shape", "workflow-run answer has an unexpected shape"), ("runshape", "workflow-run answer has an unexpected shape"), ("checkshape", "check-run answer has an unexpected shape")):
        tree = clone(f"api-{mode}", c1)
        world([qualified(c3, 30)], mode=mode)
        code, receipt, _ = run(tree)
        check(code == 1 and receipt.get("outcome") == "error" and needle in str(receipt.get("reason")) and head(tree) == c1, f"GitHub {mode}: nothing moves, exit 1")
    tree = clone("api-down", c1)
    proc = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "dev_follow_main.py"), "--api-base", "http://127.0.0.1:9", "--expected-remote", str(origin), "run", "--worktree", str(tree), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 1 and "could not be reached" in proc.stdout and head(tree) == c1, "GitHub unreachable: nothing moves, exit 1")
    world([], {})
    code, _, _ = run(clone("api-empty", c1))
    check(code == 1, "no qualified push at all: exit 1")

    # --- 2. the guards ---------------------------------------------------------------------
    world([qualified(c3, 30)])
    campaign = clone("campaign", c1, opt_in=False)
    code, receipt, _ = run(campaign)
    check(code == 1 and receipt.get("guard") == "marker" and head(campaign) == c1, "a clean detached checkout that was never opted in is not touched")
    check(not FakeGitHub.seen, "...and GitHub is not even asked")

    dirty = clone("dirty", c1)
    (dirty / "file.txt").write_text("local edit\n", encoding="utf-8")
    code, receipt, _ = run(dirty)
    check(code == 1 and receipt.get("guard") == "dirty" and head(dirty) == c1 and (dirty / "file.txt").read_text(encoding="utf-8") == "local edit\n", "a worktree with a local change is not touched")
    untracked = clone("untracked", c1)
    (untracked / "notes.md").write_text("mine\n", encoding="utf-8")
    code, receipt, _ = run(untracked)
    check(code == 1 and receipt.get("guard") == "dirty" and head(untracked) == c1, "a worktree with an untracked file is not touched")

    branch = clone("branch", c1)
    git(branch, "checkout", "-q", "-b", "work")
    code, receipt, _ = run(branch)
    check(code == 1 and receipt.get("guard") == "branch" and head(branch) == c1 and git(branch, "symbolic-ref", "--short", "HEAD") == "work", "a worktree on a branch is not touched")

    ahead = clone("ahead", c4)
    code, receipt, _ = run(ahead)
    check(code == 1 and receipt.get("guard") == "direction" and head(ahead) == c4, "a worktree ahead of the green commit is not moved back")
    diverged = clone("diverged", off_main)
    code, receipt, _ = run(diverged)
    check(code == 1 and receipt.get("guard") == "direction" and head(diverged) == off_main, "a worktree on a commit beside main is not moved")

    world([qualified(off_main, 99)])
    beside = clone("beside", c1)
    code, receipt, _ = run(beside)
    check(code == 1 and receipt.get("guard") == "not-on-main" and head(beside) == c1, "a green commit that is not on main is refused")
    world([qualified("f" * 40, 98)])
    code, receipt, _ = run(beside)
    check(code == 1 and receipt.get("outcome") == "error" and head(beside) == c1, "a green commit the remote does not have moves nothing")

    world([qualified(c3, 30)])
    elsewhere = clone("elsewhere", c1)
    git(elsewhere, "remote", "set-url", "origin", str(seed))
    code, receipt, _ = run(elsewhere)
    check(code == 1 and receipt.get("guard") == "remote" and head(elsewhere) == c1, "a worktree whose origin is another repository is not touched")
    nested = clone("nested", c1)
    (nested / "sub").mkdir()
    code, receipt, _ = run(nested / "sub")
    check(code == 1 and receipt.get("guard") == "worktree" and head(nested) == c1, "a directory inside a worktree is not a worktree")
    check(follow._same_remote("git@github.com:Ternedal/ModelRig.git", "https://github.com/Ternedal/ModelRig") and follow._same_remote("https://github.com/ternedal/modelrig/", "https://github.com/Ternedal/ModelRig.git") and not follow._same_remote("https://github.com/Other/ModelRig", "https://github.com/Ternedal/ModelRig") and not follow._same_remote("https://example.invalid/Ternedal/ModelRig", "https://github.com/Ternedal/ModelRig"), "the remote is compared as a repository, not as a string")
    same = follow._same_remote
    check(same("https://x-access-token:s3cret@github.com/Ternedal/ModelRig.git", "https://github.com/Ternedal/ModelRig") and same("https://an001@GitHub.com/Ternedal/ModelRig", "https://github.com/Ternedal/ModelRig"), "credentials in the rig's remote URL do not make it another repository")
    check(not same("https://github.com.evil.invalid/Ternedal/ModelRig", "https://github.com/Ternedal/ModelRig") and not same("https://github.com@evil.invalid/Ternedal/ModelRig", "https://github.com/Ternedal/ModelRig") and not same("https://github.com/Ternedal/ModelRig-fork", "https://github.com/Ternedal/ModelRig") and not same("https://github.com/Ternedal", "https://github.com/Ternedal/ModelRig"), "a look-alike host, a host hidden behind a user name, a fork and a bare owner are all another repository")
    check(same(str(origin) + "/", str(origin)) and not same(str(origin), str(seed)) and not same("", "https://github.com/Ternedal/ModelRig"), "local paths compare as paths, and an empty remote matches nothing")
    cred = clone("cred", c1, opt_in=False)
    git(cred, "remote", "set-url", "origin", "https://user:" + TOKEN + "@github.com/Other/Repo.git")
    proc = subprocess.run([*cli[:3], "--expected-remote", "https://github.com/Ternedal/ModelRig", "init", "--worktree", str(cred), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 1 and TOKEN not in proc.stdout + proc.stderr, "a refused remote is not echoed, so a credential in it is not printed")

    gone = base / "no-such-worktree"
    code, receipt, _ = run(gone)
    check(code == 1 and receipt.get("outcome") == "error" and "is not a directory" in str(receipt.get("reason")), "a worktree that does not exist is reported, not crashed on")

    # The checks behind the checks: each one is driven alone, with git answering wrongly in one place.
    real_git = follow._git

    def in_process(tree: Path, overrides) -> tuple[int, dict]:
        calls: dict[tuple, int] = {}

        def fake(worktree, *args):
            calls[args] = calls.get(args, 0) + 1
            for matches, answer in overrides:
                if matches(args, calls[args]):
                    return answer
            return real_git(worktree, *args)

        follow._git = fake
        try:
            return follow.run(tree, status, api_base=API, repository=REPO, expected_remote=str(origin))
        finally:
            follow._git = real_git

    world([qualified(c3, 30)])
    for label, overrides, needle in (
        ("git itself fails", [(lambda a, n: a == ("status", "--porcelain"), (128, "warning: first line\nfatal: boom"))], "git status failed: fatal: boom"),
        ("HEAD is not a commit id", [(lambda a, n: a == ("rev-parse", "HEAD"), (0, "garbage"))], "git gave no commit for HEAD"),
        ("the fetch returned another commit", [(lambda a, n: a == ("rev-parse", "FETCH_HEAD"), (0, c4))], "the fetch did not return the commit that was asked for"),
        ("git cannot compare the commits", [(lambda a, n: a[:1] == ("merge-base",), (128, "fatal: bad object"))], "git could not compare the two commits"),
        ("checkout reports success without moving", [(lambda a, n: a[:1] == ("checkout",), (0, ""))], "HEAD is not the green commit after checkout"),
        ("the tree is dirty after checkout", [(lambda a, n: a == ("status", "--porcelain") and n == 3, (0, " M file.txt"))], "the worktree is not clean after checkout"),
    ):
        tree = clone("unit", c1)
        code, receipt = in_process(tree, overrides)
        check(code == 1 and receipt.get("outcome") == "error" and needle in str(receipt.get("reason")), f"{label}: reported as an error, by name")
    tree = clone("unit-target", c1)
    try:
        follow.move_to(tree, c1, c3[:12], dry_run=True)
        refused = False
    except follow.FollowError as exc:
        refused = "not a full commit SHA" in str(exc)
    check(refused and head(tree) == c1, "an abbreviated target is refused before git is asked")

    # PAUSE: an expected state, exit 0, nothing asked and nothing moved.
    paused_status = base / "paused-status"
    paused = clone("paused", c1, status_dir=paused_status)
    (paused_status / "PAUSE").write_text("rigdag 26/12\nsecond line\n", encoding="utf-8")
    world([qualified(c3, 30)])
    code, receipt, _ = run(paused, status_dir=paused_status)
    check(code == 0 and receipt.get("outcome") == "paused" and receipt.get("reason") == "rigdag 26/12" and head(paused) == c1 and not FakeGitHub.seen, "PAUSE stops the pass before anything is asked or moved, and its first line is the reason")
    (paused_status / "PAUSE").write_text("x" * 250 + "\n", encoding="utf-8")
    code, receipt, _ = run(paused, status_dir=paused_status)
    check(code == 0 and receipt.get("reason") == "x" * 200, "a long first line is cut at 200 characters")
    (paused_status / "PAUSE").write_text("", encoding="utf-8")
    code, receipt, _ = run(paused, status_dir=paused_status)
    check(code == 0 and receipt.get("outcome") == "paused" and head(paused) == c1, "an empty PAUSE file pauses too")
    (paused_status / "PAUSE").unlink()
    code, receipt, _ = run(paused, status_dir=paused_status)
    check(code == 0 and receipt.get("outcome") == "moved" and head(paused) == c3, "removing PAUSE lets the next pass move")

    dry_status = base / "dry-status"
    dry = clone("dry", c1, status_dir=dry_status)
    code, receipt, _ = run(dry, "--dry-run", status_dir=dry_status)
    check(code == 0 and receipt.get("outcome") == "would-move" and receipt.get("to_sha") == c3 and head(dry) == c1
          and not (dry_status / "last-run.json").exists() and not (dry_status / "history.jsonl").exists(), "--dry-run says what it would do, moves nothing and writes no receipt")

    # --- 3a. Review 6542978384, P2.1: nothing moves unless the whole commit is proved green ----
    def refused(label: str, needle: str, **kwargs) -> None:
        tree = clone("proof", c1)
        world([qualified(c3, 30)], **kwargs)
        code, receipt, _ = run(tree)
        check(code == 1 and head(tree) == c1 and needle in str(receipt.get("reason")), f"{label}: the checkout does not move ({receipt.get('reason')})")

    verdict_only = [green_checks()[0]]

    # Re-review of 29/12: a run's own word "skipped" is not taken for it. Its jobs are asked.
    skipped_rig = workflow_run(3, 3, "rig", conclusion="skipped", check_suite_id=1003)

    def rig_job(name: str, conclusion: str | None = "skipped", suite: object = 1003, status: str = "completed") -> dict:
        return {"name": name, "status": status, "conclusion": conclusion, "app": {"id": ACTIONS}, "check_suite": {"id": suite} if suite is not None else None}

    refused("a workflow run that calls itself skipped, with none of its jobs listed", "workflow run 'rig' ended 'skipped', with none of its jobs listed",
            sha_runs={c3: green_runs() + [skipped_rig]})
    refused("a workflow run that calls itself skipped while a job of it succeeded", "workflow run 'rig' ended 'skipped', but 1 of its 2 jobs were not skipped",
            sha_runs={c3: green_runs() + [skipped_rig]}, checks={c3: green_checks() + [rig_job("rig-a"), rig_job("rig-b", "success")]})
    refused("a workflow run that calls itself skipped while a job of it was neutral", "workflow run 'rig' ended 'skipped', but 1 of its 2 jobs were not skipped",
            sha_runs={c3: green_runs() + [skipped_rig]}, checks={c3: green_checks() + [rig_job("rig-a"), rig_job("rig-b", "neutral")]})
    refused("a workflow run that calls itself skipped, its jobs listed under another run's check suite", "with none of its jobs listed",
            sha_runs={c3: green_runs() + [skipped_rig]}, checks={c3: green_checks() + [rig_job("rig-a", suite=1004)]})
    refused("a workflow run that calls itself skipped and names no check suite", "with none of its jobs listed",
            sha_runs={c3: green_runs() + [workflow_run(3, 3, "rig", conclusion="skipped")]}, checks={c3: green_checks() + [rig_job("rig-a", suite=None)]})
    for conclusion_of, jobs, want in (
            ("success", [], (True, "")),
            ("failure", [rig_job("x")], (False, "ended 'failure'")),
            (None, [], (False, "ended None")),
            ("skipped", [rig_job("x"), rig_job("y")], (True, "")),
            ("skipped", [rig_job("x"), rig_job("y", "success", suite=6)], (True, "")),
            ("skipped", [rig_job("x", status="in_progress")], (False, "ended 'skipped', but 1 of its 1 jobs were not skipped")),
            ("skipped", [rig_job("x", suite=6)], (False, "ended 'skipped', with none of its jobs listed")),
            ("skipped", ["x", {"name": "y"}], (False, "ended 'skipped', with none of its jobs listed"))):
        got = follow.run_ended_green({"check_suite_id": 1003, "conclusion": conclusion_of}, jobs)
        check(got == want, f"a run that ended {conclusion_of} with {len(jobs)} check-runs listed: {got}")
    for label, nameless in (("an empty check suite", {}), ("a check suite without an id", {"id": None})):
        got = follow.run_ended_green({"conclusion": "skipped"}, [{"name": "x", "status": "completed", "conclusion": "skipped", "check_suite": nameless}])
        check(got == (False, "ended 'skipped', with none of its jobs listed"), f"a run that names no check suite is not matched by a job with {label}: {got}")
    check(not follow.judge_workflow_runs(green_runs() + [skipped_rig])[0] and follow.judge_workflow_runs(green_runs() + [skipped_rig], [rig_job("rig-a")]) == (True, ""),
          "without the commit's check-runs a skipped run is not green; with its skipped job it is")
    refused("a green qualification and only the Stage B verdict", "required check 'exact-head-core' is missing", checks={c3: verdict_only})
    refused("a required check from another app", "required check 'exact-head-core' is missing",
            checks={c3: [green_checks()[0], {**green_checks()[1], "app": {"id": OTHER_APP}}, green_checks()[2]]})
    refused("a required check that was skipped", "required check 'exact-head-core' ended 'skipped'",
            checks={c3: [green_checks()[0], {**green_checks()[1], "conclusion": "skipped"}, green_checks()[2]]})
    refused("a required check that was neutral", "required check 'exact-head-core' ended 'neutral'",
            checks={c3: [green_checks()[0], {**green_checks()[1], "conclusion": "neutral"}, green_checks()[2]]})
    refused("the pull-request-only check missing altogether", "required check 'legacy-merge-tree-equivalence' is missing", checks={c3: green_checks()[:2]})
    refused("the pull-request-only check neutral", "required check 'legacy-merge-tree-equivalence' ended 'neutral'",
            checks={c3: green_checks()[:2] + [{**green_checks()[2], "conclusion": "neutral"}]})
    refused("a required check listed green and red", "ended 'failure'", checks={c3: green_checks() + [{**green_checks()[1], "conclusion": "failure"}]})
    for status_now in ("queued", "in_progress", "waiting", "requested", "pending"):
        refused(f"a workflow run that is {status_now}, before its first check-run", "workflow run 'codeql' has not finished",
                sha_runs={c3: green_runs() + [workflow_run(3, 3, "codeql", status=status_now, conclusion=None)]})
    for conclusion in ("failure", "cancelled", "timed_out", "startup_failure", "action_required", "stale", "neutral", None):
        refused(f"a workflow run that ended {conclusion}, its check-runs green", f"workflow run 'ci' ended {conclusion!r}",
                sha_runs={c3: [green_runs()[0], workflow_run(2, 2, "ci", conclusion=conclusion)]})
    refused("no workflow run listed for the commit", "lists no workflow run", sha_runs={c3: []})
    refused("a list of workflow runs that GitHub says is longer", "is incomplete", mode="shortruns")
    refused("a workflow run that cannot be read", "unexpected shape", sha_runs={c3: green_runs() + ["x"]})
    refused("workflow runs answered as a bare list", "unexpected shape", sha_runs={c3: "bare"})
    for state in ("failure", "error", "pending"):
        refused(f"a commit status that is {state}", f"commit statuses are {state!r}", statuses={c3: {"state": state, "total_count": 1}})
    refused("a commit-status answer that cannot be read", "unexpected shape", statuses={c3: {"state": "success"}})
    refused("branch protection without required checks", "lists no required checks", required={"contexts": [], "checks": []})
    refused("no protection in the branch answer", "no required checks", required=None)
    refused("a required check that cannot be read", "cannot be read", required={"contexts": [], "checks": ["exact-head-core"]})
    for label, kwargs in (
        ("a commit status that is green", {"statuses": {c3: {"state": "success", "total_count": 2}}}),
        ("a workflow run that ended skipped, and every job of it was skipped",
         {"sha_runs": {c3: green_runs() + [skipped_rig]}, "checks": {c3: green_checks() + [rig_job("rig-a"), rig_job("rig-b")]}}),
        ("an older red run of a workflow whose newest run is green", {"sha_runs": {c3: green_runs() + [workflow_run(0, 2, "ci", conclusion="failure", run_started_at="2026-12-29T07:00:00Z")]}}),
        ("protection that lists contexts without apps", {"required": {"contexts": ["exact-head-core", "legacy-merge-tree-equivalence"]}}),
        ("protection that names no app for a check", {"required": {"contexts": [], "checks": [{"context": "exact-head-core", "app_id": None}]}}),
    ):
        tree = clone("proved", c1)
        world([qualified(c3, 30)], **kwargs)
        code, receipt, _ = run(tree)
        check(code == 0 and head(tree) == c3, f"{label}: the commit is green and the checkout moves ({receipt.get('reason')})")
    tree = clone("older-green", c1)
    world([qualified(c4, 40), qualified(c3, 30)], sha_runs={c4: green_runs() + [workflow_run(3, 3, "codeql", status="queued", conclusion=None)]})
    code, receipt, _ = run(tree)
    check(code == 0 and head(tree) == c3 and receipt.get("to_sha") == c3, "a newest push with a workflow still queued is passed over for the newest proved one")
    check(follow.judge_check_runs(green_checks(), REQUIRED)[0] and follow.judge_check_runs(verdict_only)[0] and not follow.judge_check_runs(verdict_only, REQUIRED)[0],
          "the required checks are asked for by name; without the list only the verdict is")
    check(follow.judge_workflow_runs(green_runs()) == (True, "") and follow.judge_statuses({"state": "pending", "total_count": 0}) == (True, "")
          and not follow.judge_statuses({"state": "success", "total_count": True})[0] and not follow.judge_workflow_runs(None)[0],
          "green runs and a commit without statuses pass; an answer of another shape does not")
    check(follow.PULL_REQUEST_ONLY == frozenset({"legacy-merge-tree-equivalence"}) and follow.RUN_GREEN == frozenset({"success", "skipped"}),
          "one required check may be skipped on a push, and a run is green as success or as all skipped")

    # --- 3b. Review 6542978384, P2.2: PAUSE and the worktree are looked at again before the checkout ---
    def meanwhile(action):
        """Something happens on the rig while GitHub is being asked."""
        done = []

        def once() -> None:
            if not done:
                done.append(True)
                action()
        return once

    late_status = base / "late-status"
    late = clone("late-pause", c1, status_dir=late_status)
    world([qualified(c3, 30)], during=meanwhile(lambda: (late_status / "PAUSE").write_text("rigdag begynder\n", encoding="utf-8")))
    code, receipt, _ = run(late, status_dir=late_status)
    check(code == 0 and receipt.get("outcome") == "paused" and receipt.get("reason") == "rigdag begynder" and head(late) == c1 and receipt.get("to_sha") == c3,
          f"PAUSE written while GitHub was being asked stops the pass before the checkout ({receipt.get('outcome')}, {receipt.get('reason')})")
    (late_status / "PAUSE").unlink()
    code, receipt, _ = run(late, status_dir=late_status)
    check(code == 0 and receipt.get("outcome") == "moved" and head(late) == c3, "...and the next pass, with PAUSE gone, moves")
    for label, action_for, guard, stays in (
        ("HEAD moved by hand", lambda tree: (lambda: git(tree, "checkout", "-q", "--detach", c2)), "moved-meanwhile", c2),
        ("a file edited", lambda tree: (lambda: (tree / "file.txt").write_text("edited meanwhile\n", encoding="utf-8")), "dirty", c1),
        ("a branch checked out", lambda tree: (lambda: git(tree, "checkout", "-q", "-b", "work-meanwhile")), "branch", c1),
        ("the marker removed", lambda tree: (lambda: follow.marker_path(tree).unlink()), "marker", c1),
    ):
        tree = clone("meanwhile", c1)
        world([qualified(c3, 30)], during=meanwhile(action_for(tree)))
        code, receipt, _ = run(tree)
        check(code == 1 and receipt.get("outcome") == "blocked" and receipt.get("guard") == guard and head(tree) == stays,
              f"{label} while GitHub was being asked: the pass stops before the checkout ({receipt.get('guard')})")
    fetch_status = base / "fetch-status"
    fetching = clone("fetch-pause", c1, status_dir=fetch_status)
    world([qualified(c3, 30)])

    def git_with_pause(worktree, *args):
        if args[:1] == ("fetch",):
            (fetch_status / "PAUSE").write_text("under fetch\n", encoding="utf-8")
        return real_git(worktree, *args)

    follow._git = git_with_pause
    try:
        code, receipt = follow.run(fetching, fetch_status, api_base=API, repository=REPO, expected_remote=str(origin))
    finally:
        follow._git = real_git
    check(code == 0 and receipt.get("outcome") == "paused" and receipt.get("reason") == "under fetch" and head(fetching) == c1, "PAUSE written during the fetch stops the pass too: the look is the last thing before the checkout")
    start_status = base / "start-status"
    starting = clone("start-pause", c1, status_dir=start_status)
    started_flag = base / "started-although-paused.txt"
    world([qualified(c3, 30)])
    real_move = follow.move_to

    def move_then_pause(*args, **kwargs):
        real_move(*args, **kwargs)
        (start_status / "PAUSE").write_text("efter checkout\n", encoding="utf-8")

    follow.move_to = move_then_pause
    try:
        code, receipt = follow.run(starting, start_status, api_base=API, repository=REPO, expected_remote=str(origin),
                                   restart=[sys.executable, "-c", f"import pathlib; pathlib.Path(r'{started_flag}').write_text('x')"])
    finally:
        follow.move_to = real_move
    check(code == 0 and receipt.get("outcome") == "moved-paused" and "efter checkout" in str(receipt.get("reason")) and receipt.get("restart") is None
          and head(starting) == c3 and not started_flag.exists(), "PAUSE written after the checkout: the worktree has moved, and the command afterwards is not run")

    # One pass at a time, and a pause that waits until none is running.
    lock_status = base / "lock-status"
    locked = clone("locked", c1, status_dir=lock_status)
    world([qualified(c3, 30)])
    held = follow.take_lock(lock_status)
    check(held is not None and follow.take_lock(lock_status) is None, "the lock is taken once")
    code, receipt, _ = run(locked, status_dir=lock_status)
    check(code == 0 and receipt.get("outcome") == "busy" and head(locked) == c1 and not FakeGitHub.seen and not (lock_status / "history.jsonl").exists(),
          f"a pass that finds the lock held does nothing: nothing asked, nothing moved, no receipt ({receipt.get('outcome')})")
    proc = subprocess.run([*cli, "pause", "--status-dir", str(lock_status), "--reason", "rigdag 30/12"], capture_output=True, text=True)
    answer = json.loads(proc.stdout)
    check(proc.returncode == 3 and answer.get("idle") is False and (lock_status / "PAUSE").read_text(encoding="utf-8") == "rigdag 30/12\n",
          "pause writes PAUSE with its reason and says, with exit 3, that a pass is still running")
    threading.Timer(1.0, lambda: follow.release_lock(held)).start()
    proc = subprocess.run([*cli, "pause", "--status-dir", str(lock_status), "--reason", "another", "--wait-seconds", "30"], capture_output=True, text=True, timeout=60)
    answer = json.loads(proc.stdout)
    check(proc.returncode == 0 and answer.get("idle") is True and answer.get("reason") == "rigdag 30/12", "pause --wait-seconds returns when the pass is done, and keeps the PAUSE that was there")
    code, receipt, _ = run(locked, status_dir=lock_status)
    check(code == 0 and receipt.get("outcome") == "paused" and head(locked) == c1, "after the pause nothing moves")
    (lock_status / "PAUSE").unlink()
    slow = json.dumps([sys.executable, "-c", "import time; time.sleep(4)"])
    first = subprocess.Popen([*cli, "run", "--worktree", str(locked), "--status-dir", str(lock_status), "--restart-json", slow], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env={k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")})
    deadline = time.monotonic() + 30
    while head(locked) != c3 and time.monotonic() < deadline:
        time.sleep(0.1)
    code, receipt, _ = run(locked, status_dir=lock_status)
    out, _ = first.communicate(timeout=60)
    check(head(locked) == c3 and code == 0 and receipt.get("outcome") == "busy" and json.loads(out).get("outcome") == "moved",
          f"a second pass started while the first is still at its command afterwards is busy ({receipt.get('outcome')})")
    for label, argv in (("a relative status directory", ["pause", "--status-dir", "relative"]), ("a negative wait", ["pause", "--status-dir", str(lock_status), "--wait-seconds", "-1"]),
                        ("a wait of more than a day", ["pause", "--status-dir", str(lock_status), "--wait-seconds", "86401"])):
        check(subprocess.run([*cli, *argv], capture_output=True, text=True).returncode == 2, f"pause with {label} is unusable input")

    # --- 3c. Review 6542978384, P2.3: only a dedicated linked worktree can be opted in -----------
    primary = clone("primary", c1, opt_in=False, linked=False)
    proc = subprocess.run([*cli, "init", "--worktree", str(primary), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 1 and "primary checkout" in proc.stdout and "git worktree add" in proc.stdout and not follow.marker_path(primary).exists(),
          "init refuses the primary checkout of a repository, clean and detached as it is, and says what to do instead")
    follow.marker_path(primary).write_text(json.dumps({"schema": follow.SCHEMA, **follow.marker_identity(primary, status)}) + "\n", encoding="utf-8")
    world([qualified(c3, 30)])
    code, receipt, _ = run(primary)
    check(code == 1 and receipt.get("guard") == "linked-worktree" and head(primary) == c1 and not FakeGitHub.seen,
          "a primary checkout with a marker put there by hand is not moved, and GitHub is not asked")
    for label, content in (
        ("a marker from before the identity was written into it", json.dumps({"schema": follow.SCHEMA, "opted_in_utc": "2026-12-25T10:00:00Z"})),
        ("a marker written for another worktree", json.dumps({"schema": follow.SCHEMA, **follow.marker_identity(primary, status)})),
        ("a marker written for another status directory", None),
        ("a marker that is not JSON", "opted in"),
        ("an empty marker", ""),
    ):
        tree = clone("identity", c1)
        other_status = base / f"other-status-{next(clones)}"
        if content is not None:
            follow.marker_path(tree).write_text(content + "\n", encoding="utf-8")
        world([qualified(c3, 30)])
        code, receipt, _ = run(tree, status_dir=other_status if content is None else None)
        check(code == 1 and receipt.get("guard") == "marker-identity" and head(tree) == c1 and not FakeGitHub.seen, f"{label}: the worktree is not moved ({receipt.get('guard')})")
    check(follow.is_linked_worktree(dev) and not follow.is_linked_worktree(primary), "a worktree made with git worktree add is linked; a clone is not")

    # --- 4. the command afterwards ------------------------------------------------------------
    flag = base / "restarted.txt"
    restart_ok = json.dumps([sys.executable, "-c", f"import pathlib, subprocess; pathlib.Path(r'{flag}').write_text(subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout)"])
    after = clone("after", c1)
    code, receipt, _ = run(after, "--restart-json", restart_ok)
    check(code == 0 and receipt.get("restart") == {"ran": True, "exit_code": 0} and flag.read_text(encoding="utf-8").strip() == c3, "the command runs after the move, in the worktree, on the new commit")
    flag.unlink()
    code, receipt, _ = run(after, "--restart-json", restart_ok)
    check(code == 0 and receipt.get("outcome") == "current" and receipt.get("restart") is None and not flag.exists(), "no move, no command")
    code, receipt, _ = run(clone("after-dry", c1), "--dry-run", "--restart-json", restart_ok)
    check(code == 0 and not flag.exists(), "--dry-run does not run the command")
    code, receipt, _ = run(campaign, "--restart-json", restart_ok)
    check(code == 1 and not flag.exists(), "a refused pass does not run the command")
    failing = clone("after-fail", c1)
    code, receipt, _ = run(failing, "--restart-json", json.dumps([sys.executable, "-c", "raise SystemExit(7)"]))
    check(code == 3 and receipt.get("outcome") == "moved-restart-failed" and receipt.get("restart") == {"ran": True, "exit_code": 7} and head(failing) == c3, "a failing command is exit 3, and the receipt says the worktree did move")
    missing = clone("after-missing", c1)
    code, receipt, _ = run(missing, "--restart-json", json.dumps([str(base / "no-such-program")]))
    check(code == 3 and receipt.get("restart", {}).get("ran") is False and head(missing) == c3, "a command that cannot start is exit 3 too")
    proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), "--restart-json", "not json"], capture_output=True, text=True)
    check(proc.returncode == 2 and "--restart-json is not JSON" in proc.stdout, "text that is not JSON is named as such")
    for bad in ("not json", "{}", "[]", '["ok", 5]', '[""]'):
        proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), "--restart-json", bad], capture_output=True, text=True)
        check(proc.returncode == 2 and '"ok": false' in proc.stdout, f"--restart-json {bad!r} is unusable input")

    # The rig task does not write JSON on a Windows command line: the dev-appliance start is a flag.
    expected = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(after / "scripts" / "start-dev-appliance.ps1"), "-ApplianceDir", str(base / "appliance")]
    check(follow.dev_appliance_command(after, str(base / "appliance"), False) == expected, "the dev-appliance command is the one START_DEV_APPLIANCE.cmd runs, from the worktree")
    check(follow.dev_appliance_command(after, str(base / "appliance"), True) == expected + ["-SkipVisionRig"], "--skip-visionrig adds -SkipVisionRig and nothing else")
    for extra, needle in (
        (["--start-dev-appliance"], "needs --appliance-dir"),
        (["--start-dev-appliance", "--appliance-dir", "relative"], "needs --appliance-dir"),
        (["--appliance-dir", str(base / "appliance")], "belong to --start-dev-appliance"),
        (["--skip-visionrig"], "belong to --start-dev-appliance"),
        (["--start-dev-appliance", "--appliance-dir", str(base / "appliance"), "--restart-json", restart_ok], "cannot be combined"),
    ):
        proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), *extra], capture_output=True, text=True)
        check(proc.returncode == 2 and needle in proc.stdout, f"{' '.join(extra[:2])}: unusable input")
    code, receipt, _ = run(after, "--start-dev-appliance", "--appliance-dir", str(base / "appliance"), "--skip-visionrig")
    check(code == 0 and receipt.get("outcome") == "current" and receipt.get("restart") is None, "the complete flag set is accepted, and starts nothing when nothing moved")
    launcher = code_of(ROOT / "START_DEV_APPLIANCE.cmd") if (ROOT / "START_DEV_APPLIANCE.cmd").is_file() else ""
    check('powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\start-dev-appliance.ps1" %*' in launcher, "...and that is still how the launcher starts it")

    # A linked worktree (git worktree add) has its own git directory: opting it in
    # does not opt in the checkout it was added from. On the rig that checkout is the campaign one.
    main_tree = clone("campaign-main", c1, opt_in=False, linked=False)
    linked = base / "linked-dev"
    git(main_tree, "worktree", "add", "-q", "--detach", str(linked), c1)
    proc = subprocess.run([*cli, "init", "--worktree", str(linked), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 0 and follow.marker_path(linked).is_file() and not follow.marker_path(main_tree).exists(), "opting a linked worktree in leaves the checkout it came from out")
    world([qualified(c3, 30)])
    code, receipt, _ = run(main_tree)
    check(code == 1 and receipt.get("guard") == "linked-worktree" and head(main_tree) == c1, "the checkout a linked dev worktree was added from is still not touched")
    code, receipt, _ = run(linked)
    check(code == 0 and receipt.get("outcome") == "moved" and head(linked) == c3 and head(main_tree) == c1, "the linked dev worktree moves, and the checkout it came from stays where it was")
    check(git(main_tree, "status", "--porcelain") == "" and git(linked, "status", "--porcelain") == "", "both stay clean")

    # --- 6. the watch after a start ---------------------------------------------------------
    collector = follow.load_collector()
    parameters = inspect.signature(collector.probe).parameters
    check(all(name in parameters and parameters[name].kind is inspect.Parameter.KEYWORD_ONLY for name in ("backend_url", "worker_url", "heartbeat", "heartbeat_settle_seconds")), "the soak collector's probe still takes the arguments the watch passes")
    check(set(collector.HEALTH_FIELDS) - set(follow.DEV_HEALTH_FIELDS) == {"supervisor_looping"} and set(follow.DEV_HEALTH_FIELDS) < set(collector.HEALTH_FIELDS), "healthy on the dev channel is the soak gate's fields minus the supervisor heartbeat")
    check(follow.MAX_WATCH_SECONDS == 86400, "a watch is at most a day")

    for reported, expect in ((c3, True), (c3[:12], True), (c3[:7], True), (c1, False), (c1[:12], False), (c3[:6], None), (c3.upper(), None), ("unknown", None), ("", None), (None, None), (5, None)):
        check(follow.same_commit(reported, c3) is expect, f"a worker reporting {str(reported)[:14]!r} -> {expect}")

    def scripted(records: list[dict]):
        calls: list[dict] = []

        def probe(**kwargs):
            calls.append(kwargs)
            if len(calls) > 50:
                raise AssertionError("the watch does not stop")
            return records[min(len(calls), len(records)) - 1]

        return probe, calls

    def green_probe(commit=c3, **red) -> dict:
        record = {"observed_at": "2026-12-24T00:00:00+00:00", "backend_healthy": True, "worker_healthy": True, "supervisor_looping": False, "state_error_absent": True, "detail": {"worker_commit_sha": commit}}
        record.update(red)
        return record

    def timed_watch(records, seconds, interval):
        now = [0.0]
        naps: list[float] = []

        def nap(duration: float) -> None:
            naps.append(duration)
            now[0] += max(duration, 1.0)

        probe, calls = scripted(records)
        journal = base / f"watch-unit-{next(clones)}" / "watch.jsonl"
        report = follow.watch(probe, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=seconds, interval=interval, expected_sha=c3, journal=journal, sleep=nap, clock=lambda: now[0])
        return report, calls, naps, journal

    report, calls, naps, journal = timed_watch([green_probe()], 600, 300)
    check(report["probes"] == 3 and naps == [300, 300] and report["verdict"] == "healthy" and report["healthy_probes"] == 3, "ten minutes at five-minute intervals is three probes: at the start, in the middle and at the end")
    check(report["worker_commit"] == "matches" and report["first_red"] is None and report["supervisor_looping"] == "not judged on the dev channel", "a healthy watch names the commit as matching and does not judge the supervisor")
    check(len(journal.read_text(encoding="utf-8").splitlines()) == 3 and all(json.loads(line)["backend_healthy"] for line in journal.read_text(encoding="utf-8").splitlines()), "every probe is journalled")
    check(all(call["heartbeat_settle_seconds"] == 0.0 and not Path(call["heartbeat"]).exists() and call["backend_url"] == "http://127.0.0.1:1" and call["worker_url"] == "http://127.0.0.1:2" for call in calls), "the probe is given no heartbeat to wait for, and the two URLs it was told")
    report, _, naps, _ = timed_watch([green_probe()], 700, 300)
    check(report["probes"] == 4 and naps == [300, 300, 100], "the last probe lands at the end of the watch, not after it")
    report, _, naps, _ = timed_watch([green_probe()], 1, 1)
    check(report["probes"] == 2 and naps == [1], "the shortest watch is two probes")
    for field in follow.DEV_HEALTH_FIELDS:
        report, _, _, _ = timed_watch([green_probe(), green_probe(**{field: False}), green_probe()], 600, 300)
        check(report["verdict"] == "unhealthy" and report["healthy_probes"] == 2 and report["first_red"] == {"observed_at": "2026-12-24T00:00:00+00:00", "red": [field]}, f"one probe with {field} false makes the watch unhealthy and is named")
    report, _, _, _ = timed_watch([green_probe(backend_healthy=False, observed_at="first"), green_probe(worker_healthy=False, observed_at="second"), green_probe()], 600, 300)
    check(report["first_red"] == {"observed_at": "first", "red": ["backend_healthy"]} and report["healthy_probes"] == 1, "of two red probes it is the first that is named")
    report, _, _, _ = timed_watch([green_probe(**{field: None for field in follow.DEV_HEALTH_FIELDS})], 300, 300)
    check(report["verdict"] == "unhealthy" and report["healthy_probes"] == 0 and report["first_red"]["red"] == list(follow.DEV_HEALTH_FIELDS), "what the probe could not determine is red")
    report, _, _, _ = timed_watch([green_probe(), green_probe(commit=c1), green_probe()], 600, 300)
    check(report["verdict"] == "unhealthy" and report["worker_commit"] == "differs" and report["first_red"]["red"] == ["worker_commit"], "a worker that reports another commit makes the watch unhealthy, and a later match does not clear it")
    report, _, _, _ = timed_watch([green_probe(commit=None)], 300, 300)
    check(report["verdict"] == "healthy" and report["worker_commit"] == "not reported", "a worker that reports no commit is judged on health alone, and the report says so")
    report, _, _, _ = timed_watch([green_probe(commit=c3[:12])], 300, 300)
    check(report["verdict"] == "healthy" and report["worker_commit"] == "matches", "an abbreviated commit from the worker matches")
    report, _, _, _ = timed_watch([{"observed_at": None, "detail": "x"}], 300, 300)
    check(report["verdict"] == "unhealthy" and report["healthy_probes"] == 0, "a malformed probe record is red")

    # PAUSE ends a watch. A pass that only watches must not keep a pause waiting for an hour.
    def paused_watch(records, seconds, interval, pause_at):
        """A watch on a made-up clock, where PAUSE is there once the clock has reached ``pause_at``."""
        now = [0.0]
        naps: list[float] = []
        looks: list[float] = []
        probed_at: list[float] = []

        def nap(duration: float) -> None:
            naps.append(duration)
            if len(naps) > 5000 or duration <= 0:
                raise AssertionError("the watch does not stop waiting")
            now[0] += duration

        def paused():
            looks.append(now[0])
            return "rigdag 30/12" if pause_at is not None and now[0] >= pause_at else None

        def probe(**_kwargs):
            probed_at.append(now[0])
            if len(probed_at) > 50:
                raise AssertionError("the watch does not stop")
            return records[min(len(probed_at), len(records)) - 1]

        journal = base / f"watch-unit-{next(clones)}" / "watch.jsonl"
        report = follow.watch(probe, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=seconds, interval=interval, expected_sha=c3, journal=journal,
                              paused=paused, sleep=nap, clock=lambda: now[0])
        return report, probed_at, naps, looks, now[0]

    look = follow.WATCH_PAUSE_LOOK_SECONDS
    check(0 < look <= 5, f"a watch looks for PAUSE at least every few seconds ({look})")
    report, probed_at, naps, looks, _ = paused_watch([green_probe()], 600, 300, None)
    check(report["verdict"] == "healthy" and report["ended"] == "time" and report["pause_reason"] is None and probed_at == [0.0, 300.0, 600.0],
          f"a watch that is never paused probes when it did before: at the start, in the middle and at the end ({probed_at})")
    check(naps and max(naps) <= look and abs(sum(naps) - 600) < 1e-6 and all(b - a <= look for a, b in zip(looks, looks[1:])),
          "between two probes it waits in short pieces and looks for PAUSE after each: no stretch without a look is longer than the limit")
    report, probed_at, _, _, ended_at = paused_watch([green_probe()], 3600, 300, 450)
    check(report["verdict"] == "paused" and report["ended"] == "paused" and report["pause_reason"] == "rigdag 30/12" and probed_at == [0.0, 300.0] and report["healthy_probes"] == 2,
          f"PAUSE written between two probes ends the watch: no probe after it, and the report says paused, with the reason ({report['verdict']}, {probed_at})")
    check(450 <= ended_at <= 450 + look, f"and it ends within the limit of the PAUSE, not at the next probe or after the hour ({ended_at})")
    report, probed_at, naps, _, _ = paused_watch([green_probe()], 3600, 300, 0)
    check(report["verdict"] == "paused" and report["probes"] == 0 and probed_at == [] and naps == [], "PAUSE that is there when the watch begins: no probe at all, and that is paused, never healthy")
    report, probed_at, _, _, _ = paused_watch([green_probe(), green_probe(worker_healthy=False)], 3600, 300, 450)
    check(report["verdict"] == "unhealthy" and report["ended"] == "paused" and report["first_red"]["red"] == ["worker_healthy"] and probed_at == [0.0, 300.0],
          "a red probe before the PAUSE stays red: the pause ends the watch and hides nothing")
    report, probed_at, _, _, _ = paused_watch([green_probe()], 300, 300, 301)
    check(report["verdict"] == "healthy" and report["ended"] == "time" and probed_at == [0.0, 300.0], "a PAUSE that comes after the watch is over changes nothing in it")
    report, probed_at, _, _, _ = paused_watch([green_probe()], 600, 300, 300)
    check(report["verdict"] == "paused" and probed_at == [0.0], "PAUSE that is there when a probe is due: the look comes first, and the probe is not made")
    flicker = {"looks": 0, "now": 0.0, "probes": 0}

    def seen_once():
        flicker["looks"] += 1
        return "rigdag 30/12" if flicker["looks"] == 5 else None

    def count_probe(**_kwargs):
        flicker["probes"] += 1
        if flicker["probes"] > 50:
            raise AssertionError("the watch does not stop")
        return green_probe()

    report = follow.watch(count_probe, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=3600, interval=300, expected_sha=c3,
                          journal=base / f"watch-unit-{next(clones)}" / "watch.jsonl", paused=seen_once,
                          sleep=lambda duration: flicker.__setitem__("now", flicker["now"] + duration), clock=lambda: flicker["now"])
    check(report["verdict"] == "paused" and report["pause_reason"] == "rigdag 30/12" and flicker["probes"] == 1 and flicker["looks"] == 5,
          f"a PAUSE that was seen once ends the watch, also if it is gone at the next look ({flicker['probes']} probes, {flicker['looks']} looks)")

    # Review 6546248284 of #2762, P2.2: a probe that is under way is not interrupted, so (1) PAUSE is looked for
    # after every probe, the last one too, and (2) a probe has a limit of its own.
    def slow_watch(records, seconds, interval, pause_at, probe_takes):
        """As paused_watch, with probes that take ``probe_takes`` seconds of the made-up clock each."""
        now = [0.0]
        looks: list[float] = []
        probed_at: list[float] = []

        def nap(duration: float) -> None:
            if duration <= 0 or len(looks) > 5000:
                raise AssertionError("the watch does not stop waiting")
            now[0] += duration

        def paused():
            looks.append(now[0])
            return "rigdag 30/12" if pause_at is not None and now[0] >= pause_at else None

        def probe(**_kwargs):
            probed_at.append(now[0])
            if len(probed_at) > 50:
                raise AssertionError("the watch does not stop")
            now[0] += probe_takes
            return records[min(len(probed_at), len(records)) - 1]

        journal = base / f"watch-unit-{next(clones)}" / "watch.jsonl"
        report = follow.watch(probe, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=seconds, interval=interval, expected_sha=c3, journal=journal,
                              paused=paused, sleep=nap, clock=lambda: now[0])
        return report, probed_at, looks, now[0]

    report, probed_at, looks, ended_at = slow_watch([green_probe()], 300, 300, 305, 10)
    check(report["verdict"] == "paused" and report["ended"] == "paused" and report["pause_reason"] == "rigdag 30/12" and probed_at == [0.0, 300.0] and report["healthy_probes"] == 2,
          f"PAUSE that comes while the last probe is under way: the watch says paused, not healthy ({report['verdict']}, probes at {probed_at})")
    check(looks[-1] == ended_at == 310.0, f"it is seen at the look after that probe, and nothing is waited for after it (ended at {ended_at})")
    report, probed_at, _, _ = slow_watch([green_probe(), green_probe(worker_healthy=False)], 300, 300, 305, 10)
    check(report["verdict"] == "unhealthy" and report["ended"] == "paused" and report["first_red"]["red"] == ["worker_healthy"] and probed_at == [0.0, 300.0],
          "PAUSE that comes while a red last probe is under way: the probe is finished and counted, and the watch is unhealthy")
    report, probed_at, _, ended_at = slow_watch([green_probe()], 3600, 300, 5, 10)
    check(report["verdict"] == "paused" and probed_at == [0.0] and ended_at == 10.0 and report["probes"] == 1,
          f"PAUSE that comes while the first of many probes is under way ends the watch when that probe is done, with no wait after it ({probed_at}, ended at {ended_at})")
    report, probed_at, _, _ = slow_watch([green_probe()], 300, 300, None, 10)
    check(report["verdict"] == "healthy" and report["ended"] == "time" and probed_at == [0.0, 300.0] and report["unanswered_probes"] == 0, "slow probes and no PAUSE: healthy, as before")
    now_plain = [0.0]

    def plain_slow(**_kwargs):
        now_plain[0] += 10
        return green_probe()

    report = follow.watch(plain_slow, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=300, interval=300, expected_sha=c3,
                          journal=base / f"watch-unit-{next(clones)}" / "watch.jsonl", sleep=lambda d: now_plain.__setitem__(0, now_plain[0] + d), clock=lambda: now_plain[0])
    check(report["verdict"] == "healthy" and report["probes"] == 2 and report["ended"] == "time", "a watch that is not told about PAUSE is as it was")

    # The limit on one probe, in real time: a probe that is stuck does not keep the watch, and so not the lock.
    release = threading.Event()
    stuck_calls: list[dict] = []

    def stuck(**kwargs):
        stuck_calls.append(kwargs)
        release.wait(30)
        return green_probe()

    try:
        check(follow.bounded_probe(lambda **kw: {"saw": kw}, 5, a=1, b="x") == {"saw": {"a": 1, "b": "x"}}, "a probe that answers in time: its answer, and it was given the arguments")
        began = time.monotonic()
        check(follow.bounded_probe(stuck, 0.3, a=1) is None and 0.25 <= time.monotonic() - began < 5, "a probe that has not answered by the limit: no answer, and the wait ends at the limit")

        def raising(**_kwargs):
            raise KeyError("from the probe")

        try:
            follow.bounded_probe(raising, 5)
            raised = None
        except KeyError as exc:
            raised = str(exc)
        check(raised is not None and "from the probe" in raised, "what a probe raises is raised to the watch, not swallowed in the helper thread")
        fake_now = [0.0]
        unanswered_journal = base / f"watch-unit-{next(clones)}" / "watch.jsonl"
        began = time.monotonic()
        report = follow.watch(stuck, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=1, interval=1, expected_sha=c3, journal=unanswered_journal,
                              probe_limit=0.3, sleep=lambda d: fake_now.__setitem__(0, fake_now[0] + max(d, 1.0)), clock=lambda: fake_now[0])
        took = time.monotonic() - began
        journalled = [json.loads(line) for line in unanswered_journal.read_text(encoding="utf-8").splitlines()]
        check(report["verdict"] == "unhealthy" and report["probes"] == 2 and report["unanswered_probes"] == 2 and report["healthy_probes"] == 0
              and report["first_red"]["red"] == list(follow.DEV_HEALTH_FIELDS) and report["probe_limit_seconds"] == 0.3 and took < 5,
              f"a probe that does not answer by its limit is a red probe, and the watch goes on without it ({report['unanswered_probes']} unanswered in {took:.1f} s)")
        check(len(journalled) == 2 and all(line.get("probe_unanswered") is True and "had not answered after 0.3 seconds" in line.get("detail", "") for line in journalled),
              "and the journal says so for each of them")
        pause_seen = {"looks": 0}

        def pause_after_first_look():
            pause_seen["looks"] += 1
            return "rigdag 30/12" if pause_seen["looks"] >= 2 else None

        began = time.monotonic()
        report = follow.watch(stuck, backend_url="http://127.0.0.1:1", worker_url="http://127.0.0.1:2", seconds=3600, interval=300, expected_sha=c3,
                              journal=base / f"watch-unit-{next(clones)}" / "watch.jsonl", paused=pause_after_first_look, probe_limit=0.3,
                              sleep=lambda d: fake_now.__setitem__(0, fake_now[0] + d), clock=lambda: fake_now[0])
        took = time.monotonic() - began
        check(report["verdict"] == "unhealthy" and report["ended"] == "paused" and report["unanswered_probes"] == 1 and report["probes"] == 1 and took < 5,
              f"PAUSE while a probe is stuck: the watch ends when the limit is up, and the unanswered probe stays red ({took:.1f} s)")
    finally:
        release.set()
    check(follow.WATCH_PROBE_LIMIT_SECONDS == 30 and follow.MAX_WATCH_PROBE_LIMIT_SECONDS == 600 and follow.WATCH_PROBE_LIMIT_SECONDS > 15,
          "one probe is waited for 30 seconds unless told otherwise: longer than the collector's three timeouts of five seconds")


    # A PAUSE that is there and cannot be read is a pause, not an error in the middle of a watch.
    unreadable = base / "unreadable-status"
    unreadable.mkdir()
    (unreadable / "PAUSE").write_text("rigdag\n", encoding="utf-8")
    real_read_text = Path.read_text

    def refusing_read_text(self, *args, **kwargs):
        if self.name == "PAUSE":
            raise PermissionError(13, "sharing violation", str(self))
        return real_read_text(self, *args, **kwargs)

    Path.read_text = refusing_read_text
    try:
        try:
            answer = follow.pause_reason(unreadable)
        except OSError as exc:
            answer = f"raised {type(exc).__name__}"
    finally:
        Path.read_text = real_read_text
    check(answer == "PAUSE exists in the status directory" and follow.pause_reason(unreadable) == "rigdag" and follow.pause_reason(base / "no-such-status") is None,
          f"a PAUSE that cannot be read pauses, under a stand-in reason ({answer})")


    # End to end: the real probe against a loopback appliance, after a real move.
    def appliance_is(full_ok: bool = True, tools_ok: bool = True, commit: str | None = c3, delay: float = 0.0) -> None:
        FakeAppliance.full_ok, FakeAppliance.tools_ok, FakeAppliance.commit, FakeAppliance.delay = full_ok, tools_ok, commit, delay

    world([qualified(c3, 30)])
    watch_flags = ["--restart-json", json.dumps([sys.executable, "-c", "pass"]), "--watch-seconds", "2", "--watch-interval-seconds", "1", "--backend-url", APPLIANCE, "--worker-url", APPLIANCE]
    appliance_is()
    tree = clone("watch", c1)
    code, receipt, _ = run(tree, *watch_flags)
    seen_watch = receipt.get("watch") or {}
    check(code == 0 and receipt.get("outcome") == "moved" and seen_watch.get("verdict") == "healthy" and seen_watch.get("probes", 0) >= 2 and seen_watch.get("worker_commit") == "matches", "after a move and a start, a healthy appliance on the right commit is exit 0")
    check(Path(str(seen_watch.get("journal"))) == status / f"watch-{c3[:12]}.jsonl" and Path(str(seen_watch.get("journal"))).is_file() and git(tree, "status", "--porcelain") == "", "the watch journal is in the status directory, named for the commit, and the worktree stays clean")
    for label, state, commit_word in (("an appliance whose worker reports unhealthy", {"full_ok": False}, "matches"), ("a tool-gate state error", {"tools_ok": False}, "matches"), ("a worker on another commit", {"commit": c1}, "differs")):
        appliance_is(**state)
        tree = clone("watch-red", c1)
        code, receipt, _ = run(tree, *watch_flags)
        check(code == 4 and receipt.get("outcome") == "moved-unhealthy" and (receipt.get("watch") or {}).get("verdict") == "unhealthy" and (receipt.get("watch") or {}).get("worker_commit") == commit_word and head(tree) == c3, f"{label}: exit 4, and the receipt says the worktree did move")
    appliance_is()
    tree = clone("watch-down", c1)
    code, receipt, _ = run(tree, *watch_flags[:6], "--backend-url", "http://127.0.0.1:9", "--worker-url", "http://127.0.0.1:9")
    check(code == 4 and (receipt.get("watch") or {}).get("healthy_probes") == 0, "nothing listening on the ports: exit 4")
    code, receipt, _ = run(tree, *watch_flags)
    check(code == 0 and receipt.get("outcome") == "current" and receipt.get("watch") is None, "no move, no watch")
    tree = clone("watch-nostart", c1)
    code, receipt, _ = run(tree, "--restart-json", json.dumps([sys.executable, "-c", "raise SystemExit(7)"]), *watch_flags[2:])
    check(code == 3 and receipt.get("watch") is None, "a start that failed is exit 3 and is not watched")
    code, receipt, _ = run(clone("watch-dry", c1), "--dry-run", *watch_flags)
    check(code == 0 and receipt.get("watch") is None, "--dry-run does not watch")

    # End to end, with real processes: a pause is not kept waiting by a pass that is only watching.
    world([qualified(c3, 30)])
    appliance_is()
    pause_status = base / "watch-pause-status"
    tree = clone("watch-pause", c1, status_dir=pause_status)
    long_watch = ["--restart-json", json.dumps([sys.executable, "-c", "pass"]), "--watch-seconds", "120", "--watch-interval-seconds", "60", "--backend-url", APPLIANCE, "--worker-url", APPLIANCE]
    watching = subprocess.Popen([*cli, "run", "--worktree", str(tree), "--status-dir", str(pause_status), *long_watch], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")})
    watch_journal = pause_status / f"watch-{c3[:12]}.jsonl"
    deadline = time.monotonic() + 30
    while not (watch_journal.is_file() and watch_journal.read_text(encoding="utf-8").strip()) and time.monotonic() < deadline:
        time.sleep(0.1)
    first_probe_made = watch_journal.is_file() and bool(watch_journal.read_text(encoding="utf-8").strip())
    began = time.monotonic()
    proc = subprocess.run([*cli, "pause", "--status-dir", str(pause_status), "--reason", "rigdag 30/12", "--wait-seconds", "30"], capture_output=True, text=True, timeout=90)
    took = time.monotonic() - began
    try:
        out, _ = watching.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        watching.kill()
        out, _ = watching.communicate()
    receipt = json.loads(out) if out.strip().startswith("{") else {}
    seen_watch = receipt.get("watch") or {}
    check(first_probe_made and proc.returncode == 0 and json.loads(proc.stdout).get("idle") is True and took < 20,
          f"pause --wait-seconds answers 0 within seconds while a pass is in a two-minute watch (exit {proc.returncode} after {took:.1f} s)")
    check(watching.returncode == 0 and receipt.get("outcome") == "moved-watch-paused" and seen_watch.get("verdict") == "paused" and seen_watch.get("ended") == "paused"
          and seen_watch.get("probes", 0) >= 1 and seen_watch.get("healthy_probes") == seen_watch.get("probes") and "rigdag 30/12" in str(receipt.get("reason")) and head(tree) == c3,
          f"the watching pass ends with exit 0 and says what happened: moved, started, and the watch ended at PAUSE ({receipt.get('outcome')})")
    history = pause_status / "history.jsonl"
    last = json.loads(history.read_text(encoding="utf-8").splitlines()[-1]) if history.is_file() and history.read_text(encoding="utf-8").strip() else {}
    check(last.get("outcome") == "moved-watch-paused" and follow.take_lock(pause_status) is not None, "its receipt is written, and the lock is free")
    code, receipt, _ = run(tree, *long_watch, status_dir=pause_status)
    check(code == 0 and receipt.get("outcome") == "paused" and receipt.get("watch") is None, "and the next pass stops at its start")

    # Review 6546248284, with real processes. First: PAUSE written by hand while the last probe is under way.
    world([qualified(c3, 30)])
    appliance_is(delay=1.0)                      # three answers of one second each: a probe takes about three seconds
    last_status = base / "watch-last-probe-status"
    tree = clone("watch-last-probe", c1, status_dir=last_status)
    start_flag = base / "watch-last-probe-started.txt"
    touch = json.dumps([sys.executable, "-c", f"import pathlib; pathlib.Path(r'{start_flag}').write_text('x')"])
    hits_before = FakeAppliance.hits
    watching = subprocess.Popen([*cli, "run", "--worktree", str(tree), "--status-dir", str(last_status), "--restart-json", touch, "--watch-seconds", "1", "--watch-interval-seconds", "1",
                                 "--backend-url", APPLIANCE, "--worker-url", APPLIANCE], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")})
    deadline = time.monotonic() + 30
    while FakeAppliance.hits == hits_before and time.monotonic() < deadline:
        time.sleep(0.02)
    probe_under_way = FakeAppliance.hits > hits_before   # its first request has arrived, and its answers are a second each
    (last_status / "PAUSE").write_text("rigdag 30/12\n", encoding="utf-8")
    try:
        out, _ = watching.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        watching.kill()
        out, _ = watching.communicate()
    receipt = json.loads(out) if out.strip().startswith("{") else {}
    seen_watch = receipt.get("watch") or {}
    check(start_flag.exists() and probe_under_way and watching.returncode == 0 and receipt.get("outcome") == "moved-watch-paused" and seen_watch.get("verdict") == "paused" and seen_watch.get("probes") == 1
          and seen_watch.get("healthy_probes") == 1 and seen_watch.get("ended") == "paused" and head(tree) == c3,
          f"PAUSE written while the last probe is under way: the pass says the watch ended at PAUSE, not that the appliance was healthy for the whole watch ({receipt.get('outcome')}, {seen_watch.get('verdict')})")

    # Second: an appliance that does not answer. The probe is given up on at its limit, and a pause is not kept waiting.
    world([qualified(c3, 30)])
    appliance_is(delay=8.0)                      # longer than the collector's own timeout of five seconds
    stuck_status = base / "watch-stuck-status"
    tree = clone("watch-stuck", c1, status_dir=stuck_status)
    watching = subprocess.Popen([*cli, "run", "--worktree", str(tree), "--status-dir", str(stuck_status), "--restart-json", json.dumps([sys.executable, "-c", "pass"]),
                                 "--watch-seconds", "120", "--watch-interval-seconds", "60", "--watch-probe-limit-seconds", "1", "--backend-url", APPLIANCE, "--worker-url", APPLIANCE],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")})
    stuck_journal = stuck_status / f"watch-{c3[:12]}.jsonl"
    deadline = time.monotonic() + 30
    while not (stuck_journal.is_file() and stuck_journal.read_text(encoding="utf-8").strip()) and time.monotonic() < deadline:
        time.sleep(0.1)
    began = time.monotonic()
    proc = subprocess.run([*cli, "pause", "--status-dir", str(stuck_status), "--reason", "rigdag 30/12", "--wait-seconds", "30"], capture_output=True, text=True, timeout=90)
    took = time.monotonic() - began
    try:
        out, _ = watching.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        watching.kill()
        out, _ = watching.communicate()
    appliance_is()
    receipt = json.loads(out) if out.strip().startswith("{") else {}
    seen_watch = receipt.get("watch") or {}
    check(proc.returncode == 0 and json.loads(proc.stdout).get("idle") is True and took < 20,
          f"an appliance that does not answer does not keep a pause waiting (exit {proc.returncode} after {took:.1f} s)")
    check(watching.returncode == 4 and receipt.get("outcome") == "moved-unhealthy" and seen_watch.get("verdict") == "unhealthy" and seen_watch.get("unanswered_probes") == 1
          and seen_watch.get("ended") == "paused" and seen_watch.get("probe_limit_seconds") == 1 and head(tree) == c3,
          f"and the pass says what it saw: a probe that did not answer by its limit is red, exit 4 ({receipt.get('outcome')}, {seen_watch.get('unanswered_probes')} unanswered)")
    for extra, needle in ((["--watch-probe-limit-seconds", "0"], "--watch-probe-limit-seconds must be 1 to 600"), (["--watch-probe-limit-seconds", "601"], "--watch-probe-limit-seconds must be 1 to 600")):
        proc = subprocess.run([*cli, "run", "--worktree", str(tree), "--status-dir", str(stuck_status), "--restart-json", json.dumps([sys.executable, "-c", "pass"]), "--watch-seconds", "5",
                               "--watch-interval-seconds", "1", *extra], capture_output=True, text=True)
        check(proc.returncode == 2 and needle in proc.stdout, f"{' '.join(extra)}: unusable input")


    started = follow.time.monotonic()
    record = collector.probe(backend_url=APPLIANCE, worker_url=APPLIANCE, heartbeat=base / "no-heartbeat", heartbeat_settle_seconds=0.0)
    check(follow.time.monotonic() - started < 5 and record["supervisor_looping"] is False and all(record[field] is True for field in follow.DEV_HEALTH_FIELDS) and record["detail"]["worker_commit_sha"] == c3, "the real probe answers at once without a heartbeat and carries the worker's commit")
    for extra, needle in (
        (["--watch-seconds", "5"], "needs a start command"),
        (["--restart-json", restart_ok, "--watch-seconds", "0"], "must be 1 to 86400"),
        (["--restart-json", restart_ok, "--watch-seconds", "86401"], "must be 1 to 86400"),
        (["--restart-json", restart_ok, "--watch-seconds", "5", "--watch-interval-seconds", "6"], "must be 1 to 86400"),
        (["--restart-json", restart_ok, "--watch-seconds", "5", "--watch-interval-seconds", "0"], "must be 1 to 86400"),
        (["--restart-json", restart_ok, "--watch-seconds", "5", "--watch-interval-seconds", "1", "--backend-url", "http://example.invalid:8080"], "--backend-url must be a loopback URL"),
        (["--restart-json", restart_ok, "--watch-seconds", "5", "--watch-interval-seconds", "1", "--worker-url", "https://127.0.0.1:8099"], "--worker-url must be a plain http URL"),
        (["--restart-json", restart_ok, "--watch-seconds", "5"], "must be 1 to 86400"),
    ):
        proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), *extra], capture_output=True, text=True)
        check(proc.returncode == 2 and needle in proc.stdout, f"{' '.join(extra[-2:])}: unusable input")
    proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), "--restart-json", restart_ok, "--watch-seconds", "86400", "--watch-interval-seconds", "86400"], capture_output=True, text=True)
    check(proc.returncode == 0 and '"outcome": "current"' in proc.stdout, "a day-long watch at one probe a day is accepted")
    proc = subprocess.run([*cli, "run", "--worktree", str(after), "--status-dir", str(status), "--restart-json", restart_ok, "--watch-seconds", "1", "--watch-interval-seconds", "1"], capture_output=True, text=True)
    check(proc.returncode == 0 and '"outcome": "current"' in proc.stdout, "a one-second watch is the shortest that is accepted")

    # Without the collector beside it, or with one that cannot be loaded, the tool says so instead of watching blind.
    for label, collector_text in (("missing", None), ("broken", "def probe(:\n")):
        lonely = base / f"lonely-{label}"
        lonely.mkdir()
        (lonely / "dev_follow_main.py").write_text((ROOT / "scripts" / "dev_follow_main.py").read_text(encoding="utf-8"), encoding="utf-8")
        if collector_text is not None:
            (lonely / "kaliv_recovery_soak_collector.py").write_text(collector_text, encoding="utf-8")
        proc = subprocess.run([sys.executable, "-B", str(lonely / "dev_follow_main.py"), *cli[3:], "run", "--worktree", str(after), "--status-dir", str(status), "--restart-json", restart_ok, "--watch-seconds", "5", "--watch-interval-seconds", "1"], capture_output=True, text=True)
        check(proc.returncode == 2 and "the soak collector cannot be loaded" in proc.stdout, f"a {label} soak collector is unusable input, by name")

    # --- arguments and init ----------------------------------------------------------------------
    proc = subprocess.run([*cli, "run", "--worktree", "relative", "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 2 and "absolute" in proc.stdout, "a relative worktree is unusable input")
    proc = subprocess.run([*cli, "run", "--worktree", str(dev), "--status-dir", str(dev / "status")], capture_output=True, text=True)
    check(proc.returncode == 2 and "outside the worktree" in proc.stdout and not (dev / "status").exists(), "a status directory inside the worktree is unusable input")
    proc = subprocess.run([*cli, "run", "--worktree", str(dev), "--status-dir", str(dev)], capture_output=True, text=True)
    check(proc.returncode == 2, "the worktree itself as status directory is unusable input")
    proc = subprocess.run([*cli[:3], "--repository", "not a repo", "resolve"], capture_output=True, text=True)
    check(proc.returncode == 2, "a malformed repository name is unusable input")
    check(subprocess.run([*cli, "run"], capture_output=True, text=True).returncode == 2, "missing arguments are exit 2")
    check(subprocess.run([*cli, "--help"], capture_output=True, text=True).returncode == 0, "--help is exit 0")
    proc = subprocess.run([*cli, "init", "--worktree", str(dev), "--status-dir", str(status), "--dry-run"], capture_output=True, text=True)
    check(proc.returncode == 2, "init takes none of run's flags")
    proc = subprocess.run([*cli, "init", "--worktree", str(base / "no-such-worktree"), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 1 and "is not a directory" in proc.stdout, "init on a directory that does not exist is exit 1, by name")
    proc = subprocess.run([*cli, "init", "--worktree", str(nested / "sub"), "--status-dir", str(status)], capture_output=True, text=True)
    check(proc.returncode == 1 and "is not the top of a worktree" in proc.stdout, "init inside a worktree is exit 1, by name")

    for label, prepare in (
        ("on a branch", lambda tree: git(tree, "checkout", "-q", "-b", "work")),
        ("dirty", lambda tree: (tree / "file.txt").write_text("edit\n", encoding="utf-8")),
        ("from another repository", lambda tree: git(tree, "remote", "set-url", "origin", str(seed))),
    ):
        tree = clone("init", c1, opt_in=False)
        prepare(tree)
        proc = subprocess.run([*cli, "init", "--worktree", str(tree), "--status-dir", str(status)], capture_output=True, text=True)
        check(proc.returncode == 1 and not follow.marker_path(tree).exists(), f"init refuses a worktree that is {label}")
    fresh = clone("init-fresh", c1, opt_in=False)
    proc = subprocess.run([*cli, "init", "--worktree", str(fresh), "--status-dir", str(base / "fresh-status")], capture_output=True, text=True)
    marker = follow.marker_path(fresh)
    check(proc.returncode == 0 and marker.is_file() and (base / "fresh-status").is_dir(), "init opts a clean, detached, linked worktree in and creates the status directory")
    written = json.loads(marker.read_text(encoding="utf-8"))
    check(written.get("worktree") == str(fresh.resolve()) and written.get("status_dir") == str((base / "fresh-status").resolve()) and written.get("schema") == follow.SCHEMA,
          "the marker names the worktree and the status directory it was written for")
    check(fresh.resolve() not in marker.resolve().parents or ".git" in marker.parts, "the marker lives in the git directory")
    check(git(fresh, "status", "--porcelain") == "", "...so opting in does not make the worktree dirty")

    world([qualified(c3, 30)])
    proc = subprocess.run([*cli, "resolve"], capture_output=True, text=True)
    check(proc.returncode == 0 and json.loads(proc.stdout).get("sha") == c3, "resolve prints the newest green commit and touches no worktree")
    world([qualified(c3, 30)], mode="http500")
    proc = subprocess.run([*cli, "resolve"], capture_output=True, text=True)
    check(proc.returncode == 1 and '"ok": false' in proc.stdout, "resolve exits 1 when GitHub gives no usable answer")

server.shutdown()
appliance.shutdown()

# --- the names the tool asks GitHub for are the repository's own -------------------------
workflow = code_of(ROOT / ".github" / "workflows" / follow.QUALIFICATION_WORKFLOW)
check(f"\n  {follow.REQUIRED_CHECK}:\n" in workflow, "the required check is a job of the qualification workflow")
check("  push:\n    branches: [main]\n" in workflow or "  push:\n    branches:\n      - main\n" in workflow, "the qualification workflow runs on pushes to main")
check(follow.BRANCH == "main" and follow.REPOSITORY == "Ternedal/ModelRig" and follow.MARKER == "kaliv-dev-follow" and follow.PAUSE_FILE == "PAUSE", "branch, repository, marker and pause file are pinned")
start = code_of(ROOT / "scripts" / "start-dev-appliance.ps1")
check("[switch]$SkipVisionRig" in start and '[string]$ApplianceDir = ""' in start, "the dev-appliance start script still takes the arguments the rig task passes")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
