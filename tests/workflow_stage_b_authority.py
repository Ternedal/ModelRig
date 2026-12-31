#!/usr/bin/env python3
"""Contract for scripts/stage_b_authority.py (ADR-SYS-005, draft).

The tool decides whether a green Stage B chain run on main may stand in for a
commit, from GitHub's own run history and from nothing else. This test holds
its three parts against fixtures shaped like GitHub's answers:

* the fingerprint of a commit read through the API is the fingerprint
  ``stage_b_chain.compute`` reads with git;
* what one attempt of one run shows: green, red or nothing;
* which evidence is newest and whether it may stand in.

The cases named P2.1 to P2.5 and N1 are the findings of review 6562614488 on
the earlier design, in which a cache record said these things of itself.

Run: python3 tests/workflow_stage_b_authority.py
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stage_b_authority as tool  # noqa: E402
import stage_b_chain as chain  # noqa: E402

REPO = "owner/repo"
ENV = "ubuntu26-py3.12.16"
NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {label}")


def at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
print("== what one attempt shows ==")


def job(name: str, attempt: int = 1, conclusion: str | None = "success", ended: float = 3.0, steps: dict | None = None, number: int = 0) -> dict:
    wanted = {tool.PREFIX_STEP: "success", tool.CHAIN_STEP: "success"} if name == "stage-b-admission" else {tool.SHARD_STEP: "success"}
    wanted.update(steps or {})
    return {"id": 1000 + number, "name": f"{tool.CALLER_JOB} / {name}", "run_attempt": attempt, "status": "completed" if conclusion else "in_progress", "conclusion": conclusion,
            "completed_at": at(ended) if conclusion else None, "steps": [{"name": "Set up job", "conclusion": "success"}] + [{"name": key, "conclusion": value} for key, value in wanted.items()]}


def nine(attempt: int = 1, ended: float = 3.0, **changed: dict) -> list[dict]:
    jobs = [job(name, attempt, ended=ended, number=index, **changed.get(name.replace("-", "_"), {})) for index, name in enumerate(chain.REQUIRED_CHAIN_JOBS)]
    return jobs + [{"id": 1, "name": "exact-head-core", "run_attempt": attempt, "conclusion": "success", "completed_at": at(ended), "steps": []}]


def state(jobs: list[dict], attempt: int = 1) -> str:
    return tool.classify(jobs, attempt)["state"]


green = tool.classify(nine(), 1)
check(green["state"] == "green" and green["at"] == at(3.0) and sorted(green["job_ids"]) == sorted(chain.REQUIRED_CHAIN_JOBS), "nine jobs green in the first attempt: green, with the time they ended and their ids")
for label, jobs, attempt, want in (
    ("a shard red", nine(stage_b_midchain_2={"conclusion": "failure"}), 1, "red"),
    ("a shard timed out", nine(stage_b_downstream_4={"conclusion": "timed_out"}), 1, "red"),
    ("the admission chain red behind a green prefix", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.CHAIN_STEP: "failure"}}), 1, "red"),
    ("the prefix red (product code)", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.PREFIX_STEP: "failure", tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("the admission job red elsewhere", nine(stage_b_admission={"conclusion": "failure", "steps": {tool.CHAIN_STEP: "success", "Verify exact-head Stage-B shared cache": "failure"}}), 1, "none"),
    ("P2.1: prefix and chain taken from this head's cache", nine(stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("only the chain step skipped", nine(stage_b_admission={"steps": {tool.CHAIN_STEP: "skipped"}}), 1, "none"),
    ("a shard skipped (a reused run)", nine(stage_b_midchain_1={"conclusion": "skipped"}), 1, "none"),
    ("a shard cancelled", nine(stage_b_midchain_1={"conclusion": "cancelled"}), 1, "none"),
    ("a shard still running", nine(stage_b_midchain_3={"conclusion": None}), 1, "none"),
    ("a shard green without its own step", nine(stage_b_downstream_1={"steps": {tool.SHARD_STEP: "skipped"}}), 1, "none"),
    ("green in a second attempt", nine(attempt=2), 2, "none"),
    ("P2.2: attempt 2 in which no chain job ran again", nine(attempt=1), 2, "none"),
    ("a red shard in a second attempt", nine(attempt=2, stage_b_midchain_2b={"conclusion": "failure"}), 2, "red"),
    ("a shard red while another still runs", nine(stage_b_midchain_1={"conclusion": "failure"}, stage_b_downstream_3={"conclusion": None}), 1, "red"),
    ("no chain jobs at all (a draft)", [{"id": 1, "name": "exact-head-core", "run_attempt": 1, "conclusion": "success", "completed_at": at(1), "steps": []}], 1, "none"),
    ("a job listed twice", nine() + [job("stage-b-midchain-1", number=99)], 1, "none"),
    ("the same names under another caller", [dict(item, name=item["name"].replace(tool.CALLER_JOB, "test / stage-b-slices")) for item in nine()], 1, "none"),
):
    check(state(jobs, attempt) == want, f"{label}: {want}")
mixed = nine(attempt=2, stage_b_midchain_1={"conclusion": "failure"})
mixed = [dict(item, run_attempt=1) if "midchain-1" not in item["name"] else item for item in mixed]
check(state(mixed, 2) == "red" and state(mixed, 1) == "none", "a run started again for one shard that went red: red in attempt 2; attempt 1 lacks that shard")
REAL = json.loads((ROOT / "tests" / "fixtures" / "stage_b_authority_run_52745374491.json").read_text(encoding="utf-8"))
real = tool.classify(REAL["jobs"], 1)
check(real["state"] == "green" and real["at"] == "2026-12-30T14:13:05Z" and len(real["job_ids"]) == 9, "GitHub's own answer for main run 52745374491 (30/12, the first minted verdict): green")
check(tool.classify(REAL["jobs"], 2)["state"] == "none", "and nothing in an attempt that run never had")

# ---------------------------------------------------------------------------
print("== the fingerprint of a commit, read through the API ==")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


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
    answers = {f"repos/{REPO}/git/trees/{sha}?recursive=1": {"sha": sha, "tree": entries, "truncated": spoil == "truncated"}}
    if list_blob:
        raw = subprocess.run(["git", "cat-file", "blob", list_blob], cwd=repo, capture_output=True, check=True).stdout
        answers[f"repos/{REPO}/git/blobs/{list_blob}"] = {"encoding": "utf-8" if spoil == "encoding" else "base64", "content": base64.b64encode(raw).decode("ascii")}
    return answers


with tempfile.TemporaryDirectory() as temp:
    repo = Path(temp)
    git(repo, "init", "-q")
    for path, text in ((chain.INPUTS_FILE, "\n".join(("chain/**", *chain.REQUIRED_SELF_INPUTS)) + "\n"), ("chain/a.txt", "a\n"), ("chain/deep/b.txt", "b\n"), ("other.txt", "o\n"),
                       *((name, f"# {name}\n") for name in chain.REQUIRED_SELF_INPUTS[1:])):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "one")
    one = git(repo, "rev-parse", "HEAD").strip()
    answers = tree_api(repo, one)
    local = chain.compute(repo, one)["chain_fingerprint"]
    check(tool.fingerprint_of_commit(answers.__getitem__, REPO, one) == local, "the API's tree gives the fingerprint git gives")
    (repo / "other.txt").write_text("changed\n")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "outside the inputs")
    two = git(repo, "rev-parse", "HEAD").strip()
    check(tool.fingerprint_of_commit(tree_api(repo, two).__getitem__, REPO, two) == local, "a commit that changes a file outside the list: the same fingerprint")
    (repo / "chain/deep/b.txt").write_text("changed\n")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "inside the inputs")
    three = git(repo, "rev-parse", "HEAD").strip()
    other = tool.fingerprint_of_commit(tree_api(repo, three).__getitem__, REPO, three)
    check(other == chain.compute(repo, three)["chain_fingerprint"] and other != local, "a commit that changes an input: another fingerprint, and again git's")
    for spoil in ("truncated", "encoding"):
        try:
            tool.fingerprint_of_commit(tree_api(repo, one, spoil).__getitem__, REPO, one)
            check(False, f"a {spoil} answer is refused")
        except tool.AuthorityError:
            check(True, f"a {spoil} answer is refused")
    git(repo, "rm", "-q", chain.INPUTS_FILE)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "no list")
    four = git(repo, "rev-parse", "HEAD").strip()
    check(tool.fingerprint_of_commit(tree_api(repo, four).__getitem__, REPO, four) is None, "a commit without an input list has no fingerprint: its inputs are not these")
    (repo / chain.INPUTS_FILE).write_text("no/such/file.txt\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a list that matches nothing")
    five = git(repo, "rev-parse", "HEAD").strip()
    check(tool.fingerprint_of_commit(tree_api(repo, five).__getitem__, REPO, five) is None, "nor has a commit whose list cannot be used")

# ---------------------------------------------------------------------------
print("== which evidence is newest, and whether it may stand in ==")

F, G = "f" * 64, "9" * 64


class History:
    """A made-up main: runs, their jobs, what the jobs reported, and where their commits are."""

    def __init__(self) -> None:
        self.runs: list[dict] = []
        self.answers: dict[str, object] = {}
        self.fingerprints: dict[str, str | None] = {}
        self.calls: list[str] = []
        self.broken: str | None = None

    def run(self, run_id: int, created: float, attempts: list[list[dict]], *, fingerprint: str | None = F, event: str = "push", branch: str = "main", repo: str = REPO,
            path: str = ".github/workflows/exact-head-qualification.yml", environment: object = ENV, behind_main: bool = True, sha: str | None = None, other_notes: list | None = None) -> "History":
        sha = sha or f"{run_id:040x}"
        self.runs.append({"id": run_id, "head_sha": sha, "event": event, "head_branch": branch, "head_repository": {"full_name": repo}, "path": path, "run_attempt": len(attempts), "created_at": at(created)})
        self.fingerprints[sha] = fingerprint
        self.answers[f"repos/{REPO}/compare/{sha}...main"] = {"status": "ahead" if behind_main else "diverged"}
        for number, jobs in enumerate(attempts, start=1):
            jobs = [dict(item, id=run_id * 100 + index) for index, item in enumerate(jobs)]
            self.answers[f"repos/{REPO}/actions/runs/{run_id}/attempts/{number}/jobs?per_page=100"] = {"jobs": jobs}
            for item in jobs:
                said = environment.get(item["name"].rpartition(" / ")[2], ENV) if isinstance(environment, dict) else environment
                self.answers[f"repos/{REPO}/check-runs/{item['id']}/annotations"] = list(other_notes or []) + ([] if said is None else [{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": said}])
        return self

    def api(self, path: str) -> object:
        self.calls.append(path)
        if self.broken and self.broken in path:
            raise tool.AuthorityError("GitHub did not answer")
        if "/actions/workflows/" in path:
            return {"workflow_runs": list(self.runs)}
        return self.answers[path]

    def decide(self, environment: str | None = ENV, fingerprint: str = F, **more: object) -> dict:
        return tool.decide(self.api, REPO, fingerprint, environment, now=NOW, fingerprints=self.fingerprints, **more)


def rule(history: History, **more: object) -> tuple:
    said = history.decide(**more)
    return said["reuse"], said["rule"], (said["source"] or {}).get("run_id")


check(rule(History().run(7, 5, [nine(ended=3)])) == (True, None, 7), "one green run on main for these inputs, in this environment: it may stand in")
check(rule(History()) == (False, "none", None) and rule(History().run(7, 5, [nine(ended=3)], fingerprint=G)) == (False, "none", None), "no run, or only runs for other inputs: nothing to stand in")
check(rule(History().run(7, 5, [nine(ended=3)], fingerprint=None)) == (False, "none", None), "a run for a commit without an input list is not for these inputs")
red = nine(ended=1, stage_b_midchain_2={"conclusion": "failure"})
check(rule(History().run(7, 9, [nine(ended=7)]).run(8, 4, [red])) == (False, "red", 8), "a newer red run on main ends the reuse, with nothing written anywhere")
check(rule(History().run(7, 9, [nine(ended=7)]).run(8, 6, [red]).run(9, 3, [nine(ended=1)])) == (True, None, 9), "and a green run after it begins it again")
check(rule(History().run(8, 6, [red]).run(7, 5, [nine(ended=0.5)])) == (True, None, 7) and rule(History().run(8, 6, [nine(ended=4)]).run(7, 5, [nine(ended=1, stage_b_downstream_2={"conclusion": "failure"})])) == (False, "red", 7),
      "newest is by when the chain jobs ended")
check(rule(History().run(8, 2, [nine(ended=4.5)]).run(7, 7, [nine(ended=0.5, stage_b_downstream_2={"conclusion": "failure"})])) == (False, "red", 7),
      "P2.4: a red run that was created earlier but ended later decides over a green one; there is no record whose arrival could reorder them")
check(rule(History().run(7, 5, [nine(ended=3), nine(attempt=1, ended=3) + [{"id": 5, "name": "stage-b-chain-shadow", "run_attempt": 2, "conclusion": "success", "completed_at": at(0.2), "steps": []}]])) == (True, None, 7),
      "P2.2: starting one other job of a green run again changes nothing: the evidence is still attempt 1, with its own time")
check(rule(History().run(7, 5, [nine(ended=3), nine(attempt=2, ended=1)])) == (True, None, 7) and History().run(7, 5, [nine(ended=3), nine(attempt=2, ended=1)]).decide()["source"]["at"] == at(3),
      "P2.2: a whole green second attempt adds no evidence and makes the first no younger")
check(rule(History().run(7, 5, [nine(ended=3), nine(attempt=2, ended=1, stage_b_midchain_3={"conclusion": "failure"})])) == (False, "red", 7), "a red second attempt of the same run ends the reuse")
check(rule(History().run(7, 5, [nine(ended=3, stage_b_midchain_3={"conclusion": "failure"}), nine(attempt=2, ended=1)])) == (False, "red", 7), "and a green second attempt does not undo a red first one")
cached = nine(ended=1, stage_b_admission={"steps": {tool.PREFIX_STEP: "skipped", tool.CHAIN_STEP: "skipped"}})
check(rule(History().run(7, 5, [cached])) == (False, "none", None) and rule(History().run(6, 9, [nine(ended=7)]).run(7, 5, [cached])) == (True, None, 6),
      "P2.1: a run whose admission came from a cache is no evidence; an older run in which the chain ran still is")
check(rule(History().run(7, 5, [nine(ended=3)], environment="ubuntu24-py3.12.3")) == (False, "environment", 7) and rule(History().run(7, 5, [nine(ended=3)]), environment="ubuntu24-py3.12.3") == (False, "environment", 7),
      "P2.3: the chain ran in another environment than the runner that asks: no")
for odd in ("ubuntu24-py3.12.3", "ubuntu27-py3.13.0"):
    check(rule(History().run(7, 5, [nine(ended=3)], environment={"stage-b-downstream-3": odd})) == (False, "environment", 7), f"P2.3: one shard in another environment ({odd}): no")
noise = [{"title": "stage-b-chain-shadow", "annotation_level": "notice", "message": ENV}, {"title": None, "annotation_level": "warning", "message": "Node 20 is deprecated"}]
check(rule(History().run(7, 5, [nine(ended=3)], other_notes=noise)) == (True, None, 7), "other annotations on a job are not its environment report and do not disturb it")
check(rule(History().run(7, 5, [nine(ended=3)], environment=None, other_notes=noise)) == (False, "environment", 7), "and cannot stand in for one, whatever they say")
check(rule(History().run(7, 5, [nine(ended=3)], other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": ENV}])) == (False, "environment", 7), "a job that reports its environment twice has not reported one")
check(rule(History().run(7, 5, [nine(ended=3)], environment=None, other_notes=[{"title": tool.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "warning", "message": ENV}])) == (False, "environment", 7), "a warning with that title is not the report")
check(rule(History().run(7, 5, [nine(ended=3)], environment={"stage-b-midchain-1": None})) == (False, "environment", 7) and rule(History().run(7, 5, [nine(ended=3)], environment=None)) == (False, "environment", 7),
      "P2.3: a job that reported no environment: no; the asking runner's own is never taken instead")
check(rule(History().run(7, 5, [nine(ended=3)], environment="not a key!")) == (False, "environment", 7), "a report that is not a plain key is no report")
check(rule(History().run(6, 9, [nine(ended=7)]).run(7, 5, [nine(ended=3)], environment="ubuntu24-py3.12.3")) == (False, "environment", 7), "the newest evidence decides also here: an older run in the right environment does not stand in")
check(rule(History().run(7, 5, [nine(ended=3)], behind_main=False)) == (False, "ref", 7), "N1: a run that says main, for a commit that is not on main: no")
for label, changed in (("a pull request from a branch called main", {"event": "pull_request"}), ("a run on another branch", {"branch": "topic"}), ("a run of another repository", {"repo": "fork/repo"}),
                       ("a run of another workflow", {"path": ".github/workflows/ci.yml"}), ("a merge group", {"event": "merge_group"})):
    history = History().run(7, 5, [nine(ended=3)], **changed)
    check(rule(history) == (False, "none", None) and not any("/jobs" in call for call in history.calls), f"N1: {label} is not read as evidence")
old = History().run(7, 24 * 15 + 2, [nine(ended=24 * 15)])
check(rule(old) == (False, "age", 7) and rule(old, max_age_days=30) == (True, None, 7), "evidence older than the limit does not stand in; its age is the chain's, not the moment of asking")
for where in ("/actions/workflows/", "/attempts/1/jobs", "/annotations", "/compare/"):
    history = History().run(7, 5, [nine(ended=3)])
    history.broken = where
    said = history.decide()
    check(said["reuse"] is False and said["rule"] == "unreadable" and said["newest"] == "unknown", f"GitHub does not answer {where}: no reuse, and it says that it does not know")
history = History()
history.fingerprints = {}
history.run(7, 5, [nine(ended=3)])
history.fingerprints = {}
history.broken = "/git/trees/"
check(history.decide()["rule"] == "unreadable", "nor when the tree of a run's commit cannot be read")
again = History().run(9, 3, [nine(ended=1)]).run(7, 80, [nine(ended=78), nine(attempt=2, ended=0.2, stage_b_downstream_1={"conclusion": "failure"})])
check(rule(again) == (False, "red", 7) and again.decide()["source"]["run_attempt"] == 2, "a run from days ago that is started again today and goes red ends the reuse: every listed run is read, however old")
crowd = History()
for number in range(1, tool.MAX_RUNS + 6):
    crowd.run(number, 200 - number, [nine(ended=199.5 - number)], fingerprint=F if number in (1, 3) else G)
check(rule(crowd) == (False, "none", None) and crowd.decide()["looked"]["runs_read"] == tool.MAX_RUNS, f"only main's {tool.MAX_RUNS} newest runs are read: evidence older than them is not seen and does not stand in")
unjudged = History().run(7, 5, [nine(ended=3)], environment=None)
check(unjudged.decide(environment=None)["reuse"] is True and not any("/annotations" in call for call in unjudged.calls), "with the environment left unjudged (looking back only) no report is asked for")
late = History().run(7, 5, [nine(ended=3)])
check(late.decide(as_of=NOW - timedelta(hours=4))["rule"] == "none" and late.decide(as_of=NOW - timedelta(hours=2))["reuse"] is True, "looking back to a moment before the chain had ended: no evidence yet; after it: evidence")
said = History().run(7, 5, [nine(ended=3)]).decide()
check(said["schema"] == tool.SCHEMA and said["source"] == {"run_id": 7, "run_attempt": 1, "git_sha": f"{7:040x}", "event": "push", "workflow": "exact-head-qualification.yml", "at": at(3), "why": "nine jobs green in the first attempt", "environment": ENV}
      and said["looked"] == {"runs_listed": 1, "runs_read": 1, "same_inputs": 1}, "the answer names the run, the attempt, the commit, when the chain ended and what was looked at")

# ---------------------------------------------------------------------------
print("== the tool against this checkout ==")

def lines_of(workflow: str) -> list[str]:
    return (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8").splitlines()


slices = lines_of("_stage_b_slices.yml")
for name in (tool.PREFIX_STEP, tool.CHAIN_STEP, tool.SHARD_STEP):
    check(slices.count(f"      - name: {name}") == 1, f"the step the tool reads by name is in the called workflow once: {name}")
for workflow in tool.WORKFLOWS:
    lines = lines_of(workflow)
    start = lines.index(f"  {tool.CALLER_JOB}:") if lines.count(f"  {tool.CALLER_JOB}:") == 1 else -1
    block = lines[start + 1:next((index for index in range(start + 1, len(lines)) if lines[index].startswith("  ") and not lines[index].startswith("   ")), len(lines))] if start >= 0 else []
    check(block.count("    uses: ./.github/workflows/_stage_b_slices.yml") == 1, f"{workflow} calls the chain from the job the tool names")
check("scripts/stage_b_authority.py" in chain.REQUIRED_SELF_INPUTS, "the tool is one of the chain's own inputs: a change to it is a change of inputs")
check(chain.parse_inputs((ROOT / chain.INPUTS_FILE).read_text(encoding="utf-8")).count("scripts/stage_b_authority.py") == 1, "and the tracked list names it")


def run(arguments: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = tool.main(arguments)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue() + err.getvalue()


check(run(["decide", "--environment", "not a key!", "--repo", REPO])[0] == 2 and run(["decide", "--environment", ENV, "--repo", "norepo"])[0] == 2 and run(["decide", "--repo", REPO])[0] == 2
      and run(["decide", "--environment", ENV, "--repo", REPO, "--max-age-days", "0"])[0] == 2, "called wrongly: exit 2")
real_api = tool.gh_api
try:
    head = git(ROOT, "rev-parse", "HEAD").strip()
    here = History().run(7, 5, [nine(ended=3)], sha=head)
    here.answers.update(tree_api(ROOT, head))
    tool.gh_api = here.api
    code, text = run(["decide", "--environment", ENV, "--repo", REPO])
    answer = json.loads(text)
    check(code == 0 and answer["rule"] in (None, "age") and answer["source"]["run_id"] == 7 and answer["chain_fingerprint"] == chain.compute(ROOT, "HEAD")["chain_fingerprint"],
          "decide fingerprints this checkout's HEAD, reads the run's commit through the API, and prints the answer as JSON with exit 0")
    tool.gh_api = lambda path: (_ for _ in ()).throw(tool.AuthorityError("no network"))
    code, text = run(["decide", "--environment", ENV, "--repo", REPO])
    check(code == 0 and json.loads(text)["reuse"] is False and json.loads(text)["rule"] == "unreadable", "when GitHub cannot be reached it still exits 0 and says no")
finally:
    tool.gh_api = real_api

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
