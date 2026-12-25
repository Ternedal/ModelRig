#!/usr/bin/env python3
"""Contract for scripts/kaliv_software_exact_green_assembler.py (V1 gate 1).

GitHub is replaced by an in-memory API with the same paths and paging. Every
assembled file goes through the real qualifier.

Run: python3 tests/workflow_software_exact_green_assembler.py
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "kaliv_software_exact_green_assembler.py"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


asm = _load("software_exact_green_assembler", SCRIPT)
qualifier = _load("software_exact_green_qualifier_for_test", ROOT / "scripts" / "kaliv_software_exact_green_qualifier.py")

PINS = {
    "modelrig": "1" * 40,
    "bodyrig": "2" * 40,
    "visionrig": "3" * 40,
    "voicerig": "4" * 40,
}
CHECKS = 0
FAILED: list[str] = []


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILED.append(label)
        print(f"  FAIL: {label}")


def run(rid: int, name: str, sha: str, conclusion: str = "success", status: str = "completed",
        created: str = "2026-11-14T10:00:00Z", attempt: int = 1) -> dict[str, Any]:
    return {"id": rid, "run_attempt": attempt, "name": name, "path": f".github/workflows/{name}.yml",
            "event": "push", "head_sha": sha, "status": status, "conclusion": conclusion,
            "created_at": created, "html_url": f"https://example.invalid/runs/{rid}", "extra": "dropped"}


def check_run(cid: int, name: str, sha: str, conclusion: str | None = "success", status: str = "completed") -> dict[str, Any]:
    return {"id": cid, "name": name, "app": {"slug": "github-actions"}, "head_sha": sha,
            "status": status, "conclusion": conclusion, "completed_at": "2026-11-14T10:05:00Z"}


MODELRIG = "Ternedal/ModelRig"
CHAIN = [f"{asm.FULL_CHAIN_CALL} / {short}" for short in asm.FULL_CHAIN_JOBS]


def job(jid: int, name: str, sha: str, rid: int, attempt: int = 1, conclusion: str | None = "success",
        status: str = "completed") -> dict[str, Any]:
    return {"id": jid, "name": name, "run_id": rid, "run_attempt": attempt, "head_sha": sha, "status": status,
            "conclusion": conclusion, "completed_at": "2026-11-14T12:30:00Z", "steps": ["dropped"]}


def full_run_jobs(sha: str, rid: int, attempt: int = 1) -> list[dict[str, Any]]:
    """The jobs of an exact-head run that ran the chain, as GitHub lists them (123d5ba5, run 51553428336)."""
    names = ["exact-head-core", CHAIN[0], "legacy-merge-tree-equivalence", "release-class", *CHAIN[1:], "stage-b-verdict"]
    skipped = {"legacy-merge-tree-equivalence", "release-class"}
    return [job(rid * 100 + i, name, sha, rid, attempt, "skipped" if name in skipped else "success")
            for i, name in enumerate(names)]


def reused_run_jobs(sha: str, rid: int, attempt: int = 1) -> list[dict[str, Any]]:
    """A run that reused a chain verdict: the admission job is green, the shards never ran."""
    names = ["exact-head-core", CHAIN[0], "release-class", "stage-b-slices / stage-b-shard", "stage-b-verdict"]
    skipped = {"release-class", "stage-b-slices / stage-b-shard"}
    return [job(rid * 100 + i, name, sha, rid, attempt, "skipped" if name in skipped else "success")
            for i, name in enumerate(names)]


class FakeGitHub:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.commits: dict[tuple[str, str], str] = {}
        self.runs: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.checks: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.jobs: dict[tuple[str, int, int], Any] = {}
        rid = 1000
        for slot, (repository, required) in asm.REPOSITORIES.items():
            sha = PINS[slot]
            self.commits[(repository, sha)] = sha
            self.runs[(repository, sha)] = []
            for name in required:
                rid += 1
                self.runs[(repository, sha)].append(run(rid, name, sha))
                if name == asm.EXACT_HEAD:
                    self.jobs[(repository, rid, 1)] = full_run_jobs(sha, rid)
            self.checks[(repository, sha)] = [check_run(rid * 10 + i, f"job-{i}", sha) for i in range(3)]

    def __call__(self, path: str) -> Any:
        self.calls.append(path)
        parsed = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        parts = parsed.path.split("/")
        repository = "/".join(parts[1:3])
        page, per = int(query.get("page", 1)), int(query.get("per_page", 30))
        if parts[3] == "commits" and len(parts) == 5:
            sha = self.commits.get((repository, parts[4]))
            if sha is None:
                raise asm.AssemblerError(f"gh api {path} failed: HTTP 422 No commit found")
            return {"sha": sha}
        if parts[3] == "actions" and parts[-1] == "jobs":
            if len(parts) != 9 or parts[4] != "runs" or parts[6] != "attempts":
                raise asm.AssemblerError(f"gh api {path} failed: HTTP 404")
            items = self.jobs.get((repository, int(parts[5]), int(parts[7])))
            if items is None:
                raise asm.AssemblerError(f"gh api {path} failed: HTTP 404 Not Found")
            if not isinstance(items, list):
                return items
            key = "jobs"
        elif parts[3] == "actions":
            items = self.runs.get((repository, query["head_sha"]), [])
            key = "workflow_runs"
        else:
            items = self.checks.get((repository, parts[4]), [])
            key = "check_runs"
        return {"total_count": len(items), key: copy.deepcopy(items[(page - 1) * per: page * per])}


def refused(github: FakeGitHub, needle: str, label: str, pins: dict[str, str] | None = None) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        try:
            asm.assemble(pins or PINS, out, api=github, qualifier=qualifier)
        except asm.AssemblerError as exc:
            check(needle in str(exc), f"{label}: {exc}")
        else:
            check(False, f"{label}: was not refused")
        check(not out.exists(), f"{label}: nothing is written")


def everything_green_assembles() -> None:
    github = FakeGitHub()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        record = asm.assemble(PINS, out, api=github, qualifier=qualifier)
        names = sorted(p.name for p in out.iterdir())
        check(names == sorted([*(f"{s}-github-actions.json" for s in PINS),
                               "software-exact-green-evidence.json", "software-exact-green-assembly.json"]),
              f"the directory holds exactly the captures, evidence and record: {names}")
        evidence = json.loads((out / "software-exact-green-evidence.json").read_bytes())
        verdict = qualifier.qualify(evidence)
        check(verdict["state"] == "QUALIFIED", "the written evidence qualifies with the real qualifier")
        check(record["qualifier_verdict"] == verdict, "the record carries that verdict")
        for entry, slot in zip(evidence["repositories"], PINS):
            capture = (out / f"{slot}-github-actions.json").read_bytes()
            digest = hashlib.sha256(capture).hexdigest()
            check(entry["evidence_ref"].endswith(":sha256:" + digest), f"{slot}: the reference binds its capture file")
            check(f"@{PINS[slot]}:exact-head-run:" in entry["evidence_ref"], f"{slot}: the reference names pin and run")
            judged = json.loads(capture)
            check("extra" not in json.dumps(judged), f"{slot}: the capture keeps only judged fields")
            check(set(judged["judged_runs"]) == set(asm.REPOSITORIES[slot][1]), f"{slot}: every required run is kept")
        check(all("/repos/" not in c and not c.startswith("/") for c in github.calls), "relative REST paths only")
        check(not [p for p in Path(tmp).rglob("*.staged")], "no staged files left")


def a_missing_exact_head_run_refuses() -> None:
    github = FakeGitHub()
    key = ("Ternedal/VisionRig", PINS["visionrig"])
    github.runs[key] = [r for r in github.runs[key] if r["name"] != asm.EXACT_HEAD]
    refused(github, "dispatch it for the pin", "VisionRig without exact-head")


def the_newest_run_decides() -> None:
    github = FakeGitHub()
    key = ("Ternedal/BodyRig", PINS["bodyrig"])
    github.runs[key].append(run(9001, asm.EXACT_HEAD, PINS["bodyrig"], "failure", created="2026-11-15T10:00:00Z"))
    refused(github, "newest exact-head-qualification run 9001 is completed/failure", "a newer failed run")

    github = FakeGitHub()
    github.runs[key].append(run(9002, asm.EXACT_HEAD, PINS["bodyrig"], "failure", created="2026-11-13T10:00:00Z"))
    with tempfile.TemporaryDirectory() as tmp:
        asm.assemble(PINS, Path(tmp) / "out", api=github, qualifier=qualifier)
        evidence = json.loads((Path(tmp) / "out" / "software-exact-green-evidence.json").read_bytes())
        ref = [e for e in evidence["repositories"] if e["repository"] == "Ternedal/BodyRig"][0]["evidence_ref"]
        check(":exact-head-run:9002/" not in ref, "an older failure followed by a success passes, citing the success")

    github = FakeGitHub()
    key = ("Ternedal/ModelRig", PINS["modelrig"])
    github.runs[key].append(run(9003, "ci", PINS["modelrig"], None, status="in_progress", created="2026-11-15T10:00:00Z"))
    refused(github, "newest ci run 9003 is in_progress/None", "a required run still in progress")


def one_bad_check_run_refuses() -> None:
    for conclusion, status in (("failure", "completed"), ("cancelled", "completed"), ("timed_out", "completed"),
                               ("action_required", "completed"), (None, "in_progress"), (None, "queued")):
        github = FakeGitHub()
        github.checks[("Ternedal/VoiceRig", PINS["voicerig"])].append(
            check_run(77, "late-job", PINS["voicerig"], conclusion, status))
        refused(github, "check run 'late-job'", f"a check run {status}/{conclusion}")
    github = FakeGitHub()
    github.checks[("Ternedal/VoiceRig", PINS["voicerig"])].append(check_run(78, "skip", PINS["voicerig"], "skipped"))
    with tempfile.TemporaryDirectory() as tmp:
        asm.assemble(PINS, Path(tmp) / "out", api=github, qualifier=qualifier)
        check(True, "skipped check runs pass")
    github = FakeGitHub()
    github.checks[("Ternedal/VoiceRig", PINS["voicerig"])] = []
    refused(github, "no check runs on the commit", "a commit without check runs")


def exact_run_of(github: FakeGitHub) -> dict[str, Any]:
    return [r for r in github.runs[(MODELRIG, PINS["modelrig"])] if r["name"] == asm.EXACT_HEAD][0]


def modelrig_capture(github: FakeGitHub) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory() as tmp:
        asm.assemble(PINS, Path(tmp) / "out", api=github, qualifier=qualifier)
        evidence = json.loads((Path(tmp) / "out" / "software-exact-green-evidence.json").read_bytes())
        ref = [e for e in evidence["repositories"] if e["repository"] == MODELRIG][0]["evidence_ref"]
        return json.loads((Path(tmp) / "out" / "modelrig-github-actions.json").read_bytes()), ref


def the_chain_ran_in_full_on_the_pin() -> None:
    """ADR-SYS-005 D7 and contract test 5: a reused verdict on the pin is not a full run."""
    chain = _load("stage_b_chain_for_assembler_test", ROOT / "scripts" / "stage_b_chain.py")
    check(asm.FULL_CHAIN_JOBS == chain.REQUIRED_CHAIN_JOBS and len(set(asm.FULL_CHAIN_JOBS)) == 9,
          "the nine jobs are the chain tool's own list of one full chain run")
    sys.path.insert(0, str(ROOT / "tests" / "support"))
    from source_code import code_of  # noqa: E402
    caller = code_of(ROOT / ".github" / "workflows" / "exact-head-qualification.yml")
    call = caller.split(f"\n  {asm.FULL_CHAIN_CALL}:\n", 1)[1].split("\n  stage-b-verdict:\n", 1)[0]
    check("    uses: ./.github/workflows/_stage_b_slices.yml\n" in call, "the job prefix is the job that calls the Stage B workflow")
    slices = code_of(ROOT / ".github" / "workflows" / "_stage_b_slices.yml")
    check("    name: stage-b-admission\n" in slices and "    name: stage-b-${{ matrix.name }}\n" in slices,
          "and the called workflow names its jobs stage-b-<slice>")
    check(asm.FULL_CHAIN_SLOTS == {"modelrig"} and "workflow_dispatch" in caller.split("\njobs:\n", 1)[0]
          and "github.event_name != 'workflow_dispatch'" in call,
          "only ModelRig has the chain, and the dispatch the refusal points to never reuses")

    github = FakeGitHub()
    exact = exact_run_of(github)
    capture, _ref = modelrig_capture(github)
    full = capture.get("full_chain") or {}
    check(full.get("run_id") == exact["id"] and full.get("run_attempt") == 1, "the capture names the run and attempt whose jobs were read")
    check([j["name"] for j in full.get("jobs", [])] == CHAIN and all(j["conclusion"] == "success" and j["head_sha"] == PINS["modelrig"] for j in full["jobs"]),
          "and keeps exactly the nine chain jobs, in the chain's order")
    check(set(full["jobs"][0]) == {"id", "name", "run_id", "run_attempt", "head_sha", "status", "conclusion", "completed_at"},
          "reduced to the fields that were judged")
    paths = [c for c in github.calls if c.split("?")[0].endswith("/jobs")]
    check(paths == [f"repos/{MODELRIG}/actions/runs/{exact['id']}/attempts/1/jobs?per_page=100&page=1"],
          f"the jobs are read once, from the judged run and attempt, for ModelRig only: {paths}")
    with tempfile.TemporaryDirectory() as tmp:
        record = asm.assemble(PINS, Path(tmp) / "out", api=FakeGitHub(), qualifier=qualifier)
        others = [json.loads((Path(tmp) / "out" / f"{slot}-github-actions.json").read_bytes()) for slot in PINS if slot != "modelrig"]
        check(all("full_chain" not in other for other in others), "the other repositories' captures are unchanged")
        check(any("ModelRig only" in line for line in record["limitations"]), "the record says the rule covers ModelRig only")

    # Contract test 5: the pin's newest exact-head run reused a verdict.
    github = FakeGitHub()
    exact = exact_run_of(github)
    github.jobs[(MODELRIG, exact["id"], 1)] = reused_run_jobs(PINS["modelrig"], exact["id"])
    refused(github, "has 0 jobs named 'stage-b-slices / stage-b-midchain-1'", "a pin whose run reused the chain verdict")
    refused(github, "dispatch exact-head-qualification while the pin is the branch head", "the refusal says what to do")
    refused(github, f"{MODELRIG} @ {PINS['modelrig'][:12]} is not exact-head green", "and names repository and pin")

    github = FakeGitHub()
    exact = exact_run_of(github)
    github.jobs[(MODELRIG, exact["id"], 1)] = [job(1, "exact-head-core", PINS["modelrig"], exact["id"]),
                                                 job(2, "stage-b-slices", PINS["modelrig"], exact["id"], conclusion="skipped"),
                                                 job(3, "stage-b-verdict", PINS["modelrig"], exact["id"])]
    refused(github, "has 0 jobs named 'stage-b-slices / stage-b-admission'", "a pin whose Stage B was skipped altogether")

    for index, name in enumerate(CHAIN):
        short = asm.FULL_CHAIN_JOBS[index]
        for conclusion, status in (("skipped", "completed"), ("failure", "completed"), ("cancelled", "completed"),
                                   ("neutral", "completed"), (None, "in_progress"), ("success", "in_progress")):
            github = FakeGitHub()
            exact = exact_run_of(github)
            for item in github.jobs[(MODELRIG, exact["id"], 1)]:
                if item["name"] == name:
                    item["conclusion"], item["status"] = conclusion, status
            refused(github, f"chain job {short} is {status}/{conclusion}", f"{short} {status}/{conclusion}")
        github = FakeGitHub()
        exact = exact_run_of(github)
        github.jobs[(MODELRIG, exact["id"], 1)] = [j for j in github.jobs[(MODELRIG, exact["id"], 1)] if j["name"] != name]
        refused(github, f"has 0 jobs named {name!r}", f"{short} missing")
        github = FakeGitHub()
        exact = exact_run_of(github)
        github.jobs[(MODELRIG, exact["id"], 1)].append(job(999, name, PINS["modelrig"], exact["id"]))
        refused(github, f"has 2 jobs named {name!r}", f"{short} listed twice")
        for field, value in (("head_sha", "9" * 40), ("run_id", exact["id"] + 1), ("run_attempt", 2)):
            github = FakeGitHub()
            exact = exact_run_of(github)
            for item in github.jobs[(MODELRIG, exact["id"], 1)]:
                if item["name"] == name:
                    item[field] = value
            refused(github, f"chain job {short} is not of run {exact['id']}/1 on the pin", f"{short} with another {field}")

    # A job outside the chain does not decide; the bare names without the call prefix do not count.
    github = FakeGitHub()
    exact = exact_run_of(github)
    for item in github.jobs[(MODELRIG, exact["id"], 1)]:
        item["name"] = item["name"].replace(f"{asm.FULL_CHAIN_CALL} / ", "")
    refused(github, "has 0 jobs named 'stage-b-slices / stage-b-admission'", "chain job names without the calling job's prefix")
    github = FakeGitHub()
    exact = exact_run_of(github)
    github.jobs[(MODELRIG, exact["id"], 1)].append(job(998, "test / stage-b-slices / stage-b-admission", PINS["modelrig"], exact["id"], conclusion="failure"))
    capture, _ref = modelrig_capture(github)
    check(len(capture["full_chain"]["jobs"]) == 9, "a job of another calling job is not one of the nine")

    # The newest exact-head run decides, in both directions.
    github = FakeGitHub()
    key = (MODELRIG, PINS["modelrig"])
    first = exact_run_of(github)
    github.jobs[(MODELRIG, first["id"], 1)] = reused_run_jobs(PINS["modelrig"], first["id"])
    dispatched = run(9100, asm.EXACT_HEAD, PINS["modelrig"], created="2026-11-15T10:00:00Z")
    dispatched["event"] = "workflow_dispatch"
    github.runs[key].append(dispatched)
    github.jobs[(MODELRIG, 9100, 1)] = full_run_jobs(PINS["modelrig"], 9100)
    capture, ref = modelrig_capture(github)
    check(":exact-head-run:9100/1:" in ref and capture["full_chain"]["run_id"] == 9100 and capture["judged_runs"][asm.EXACT_HEAD]["event"] == "workflow_dispatch",
          "a dispatched full run after a run that reused passes, and it is the run that is cited")
    github = FakeGitHub()
    later = run(9101, asm.EXACT_HEAD, PINS["modelrig"], created="2026-11-15T10:00:00Z")
    github.runs[key].append(later)
    github.jobs[(MODELRIG, 9101, 1)] = reused_run_jobs(PINS["modelrig"], 9101)
    refused(github, "exact-head run 9101/1 has 0 jobs named", "a newer run that reused, after an older full run")

    # A re-run of failed jobs: the judged attempt is the one that is read.
    github = FakeGitHub()
    exact = exact_run_of(github)
    exact["run_attempt"] = 2
    first_attempt = full_run_jobs(PINS["modelrig"], exact["id"], 1)
    first_attempt[4]["conclusion"] = "failure"
    github.jobs[(MODELRIG, exact["id"], 1)] = first_attempt
    github.jobs[(MODELRIG, exact["id"], 2)] = full_run_jobs(PINS["modelrig"], exact["id"], 2)
    capture, ref = modelrig_capture(github)
    check(f":exact-head-run:{exact['id']}/2:" in ref and capture["full_chain"]["run_attempt"] == 2
          and any(c.startswith(f"repos/{MODELRIG}/actions/runs/{exact['id']}/attempts/2/jobs?") for c in github.calls)
          and not any("/attempts/1/jobs" in c for c in github.calls),
          "attempt 2 is judged from attempt 2's jobs")
    github = FakeGitHub()
    exact = exact_run_of(github)
    exact["run_attempt"] = 2
    refused(github, "HTTP 404", "an attempt GitHub does not know")
    for field, value in (("run_attempt", None), ("run_attempt", 0), ("run_attempt", True), ("run_attempt", "1"), ("run_attempt", -1),
                         ("id", 0), ("id", -5), ("id", True)):
        github = FakeGitHub()
        exact = exact_run_of(github)
        exact[field] = value
        refused(github, "no usable id and attempt", f"an exact-head run with {field}={value!r}")
    github = FakeGitHub()
    exact = exact_run_of(github)
    github.jobs[(MODELRIG, exact["id"], 1)] = {"total_count": 9, "jobs": "nine"}
    refused(github, "did not return a jobs list", "a jobs answer that is not a list")
    github = FakeGitHub()
    exact = exact_run_of(github)
    github.jobs[(MODELRIG, exact["id"], 1)] = [None, "text", 7, *full_run_jobs(PINS["modelrig"], exact["id"])]
    capture, _ref = modelrig_capture(github)
    check(len(capture["full_chain"]["jobs"]) == 9, "entries that are not objects are not jobs")

    # Paging: the chain jobs may sit behind other jobs.
    github = FakeGitHub()
    exact = exact_run_of(github)
    padding = [job(70000 + i, f"other-{i}", PINS["modelrig"], exact["id"]) for i in range(215)]
    github.jobs[(MODELRIG, exact["id"], 1)] = padding + full_run_jobs(PINS["modelrig"], exact["id"])
    capture, _ref = modelrig_capture(github)
    pages = [c for c in github.calls if "/jobs?" in c]
    check(len(capture["full_chain"]["jobs"]) == 9 and len(pages) == 3, f"jobs on the third page are found: {len(pages)} pages")
    github = FakeGitHub()
    exact = exact_run_of(github)
    late = full_run_jobs(PINS["modelrig"], exact["id"])
    late[-2]["conclusion"] = "skipped"
    github.jobs[(MODELRIG, exact["id"], 1)] = padding + late
    refused(github, "chain job stage-b-downstream-4 is completed/skipped", "a skipped chain job on the third page")

    # The other rules still come first, and the jobs are not read for a run that is not green.
    github = FakeGitHub()
    exact = exact_run_of(github)
    exact["conclusion"] = "failure"
    refused(github, f"newest exact-head-qualification run {exact['id']} is completed/failure", "a failed exact-head run")
    check(not any("/jobs?" in c for c in github.calls), "the jobs of a run that is not green are not read")


def the_runbooks_state_the_full_chain_rule() -> None:
    sys.path.insert(0, str(ROOT / "tests" / "support"))
    from source_code import code_of  # noqa: E402
    doc = code_of(ROOT / "docs" / "KALIV_SOFTWARE_EXACT_GREEN_QUALIFICATION.md")
    check("ran the Stage B chain in full" in doc and "ADR-SYS-005 D7" in doc and "gh workflow run exact-head-qualification.yml -R Ternedal/ModelRig --ref main" in doc,
          "the gate 1 runbook states the full-chain rule and the dispatch that satisfies it")


def paging_reaches_every_check_run() -> None:
    github = FakeGitHub()
    key = ("Ternedal/ModelRig", PINS["modelrig"])
    github.checks[key] = [check_run(5000 + i, f"job-{i}", PINS["modelrig"]) for i in range(230)]
    github.checks[key][-1]["conclusion"] = "failure"
    refused(github, "check run 'job-229'", "a failure on the third page")
    pages = [c for c in github.calls if "check-runs" in c and "ModelRig" in c]
    check(len(pages) == 3, f"three pages were read: {pages}")


def runs_for_another_commit_do_not_count() -> None:
    github = FakeGitHub()
    key = ("Ternedal/VoiceRig", PINS["voicerig"])
    for r in github.runs[key]:
        if r["name"] == asm.EXACT_HEAD:
            r["head_sha"] = "9" * 40
    refused(github, "no exact-head-qualification run for the pin", "an exact-head run for another commit")
    github = FakeGitHub()
    github.checks[key].append(check_run(79, "other-commit", "9" * 40, "failure"))
    with tempfile.TemporaryDirectory() as tmp:
        asm.assemble(PINS, Path(tmp) / "out", api=github, qualifier=qualifier)
        check(True, "a failed check run on another commit is not this pin's")


def pins_are_exact() -> None:
    for bad in ("main", "v2.0.20", "1" * 12, "A" * 40, "1" * 41):
        pins = dict(PINS, modelrig=bad)
        refused(FakeGitHub(), "full lowercase 40-hex SHA", f"pin {bad!r}", pins)
    github = FakeGitHub()
    github.commits[("Ternedal/BodyRig", PINS["bodyrig"])] = "5" * 40
    refused(github, "is not a commit of that repository", "a pin GitHub resolves to another commit")
    refused(FakeGitHub(), "exactly one pin per core repository", "a missing pin",
            {k: v for k, v in PINS.items() if k != "voicerig"})


def the_qualifier_decides_before_writing() -> None:
    class Refuses:
        def qualify(self, _value: Any) -> Any:
            raise qualifier.SoftwareExactGreenError("refused for the test")

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        try:
            asm.assemble(PINS, out, api=FakeGitHub(), qualifier=Refuses())
        except asm.AssemblerError as exc:
            check("refused for the test" in str(exc), "the qualifier's reason is passed on")
        else:
            check(False, "a qualifier refusal stops the assembly")
        check(not out.exists(), "and nothing is written")


def an_existing_directory_is_not_reused() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        (out / "keep.txt").write_text("mine")
        try:
            asm.assemble(PINS, out, api=FakeGitHub(), qualifier=qualifier)
        except asm.AssemblerError as exc:
            check("new directory" in str(exc), str(exc))
        else:
            check(False, "an existing directory is refused")
        check(sorted(p.name for p in out.iterdir()) == ["keep.txt"], "and left as it was")


def command_line() -> None:
    proc = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, cwd=ROOT, timeout=60)
    check(proc.returncode == 0 and all(f"--pin-{s}" in proc.stdout for s in PINS) and "--out" in proc.stdout,
          "--help lists the four pins and --out")
    proc = subprocess.run([sys.executable, str(SCRIPT), "--pin-modelrig", "main", "--pin-bodyrig", "2" * 40,
                           "--pin-visionrig", "3" * 40, "--pin-voicerig", "4" * 40, "--out", "unused"],
                          capture_output=True, text=True, cwd=ROOT, timeout=60)
    check(proc.returncode == 2 and json.loads(proc.stdout)["state"] == "REFUSED", "a bad pin exits 2 with REFUSED")
    check(not (ROOT / "unused").exists(), "and writes nothing")
    check(not list((ROOT / "scripts" / "__pycache__").glob("kaliv_software_exact_green_assembler*")),
          "no bytecode for the assembler")


def the_runbook_names_the_assembler() -> None:
    sys.path.insert(0, str(ROOT / "tests" / "support"))
    from source_code import code_of  # noqa: E402
    doc = code_of(ROOT / "docs" / "KALIV_SOFTWARE_EXACT_GREEN_QUALIFICATION.md")
    check("kaliv_software_exact_green_assembler.py" in doc, "the runbook names the assembler")


def main() -> None:
    for fn in (everything_green_assembles, a_missing_exact_head_run_refuses, the_newest_run_decides,
               one_bad_check_run_refuses, the_chain_ran_in_full_on_the_pin, the_runbooks_state_the_full_chain_rule,
               paging_reaches_every_check_run, runs_for_another_commit_do_not_count,
               pins_are_exact, the_qualifier_decides_before_writing, an_existing_directory_is_not_reused,
               command_line, the_runbook_names_the_assembler):
        fn()
    if FAILED:
        print(f"===== SOFTWARE EXACT-GREEN ASSEMBLER: {CHECKS - len(FAILED)} passed, {len(FAILED)} failed =====")
        raise SystemExit(1)
    print(f"===== SOFTWARE EXACT-GREEN ASSEMBLER: {CHECKS} passed, 0 failed =====")


if __name__ == "__main__":
    main()
