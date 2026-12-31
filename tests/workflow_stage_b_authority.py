#!/usr/bin/env python3
"""Contract for scripts/stage_b_authority.py (ADR-SYS-005, draft).

The tool decides whether a green Stage B chain run on main may stand in for a
commit, from GitHub's own run history and from nothing else. This test holds
it against a made-up GitHub that answers the way the real one does (counted,
paged listings; one object per path) and against real answers kept as
fixtures:

* what one attempt of one run shows: green, red, pending or nothing;
* the fingerprint of a commit, read from git or through the API;
* the history must be whole before anything is concluded from it;
* which evidence is newest, and when the order is left open;
* nothing may move while it is read;
* the environment report of each job, whole and bound to that job;
* every answer that cannot be used is a no, in one form;
* ``accept``, the only reader a workflow may use, and ``look-back``, which is
  never a verdict.

The cases named P2.1 to P2.5 and N1 are the findings of review 6562614488 on
the earlier design, in which a cache record said these things of itself. The
cases named P2-A to P2-D are the findings of review 6573711101 on this one.

Run: python3 tests/workflow_stage_b_authority.py
"""
from __future__ import annotations

import base64
import contextlib
import copy
import io
import json
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stage_b_authority as tool  # noqa: E402
import stage_b_chain as chain  # noqa: E402

REPO = "owner/repo"
ENV = "ubuntu26-py3.12.16"
NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
MAIN = tool.SOURCES[0]
passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {label}")


def refused(action, label: str, kind: type = tool.AuthorityError) -> None:
    try:
        action()
        check(False, label)
    except kind:
        check(True, label)


def at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def job(name: str, attempt: int = 1, conclusion: str | None = "success", began: float = 5.0, ended: float = 3.0, steps: dict | None = None, caller: str = MAIN.caller) -> dict:
    """One job as GitHub lists it, without the ids a run gives it."""
    wanted = {tool.PREFIX_STEP: "success", tool.CHAIN_STEP: "success"} if name == "stage-b-admission" else {tool.SHARD_STEP: "success"}
    wanted.update(steps or {})
    done = conclusion is not None
    return {"name": f"{caller} / {name}", "run_attempt": attempt, "status": "completed" if done else "in_progress", "conclusion": conclusion, "started_at": at(began), "completed_at": at(ended) if done else None,
            "steps": [{"name": "Set up job", "status": "completed", "conclusion": "success", "completed_at": at(began)}]
            + [{"name": key, "status": "completed" if done else "in_progress", "conclusion": value if done else None, "completed_at": at(ended) if done else None} for key, value in wanted.items()]}


def nine(attempt: int = 1, began: float = 5.0, ended: float = 3.0, caller: str = MAIN.caller, **changed: dict) -> list[dict]:
    jobs = [job(name, attempt, **{"began": began, "ended": ended, "caller": caller, **changed.get(name.replace("-", "_"), {})}) for name in chain.REQUIRED_CHAIN_JOBS]
    return jobs + [{"name": "exact-head-core", "run_attempt": attempt, "status": "completed", "conclusion": "success", "started_at": at(began), "completed_at": at(ended), "steps": []}]


def parsed(jobs: list[dict], run_id: int = 1, sha: str = "a" * 40) -> list[dict]:
    """The jobs as the tool holds them once they have passed its boundary."""
    run = {"id": run_id, "head_sha": sha}
    return [tool._job(dict(item, id=1000 + index, run_id=run_id, head_sha=sha), run) for index, item in enumerate(jobs)]


def state(jobs: list[dict], attempt: int = 1, finished: bool = True, caller: str = MAIN.caller) -> str:
    return tool.classify(parsed(jobs), attempt, caller=caller, finished=finished)["state"]


def utc(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
print("== what one attempt shows ==")

green = tool.classify(parsed(nine()), 1, caller=MAIN.caller, finished=True)
check(green["state"] == "green" and green["start"] == utc(at(5.0)) and green["end"] == utc(at(3.0)) and sorted(green["job_ids"]) == sorted(chain.REQUIRED_CHAIN_JOBS),
      "nine jobs green in a finished first attempt: green, with when the chain began and ended and the jobs' ids")
for label, jobs, attempt, want in (
    ("a shard red", nine(stage_b_midchain_2={"conclusion": "failure"}), 1, "red"),
    ("a shard timed out", nine(stage_b_downstream_4={"conclusion": "timed_out"}), 1, "red"),
    ("the admission chain red behind a green prefix", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.CHAIN_STEP: "failure"}}), 1, "red"),
    ("the prefix red (product code)", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.PREFIX_STEP: "failure", tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("the admission job red elsewhere", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.CHAIN_STEP: "success", "Verify exact-head Stage-B shared cache": "failure"}}), 1, "none"),
    ("P2.1: prefix and chain taken from this head's cache", nine(stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("only the chain step skipped", nine(stage_b_admission={"steps": {tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("a shard skipped (a reused run)", nine(stage_b_midchain_1={"conclusion": "skipped"}), 1, "none"),
    ("P2-B: an interrupted attempt (a shard cancelled) with no red in it", nine(stage_b_midchain_1={"conclusion": "cancelled"}), 1, "none"),
    ("P2-B: an interrupted attempt in which a shard had already gone red", nine(stage_b_midchain_1={"conclusion": "cancelled"}, stage_b_downstream_2={"conclusion": "failure"}), 1, "red"),
    ("a shard green without its own step", nine(stage_b_downstream_1={"steps": {tool.SHARD_STEP: "skipped"}}), 1, "none"),
    ("green in a second attempt", nine(attempt=2), 2, "none"),
    ("P2.2: attempt 2 in which no chain job ran again", nine(attempt=1), 2, "none"),
    ("a red shard in a second attempt", nine(attempt=2, stage_b_midchain_2b={"conclusion": "failure"}), 2, "red"),
    ("no chain jobs at all (a draft)", nine()[-1:], 1, "none"),
):
    check(state(jobs, attempt) == want, f"{label}: {want}")
running = nine(stage_b_midchain_3={"conclusion": None})
check(state(running, finished=False) == "pending", "P2-B: an attempt in which a shard still runs, and none is red, is pending: not evidence either way")
check(state([], finished=False) == "pending" and state(nine()[-1:], finished=False) == "pending", "P2-B: so is an attempt that has not finished and has no chain job yet (a run that waits)")
check(state(nine(), finished=False) == "pending", "P2-B: and one whose nine jobs are green while the attempt itself has not ended: a green is taken from a finished attempt only")
half = tool.classify(parsed(nine(stage_b_midchain_1={"conclusion": "failure", "ended": 4.0}, stage_b_downstream_3={"conclusion": None})), 1, caller=MAIN.caller, finished=False)
check(half["state"] == "red" and half["end"] is None, "P2-B: a shard red while another still runs is red at once, and has no end yet: it is newer than everything")
whole = tool.classify(parsed(nine(ended=3.0, stage_b_midchain_1={"conclusion": "failure", "ended": 4.0})), 1, caller=MAIN.caller, finished=True)
check(whole["state"] == "red" and whole["end"] == utc(at(3.0)) and whole["start"] == utc(at(5.0)), "a finished red attempt ends when its last chain job ended, not when the red job did")
refused(lambda: state(running, finished=True), "P2-B: an attempt said to have ended while one of its chain jobs has not: unusable, not a guess")
refused(lambda: state(nine() + [job("stage-b-midchain-1")]), "a chain job listed twice in one attempt: unusable (a second copy could hide a red one)")
refused(lambda: state([dict(item, name=item["name"].replace(MAIN.caller, "test / stage-b-slices")) for item in nine()]), "P2-A: the chain's jobs under another name than this workflow's caller: unusable, never passed over")
check(state(nine(caller="test / stage-b-slices", stage_b_midchain_1={"conclusion": "failure"}), caller="test / stage-b-slices") == "red", "the same jobs under the caller the source names are read")
mixed = nine(attempt=2, stage_b_midchain_1={"conclusion": "failure"})
mixed = [dict(item, run_attempt=1) if "midchain-1" not in item["name"] else item for item in mixed]
check(state(mixed, 2) == "red" and state(mixed, 1) == "none", "a run started again for one shard that went red: red in attempt 2; attempt 1 lacks that shard")
REAL = json.loads((ROOT / "tests" / "fixtures" / "stage_b_authority_run_52745374491.json").read_text(encoding="utf-8"))
real_run = tool._run(REAL["run"], MAIN)
real_jobs = [tool._job(item, real_run) for item in REAL["jobs"]["jobs"]]
real = tool.classify(real_jobs, 1, caller=MAIN.caller, finished=True)
check(real["state"] == "green" and tool._stamp(real["start"]) == "2026-12-30T11:59:47Z" and tool._stamp(real["end"]) == "2026-12-30T14:13:05Z" and len(real["job_ids"]) == 9,
      "GitHub's own answer for main run 52745374491 (30/12, the first minted verdict) passes the boundary and is green")
check(tool.classify(real_jobs, 2, caller=MAIN.caller, finished=True)["state"] == "none", "and nothing in an attempt that run never had")
before, begun, ended_ = tool._as_of(real_jobs, 1, utc("2026-12-30T13:00:00Z"))
check(begun and not ended_ and tool.classify(before, 1, caller=MAIN.caller, finished=False)["state"] == "pending", "looked at as it stood an hour into the run, the same answer is a pending attempt")

# ---------------------------------------------------------------------------
print("== the fingerprint of a commit ==")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def tree_api(repo: Path, sha: str, spoil: str = "") -> dict:
    """GitHub's answers for one commit of a local repository."""
    entries, list_blob = [], None
    for record in git(repo, "ls-tree", "-r", "-t", "-z", sha).split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        mode, kind, obj = meta.split()
        entries.append({"path": path, "mode": mode, "type": kind, "sha": obj})
        if path == chain.INPUTS_FILE:
            list_blob = obj
    if spoil == "shuffled":
        random.Random(7).shuffle(entries)
    if spoil == "twice":
        entries.append(dict(entries[-1]))
    answers = {f"repos/{REPO}/git/trees/{sha}?recursive=1": {"sha": sha, "tree": entries, "truncated": spoil == "truncated"}}
    if spoil == "unsaid":
        del answers[f"repos/{REPO}/git/trees/{sha}?recursive=1"]["truncated"]
    if list_blob:
        raw = subprocess.run(["git", "cat-file", "blob", list_blob], cwd=repo, capture_output=True, check=True).stdout
        answers[f"repos/{REPO}/git/blobs/{list_blob}"] = {"encoding": "utf-8" if spoil == "encoding" else "base64", "content": base64.b64encode(raw + (b"# more\n" if spoil == "other bytes" else b"")).decode("ascii")}
    return answers


TREES: dict[str | None, dict] = {}
FP: dict[str, str] = {}
with tempfile.TemporaryDirectory() as temp:
    repo = Path(temp)
    git(repo, "init", "-q")
    for path, text in ((chain.INPUTS_FILE, "\n".join(("chain/**", *chain.REQUIRED_SELF_INPUTS)) + "\n"), ("chain/a.txt", "a\n"), ("chain/deep/b.txt", "b\n"), ("other.txt", "o\n"),
                       # Names whose order differs between a tree walked directory by directory and one sorted as plain text.
                       ("chain/a-b", "1\n"), ("chain/a/c", "2\n"), ("chain/a.b", "3\n"), ("chain/a0", "4\n"), ("chain/æ", "5\n"),
                       *((name, f"# {name}\n") for name in chain.REQUIRED_SELF_INPUTS[1:])):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    one = commit(repo, "one")
    answers = tree_api(repo, one)
    local = chain.compute(repo, one)["chain_fingerprint"]
    check(tool.fingerprint_of_commit(answers.__getitem__, REPO, one) == local, "the API's tree gives the fingerprint git gives")
    check(tool.fingerprint_of_commit(tree_api(repo, one, "shuffled").__getitem__, REPO, one) == local, "in whatever order GitHub lists the tree: the entries are sorted before they are hashed (review note on 6573711101)")
    never = lambda path: (_ for _ in ()).throw(tool.AuthorityError(f"asked GitHub for {path}"))  # noqa: E731
    here = tool.Inputs(never, REPO, repo)
    check(here.of(one) == local and (here.local, here.remote) == (1, 0), "a commit that is in this clone is fingerprinted from its git objects, with no call to GitHub")
    (repo / "other.txt").write_text("changed\n")
    two = commit(repo, "outside the inputs")
    check(tool.fingerprint_of_commit(tree_api(repo, two).__getitem__, REPO, two) == local, "a commit that changes a file outside the list: the same fingerprint")
    (repo / "chain/deep/b.txt").write_text("changed\n")
    three = commit(repo, "inside the inputs")
    other = tool.fingerprint_of_commit(tree_api(repo, three).__getitem__, REPO, three)
    check(other == chain.compute(repo, three)["chain_fingerprint"] and other != local and here.of(three) == other, "a commit that changes an input: another fingerprint, and again git's, by both ways")
    git(repo, "replace", one, three)
    swapped = subprocess.run(["git", "ls-tree", "-r", one], cwd=repo, capture_output=True, text=True, check=True, env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": temp}).stdout
    check(swapped == git(repo, "ls-tree", "-r", three) and tool.Inputs(never, REPO, repo).of(one) == local,
          "a replace ref in the clone makes git show another tree under the commit's id; the tool switches replace refs off and still reads the commit's own")
    git(repo, "replace", "-d", one)
    absent = "e" * 40
    elsewhere = tool.Inputs({key.replace(one, absent): value for key, value in answers.items()}.__getitem__, REPO, repo)
    check(elsewhere.of(absent) == local and (elsewhere.local, elsewhere.remote) == (0, 1), "a commit that is not in this clone is read through the API instead")
    for spoil in ("truncated", "unsaid", "encoding", "other bytes", "twice"):
        refused(lambda spoil=spoil: tool.fingerprint_of_commit(tree_api(repo, one, spoil).__getitem__, REPO, one), f"P2-D: a tree or list that came {spoil} is refused, not fingerprinted")
    refused(lambda: tool.fingerprint_of_commit(answers.__getitem__, REPO, "HEAD"), "a name that is not a commit id is refused")
    git(repo, "rm", "-q", chain.INPUTS_FILE)
    four = commit(repo, "no list")
    check(tool.fingerprint_of_commit(tree_api(repo, four).__getitem__, REPO, four) is None and here.of(four) is None, "a commit without an input list has no fingerprint: its inputs are not these")
    (repo / chain.INPUTS_FILE).write_text("no/such/file.txt\n")
    five = commit(repo, "a list that matches nothing")
    check(tool.fingerprint_of_commit(tree_api(repo, five).__getitem__, REPO, five) is None and here.of(five) is None, "nor has a commit whose list cannot be used")
    FP.update(F=local, G=other)
    for kind, sha in (("F", one), ("G", three), (None, four)):
        answers = tree_api(repo, sha)
        TREES[kind] = {"tree": answers.pop(f"repos/{REPO}/git/trees/{sha}?recursive=1"), **answers}

# ---------------------------------------------------------------------------


class GitHub:
    """A made-up GitHub: runs of each workflow, their jobs, the jobs' check runs and notices, and where commits are.

    It answers the paths the tool asks the way the real API does: a listing is
    filtered by ``created`` and ``branch``, counted, and cut into pages.
    """

    def __init__(self) -> None:
        self.runs: dict[str, list[dict]] = {source.workflow: [] for source in tool.SOURCES}
        self.jobs: dict[tuple[int, int], list[dict]] = {}
        self.checks: dict[int, dict] = {}
        self.notes: dict[int, list[dict]] = {}
        self.compare: dict[str, dict] = {}
        self.inputs: dict[str, str | None] = {}
        self.calls: list[str] = []
        self.hooks: list[list] = []
        self.spoil: list[tuple[str, object]] = []
        self.corrupt: tuple[int, object] | None = None

    def run(self, run_id: int, created: float, attempts: list[list[dict]], *, fingerprint: str | None = "F", event: str = "push", branch: str = "main", repo: str = REPO, workflow: str = MAIN.workflow,
            status: str = "completed", conclusion: str = "success", environment: object = ENV, behind_main: bool = True, sha: str | None = None, other_notes: list | None = None) -> "GitHub":
        sha = sha or f"{run_id:040x}"
        self.inputs[sha] = fingerprint
        self.runs[workflow].append({"id": run_id, "head_sha": sha, "event": event, "head_branch": branch, "head_repository": {"full_name": repo}, "path": f".github/workflows/{workflow}", "run_attempt": max(len(attempts), 1),
                                    "status": status, "conclusion": conclusion if status == "completed" else None, "created_at": at(created)})
        self.compare[sha] = {"status": "ahead" if behind_main else "diverged", "base_commit": {"sha": sha}, "merge_base_commit": {"sha": sha if behind_main else "0" * 40}}
        for number, jobs in enumerate(attempts or [[]], start=1):
            listed = []
            for index, item in enumerate(jobs):
                item = dict(item, id=run_id * 1000 + item["run_attempt"] * 100 + index, run_id=run_id, head_sha=sha)
                listed.append(item)
                if item["run_attempt"] != number:
                    continue
                said = environment.get(item["name"].rpartition(" / ")[2], ENV) if isinstance(environment, dict) else environment
                self.notes[item["id"]] = list(other_notes or []) + ([] if said is None else [{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": said}])
                self.checks[item["id"]] = {"id": item["id"], "head_sha": sha, "name": item["name"], "status": item["status"], "details_url": f"https://github.com/{REPO}/actions/runs/{run_id}/job/{item['id']}",
                                           "app": {"id": tool.ACTIONS_APP_ID}, "output": {"annotations_count": len(self.notes[item["id"]])}}
            self.jobs[(run_id, number)] = listed
        return self

    def when(self, part: str, nth: int, action) -> "GitHub":
        """Something happens on GitHub just before it answers the nth call whose path holds ``part``."""
        self.hooks.append([part, nth, action, 0])
        return self

    def _answer(self, path: str) -> object:
        base, _, query = path.removeprefix(f"repos/{REPO}/").partition("?")
        asked = dict(item.split("=", 1) for item in query.split("&")) if query else {}
        per, page = int(asked.get("per_page", 30)), int(asked.get("page", 1))
        cut = slice((page - 1) * per, page * per)
        parts = base.split("/")
        if base.startswith("actions/workflows/"):
            since = unquote(asked["created"]).removeprefix(">=")
            runs = sorted((run for run in self.runs[parts[2]] if run["created_at"] >= since and asked.get("branch") in (None, run["head_branch"])), key=lambda run: run["created_at"], reverse=True)
            return {"total_count": len(runs), "workflow_runs": copy.deepcopy(runs[cut])}
        if base.startswith("actions/runs/"):
            jobs = self.jobs[(int(parts[2]), int(parts[4]))]
            return {"total_count": len(jobs), "jobs": copy.deepcopy(jobs[cut])}
        if base.startswith("check-runs/"):
            return copy.deepcopy(self.notes[int(parts[1])][cut] if base.endswith("/annotations") else self.checks[int(parts[1])])
        if base.startswith("compare/"):
            return copy.deepcopy(self.compare[parts[1].split("...")[0]])
        if base.startswith("git/trees/"):
            return copy.deepcopy(TREES[self.inputs[parts[2]]]["tree"])
        if base.startswith("git/blobs/"):
            return next(copy.deepcopy(answers[path]) for answers in TREES.values() if path in answers)
        raise tool.AuthorityError(f"404: {path}")

    def api(self, path: str) -> object:
        self.calls.append(path)
        for hook in self.hooks:
            if hook[0] in path:
                hook[3] += 1
                if hook[3] == hook[1]:
                    hook[2](self)
        if self.corrupt and self.corrupt[0] == len(self.calls):
            if isinstance(self.corrupt[1], BaseException):
                raise self.corrupt[1]
            return self.corrupt[1]
        answer = self._answer(path)
        for part, change in self.spoil:
            if part in path:
                answer = change(answer)
        return answer

    def decide(self, environment: object = ENV, fingerprint: str = "F", **more: object) -> dict:
        return tool.decide(self.api, REPO, FP[fingerprint], environment, now=more.pop("now", NOW), **more)


def rule(hub: GitHub, **more: object) -> tuple:
    said = hub.decide(**more)
    return said["reuse"], said["rule"], (said["source"] or {}).get("run_id")


def one_green() -> GitHub:
    return GitHub().run(7, 6, [nine(began=5, ended=3)])


RED_SHARD = {"stage_b_midchain_2": {"conclusion": "failure"}}

# ---------------------------------------------------------------------------
print("== the history must be whole (P2-A) ==")

check(rule(one_green()) == (True, None, 7), "one green run on main for these inputs, in this environment: it may stand in")
hub = one_green()
said = hub.decide()
since = (NOW - timedelta(days=chain.DEFAULT_MAX_AGE_DAYS + 31)).strftime("%Y-%m-%dT%H:%M:%SZ")
listings = [call for call in hub.calls if "/actions/workflows/" in call]
check(len(listings) == 2 * len(tool.SOURCES) and all(f"created=%3E%3D{since}" in call for call in listings) and said["history"]["since"] == since and said["history"]["days"] == 45,
      "every source is listed from the age a green may have plus the 30 days a run can be started again plus one: 45 days back")
check([call.split("/runs?")[0].rsplit("/", 1)[-1] + ("@main" if "&branch=main" in call else "@every ref") for call in listings[:4]]
      == ["exact-head-qualification.yml@main", "ci.yml@main", "agent3-full-diagnostics.yml@main", "build-and-release.yml@every ref"], "the four workflows that call the chain; release builds on every ref (a tag is not main)")
crowd = GitHub()
for number in range(1, 251):
    crowd.run(number, 1000 - number, [nine(began=999.5 - number, ended=999.2 - number, **(RED_SHARD if number == 2 else {}))], fingerprint="F" if number in (1, 2) else "G")
said = crowd.decide(max_age_days=30)
check(said["rule"] == "red" and said["source"]["run_id"] == 2 and said["history"]["listed"][MAIN.workflow] == 250 and sum("page=3" in call and MAIN.workflow in call for call in crowd.calls) == 1,
      "250 runs come in three pages and all are read: the only red for these inputs is on the last page, and it decides")
for label, change, want in (
    ("GitHub counts 1000 runs or more (a filtered listing holds at most 1000)", lambda body: dict(body, total_count=1000), "incomplete"),
    ("the count is higher than what came", lambda body: dict(body, total_count=body["total_count"] + 1), "incomplete"),
    ("the count is lower than what came", lambda body: dict(body, total_count=body["total_count"] - 1), "incomplete"),
    ("the count is missing", lambda body: {key: value for key, value in body.items() if key != "total_count"}, "unreadable"),
    ("a run is listed twice", lambda body: dict(body, workflow_runs=body["workflow_runs"] * 2, total_count=2), "incomplete"),
):
    hub = one_green()
    hub.spoil.append((f"/actions/workflows/{MAIN.workflow}/", change))
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == want and said["newest"] == "unknown" and said["source"] is None, f"{label}: {want}, and nothing is concluded from the part that came")
for size, want in ((999, "none"), (1000, "incomplete")):
    full = GitHub()
    for number in range(1, size + 1):
        full.run(number, 1 + number / 1000, [], fingerprint="G", sha="d" * 40)
    said = full.decide()
    check(said["rule"] == want and (size == 1000 or said["history"]["listed"][MAIN.workflow] == 999), f"{size} runs in one listing: {'ten pages, all read' if size == 999 else 'at the cap, where a count may be a cut count: incomplete, though every page would have come'}")
moving = GitHub()
for number in range(1, 151):
    moving.run(number, 500 - number, [nine(began=499.5 - number, ended=499.2 - number)], fingerprint="F" if number == 1 else "G")
moving.when(f"/actions/workflows/{MAIN.workflow}/runs", 2, lambda hub: hub.run(900, 0.1, [], status="queued", fingerprint="G"))
check(moving.decide(max_age_days=30)["rule"] == "incomplete", "a run is made between two pages (the count changes, a run comes twice): incomplete")
short = GitHub()
for number in range(1, 151):
    short.run(number, 500 - number, [nine(began=499.5 - number, ended=499.2 - number)], fingerprint="F" if number == 1 else "G")
short.spoil.append(("page=2", lambda body: dict(body, workflow_runs=[]) if "workflow_runs" in body else body))
check(short.decide(max_age_days=30)["rule"] == "incomplete", "the second page comes empty though the count says more: incomplete")
many = one_green()
many.jobs[(7, 1)] = many.jobs[(7, 1)] + [dict(many.jobs[(7, 1)][-1], id=70000 + index, name=f"other-{index}") for index in range(150)]
many.jobs[(7, 1)].append(dict(job("stage-b-downstream-4", conclusion="failure"), id=79999, run_id=7, head_sha=f"{7:040x}"))
many.jobs[(7, 1)] = [item for item in many.jobs[(7, 1)] if item["id"] == 79999 or not item["name"].endswith("downstream-4")]
check(rule(many) == (False, "red", 7) and sum("/attempts/1/jobs" in call and "page=2" in call for call in many.calls) == 1, "the jobs of an attempt are read page by page too: a red shard on the second page is seen")
fewer = one_green()
fewer.spoil.append(("/attempts/1/jobs", lambda body: dict(body, jobs=body["jobs"][:-1])))
check(fewer.decide()["rule"] == "incomplete", "jobs that do not add up to their count: incomplete")
again = GitHub().run(9, 30, [nine(began=29, ended=27)]).run(7, 24 * 44, [nine(began=24 * 44 - 1, ended=24 * 44 - 3), nine(attempt=2, began=2, ended=0.5, stage_b_downstream_1={"conclusion": "failure"})])
check(rule(again) == (False, "red", 7) and again.decide()["source"]["run_attempt"] == 2, "a run made 44 days ago that is started again today and goes red ends the reuse: the whole horizon is read, however old the run")
beyond = GitHub().run(9, 30, [nine(began=29, ended=27)]).run(7, 24 * 46, [nine(began=24 * 46 - 1, ended=24 * 46 - 3), nine(attempt=2, began=2, ended=0.5, stage_b_downstream_1={"conclusion": "failure"})])
check(rule(beyond) == (True, None, 9), "the stated bound: a run made 46 days ago is outside the horizon. GitHub starts no run again after 30 days, so it cannot hold anything newer than a green of at most 14")
edge = lambda seconds: GitHub().run(7, 24 * 14 + 3, [nine(began=24 * 14 + 2, ended=24 * 14 + seconds / 3600)])  # noqa: E731
check(rule(edge(0)) == (True, None, 7) and rule(edge(1)) == (False, "age", 7), "a green that ended exactly 14 days ago stands; one second older does not. Its age is the chain's end, not the moment of asking")
longer = edge(1)
said = longer.decide(max_age_days=30)
check(said["reuse"] is True and said["history"]["days"] == 61 and all("created=%3E%3D" + (NOW - timedelta(days=61)).strftime("%Y-%m-%dT%H:%M:%SZ") in call for call in longer.calls if "/actions/workflows/" in call),
      "with a longer age limit the horizon grows with it: 30 days of age are listed 61 days back")
for days in (0, 31, 90, True, "14", None):
    said = one_green().decide(max_age_days=days)
    check(said["reuse"] is False and said["rule"] == "unreadable", f"an age limit of {days!r} is refused: the limit is 1 to 30 days, so that the horizon stays inside what a listing can hold")
old_cap = tool.MAX_API_CALLS
tool.MAX_API_CALLS = 20
check(one_green().decide()["rule"] == "unreadable", "a decision that would need more calls than its budget is a no, not a half-read history")
tool.MAX_API_CALLS = old_cap

# ---------------------------------------------------------------------------
print("== whose runs count (P2-A: the authoritative workflows) ==")

check(rule(GitHub()) == (False, "none", None) and rule(one_green(), fingerprint="G") == (False, "none", None), "no run, or only runs for other inputs: nothing to stand in")
check(rule(GitHub().run(7, 6, [nine()], fingerprint=None)) == (False, "none", None), "a run for a commit without an input list is not for these inputs")
for label, changed in (("a pull request from a fork's branch called main", {"event": "pull_request", "repo": "fork/repo"}), ("a run of another repository", {"repo": "fork/repo"})):
    hub = GitHub().run(7, 6, [nine()], **changed)
    check(rule(hub) == (False, "none", None) and not any("/jobs" in call or "/git/" in call for call in hub.calls), f"N1: {label} is not read as evidence, green or red")
for label, changed in (("on a schedule", {"event": "schedule"}), ("from a merge group", {"event": "merge_group"}), ("for a pull request in this repository", {"event": "pull_request"})):
    check(rule(GitHub().run(7, 6, [nine()], **changed)) == (False, "none", None), f"N1: a green run of the qualification workflow {label} does not stand in: only a push to main or a dispatch on main does")
    check(rule(one_green().run(8, 2, [nine(began=1.5, ended=1, **RED_SHARD)], **changed)) == (False, "red", 8), f"but a red one {label} counts: red is taken wherever this repository measured it")
for source in tool.SOURCES[1:]:
    ref = "main" if source.branch else "v2.0.24"
    check(rule(GitHub().run(7, 6, [nine(caller=source.caller)], workflow=source.workflow, branch=ref, event="workflow_dispatch" if source.branch else "push")) == (False, "none", None),
          f"a green chain in {source.workflow} does not stand in: only the qualification workflow's does")
    check(rule(one_green().run(8, 2, [nine(began=1.5, ended=1, caller=source.caller, **RED_SHARD)], workflow=source.workflow, branch=ref, event="workflow_dispatch" if source.branch else "push")) == (False, "red", 8),
          f"a red chain in {source.workflow} on {ref} for the same inputs ends the reuse")
check(rule(one_green().run(8, 2, [nine(began=1.5, ended=1, **RED_SHARD)], fingerprint="G")) == (True, None, 7), "a red run for other inputs says nothing about these")
check(rule(GitHub().run(7, 6, [nine()], behind_main=False)) == (False, "ref", 7), "N1: a run that says main, for a commit that is not on main: no")
for label, change, want in (
    ("main and the commit have parted, whatever the merge base", lambda body: dict(body, status="diverged"), "ref"),
    ("main is behind the commit (a pull request built on main's tip)", lambda body: dict(body, status="behind"), "ref"),
    ("the comparison says ahead, and its merge base is another commit", lambda body: dict(body, merge_base_commit={"sha": "c" * 40}), "ref"),
    ("the comparison is of another commit", lambda body: dict(body, base_commit={"sha": "c" * 40}), "unreadable"),
):
    hub = one_green()
    hub.spoil.append(("/compare/", change))
    check(hub.decide()["reuse"] is False and hub.decide()["rule"] == want, f"N1: {label}: {want}")
astray = one_green()
astray.spoil.append((f"/actions/workflows/{MAIN.workflow}/", lambda body: dict(body, workflow_runs=[dict(item, head_branch="topic") for item in body["workflow_runs"]])))
check(rule(astray) == (False, "none", None), "N1: a run that comes in main's listing and names another branch does not stand in: the filter that was asked for is not taken on trust")
cached = nine(began=2, ended=1, stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}})
check(rule(GitHub().run(7, 6, [cached])) == (False, "none", None) and rule(GitHub().run(6, 9, [nine(began=8, ended=7)]).run(7, 5, [cached])) == (True, None, 6),
      "P2.1: a run whose admission came from a cache is no evidence; an older run in which the chain ran still is")

# ---------------------------------------------------------------------------
print("== which evidence is newest, and when the order is open (P2-B) ==")

red_at = lambda began, ended, run_id=8, **more: (run_id, began + 0.5, [nine(began=began, ended=ended, **RED_SHARD)])  # noqa: E731
check(rule(GitHub().run(7, 9, [nine(began=8, ended=7)]).run(*red_at(3, 1))) == (False, "red", 8), "a red run that ended after the green one ends the reuse, with nothing written anywhere")
check(rule(GitHub().run(7, 12, [nine(began=11, ended=10)]).run(*red_at(8, 6)).run(9, 4, [nine(began=3, ended=1)])) == (True, None, 9), "and a green run that began after the red one had ended begins it again")
check(rule(GitHub().run(*red_at(9, 7)).run(7, 6, [nine(began=5, ended=3)])) == (True, None, 7), "a red that ended two hours before the green began is clearly older: the green stands")
check(rule(GitHub().run(*red_at(7, 4)).run(7, 6, [nine(began=5, ended=3)])) == (False, "unsettled", 7),
      "P2-B: a red run that was still going when the green one began, and ended before it: the two overlap, their order is open, and open is a no")
check(rule(GitHub().run(8, 2, [nine(began=1.9, ended=1.5)]).run(7, 7, [nine(began=6, ended=0.5, stage_b_downstream_2={"conclusion": "failure"})])) == (False, "red", 7),
      "P2.4: a red run that was created earlier but ended later decides over a green one; there is no record whose arrival could reorder them")
close = lambda seconds: GitHub().run(*red_at(9, 5 + seconds / 3600)).run(7, 6, [nine(began=5, ended=3)])  # noqa: E731
check(rule(close(120)) == (False, "unsettled", 7) and rule(close(121)) == (True, None, 7), "P2-B: a red that ended less than two minutes before the green began is not told apart from it by the clock; 121 seconds is")
check(rule(GitHub().run(*red_at(6, 3)).run(7, 6, [nine(began=5, ended=3)])) == (False, "unsettled", 7), "P2-B: a red and a green that ended in the same second: no tie is broken in the green's favour")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3)]).run(6, 7, [nine(began=6, ended=3)])) == (False, "unsettled", 7) and rule(GitHub().run(7, 6, [nine(began=5, ended=3)]).run(6, 7, [nine(began=6, ended=3.001)])) == (True, None, 7),
      "P2-B: two green runs that ended in the same second are not told apart either; a few seconds apart, the later is the newest")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=1, began=5, ended=3) + [dict(nine()[-1], name="stage-b-chain-shadow", run_attempt=2, completed_at=at(0.2))]])) == (True, None, 7),
      "P2.2: starting one other job of a green run again changes nothing: the evidence is still attempt 1, with its own time")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1)])) == (True, None, 7) and GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1)]).decide()["source"]["end"] == at(3),
      "P2.2: a whole green second attempt adds no evidence and makes the first no younger")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3), nine(attempt=2, began=2, ended=1, stage_b_midchain_3={"conclusion": "failure"})])) == (False, "red", 7), "a red second attempt of the same run ends the reuse")
check(rule(GitHub().run(7, 6, [nine(began=5, ended=3, stage_b_midchain_3={"conclusion": "failure"}), nine(attempt=2, began=2, ended=1)])) == (False, "red", 7), "and a green second attempt does not undo a red first one")
open_red = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 9, [nine(began=8, ended=7, stage_b_midchain_1={"conclusion": "failure"}, stage_b_downstream_3={"conclusion": None})], status="in_progress")
said = open_red.decide()
check((said["reuse"], said["rule"], said["source"]["run_id"], said["source"]["end"]) == (False, "red", 8, None), "P2-B: a run that began before the green one, has a red shard and has not finished is red and newer than the green: nobody waits for its end")
both = GitHub().run(*red_at(12, 10, run_id=5)).run(7, 6, [nine(began=5, ended=3)]).run(8, 9, [nine(began=8, ended=7, stage_b_midchain_1={"conclusion": "failure"}, stage_b_downstream_3={"conclusion": None})], status="in_progress")
check(rule(both) == (False, "red", 8), "with an old finished red and an unfinished one, the unfinished one is the newest")
waiting = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 1, [nine(began=0.9, ended=0.5, stage_b_midchain_3={"conclusion": None}, stage_b_downstream_4={"conclusion": None})], status="in_progress")
said = waiting.decide()
check(said["reuse"] is True and said["pending"] == [{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}],
      "P2-B: a run on main for the same inputs that is still going, with no red in it, is not evidence: the finished green stands, and the answer names the open run")
stuck = GitHub().run(7, 6, [nine(began=5, ended=3)]).run(8, 24 * 24, [], status="queued")
check(stuck.decide()["reuse"] is True and stuck.decide()["pending"] == [{"run_id": 8, "run_attempt": 1, "workflow": MAIN.workflow}],
      "a run that has waited without a job for 24 days (as main run 47899496892 has since 7/12) is open, not evidence, and does not switch the reuse off")
waiting.when("/actions/runs/8/attempts/1/jobs", 2, lambda hub: hub.jobs.__setitem__((8, 1), [dict(item, conclusion="failure", status="completed", completed_at=at(0.01)) if item["name"].endswith("midchain-3") else item for item in hub.jobs[(8, 1)]]))
said = waiting.decide()
check((said["reuse"], said["rule"], said["newest"], said["source"]["run_id"]) == (False, "red", "red", 8) and sum("/actions/runs/8/attempts/1/jobs" in call for call in waiting.calls[-40:]) >= 2,
      "P2-B: an open run is looked at once more at the end of the read: a shard that went red meanwhile makes the answer red")
for label, action in (
    ("a new run appears on main", lambda hub: hub.run(9, 0.01, [], status="queued", fingerprint="G")),
    ("the green run is started again", lambda hub: hub.runs[MAIN.workflow][0].update(run_attempt=2, status="queued", conclusion=None)),
    ("a run of another workflow finishes", lambda hub: hub.runs["ci.yml"][0].update(status="completed", conclusion="failure")),
    ("the green run has been started again and has ended again", lambda hub: hub.runs[MAIN.workflow][0].update(run_attempt=2)),
):
    hub = one_green().run(5, 3, [], workflow="ci.yml", status="in_progress", fingerprint="G")
    hub.when(f"/actions/workflows/{MAIN.workflow}/runs", 2, action)
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == "unsettled" and "changed while it was read" in said["source"]["why"], f"P2-B: {label} while the history is read: the second listing differs from the first, and that is a no")
future = GitHub().run(7, 6, [nine(began=5, ended=-0.2)])
check(future.decide()["rule"] == "unreadable" and GitHub().run(7, 6, [nine(began=5, ended=-0.05)]).decide()["reuse"] is True, "a chain that ended later than now (beyond five minutes of clock skew) is not a time order anyone can use")
refused(lambda: tool.weigh([{"state": "green", "run_id": 1, "start": NOW + timedelta(hours=1), "end": NOW + timedelta(hours=2)}], now=NOW, max_age_days=14), "weigh refuses evidence from the future by itself")

# ---------------------------------------------------------------------------
print("== the environment report: whole, and bound to its job (P2-C) ==")

check(rule(GitHub().run(7, 6, [nine()], environment="ubuntu24-py3.12.3")) == (False, "environment", 7) and rule(one_green(), environment="ubuntu24-py3.12.3") == (False, "environment", 7),
      "P2.3: the chain ran in another environment than the runner that asks: no")
for odd in ("ubuntu24-py3.12.3", "ubuntu27-py3.13.0"):
    check(rule(GitHub().run(7, 6, [nine()], environment={"stage-b-downstream-3": odd})) == (False, "environment", 7), f"P2.3: one shard in another environment ({odd}): no")
noise = [{"title": "stage-b-chain-shadow", "annotation_level": "notice", "message": ENV}, {"title": "", "annotation_level": "warning", "message": "Restore cache failed: Dependencies file is not found"}]
check(rule(GitHub().run(7, 6, [nine()], other_notes=noise)) == (True, None, 7), "other annotations on a job (as the real admission job has) are not its environment report and do not disturb it")
check(rule(GitHub().run(7, 6, [nine()], environment=None, other_notes=noise)) == (False, "environment", 7), "and cannot stand in for one, whatever they say")
check(rule(GitHub().run(7, 6, [nine()], other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": ENV}])) == (False, "environment", 7), "a job that reports its environment twice has not reported one")
check(rule(GitHub().run(7, 6, [nine()], environment=None, other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "warning", "message": ENV}])) == (False, "environment", 7), "a warning with that title is not the report")
check(rule(GitHub().run(7, 6, [nine()], environment={"stage-b-midchain-1": None})) == (False, "environment", 7) and rule(GitHub().run(7, 6, [nine()], environment=None)) == (False, "environment", 7),
      "P2.3: a job that reported no environment: no; the asking runner's own is never taken instead")
odd = GitHub().run(7, 6, [nine()], environment="not a key!").decide()
check((odd["rule"], odd["source"]["environment"], odd["source"]["why"]) == ("environment", None, "stage-b-admission reported no single environment"), "a report that is not a plain key is no report, and its text does not travel into the answer")
check(rule(GitHub().run(6, 12, [nine(began=11, ended=10)]).run(7, 6, [nine()], environment="ubuntu24-py3.12.3")) == (False, "environment", 7), "the newest green decides also here: an older run in the right environment does not stand in")
for bad in (None, "", "not a key!", 7, ["x"]):
    hub = one_green()
    said = hub.decide(environment=bad)
    check(said["reuse"] is False and said["rule"] == "unreadable" and not hub.calls, f"P2-C: a decision asked without a usable environment ({bad!r}) is refused before anything is read: there is no way to leave the environment unjudged")
far = GitHub().run(7, 6, [nine()], other_notes=[{"title": "", "annotation_level": "warning", "message": f"warning {index}"} for index in range(130)])
check(rule(far) == (True, None, 7) and sum("/annotations" in call and "page=2" in call for call in far.calls) == 9, "P2-C: a job with 131 annotations has them on two pages; the report on the second page is found")
first_job = 7 * 1000 + 100
for label, part, change, want in (
    ("fewer notices came than the check run counts", f"check-runs/{first_job}/annotations", lambda notes: notes[:-1], "incomplete"),
    ("more notices came than the check run counts", f"check-runs/{first_job}/annotations", lambda notes: notes * 2, "incomplete"),
    ("the check run counts none though the job reported", f"check-runs/{first_job}", lambda body: dict(body, output={"annotations_count": 0}) if isinstance(body, dict) else body, "environment"),
    ("the check run is of another commit", f"check-runs/{first_job}", lambda body: dict(body, head_sha="b" * 40) if isinstance(body, dict) else body, "unreadable"),
    ("the check run is of another job", f"check-runs/{first_job}", lambda body: dict(body, id=5) if isinstance(body, dict) else body, "unreadable"),
    ("the check run has another name", f"check-runs/{first_job}", lambda body: dict(body, name="stage-b-slices / stage-b-midchain-1") if isinstance(body, dict) else body, "unreadable"),
    ("the check run belongs to another run", f"check-runs/{first_job}", lambda body: dict(body, details_url=body["details_url"].replace("/runs/7/", "/runs/8/")) if isinstance(body, dict) else body, "unreadable"),
    ("the check run is another app's", f"check-runs/{first_job}", lambda body: dict(body, app={"id": 1}) if isinstance(body, dict) else body, "unreadable"),
    ("the check run has not ended", f"check-runs/{first_job}", lambda body: dict(body, status="in_progress") if isinstance(body, dict) else body, "unreadable"),
    ("a notice has no text", f"check-runs/{first_job}/annotations", lambda notes: [dict(note, message=None) for note in notes], "unreadable"),
):
    hub = one_green()
    hub.spoil.append((part, change))
    said = hub.decide()
    check(said["reuse"] is False and said["rule"] == want, f"P2-C: {label}: {want}")
shadow = REAL["shadow_notice"]
real_api = {f"repos/{REPO}/check-runs/{shadow['check_run']['id']}": shadow["check_run"], f"repos/{REPO}/check-runs/{shadow['check_run']['id']}/annotations?per_page=100&page=1": shadow["annotations"]}.__getitem__
notes = tool.notices_of(real_api, REPO, shadow["check_run"]["id"], run_id=shadow["run_id"], git_sha=shadow["check_run"]["head_sha"], name="stage-b-chain-shadow")
check(notes == [{"title": "stage-b-chain-shadow", "level": "notice", "message": "agree lookup=reusable rule=- actual=success"}], "GitHub's own check run and annotations for a real job that reported with a notice pass the boundary, bound to that job")
admission_api = {f"repos/{REPO}/check-runs/{REAL['check_run']['id']}": REAL["check_run"], f"repos/{REPO}/check-runs/{REAL['check_run']['id']}/annotations?per_page=100&page=1": REAL["annotations"]}.__getitem__
real_green = {**real, "run_id": real_run["id"], "git_sha": real_run["head_sha"], "caller": MAIN.caller}
refused(lambda: tool.environment_of(admission_api, REPO, {**real_green, "git_sha": "b" * 40}), "the real admission job's check run does not pass as the job of another commit")
try:
    ran_in, why = tool.environment_of(admission_api, REPO, real_green)
except KeyError:
    ran_in, why = "the next job was asked for", ""
check((ran_in, why) == (None, "stage-b-admission reported no single environment"), "the real admission job of 30/12 (one warning, no report: the jobs do not report yet) gives no environment, and so no reuse")

# ---------------------------------------------------------------------------
print("== every answer that cannot be used is a no, in one form (P2-D) ==")

clean = one_green()
yes = clean.decide()
KEYS = sorted(yes)
check(yes["reuse"] is True and KEYS == sorted(["schema", "chain_fingerprint", "environment", "reuse", "rule", "newest", "source", "pending", "history", "read_at", "error"]) and yes["error"] is None, "a yes and a no have the same eleven fields")
kinds = {}
for call in clean.calls:
    kind = "listing" if "/actions/workflows/" in call else "jobs" if "/jobs" in call else "tree" if "/git/trees/" in call else "blob" if "/git/blobs/" in call else "compare" if "/compare/" in call else "notices" if "/annotations" in call else "check run"
    kinds[kind] = kinds.get(kind, 0) + 1
check(kinds == {"listing": 8, "tree": 1, "blob": 1, "jobs": 1, "compare": 1, "check run": 9, "notices": 9}, "the clean decision reads seven kinds of answer in thirty calls")
junk = (None, [], {}, "text", 7, True, 1.5, [None], {"total_count": "1"}, {"total_count": 1}, {"workflow_runs": [], "jobs": [], "tree": []}, [[]])
bad = [(number, value) for number in range(1, len(clean.calls) + 1) for value in junk]
wrong = []
for number, value in bad:
    hub = one_green()
    hub.corrupt = (number, value)
    said = hub.decide()
    if said["reuse"] is not False or said["rule"] not in ("unreadable", "incomplete") or sorted(said) != KEYS or not said["error"] or said["newest"] != "unknown" or said["source"] is not None:
        wrong.append((clean.calls[number - 1], value, said["rule"]))
check(not wrong, f"each of the {len(clean.calls)} answers replaced in turn by {len(junk)} things that are not that answer: {len(bad)} decisions, every one a no with the same fields {wrong[:2] or ''}")
errors = (KeyError("x"), TypeError("x"), ValueError("x"), RuntimeError("x"), OSError("x"), json.JSONDecodeError("x", "y", 0), RecursionError("x"), tool.AuthorityError("x"), subprocess.TimeoutExpired("gh", 1))
wrong = []
for number in range(1, len(clean.calls) + 1):
    for error in errors:
        hub = one_green()
        hub.corrupt = (number, error)
        said = hub.decide()
        if said["reuse"] is not False or said["rule"] != "unreadable" or said["newest"] != "unknown" or sorted(said) != KEYS or type(error).__name__ not in said["error"]:
            wrong.append((clean.calls[number - 1], type(error).__name__, said["rule"]))
check(not wrong, f"each of the {len(clean.calls)} calls failing in turn in {len(errors)} ways (a transport error, a time-out, and failures the tool does not name): always unreadable, never an exception {wrong[:2] or ''}")


def without(path_part: str, where, key: str, value: object = KeyError) -> dict:
    """The verdict when one field of one answer is missing or of another kind."""
    def change(answer: object) -> object:
        target = where(answer)
        for item in target if isinstance(target, list) else [target]:
            if value is KeyError:
                item.pop(key, None)
            else:
                item[key] = value
        return answer
    hub = one_green()
    hub.spoil.append((path_part, change))
    return hub.decide()


fields = (
    ("a run", "/actions/workflows/", lambda body: body["workflow_runs"], ("id", "run_attempt", "status", "event", "head_sha", "created_at", "path"), {"id": "7", "run_attempt": 0, "status": 5, "conclusion": 7, "event": None, "head_branch": 3, "head_sha": "abc", "created_at": "yesterday", "path": ".github/workflows/other.yml", "head_repository": "owner/repo"}),
    ("a job", "/attempts/1/jobs", lambda body: body["jobs"], ("id", "run_id", "head_sha", "name", "run_attempt", "status"), {"id": True, "run_id": 8, "head_sha": "b" * 40, "name": "", "run_attempt": "1", "status": None, "conclusion": 1, "started_at": "soon", "completed_at": "2026-12-31 09:00", "steps": "none"}),
    ("a step", "/attempts/1/jobs", lambda body: [step for item in body["jobs"] for step in item["steps"]], ("name",), {"name": None, "conclusion": 0, "completed_at": 5}),
    ("the comparison", "/compare/", lambda body: body, ("status", "base_commit", "merge_base_commit"), {"status": "somewhere", "base_commit": "x", "merge_base_commit": None}),
    ("a check run", "check-runs/7100", lambda body: body if isinstance(body, dict) else {}, ("id", "head_sha", "name", "status", "details_url", "app", "output"), {"details_url": 5, "app": "x", "output": {"annotations_count": "1"}}),
    ("a notice", "check-runs/7100/annotations", lambda body: body, ("annotation_level", "message"), {"annotation_level": 3, "title": 5, "message": 5}),
    ("a tree", "/git/trees/", lambda body: body, ("tree", "truncated"), {"tree": "x", "truncated": None}),
    ("a tree entry", "/git/trees/", lambda body: body["tree"], ("path", "mode", "sha", "type"), {"path": 5, "mode": None, "sha": "x", "type": "tag"}),
    ("the input list", "/git/blobs/", lambda body: body, ("encoding", "content"), {"encoding": "utf-8", "content": 5}),
)
count = 0
wrong = []
for what, part, where, mandatory, kinds_ in fields:
    for key in mandatory:
        count += 1
        said = without(part, where, key)
        if said["reuse"] is not False or said["rule"] != "unreadable":
            wrong.append((what, key, "missing", said["rule"]))
    for key, value in kinds_.items():
        count += 1
        said = without(part, where, key, value)
        if said["reuse"] is not False or said["rule"] != "unreadable":
            wrong.append((what, key, value, said["rule"]))
check(not wrong, f"{count} single fields of the nine kinds of record missing or of another kind: each is unreadable {wrong[:3] or ''}")
check(without("/attempts/1/jobs", lambda body: body["jobs"][3], "completed_at", None)["rule"] == "unreadable", "a shard said to be completed without an end is not a job state the tool will guess about")
check(without("/attempts/1/jobs", lambda body: body["jobs"][3], "run_attempt", 2)["rule"] == "unreadable", "nor is a job of attempt 2 in the listing of attempt 1")
twice = one_green()
twice.spoil.append(("/attempts/1/jobs", lambda body: dict(body, jobs=body["jobs"] + body["jobs"][:1], total_count=body["total_count"] + 1)))
check(twice.decide()["rule"] == "incomplete", "one job listed twice, with a count to match: the listing is not whole")
half_said = without("/actions/workflows/", lambda body: body["workflow_runs"], "head_repository", None)
check(half_said["reuse"] is False and half_said["rule"] == "none", "a run whose repository GitHub no longer names (a deleted fork) is nobody's evidence")

# ---------------------------------------------------------------------------
print("== accept: the only reader of a verdict ==")


def accepts(said: object, **more: object) -> bool:
    text = said if isinstance(said, (str, bytes)) or said is None else json.dumps(said)
    return tool.accept(text, fingerprint=more.pop("fingerprint", FP["F"]), environment=more.pop("environment", ENV), now=more.pop("now", NOW), **more)[0]


check(accepts(yes) is True, "a whole, fresh yes for these inputs and this environment is accepted")
no = one_green().decide(environment="ubuntu24-py3.12.3")
changes = (
    ("a no", no), ("an unreadable answer", GitHub().decide(environment=None)), ("nothing", None), ("an empty text", ""), ("half a verdict", json.dumps(yes)[:200]), ("a list", [yes]), ("a text that says true", "true"),
    ("a yes without reuse", {key: value for key, value in yes.items() if key != "reuse"}), ("reuse as the word true", dict(yes, reuse="true")), ("reuse as 1", dict(yes, reuse=1)),
    ("a yes that names a rule", dict(yes, rule="age")), ("a yes whose newest evidence is not green", dict(yes, newest="red")), ("a yes with an error", dict(yes, error="x")),
    ("the earlier schema", dict(yes, schema="kaliv-stage-b-chain-authority/v1")), ("a yes without its source", dict(yes, source=None)), ("a yes without its history", {key: value for key, value in yes.items() if key != "history"}),
    ("a source in a second attempt", dict(yes, source=dict(yes["source"], run_attempt=2))), ("a source of another workflow", dict(yes, source=dict(yes["source"], workflow="ci.yml"))),
    ("a source from a pull request", dict(yes, source=dict(yes["source"], event="pull_request"))), ("a source in another environment", dict(yes, source=dict(yes["source"], environment="ubuntu24-py3.12.3"))),
    ("a source without a commit", dict(yes, source=dict(yes["source"], git_sha=None))), ("a source without an end", dict(yes, source=dict(yes["source"], end=None))), ("a yes without its time", dict(yes, read_at=None)),
)
for label, said in changes:
    check(accepts(said) is False, f"P2-D: {label} is not accepted")
check(accepts(yes, fingerprint=FP["G"]) is False and accepts(yes, environment="ubuntu24-py3.12.3") is False, "a yes for other inputs, or for another environment, is not accepted for these")
check(accepts(dict(yes, environment="ubuntu24-py3.12.3")) is False and accepts(dict(yes, chain_fingerprint=FP["G"])) is False, "nor is a yes that names another environment or other inputs than its own source does")
check(tool.accept(json.dumps({key: value for key, value in yes.items() if key != "history"}), fingerprint=FP["F"], environment=ENV, now=NOW) == (False, "a verdict without its source or its history")
      and tool.accept(json.dumps(no), fingerprint=FP["F"], environment="ubuntu24-py3.12.3", now=NOW) == (False, "the verdict says no (environment)") and tool.accept("{", fingerprint=FP["F"], environment=ENV, now=NOW)[1].startswith("not a usable verdict"),
      "accept says why it refused")
check(accepts(yes, now=NOW + timedelta(minutes=10)) is True and accepts(yes, now=NOW + timedelta(minutes=10, seconds=1)) is False and accepts(yes, now=NOW - timedelta(minutes=6)) is False,
      "P2-B: a yes is good for ten minutes from the moment its read began; older, or from the future, it must be asked again")
check(accepts(yes, now=NOW + timedelta(minutes=30), window=timedelta(minutes=45)) is True, "the window is the caller's to set, and it is always there")

# ---------------------------------------------------------------------------
print("== look-back is never a verdict (P2-C) ==")

hub = GitHub().run(7, 6, [nine(began=5, ended=3)], environment=None)
back = tool.look_back(hub.api, REPO, FP["F"], as_of=NOW)
check(back["would_stand"] is True and back["schema"] == tool.LOOK_BACK_SCHEMA != tool.SCHEMA and back["authoritative"] is False and "reuse" not in back and "environment" not in back,
      "looking back says what would have stood, in another schema, marked as not authoritative, and without the field a verdict is read by")
check(not any("check-runs" in call for call in hub.calls) and sum("/actions/workflows/" in call for call in hub.calls) == len(tool.SOURCES), "it asks for no environment report and reads the history once")
check(accepts(back) is False and accepts(dict(back, reuse=True)) is False and accepts(dict(back, reuse=True, rule=None, newest="green", error=None, environment=ENV, read_at=at(0))) is False,
      "accept refuses it, also when someone adds the fields of a yes to it")
check(tool.look_back(hub.api, REPO, FP["F"], as_of=NOW - timedelta(hours=4))["rule"] == "none" and tool.look_back(hub.api, REPO, FP["F"], as_of=NOW - timedelta(hours=4))["pending"] == [{"run_id": 7, "run_attempt": 1, "workflow": MAIN.workflow}],
      "looking back to a moment at which the chain had begun and not ended: no evidence yet, and the run is open")
check(tool.look_back(hub.api, REPO, FP["F"], as_of=NOW - timedelta(hours=7))["pending"] == [] and tool.look_back(hub.api, REPO, FP["F"], as_of=NOW - timedelta(hours=2))["would_stand"] is True,
      "before the run was made it is not there at all; after the chain ended it would have stood")
late_red = GitHub().run(7, 9, [nine(began=8, ended=7)]).run(8, 4, [nine(began=3, ended=1, **RED_SHARD)])
check(tool.look_back(late_red.api, REPO, FP["F"], as_of=NOW - timedelta(hours=2))["would_stand"] is True and tool.look_back(late_red.api, REPO, FP["F"], as_of=NOW)["rule"] == "red",
      "a shard that went red later is not red yet at the earlier moment")
broken = GitHub()
broken.corrupt = (1, KeyError("x"))
check(tool.look_back(broken.api, REPO, FP["F"], as_of=NOW)["rule"] == "unreadable" and "reuse" not in tool.look_back(broken.api, REPO, FP["F"], as_of=NOW), "and it too says unreadable instead of failing")

# ---------------------------------------------------------------------------
print("== the tool against this checkout ==")


def lines_of(workflow: str) -> list[str]:
    return (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8").splitlines()


def callers_of(workflow: str, called: str) -> list[str]:
    """The jobs of one workflow file that call another, by their own names."""
    found, current = [], None
    for line in lines_of(workflow):
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"):
            current = line.strip()[:-1]
        if line == f"    uses: ./.github/workflows/{called}":
            found.append(current)
    return found


slices = lines_of("_stage_b_slices.yml")
for name in (tool.PREFIX_STEP, tool.CHAIN_STEP, tool.SHARD_STEP):
    check(slices.count(f"      - name: {name}") == 1, f"the step the tool reads by name is in the called workflow once: {name}")
inner = callers_of("_tests.yml", "_stage_b_slices.yml")
found = {}
for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
    if path.name == "_tests.yml":
        continue
    names = callers_of(path.name, "_stage_b_slices.yml") + [f"{caller} / {inside}" for caller in callers_of(path.name, "_tests.yml") for inside in inner]
    if names:
        found[path.name] = names
check(inner == ["stage-b-slices"] and found == {source.workflow: [source.caller] for source in tool.SOURCES},
      f"P2-A: the workflows that call the chain, directly or through _tests.yml, are exactly the tool's four sources, each under the job name the tool reads: {sorted(found)}")
check([source.workflow for source in tool.SOURCES if source.green] == ["exact-head-qualification.yml"] and tool.SOURCES[0].branch == "main" and [source.branch for source in tool.SOURCES[1:]] == ["main", "main", None],
      "one of them may stand in; the others are read for red only, release builds on every ref")
triggers = lines_of(MAIN.workflow)
check(triggers.count("  push:") == 1 and triggers[triggers.index("  push:") + 1] == "    branches: [main]" and triggers.count("  workflow_dispatch:") == 1 and tool.GREEN_EVENTS == ("push", "workflow_dispatch"),
      "the qualification workflow runs on a push to main and on dispatch: the two events a green may come from")
sys.path.insert(0, str(ROOT / "scripts"))
import repository_authority  # noqa: E402
check(tool.ACTIONS_APP_ID == repository_authority.REQUIRED_STATUS_CHECK_APP_ID, "the app a job's check run must belong to is the one the required checks are bound to")
check("scripts/stage_b_authority.py" in chain.REQUIRED_SELF_INPUTS, "the tool is one of the chain's own inputs: a change to it is a change of inputs")
check(chain.parse_inputs((ROOT / chain.INPUTS_FILE).read_text(encoding="utf-8")).count("scripts/stage_b_authority.py") == 1, "and the tracked list names it")
check((tool.RERUN_DAYS, tool.MARGIN_DAYS, tool.MAX_AGE_DAYS, tool.LIST_CAP, tool.PAGE) == (30, 1, (1, 30), 1000, 100) and tool.ORDER_MARGIN == timedelta(minutes=2) and tool.LANDING_WINDOW == timedelta(minutes=10),
      "the numbers the ADR states are the numbers the tool uses")


def run(arguments: list[str], stdin: str = "", **more: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    real_stdin, sys.stdin = sys.stdin, io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = tool.main(arguments, **more)
            except SystemExit as exit_:
                code = int(exit_.code or 0)
    finally:
        sys.stdin = real_stdin
    return code, out.getvalue(), err.getvalue()


none = GitHub()
check(run(["decide", "--environment", "not a key!", "--repo", REPO], api=none.api)[0] == 2 and run(["decide", "--environment", ENV, "--repo", "norepo"], api=none.api)[0] == 2 and run(["decide", "--repo", REPO], api=none.api)[0] == 2
      and run(["decide", "--environment", ENV, "--repo", REPO, "--max-age-days", "0"], api=none.api)[0] == 2 and run(["decide", "--environment", ENV, "--repo", REPO, "--max-age-days", "31"], api=none.api)[0] == 2 and not none.calls,
      "decide called wrongly: exit 2, and nothing is read")
head = git(ROOT, "rev-parse", "HEAD").strip()
here = GitHub().run(7, 6, [nine(began=5, ended=3)], sha=head)
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO], api=here.api, now=NOW)
answer = json.loads(text)
check(code == 0 and answer["reuse"] is True and answer["source"]["run_id"] == 7 and answer["chain_fingerprint"] == chain.compute(ROOT, "HEAD")["chain_fingerprint"] and sorted(answer) == KEYS
      and (answer["history"]["fingerprints_from_git"], answer["history"]["fingerprints_from_api"]) == (1, 0),
      "decide fingerprints this checkout's HEAD, reads the run's commit from this clone's git objects, and prints the answer as JSON with exit 0")
code, word, why = run(["accept", "--fingerprint", answer["chain_fingerprint"], "--environment", ENV], stdin=text, now=NOW + timedelta(minutes=5))
check((code, word) == (0, "true\n") and why == "a whole, fresh yes\n", "accept reads that answer from standard input and prints true")
for label, arguments, stdin, moment in (("an answer that is eleven minutes old", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], text, NOW + timedelta(minutes=11)),
                                        ("the answer cut short", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], text[:300], NOW), ("no answer at all", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV], "", NOW),
                                        ("the answer for other inputs", ["--fingerprint", "0" * 64, "--environment", ENV], text, NOW), ("a file that is not there", ["--fingerprint", answer["chain_fingerprint"], "--environment", ENV, "/no/such/verdict.json"], "", NOW)):
    code, word, why = run(["accept", *arguments], stdin=stdin, now=moment)
    check((code, word) == (0, "false\n") and why.strip(), f"P2-D: accept given {label} prints false, with exit 0 and the reason")
check(run(["accept", "--fingerprint", "abc", "--environment", ENV])[0] == 2 and run(["accept", "--fingerprint", "0" * 64, "--environment", ENV, "--window-minutes", "0"])[0] == 2 and run(["accept", "--environment", ENV])[0] == 2, "accept called wrongly: exit 2")
down = lambda path: (_ for _ in ()).throw(tool.AuthorityError("no network"))  # noqa: E731
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO], api=down, now=NOW)
check(code == 0 and json.loads(text)["reuse"] is False and json.loads(text)["rule"] == "unreadable" and sorted(json.loads(text)) == KEYS, "when GitHub cannot be reached decide still exits 0 and says no, in the same form")
code, text, _ = run(["decide", "--environment", ENV, "--repo", REPO, "no-such-commit"], api=here.api, now=NOW)
check(code == 0 and json.loads(text)["rule"] == "unreadable" and json.loads(text)["chain_fingerprint"] is None and sorted(json.loads(text)) == KEYS and not accepts(json.loads(text)),
      "P2-D: when this commit's own fingerprint cannot be made, the answer is still that form, and it is a no")
code, text, _ = run(["look-back", "--as-of", at(1), "--repo", REPO], api=here.api)
check(code == 0 and json.loads(text)["schema"] == tool.LOOK_BACK_SCHEMA and json.loads(text)["would_stand"] is True and "reuse" not in json.loads(text), "look-back prints its own kind of answer")
check(run(["look-back", "--as-of", "yesterday", "--repo", REPO], api=here.api)[0] == 2, "look-back without a usable moment: exit 2")
api_tree = {f"repos/{REPO}/git/trees/{'1' * 40}?recursive=1": TREES["F"]["tree"], f"repos/{REPO}/git/trees/{'2' * 40}?recursive=1": TREES[None]["tree"], **{key: value for key, value in TREES["F"].items() if key != "tree"}}
check(run(["fingerprint-of", "1" * 40, "--repo", REPO], api=api_tree.__getitem__)[:2] == (0, FP["F"] + "\n"), "fingerprint-of prints the fingerprint the API's tree gives, with exit 0")
check(run(["fingerprint-of", "2" * 40, "--repo", REPO], api=api_tree.__getitem__)[:2] == (1, "none\n"), "for a commit without an input list it prints the one word none, with exit 1")
code, text, why = run(["fingerprint-of", "1" * 40, "--repo", REPO], api=down)
check((code, text, why) == (1, "", "no network\n"), "and when GitHub does not answer it prints nothing but the reason, with exit 1")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
