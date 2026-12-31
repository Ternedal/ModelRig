#!/usr/bin/env python3
"""ADR-SYS-005 (draft) contract tests 3 and 4: the Stage B chain verdict.

A verdict records one full, green chain run. ``verify_verdict`` decides whether
it may stand in for a chain run on another commit. These tests pin that the
decision fails closed:

1. A verdict is only written for a full run where every required job
   succeeded, and the required jobs are exactly the jobs of the workflow.
2. A verdict minted on one commit is accepted for another commit with
   byte-identical chain inputs, and for nothing else.
3. Every rule of the verifier rejects on its own. The forgeries here are
   *consistent*: the digest is recomputed after each change, so a rule cannot
   pass because the digest rule happened to catch the forgery first.
4. The CLI answers with exit codes: 0 reuse, 1 no reuse (names the rule),
   2 unusable input.
5. ``shadow`` holds the verifier's answer against a full run that happened
   anyway, and only a reusable verdict next to a failed run is a disagreement.
6. The shadow job in the workflow gates nothing: it cannot fail, the required
   check does not depend on it, and only a green push to main mints.

Run: python3 tests/workflow_stage_b_chain_verdict.py
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import stage_b_chain as chain  # noqa: E402
import stage_b_authority as authority  # noqa: E402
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


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write(repo: Path, relative: str, text: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


FIXTURE_LIST = """devcontrol/**
stage_b_chain_inputs.txt
scripts/stage_b_chain.py
scripts/stage_b_authority.py
scripts/release_fingerprint.py
.github/workflows/_stage_b_slices.yml
.github/workflows/exact-head-qualification.yml
"""

MAIN = "refs/heads/main"
ENV = "ubuntu-24.04-py3.12"
NOW = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
MINTED = "2026-12-23T12:00:00Z"
GREEN = {name: "success" for name in chain.REQUIRED_CHAIN_JOBS}


def reseal(verdict: dict) -> dict:
    """Recompute the digest so the forgery is internally consistent."""
    verdict["verdict_sha256"] = chain._verdict_digest(verdict)
    return verdict


def forged(base: dict, **changes) -> dict:
    verdict = copy.deepcopy(base)
    verdict.update(changes)
    return reseal(verdict)


def rule_of(repo: Path, verdict, *, sha: str, environment: str = ENV, allowed=(MAIN,), max_age_days: int = 14, now: datetime = NOW):
    try:
        chain.verify_verdict(repo, verdict, git_sha=sha, environment=environment, allowed_refs=allowed, max_age_days=max_age_days, now=now)
    except chain.VerdictRejected as exc:
        return exc.rule
    except chain.ChainError as exc:
        return f"unusable: {exc}"
    return "accepted"


def refuses(fn, needle: str) -> bool:
    try:
        fn()
    except chain.ChainError as exc:
        return needle in str(exc)
    return False


with tempfile.TemporaryDirectory(prefix="stage-b-chain-verdict-") as tmp:
    repo = Path(tmp) / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, "stage_b_chain_inputs.txt", FIXTURE_LIST)
    for relative in ("devcontrol/core.py", "scripts/stage_b_chain.py", "scripts/stage_b_authority.py", "scripts/release_fingerprint.py", ".github/workflows/_stage_b_slices.yml", ".github/workflows/exact-head-qualification.yml", "android/App.kt"):
        write(repo, relative, f"content of {relative}\n")
    minted_on = commit_all(repo, "main: full chain run here")
    write(repo, "android/App.kt", "product change, chain inputs untouched\n")
    same_inputs = commit_all(repo, "product change")
    write(repo, "devcontrol/core.py", "authority change\n")
    other_inputs = commit_all(repo, "chain input change")

    def mint(**overrides) -> dict:
        args = dict(git_sha=minted_on, ref=MAIN, environment=ENV, run_id=51387960843, run_attempt=1, jobs=dict(GREEN), completed_at_utc=MINTED)
        args.update(overrides)
        return chain.create_verdict(repo, **args)

    verdict = mint()

    # --- 1. what a verdict is --------------------------------------------------
    check(sorted(verdict) == sorted(chain.VERDICT_KEYS), "a verdict has exactly the pinned keys")
    check(verdict["schema"] == chain.VERDICT_SCHEMA and verdict["mode"] == chain.MODE_FULL, "a verdict names its schema and a full run")
    check(verdict["chain_fingerprint"] == chain.compute(repo, minted_on)["chain_fingerprint"], "a verdict carries the fingerprint of the commit it ran on")
    check(verdict["verdict_sha256"] == chain._verdict_digest(verdict), "a verdict is sealed with its own digest")
    check(tuple(verdict["jobs"]) == chain.REQUIRED_CHAIN_JOBS, "a verdict lists every required job")

    for name in chain.REQUIRED_CHAIN_JOBS:
        for conclusion in ("failure", "cancelled", "skipped", "timed_out", ""):
            jobs = dict(GREEN, **{name: conclusion})
            check(refuses(lambda jobs=jobs: mint(jobs=jobs), "did not succeed"), f"no verdict when {name} is {conclusion!r}")
        jobs = {key: value for key, value in GREEN.items() if key != name}
        check(refuses(lambda jobs=jobs: mint(jobs=jobs), "exactly the required chain jobs"), f"no verdict without {name}")
    check(refuses(lambda: mint(jobs=dict(GREEN, extra="success")), "exactly the required chain jobs"), "no verdict with an unknown job")
    check(refuses(lambda: mint(git_sha=minted_on[:12]), "full 40-character"), "no verdict for an abbreviated commit")
    check(refuses(lambda: mint(ref="main"), "ref must be"), "no verdict for a ref that is not fully qualified")
    check(refuses(lambda: mint(ref="refs/tags/v2.0.23"), "ref must be"), "no verdict for a tag ref")
    check(refuses(lambda: mint(environment="ubuntu 24"), "environment must be"), "no verdict for a malformed environment key")
    check(refuses(lambda: mint(run_id=0), "run id"), "no verdict without a run id")
    check(refuses(lambda: mint(run_id=True), "run id"), "a boolean is not a run id")
    check(refuses(lambda: mint(run_attempt=0), "run attempt"), "no verdict without a run attempt")
    first = mint(run_id=1, run_attempt=1)
    check(first["run_id"] == 1 and first["run_attempt"] == 1, "run 1, attempt 1 is a valid run")
    check(refuses(lambda: mint(completed_at_utc="2026-12-23 12:00"), "must be UTC"), "no verdict with a malformed completion time")
    check(refuses(lambda: mint(completed_at_utc="2026-02-30T12:00:00Z"), "not a real point in time"), "no verdict with an impossible date")

    # --- 2. where a verdict is accepted -------------------------------------------
    check(rule_of(repo, verdict, sha=minted_on) == "accepted", "accepted for the commit it was minted on")
    check(rule_of(repo, verdict, sha=same_inputs) == "accepted", "accepted for another commit with identical chain inputs")
    receipt = chain.verify_verdict(repo, verdict, git_sha=same_inputs, environment=ENV, allowed_refs=(MAIN,), now=NOW)
    check(receipt["reuse"] is True and receipt["git_sha"] == same_inputs and receipt["source"]["git_sha"] == minted_on, "the receipt names the qualified commit and the source run")
    check(receipt["source"]["run_id"] == 51387960843 and receipt["chain_fingerprint"] == verdict["chain_fingerprint"], "the receipt names the run and the fingerprint")
    check(rule_of(repo, verdict, sha=other_inputs) == "fingerprint", "rejected for a commit whose chain inputs differ")
    check(rule_of(repo, mint(git_sha=other_inputs), sha=same_inputs) == "fingerprint", "a verdict from changed inputs is rejected for the old inputs")

    # --- 3. every rule rejects on its own ---------------------------------------------
    def r(candidate, **kwargs):
        return rule_of(repo, candidate, sha=same_inputs, **kwargs)

    check(r(None) == "shape" and r([verdict]) == "shape" and r(json.dumps(verdict)) == "shape", "shape: only a JSON object is a verdict")
    extra = reseal(dict(copy.deepcopy(verdict), note="x"))
    check(r(extra) == "shape", "shape: an extra key is rejected")
    for key in chain.VERDICT_KEYS:
        missing = {k: v for k, v in verdict.items() if k != key}
        check(r(missing) == "shape", f"shape: a verdict without {key!r} is rejected")

    check(r(forged(verdict, schema="kaliv-stage-b-chain-verdict/v0")) == "schema", "schema: another version is rejected")
    check(r(forged(verdict, schema=None)) == "schema", "schema: a missing value is rejected")

    for key, value in (("git_sha", other_inputs), ("run_id", 7), ("completed_at_utc", "2026-12-24T11:00:00Z"), ("ref", "refs/heads/main2"), ("environment", "other")):
        tampered = dict(copy.deepcopy(verdict), **{key: value})
        check(r(tampered) == "digest", f"digest: changing {key!r} without resealing is rejected")
    tampered = copy.deepcopy(verdict)
    tampered["jobs"]["stage-b-admission"] = "failure"
    check(r(tampered) == "digest", "digest: a changed job conclusion without resealing is rejected")
    for bad in ("", "0" * 63, "G" * 64, verdict["verdict_sha256"].upper(), 12, None):
        check(r(dict(copy.deepcopy(verdict), verdict_sha256=bad)) == "digest", f"digest: {bad!r} is not a digest")

    for bad in ("partial", "shadow", "", None, True):
        check(r(forged(verdict, mode=bad)) == "mode", f"mode: {bad!r} is not a full run")

    other_fp = chain.compute(repo, other_inputs)["chain_fingerprint"]
    for bad in (other_fp, "0" * 64, verdict["chain_fingerprint"].upper(), verdict["chain_fingerprint"][:63], None, 5):
        check(r(forged(verdict, chain_fingerprint=bad)) == "fingerprint", f"fingerprint: {str(bad)[:12]!r} is rejected")

    for bad in ("0" * 64, "", None):
        check(r(forged(verdict, inputs_list_sha256=bad)) == "inputs-list", f"inputs-list: {str(bad)[:12]!r} is rejected")

    check(r(verdict, environment="ubuntu-26.04-py3.13") == "environment", "environment: another runner image or Python is rejected")
    check(r(forged(verdict, environment=None)) == "environment", "environment: a missing value is rejected")

    for bad in (minted_on[:12], minted_on.upper(), minted_on + "0", "", None, 5):
        check(r(forged(verdict, git_sha=bad)) == "source-commit", f"source-commit: {str(bad)[:14]!r} is rejected")

    for bad in ("refs/pull/2686/merge", "refs/heads/feature/x", "refs/heads/main2", "refs/heads/mai", "main", None, ["refs/heads/main"]):
        check(r(forged(verdict, ref=bad)) == "ref", f"ref: {bad!r} is not an allowed ref")
    pr_verdict = mint(ref="refs/pull/2686/merge")
    check(r(pr_verdict) == "ref", "ref: a verdict minted on a pull request is not reusable when only main is allowed")
    check(r(pr_verdict, allowed=(MAIN, "refs/pull/2686/merge")) == "accepted", "ref: the allow-list is the only thing that admits a ref")

    for key in ("run_id", "run_attempt"):
        for bad in (0, -1, True, "5", 1.0, None):
            check(r(forged(verdict, **{key: bad})) == "run", f"run: {key}={bad!r} is rejected")

    for name in chain.REQUIRED_CHAIN_JOBS:
        for conclusion in ("failure", "cancelled", "skipped", "", None):
            check(r(forged(verdict, jobs=dict(GREEN, **{name: conclusion}))) == "jobs", f"jobs: {name}={conclusion!r} is rejected")
        check(r(forged(verdict, jobs={k: v for k, v in GREEN.items() if k != name})) == "jobs", f"jobs: a verdict without {name} is rejected")
    check(r(forged(verdict, jobs=dict(GREEN, extra="success"))) == "jobs", "jobs: an unknown job is rejected")
    check(r(forged(verdict, jobs=list(GREEN))) == "jobs" and r(forged(verdict, jobs=None)) == "jobs", "jobs: only a mapping is accepted")

    for bad in ("2026-12-23 12:00:00", "2026-12-23T12:00:00+00:00", "2026-02-30T12:00:00Z", "", None, 5):
        check(r(forged(verdict, completed_at_utc=bad)) == "time", f"time: {bad!r} is rejected")
    check(r(forged(verdict, completed_at_utc="2026-12-24T12:04:59Z")) == "accepted", "time: clock skew under five minutes is tolerated")
    check(r(forged(verdict, completed_at_utc="2026-12-24T12:05:00Z")) == "accepted", "time: exactly five minutes ahead is tolerated")
    check(r(forged(verdict, completed_at_utc="2026-12-24T12:05:01Z")) == "time", "time: a verdict dated in the future is rejected")

    check(r(forged(verdict, completed_at_utc="2026-12-10T12:00:00Z")) == "accepted", "age: exactly fourteen days old is accepted")
    check(r(forged(verdict, completed_at_utc="2026-12-10T11:59:59Z")) == "age", "age: one second older is rejected")
    check(r(verdict, max_age_days=1) == "accepted" and r(verdict, max_age_days=1, now=NOW + timedelta(seconds=1)) == "age", "age: the limit is the caller's")

    # The caller's own inputs are validated before anything is accepted.
    check(r(verdict, allowed=()).startswith("unusable: at least one allowed ref"), "an empty allow-list is unusable input")
    check(r(verdict, allowed=("main",)).startswith("unusable: ref must be"), "an unqualified allowed ref is unusable input")
    check(r(verdict, environment="bad env").startswith("unusable: environment must be"), "a malformed environment is unusable input")
    check(r(verdict, max_age_days=60) == "accepted", "sixty days is the longest age limit a caller may set")
    for bad in (0, 61, True, 1.5):
        check(r(verdict, max_age_days=bad).startswith("unusable: max age"), f"max age {bad!r} is unusable input")
    check(rule_of(repo, verdict, sha=same_inputs[:12]).startswith("unusable: --git-sha must be the full"), "an abbreviated commit to qualify is unusable input")
    check(rule_of(repo, verdict, sha="f" * 40).startswith("unusable:"), "an unknown commit to qualify is unusable input")

    # Order: a verdict that breaks several rules still names a rule and is never accepted.
    wrecked = forged(verdict, mode="partial", ref="refs/pull/1/merge", jobs={}, completed_at_utc="x")
    check(r(wrecked) == "mode", "the first broken rule in the pinned order is the one named")

    # --- 4. the CLI ---------------------------------------------------------------------
    cli = [sys.executable, "-B", str(ROOT / "scripts" / "stage_b_chain.py"), "--repository-root", str(repo)]
    out = Path(tmp) / "out" / "verdict.json"
    create = [*cli, "verdict-create", "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "51387960843", "--run-attempt", "1", "--completed-at-utc", MINTED, "--out", str(out)]
    green_args = [arg for name in chain.REQUIRED_CHAIN_JOBS for arg in ("--job", f"{name}=success")]
    proc = subprocess.run([*create, *green_args], capture_output=True, text=True)
    check(proc.returncode == 0 and out.is_file() and json.loads(out.read_text(encoding="utf-8")) == verdict, "CLI verdict-create writes the same verdict")
    red = Path(tmp) / "red.json"
    red_args = [arg for name in chain.REQUIRED_CHAIN_JOBS for arg in ("--job", f"{name}={'failure' if name == 'stage-b-downstream-3' else 'success'}")]
    proc = subprocess.run([*create[:-1], str(red), *red_args], capture_output=True, text=True)
    check(proc.returncode == 2 and not red.exists() and "stage-b-downstream-3" in proc.stdout, "CLI verdict-create writes nothing for a red run")
    proc = subprocess.run([*create[:-1], str(red), *green_args, "--job", "stage-b-admission=success"], capture_output=True, text=True)
    check(proc.returncode == 2 and not red.exists(), "CLI verdict-create rejects a job given twice")

    for malformed in ("stage-b-admission", "=success", "stage-b-admission="):
        proc = subprocess.run([*create[:-1], str(red), "--job", malformed], capture_output=True, text=True)
        check(proc.returncode == 2 and not red.exists() and "expects name=conclusion" in proc.stdout, f"CLI verdict-create names a malformed --job {malformed!r}")

    verify = [*cli, "verdict-verify", "--verdict", str(out), "--environment", ENV, "--allowed-ref", MAIN, "--now", "2026-12-24T12:00:00Z"]
    proc = subprocess.run([*verify, "--git-sha", same_inputs], capture_output=True, text=True)
    answer = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
    check(proc.returncode == 0 and answer.get("reuse") is True and answer.get("source", {}).get("git_sha") == minted_on, "CLI verdict-verify exits 0 on reuse and prints the receipt")
    proc = subprocess.run([*verify, "--git-sha", other_inputs], capture_output=True, text=True)
    answer = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
    check(proc.returncode == 1 and answer.get("reuse") is False and answer.get("rule") == "fingerprint", "CLI verdict-verify exits 1 and names the rule")
    proc = subprocess.run([*cli, "verdict-verify", "--verdict", str(Path(tmp) / "absent.json"), "--environment", ENV, "--allowed-ref", MAIN, "--git-sha", same_inputs], capture_output=True, text=True)
    check(proc.returncode == 2 and '"reuse": false' in proc.stdout, "CLI verdict-verify exits 2 when there is no verdict file")
    garbage = Path(tmp) / "garbage.json"
    garbage.write_text("{not json", encoding="utf-8")
    proc = subprocess.run([*cli, "verdict-verify", "--verdict", str(garbage), "--environment", ENV, "--allowed-ref", MAIN, "--git-sha", same_inputs], capture_output=True, text=True)
    check(proc.returncode == 2 and '"reuse": false' in proc.stdout, "CLI verdict-verify exits 2 on a file that is not JSON")
    proc = subprocess.run([*cli, "verdict-verify", "--verdict", str(out), "--environment", ENV, "--git-sha", same_inputs], capture_output=True, text=True)
    check(proc.returncode == 2, "CLI verdict-verify exits 2 without an allowed ref")
    old = [*cli, "verdict-verify", "--verdict", str(out), "--environment", ENV, "--allowed-ref", MAIN, "--now", "2027-02-01T00:00:00Z", "--git-sha", same_inputs]
    proc = subprocess.run(old, capture_output=True, text=True)
    check(proc.returncode == 1 and '"rule": "age"' in proc.stdout, "CLI verdict-verify exits 1 on an expired verdict")

    # --- 5. shadow: the same decision next to a full run -------------------------------
    stored = Path(tmp) / "stored" / "verdict.json"
    stored.parent.mkdir()
    stored.write_text(json.dumps(verdict), encoding="utf-8")

    def shadow(path, *, sha=same_inputs, actual="success", **kwargs):
        options = dict(git_sha=sha, environment=ENV, allowed_refs=(MAIN,), actual=actual, now=NOW)
        options.update(kwargs)
        return chain.shadow(repo, path, **options)

    report = shadow(stored)
    check((report["lookup"], report["outcome"], report["rule"]) == ("reusable", "agree", None), "shadow: a reusable verdict and a green run agree")
    check(report["source"]["git_sha"] == minted_on and report["chain_fingerprint"] == verdict["chain_fingerprint"] and report["git_sha"] == same_inputs, "shadow: the report names the source run and the fingerprint")
    report = shadow(stored, actual="failure")
    check((report["lookup"], report["outcome"]) == ("reusable", "disagree"), "shadow: a reusable verdict next to a red run is a disagreement")
    for actual in ("cancelled", "skipped"):
        check(shadow(stored, actual=actual)["outcome"] == "not-comparable", f"shadow: a {actual} run is not comparable")
    for actual in chain.ACTUAL_RESULTS:
        report = shadow(stored, sha=other_inputs, actual=actual)
        check((report["lookup"], report["outcome"], report["rule"], report["source"]) == ("not-reusable", "would-miss", "fingerprint", None), f"shadow: changed chain inputs are a miss whatever the run did ({actual})")
        report = shadow(Path(tmp) / "stored" / "absent.json", actual=actual)
        check((report["lookup"], report["outcome"], report["rule"]) == ("none", "would-miss", None), f"shadow: nothing stored is a miss ({actual})")
    check(shadow(None)["lookup"] == "none" and shadow(stored.parent)["lookup"] == "none", "shadow: no path and a directory both mean nothing stored")
    garbage = Path(tmp) / "stored" / "garbage.json"
    garbage.write_text("{not json", encoding="utf-8")
    report = shadow(garbage, actual="failure")
    check((report["lookup"], report["outcome"], report["rule"]) == ("unreadable", "would-miss", None), "shadow: an unreadable file is a miss, never a disagreement")
    expired = shadow(stored, now=NOW + timedelta(days=30))
    check((expired["lookup"], expired["rule"], expired["outcome"]) == ("not-reusable", "age", "would-miss"), "shadow: an expired verdict is a miss")
    check(shadow(stored, environment="ubuntu26-py3.13.1")["rule"] == "environment", "shadow: another environment is a miss")
    check(shadow(stored, allowed_refs=("refs/heads/release",))["rule"] == "ref", "shadow: the allow-list decides which ref may have minted")
    check(refuses(lambda: shadow(stored, actual="neutral"), "actual must be one of"), "shadow: an unknown run result is unusable input")
    check(refuses(lambda: shadow(None, allowed_refs=()), "at least one allowed ref"), "shadow: the caller's inputs are checked even with nothing stored")
    check(refuses(lambda: shadow(None, sha=same_inputs[:12]), "full 40-character"), "shadow: an abbreviated commit is unusable input even with nothing stored")
    check(chain.ACTUAL_RESULTS == ("success", "failure", "cancelled", "skipped") and chain.SHADOW_DISAGREE_EXIT == 3, "the run results and the disagreement exit code are pinned")

    shadow_cli = [*cli, "shadow", "--git-sha", same_inputs, "--environment", ENV, "--allowed-ref", MAIN, "--now", "2026-12-24T12:00:00Z"]
    for actual, path, code, outcome in (
        ("success", out, 0, "agree"),
        ("failure", out, 3, "disagree"),
        ("cancelled", out, 0, "not-comparable"),
        ("failure", Path(tmp) / "absent.json", 0, "would-miss"),
        ("success", garbage, 0, "would-miss"),
    ):
        proc = subprocess.run([*shadow_cli, "--verdict", str(path), "--actual", actual], capture_output=True, text=True)
        answer = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
        check(proc.returncode == code and answer.get("outcome") == outcome, f"CLI shadow: {actual} against {path.name} exits {code} with {outcome}")
    proc = subprocess.run([*shadow_cli, "--actual", "success"], capture_output=True, text=True)
    check(proc.returncode == 0 and '"lookup": "none"' in proc.stdout, "CLI shadow works without --verdict")
    proc = subprocess.run([*shadow_cli, "--verdict", str(out), "--actual", "neutral"], capture_output=True, text=True)
    check(proc.returncode == 2 and '"ok": false' in proc.stdout, "CLI shadow exits 2 on an unknown run result")

    # Without --completed-at-utc and --now the tool reads the clock itself.
    fresh = Path(tmp) / "fresh.json"
    proc = subprocess.run([*cli, "verdict-create", "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "7", "--run-attempt", "2", "--all-jobs", "success", "--out", str(fresh)], capture_output=True, text=True)
    stamped = json.loads(fresh.read_text(encoding="utf-8")) if fresh.is_file() else {}
    check(proc.returncode == 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", str(stamped.get("completed_at_utc"))) is not None, "CLI verdict-create stamps the completion time itself when none is given")
    minted_at = datetime.strptime(stamped.get("completed_at_utc", "1970-01-01T00:00:00Z"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    check(abs((datetime.now(timezone.utc) - minted_at).total_seconds()) < 120, "...and the stamp is the current time in UTC")
    live = [*cli, "verdict-verify", "--verdict", str(fresh), "--git-sha", same_inputs, "--environment", ENV, "--allowed-ref", MAIN]
    proc = subprocess.run(live, capture_output=True, text=True)
    check(proc.returncode == 0 and '"reuse": true' in proc.stdout, "CLI verdict-verify without --now accepts a verdict minted a moment ago")
    for stamp, rule in (("2020-01-01T00:00:00Z", "age"), ("2099-01-01T00:00:00Z", "time")):
        dated = Path(tmp) / f"dated-{rule}.json"
        subprocess.run([*cli, "verdict-create", "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "7", "--run-attempt", "2", "--all-jobs", "success", "--completed-at-utc", stamp, "--out", str(dated)], capture_output=True, text=True)
        proc = subprocess.run([*cli, "verdict-verify", "--verdict", str(dated), "--git-sha", same_inputs, "--environment", ENV, "--allowed-ref", MAIN], capture_output=True, text=True)
        check(proc.returncode == 1 and f'"rule": "{rule}"' in proc.stdout, f"CLI verdict-verify without --now judges a verdict from {stamp[:4]} against the real clock ({rule})")
    proc = subprocess.run([*cli, "shadow", "--verdict", str(fresh), "--git-sha", same_inputs, "--environment", ENV, "--allowed-ref", MAIN, "--actual", "success"], capture_output=True, text=True)
    check(proc.returncode == 0 and '"outcome": "agree"' in proc.stdout, "CLI shadow without --now accepts a verdict minted a moment ago")

    # --all-jobs: one conclusion for every required job.
    bulk = Path(tmp) / "bulk.json"
    proc = subprocess.run([*create[:-1], str(bulk), "--all-jobs", "success"], capture_output=True, text=True)
    check(proc.returncode == 0 and json.loads(bulk.read_text(encoding="utf-8")) == verdict, "CLI --all-jobs success writes the same verdict as nine --job arguments")
    for conclusion in ("failure", "cancelled", "skipped", ""):
        refused = Path(tmp) / f"refused-{conclusion or 'empty'}.json"
        proc = subprocess.run([*create[:-1], str(refused), "--all-jobs", conclusion], capture_output=True, text=True)
        check(proc.returncode == 2 and not refused.exists(), f"CLI --all-jobs {conclusion!r} writes nothing")
    mixed = Path(tmp) / "mixed.json"
    proc = subprocess.run([*create[:-1], str(mixed), "--all-jobs", "success", "--job", "stage-b-admission=success"], capture_output=True, text=True)
    check(proc.returncode == 2 and not mixed.exists() and "cannot be combined" in proc.stdout, "CLI --all-jobs and --job cannot be combined")

    # --- 7. the workflow's own shell steps, run the way the runner runs them -------------
    # The tool takes its repository from its own location, so the real tool is laid
    # over the fixture's placeholder files. That dirties the tree, which the
    # fingerprint ignores: it reads Git objects.
    for name in ("stage_b_chain.py", "stage_b_authority.py", "release_fingerprint.py"):
        (repo / "scripts" / name).write_bytes((ROOT / "scripts" / name).read_bytes())

    def step_script(name: str, text: str | None = None) -> str:
        block = (slices_text if text is None else text).split(f"      - name: {name}\n", 1)[1].split("        run: |\n", 1)[1]
        lines = []
        for line in block.split("\n"):
            if line.strip() and not line.startswith("          "):
                break
            lines.append(line[10:])
        return "\n".join(lines) + "\n"

    slices_text = code_of(ROOT / ".github" / "workflows" / "_stage_b_slices.yml")

    def run_step(script: Path, case: str, *, sha: str, environment: str = ENV, verdict_file: Path | None = None, extra: dict | None = None) -> tuple[int, dict, str]:
        runner_temp = Path(tmp) / f"runner-{case}"
        (runner_temp / "stage-b-chain-verdict").mkdir(parents=True)
        if verdict_file is not None:
            (runner_temp / "stage-b-chain-verdict" / "verdict.json").write_bytes(verdict_file.read_bytes())
        output, summary = runner_temp / "output.txt", runner_temp / "summary.md"
        env = {**os.environ, "RUNNER_TEMP": str(runner_temp), "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary),
               "EXPECTED_SHA": sha, "ENVIRONMENT": environment, "ImageOS": "ubuntu24", **(extra or {})}
        proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=str(repo), env=env, capture_output=True, text=True)
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()) if output.is_file() else {}
        run_step.stdout = proc.stdout
        return proc.returncode, outputs, summary.read_text(encoding="utf-8") if summary.is_file() else ""

    # --- 8. the shadow outcome as one notice line, written and read by the tool ------------
    combos = [(lookup, actual, rule) for lookup in chain.SHADOW_LOOKUPS for actual in chain.ACTUAL_RESULTS
              for rule in ((("fingerprint", "jobs", "inputs-list", "age") if lookup == "not-reusable" else (None,)))]
    round_trips = 0
    for lookup, actual, rule in combos:
        outcome = "would-miss" if lookup != "reusable" else {"success": "agree", "failure": "disagree"}.get(actual, "not-comparable")
        line = chain.shadow_notice({"outcome": outcome, "lookup": lookup, "actual": actual, "rule": rule, "ok": True, "source": None})
        round_trips += line == f"{outcome} lookup={lookup} rule={rule or '-'} actual={actual}" and chain.parse_shadow_notice(line) == {"outcome": outcome, "lookup": lookup, "rule": rule, "actual": actual}
    check(round_trips == len(combos) == 28, f"every shadow report the tool can make is written as one line and read back the same ({round_trips} of {len(combos)})")
    good = {"outcome": "agree", "lookup": "reusable", "actual": "success", "rule": None}
    for label, bad in (
        ("not an object", [good]),
        ("an outcome that does not follow from lookup and actual", {**good, "outcome": "would-miss"}),
        ("agree next to a failed run", {**good, "actual": "failure"}),
        ("disagree next to a green run", {**good, "outcome": "disagree"}),
        ("agree without a reusable verdict", {**good, "lookup": "none"}),
        ("an unknown lookup", {**good, "lookup": "maybe", "outcome": "would-miss"}),
        ("an unknown result", {**good, "actual": "neutral", "outcome": "not-comparable"}),
        ("no outcome", {k: v for k, v in good.items() if k != "outcome"}),
        ("a rule next to a reusable verdict", {**good, "rule": "age"}),
        ("a rejected verdict without a rule", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": None}),
        ("a rule that is not text", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": 7}),
        ("a rule with a space", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": "age actual=failure"}),
        ("a rule in capitals", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": "Age"}),
        ("a rule of two words", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": "my rule"}),
        ("an empty rule", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": ""}),
        ("a rule of 41 characters", {"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": "a" * 41}),
        ("an empty rule next to nothing stored", {"outcome": "would-miss", "lookup": "none", "actual": "success", "rule": ""}),
        ("a zero for a rule", {**good, "rule": 0}),
        ("a false for a rule", {**good, "rule": False}),
        ("a dash for a rule", {**good, "rule": "-"}),
    ):
        check(refuses(lambda bad=bad: chain.shadow_notice(bad), "shadow report"), f"shadow notice: {label} is not written")
    check(chain.shadow_notice({"outcome": "would-miss", "lookup": "not-reusable", "actual": "success", "rule": "a" * 40}).count("a" * 40) == 1, "shadow notice: a rule of 40 characters is written")
    for label, bad in (
        ("not text", 7), ("nothing", ""), ("a trailing newline", "agree lookup=reusable rule=- actual=success\n"),
        ("text before", "x agree lookup=reusable rule=- actual=success"), ("text after", "agree lookup=reusable rule=- actual=success x"),
        ("another order", "agree rule=- lookup=reusable actual=success"), ("an unknown outcome", "fine lookup=reusable rule=- actual=success"),
        ("agree without a reusable verdict", "agree lookup=none rule=- actual=success"),
        ("would-miss with a reusable verdict", "would-miss lookup=reusable rule=- actual=success"),
        ("disagree next to a green run", "disagree lookup=reusable rule=- actual=success"),
        ("a rule next to a reusable verdict", "agree lookup=reusable rule=age actual=success"),
        ("a rejected verdict without a rule", "would-miss lookup=not-reusable rule=- actual=success"),
        ("a rule next to nothing stored", "would-miss lookup=none rule=age actual=success"),
        ("two lines", "agree lookup=reusable rule=- actual=success\nagree lookup=reusable rule=- actual=success"),
        ("a rule of two words", "would-miss lookup=not-reusable rule=my rule actual=success"),
    ):
        check(chain.parse_shadow_notice(bad) is None, f"shadow notice: {label} is not read as a report")

    caller_text = code_of(ROOT / ".github" / "workflows" / "exact-head-qualification.yml")

    # --- 8b. the two jobs' own steps, run the way the runner runs them (ADR-SYS-005 D15.16) ----
    # Review 6579505844, P2.1: the code that runs is main's own, out of main's git objects. The fixture's main
    # therefore holds the real tool as committed files: nothing is laid over a working tree, and no job has one.
    take_script, ask_script, shadow_script = Path(tmp) / "take.sh", Path(tmp) / "ask.sh", Path(tmp) / "shadow.sh"
    take_script.write_text(step_script("Take the code of main", caller_text), encoding="utf-8")
    ask_script.write_text(step_script("Ask the run history", caller_text), encoding="utf-8")
    shadow_script.write_text(step_script("Shadow comparison", caller_text), encoding="utf-8")
    remote = Path(tmp) / "server" / "owner" / "repo"
    remote.mkdir(parents=True)
    git(remote, "init", "-q", "-b", "work")
    git(remote, "config", "uploadpack.allowFilter", "true")
    git(remote, "config", "uploadpack.allowAnySHA1InWant", "true")
    CODE_FILES = ("scripts/stage_b_authority.py", "scripts/stage_b_chain.py", "scripts/release_fingerprint.py")
    write(remote, "stage_b_chain_inputs.txt", FIXTURE_LIST.replace("scripts/stage_b_authority.py\n", ""))
    for relative in ("devcontrol/core.py", ".github/workflows/_stage_b_slices.yml", ".github/workflows/exact-head-qualification.yml", "android/App.kt"):
        write(remote, relative, f"content of {relative}\n")
    for relative in CODE_FILES[1:]:
        (remote / relative).parent.mkdir(parents=True, exist_ok=True)
        (remote / relative).write_bytes((ROOT / relative).read_bytes())
    main_before_the_tool = commit_all(remote, "main, before the tool was one of its inputs")
    write(remote, "stage_b_chain_inputs.txt", FIXTURE_LIST)
    (remote / CODE_FILES[0]).write_bytes((ROOT / CODE_FILES[0]).read_bytes())
    main_with_the_tool = commit_all(remote, "main: the tool")
    write(remote, "android/App.kt", "another product change on main\n")
    on_main = commit_all(remote, "main's tip")
    write(remote, "android/App.kt", "product change, chain inputs untouched\n")
    product = commit_all(remote, "a pull request: the inputs main has")
    write(remote, "devcontrol/core.py", "authority change\n")
    new_inputs = commit_all(remote, "a pull request: inputs main never had")
    marker = Path(tmp) / "candidate-code-ran"
    HOSTILE = f"import pathlib\npathlib.Path({str(marker)!r}).write_text('ran')\n"
    git(remote, "checkout", "-q", "-f", "--detach", product)
    for relative in ("scripts/stage_b_authority.py", "scripts/json.py", "scripts/subprocess.py", "platform.py", "json.py", "sitecustomize.py", "usercustomize.py"):
        write(remote, relative, HOSTILE)
    hostile = commit_all(remote, "a pull request whose tool, and modules beside it, are not main's")

    def a_main(label: str, change) -> str:
        """A main whose tip differs from the real one in one way."""
        git(remote, "checkout", "-q", "-f", "--detach", on_main)
        change()
        return commit_all(remote, f"main where {label}")

    def as_link() -> None:
        (remote / CODE_FILES[1]).unlink()
        os.symlink("release_fingerprint.py", remote / CODE_FILES[1])

    def as_directory() -> None:
        (remote / CODE_FILES[2]).unlink()
        write(remote, CODE_FILES[2] + "/__init__.py", "")

    odd_mains = {"one code file is a link": a_main("one code file is a link", as_link), "one code file is a directory": a_main("one code file is a directory", as_directory),
                 "one code file is gone": a_main("one code file is gone", lambda: (remote / CODE_FILES[2]).unlink())}
    executable = a_main("the code files are executable", lambda: [os.chmod(remote / relative, 0o755) for relative in CODE_FILES])
    git(remote, "checkout", "-q", "-f", "work")
    fake_bin = Path(tmp) / "fake-bin"
    fake_bin.mkdir()
    # gh is a program of its own on a runner, not a Python script: the stand-in runs isolated, so that what a test puts on the Python path reaches the tool or nothing.
    (fake_bin / "gh").write_text(f"#!/bin/bash\nexec python3 -I {fake_bin / 'gh.py'} \"$@\"\n", encoding="utf-8")
    (fake_bin / "gh.py").write_text("""import json, os, sys
path = sys.argv[-1]
with open(os.environ["GH_LOG"], "a", encoding="utf-8") as log:
    log.write(path + "\\n")
if os.environ.get("GH_DOWN"):
    sys.stderr.write("gh: no network")
    sys.exit(1)
answers = json.load(open(os.environ["GH_MAP"], encoding="utf-8")) if os.environ.get("GH_MAP") else {}
if path in answers:
    print(json.dumps(answers[path]))
elif path == "repos/owner/repo/git/ref/heads/main":
    print(json.dumps({"ref": "refs/heads/main", "object": {"type": "commit", "sha": os.environ["GH_MAIN"]}}))
elif "/actions/runs?head_sha=" in path or ("/actions/workflows/" in path and "/runs?" in path):
    print(json.dumps({"total_count": 0, "workflow_runs": []}))
else:
    sys.stderr.write("gh: HTTP 404")
    sys.exit(1)
""", encoding="utf-8")
    (fake_bin / "gh").chmod(0o755)
    hostile_modules = Path(tmp) / "hostile-modules"
    hostile_modules.mkdir()
    for name in ("platform.py", "json.py", "argparse.py", "sitecustomize.py", "stage_b_chain.py"):
        (hostile_modules / name).write_text(HOSTILE, encoding="utf-8")
    real_git = subprocess.run(["bash", "-c", "command -v git"], capture_output=True, text=True, check=True).stdout.strip()
    bad_git = Path(tmp) / "bad-git"
    bad_git.mkdir()
    (bad_git / "git").write_text(f"""#!/bin/bash
# git, but a blob comes out with one byte more than it has
if [ "$1" = "cat-file" ] && [ "$2" = "blob" ]; then
  {real_git} "$@" && printf '#'
else
  exec {real_git} "$@"
fi
""", encoding="utf-8")
    (bad_git / "git").chmod(0o755)

    class Job:
        """One job of the calling workflow on a runner of its own: no checkout, an empty workspace, its own temp directory."""

        def __init__(self, case: str, sha: str, *, main: str | None = on_main, github_main: str | None = None, extra: dict | None = None, hostile_workspace: bool = False) -> None:
            self.temp = Path(tmp) / f"runner-{case}"
            self.temp.mkdir()
            self.workspace = self.temp / "workspace"
            self.workspace.mkdir()
            if hostile_workspace:
                for name in ("platform.py", "json.py", "sitecustomize.py"):
                    (self.workspace / name).write_text(HOSTILE, encoding="utf-8")
            if main is None:
                subprocess.run(["git", "update-ref", "-d", "refs/heads/main"], cwd=str(remote), check=True)
            else:
                git(remote, "update-ref", "refs/heads/main", main)
            self.log, self.summary = self.temp / "gh.log", self.temp / "summary.md"
            self.env = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}", "RUNNER_TEMP": str(self.temp), "GITHUB_STEP_SUMMARY": str(self.summary), "EXPECTED_SHA": sha,
                        "ImageOS": "ubuntu24", "GITHUB_SERVER_URL": f"file://{Path(tmp) / 'server'}", "GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ID": "7001", "GITHUB_RUN_ATTEMPT": "1",
                        "GH_LOG": str(self.log), "GH_MAIN": github_main or main or "", **(extra or {})}
            for name in ("GH_TOKEN", "GH_DOWN", "GH_MAP", "PYTHONPATH", "PYTHONSTARTUP"):
                if name not in (extra or {}):
                    self.env.pop(name, None)
            self.code = ""
            self.stdout = ""

        def step(self, script: Path, name: str, **more: str) -> tuple[int, dict]:
            output = self.temp / f"output-{name}.txt"
            proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=str(self.workspace), env={**self.env, "GITHUB_OUTPUT": str(output), **more}, capture_output=True, text=True)
            self.stdout = proc.stdout
            return proc.returncode, dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()) if output.is_file() else {}

        def take(self, **more: str) -> tuple[int, dict]:
            code, outputs = self.step(take_script, "take", **more)
            self.code = outputs.get("dir", "")
            return code, outputs

        def ask(self, **more: str) -> tuple[int, dict]:
            return self.step(ask_script, "ask", **{"GH_TOKEN": "not-a-token", "CODE": self.code, **more})

        def shadow(self, lookup: str, rule: str, actual: str, asked_in: str = "", **more: str) -> tuple[int, dict]:
            return self.step(shadow_script, "shadow", **{"GH_TOKEN": "not-a-token", "CODE": self.code, "LOOKUP": lookup, "RULE": rule, "ACTUAL": actual, "ASKED_IN": asked_in, **more})

        @property
        def calls(self) -> list[str]:
            return self.log.read_text(encoding="utf-8").split() if self.log.is_file() else []

        @property
        def said(self) -> dict | None:
            answer = self.temp / "stage-b-authority.json"
            return json.loads(answer.read_text(encoding="utf-8")) if answer.is_file() and answer.read_text(encoding="utf-8").strip() else None

        @property
        def summary_text(self) -> str:
            return self.summary.read_text(encoding="utf-8") if self.summary.is_file() else ""

        @property
        def notices(self) -> list[str]:
            return [line for line in self.stdout.splitlines() if line.startswith("::notice")]

        def code_files(self) -> list[str]:
            return sorted(str(path.relative_to(self.code)) for path in Path(self.code).rglob("*") if path.is_file() and ".git" not in path.relative_to(self.code).parts) if self.code else []

    def asked(case: str, sha: str, **more) -> Job:
        job = Job(case, sha, **more)
        job.take()
        job.outcome = job.ask()
        return job

    job = asked("same-inputs", product)
    code, outputs = job.outcome
    said = job.said
    check(code == 0 and {key: outputs.get(key) for key in ("lookup", "rule")} == {"lookup": "not-reusable", "rule": "none"} and re.fullmatch(r"ubuntu24-py3\.\d+\.\d+\S*", outputs.get("environment", "")) is not None
          and sorted(outputs) == ["environment", "lookup", "rule"] and said is not None and said["verdict"]["history"]["same_input_commits"] == 2 and said["verdict"]["history"]["main"] == on_main
          and said["verdict"]["chain_fingerprint"] == chain.compute(remote, product)["chain_fingerprint"] == chain.compute(remote, on_main)["chain_fingerprint"],
          f"asking job, a commit with the inputs main has: asked, and the answer (no run on main to stand in) is the step's outputs, with the asker's environment ({code}, {outputs})")
    check(job.calls[:1] == ["repos/owner/repo/git/ref/heads/main"] and sum(f"/actions/runs?head_sha={on_main}" in call for call in job.calls) == 1 and sum(f"/actions/runs?head_sha={main_with_the_tool}" in call for call in job.calls) == 1
          and "### Stage B run-history authority (shadow, gates nothing)" in job.summary_text and '"lookup": "not-reusable"' in job.summary_text and "Not asked" not in job.summary_text and f"`{on_main}`" in job.summary_text,
          "...GitHub is asked through gh for main and for the runs of main's commit with those inputs; the summary names the commit the code was taken from and shows the answer")
    check(job.code_files() == sorted(CODE_FILES) and all((Path(job.code) / relative).read_bytes() == (ROOT / relative).read_bytes() for relative in CODE_FILES) and list(job.workspace.iterdir()) == []
          and not (Path(job.code) / ".git" / "shallow").exists(),
          "P2.1: the directory the code runs in holds the three files of the tool, byte for byte main's, and nothing else: no file of the candidate is written anywhere, and nothing is cut off")
    try:
        authority.check_verdict(said["verdict"])
        whole = said["verdict"]["environment"] == outputs["environment"] and said["environment"] == outputs["environment"]
    except Exception:  # noqa: BLE001
        whole = False
    check(whole, "...and the answer is a whole verdict for the environment the step named: the runner image and its Python")
    job = asked("new-inputs", new_inputs)
    check(job.outcome[0] == 0 and job.outcome[1].get("lookup") == "not-reusable" and job.outcome[1].get("rule") == "none" and job.said["verdict"]["history"]["same_input_commits"] == 0 and not any("head_sha=" in call for call in job.calls) and job.calls,
          "asking job, inputs main never had: asked, and no commit of main has them")
    job = asked("push-to-main", on_main)
    check(job.outcome[1].get("rule") == "none" and job.said["verdict"]["history"]["first_parent_commits"] == 3 and job.said["verdict"]["history"]["same_input_commits"] == 2,
          "asking job, the commit asked about is main's tip (a push): main's line is whole, three commits back to its first, and is not cut off at the commit asked about")
    job = asked("main-is-executable", product, main=executable)
    check(job.outcome[1].get("lookup") == "not-reusable" and job.said is not None, "asking job, main's code files are executable files: plain files still, and asked")
    job = asked("github-down", product, extra={"GH_DOWN": "1"})
    check(job.outcome[0] == 0 and (job.outcome[1].get("lookup"), job.outcome[1].get("rule")) == ("not-reusable", "unreadable") and job.said["verdict"]["reuse"] is False, "asking job, GitHub cannot be reached: a no, and the step is not red")
    job = asked("main-moved", product, github_main=main_with_the_tool)
    check(job.outcome[0] == 0 and (job.outcome[1].get("lookup"), job.outcome[1].get("rule")) == ("not-reusable", "incomplete"), "asking job, GitHub's main is another commit than the one fetched: a no (incomplete)")
    job = asked("no-image-named", product, extra={"ImageOS": ""})
    check(job.outcome[0] == 0 and job.outcome[1] == {"lookup": "not-reusable", "rule": "unreadable", "environment": ""} and job.calls == [],
          "P2.2: asking job on a runner that names no image: the question is refused before anything is read, and no environment is handed on")
    job = asked("no-usable-call", product, extra={"ImageOS": "not a key!"})
    check(job.outcome[0] == 0 and job.outcome[1] == {"lookup": "unreadable"} and job.calls == [] and job.said is None and "the tool gave no answer" in job.summary_text, "asking job, the tool cannot be called as written: unreadable, and the step is not red")

    # P2.1: the candidate is data. Whatever its tree holds, the code that runs is main's.
    job = asked("hostile-candidate", hostile, hostile_workspace=True, extra={"PYTHONPATH": str(hostile_modules), "PYTHONSTARTUP": str(hostile_modules / "sitecustomize.py")})
    check(job.outcome[0] == 0 and (job.outcome[1].get("lookup"), job.outcome[1].get("rule")) == ("not-reusable", "none") and job.said["verdict"]["history"]["same_input_commits"] == 0 and job.code_files() == sorted(CODE_FILES) and not marker.exists(),
          "P2.1: a commit whose own tool, and modules of the standard library's names beside it, are something else, on a runner whose workspace and Python path hold more of the same: asked with main's code, answered (inputs main never had), and no line of any of it ran")
    for label, sha in odd_mains.items():
        job = Job("odd-main-" + label.replace(" ", "-"), product, main=sha)
        taken = job.take()
        code, outputs = job.ask()
        check(taken == (0, {}) and code == 0 and outputs == {"lookup": "none"} and job.calls == [] and job.said is None and "Main has no plain file" in job.summary_text and "Not asked: the code of main is not at hand." in job.summary_text and not marker.exists(),
              f"P2.1: asking job, a main where {label}: its code is not taken, and nothing is asked")
    job = Job("main-without-the-tool", on_main, main=main_before_the_tool)
    taken = job.take()
    code, outputs = job.ask()
    check(taken == (0, {}) and code == 0 and outputs == {"lookup": "none"} and job.calls == [] and "`scripts/stage_b_authority.py`" in job.summary_text, "asking job, main does not have the tool yet (the pull request that brings it): nothing is asked")
    job = Job("no-main", product, main=None)
    taken = job.take()
    code, outputs = job.ask()
    check(taken[0] != 0 and taken[1] == {} and code == 0 and outputs == {"lookup": "none"} and job.calls == [], "asking job, main cannot be fetched: the code is not taken, and nothing is asked")
    job = Job("no-server", product, extra={"GITHUB_SERVER_URL": f"file://{Path(tmp) / 'nowhere'}"})
    taken = job.take()
    check(taken[0] != 0 and taken[1] == {} and job.ask() == (0, {"lookup": "none"}) and job.calls == [], "asking job, the repository cannot be reached: nothing is asked")
    job = Job("bytes-not-mains", product, extra={"PATH": f"{bad_git}{os.pathsep}{fake_bin}{os.pathsep}{os.environ['PATH']}"})
    taken = job.take()
    check(taken[0] != 0 and taken[1] == {} and job.ask(PATH=f"{fake_bin}{os.pathsep}{os.environ['PATH']}") == (0, {"lookup": "none"}) and job.calls == [],
          "P2.1: asking job, a file that comes out of git with other bytes than main's tree names: the step stops there, the code is not handed on, and nothing is asked")
    job = asked("commit-not-there", "0123456789abcdef0123456789abcdef01234567")
    check(job.outcome == (0, {"lookup": "none"}) and job.calls == [] and job.said is None and "the commit asked about could not be fetched" in job.summary_text, "asking job, the commit asked about is not in the repository: nothing is asked")
    job = asked("not-a-commit-id", "main")
    check(job.outcome == (0, {"lookup": "none"}) and job.calls == [] and job.said is None, "asking job, what is asked about is a name and not a commit's id: it can be fetched, it is not that commit, and nothing is asked")
    for label, spoil in (("one of the files was changed after it was taken", lambda code: (Path(code) / CODE_FILES[1]).write_bytes((Path(code) / CODE_FILES[1]).read_bytes() + b"\n")),
                         ("a module was put beside the files", lambda code: (Path(code) / "scripts" / "json.py").write_text(HOSTILE, encoding="utf-8")),
                         ("one of the files was replaced by a link", lambda code: ((Path(code) / CODE_FILES[2]).unlink(), os.symlink(str(hostile_modules / "json.py"), Path(code) / CODE_FILES[2]))),
                         ("one of the files was replaced by a link to a file with the very bytes main has", lambda code: ((Path(code) / CODE_FILES[2]).unlink(), os.symlink(str(ROOT / CODE_FILES[2]), Path(code) / CODE_FILES[2]))),
                         ("one of the files is gone", lambda code: (Path(code) / CODE_FILES[0]).unlink())):
        job = Job("spoiled-" + label.replace(" ", "-"), product)
        job.take()
        spoil(job.code)
        check(job.ask() == (0, {"lookup": "none"}) and job.calls == [] and job.said is None and not marker.exists() and "Not asked: the code of main is not at hand." in job.summary_text,
              f"P2.1: asking job, {label}: the code is held against main once more where it is used, and nothing is asked")
    job = Job("no-code-handed-on", product)
    check(job.ask() == (0, {"lookup": "none"}) and job.ask(CODE=str(job.workspace)) == (0, {"lookup": "none"}) and job.calls == [], "asking job, no directory, or one that is not the code's, is handed on: nothing is asked")

    # The shadow step. What the chain's nine jobs of this run reported comes from GitHub, here from a stand-in.
    def this_run(sha: str, environments, *, run_id: int = 7001, attempt: int = 1) -> dict:
        """GitHub's answers for the nine chain jobs of one attempt of one run: the jobs, their check runs and their notices."""
        jobs, answers = [], {}
        for index, name in enumerate(chain.REQUIRED_CHAIN_JOBS):
            job_id = run_id * 100 + index
            jobs.append({"id": job_id, "run_id": run_id, "head_sha": sha, "name": f"stage-b-slices / {name}", "run_attempt": attempt, "status": "completed", "conclusion": "success",
                         "created_at": "2026-12-30T10:00:00Z", "started_at": "2026-12-30T10:00:05Z", "completed_at": "2026-12-30T11:00:00Z", "steps": []})
            said = environments.get(name) if isinstance(environments, dict) else environments
            notes = [] if said is None else [{"title": authority.ENVIRONMENT_NOTICE_TITLE, "annotation_level": "notice", "message": said}]
            answers[f"repos/owner/repo/check-runs/{job_id}"] = {"id": job_id, "head_sha": sha, "name": f"stage-b-slices / {name}", "app": {"id": authority.ACTIONS_APP_ID}, "status": "completed",
                                                                "details_url": f"https://github.com/owner/repo/actions/runs/{run_id}/job/{job_id}", "output": {"annotations_count": len(notes)}}
            if notes:
                answers[f"repos/owner/repo/check-runs/{job_id}/annotations?per_page=100&page=1"] = notes
        answers[f"repos/owner/repo/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page=1"] = {"total_count": len(jobs), "jobs": jobs}
        return answers

    HERE, ELSEWHERE = "ubuntu24-py3.12.3", "ubuntu26-py3.12.16"

    def shadowed(case: str, lookup: str, rule: str, actual: str, asked_in: str = "", *, environments=HERE, take: bool = True, extra: dict | None = None, **more) -> Job:
        answers = Path(tmp) / f"answers-{case}.json"
        answers.write_text(json.dumps(this_run(product, environments)), encoding="utf-8")
        job = Job("shadow-" + case, product, extra={"GH_MAP": str(answers), **(extra or {})}, **more)
        if take:
            job.take()
        job.outcome = job.shadow(lookup, rule, actual, asked_in)
        return job

    v2 = " authority=run-history environment="
    for case, lookup, rule, actual, asked_in, more, expected, calls in (
        ("agree", "reusable", "", "success", HERE, {}, "agree lookup=reusable rule=- actual=success" + v2 + "same", 19),
        ("chain-ran-elsewhere", "reusable", "", "success", HERE, {"environments": ELSEWHERE}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "differs", 19),
        ("one-job-elsewhere", "reusable", "", "success", HERE, {"environments": {**{name: HERE for name in chain.REQUIRED_CHAIN_JOBS}, "stage-b-downstream-2": ELSEWHERE}}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", 19),
        ("one-job-without-a-report", "reusable", "", "success", HERE, {"environments": {**{name: HERE for name in chain.REQUIRED_CHAIN_JOBS}, "stage-b-midchain-2b": None}}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", None),
        ("no-reports", "reusable", "", "success", HERE, {"environments": None}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", None),
        ("image-nobody-named", "reusable", "", "success", "unknown-py3.12.3", {"environments": "unknown-py3.12.3"}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", None),
        ("no-askers-environment", "reusable", "", "success", "", {}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", 19),
        ("github-down", "reusable", "", "success", HERE, {"extra": {"GH_DOWN": "1"}}, "not-comparable lookup=reusable rule=- actual=success" + v2 + "unknown", None),
        ("disagree", "reusable", "", "failure", HERE, {}, "disagree lookup=reusable rule=- actual=failure" + v2 + "same", 19),
        ("disagree-elsewhere", "reusable", "", "failure", HERE, {"environments": ELSEWHERE}, "disagree lookup=reusable rule=- actual=failure" + v2 + "differs", 19),
        ("disagree-github-down", "reusable", "", "failure", HERE, {"extra": {"GH_DOWN": "1"}}, "disagree lookup=reusable rule=- actual=failure" + v2 + "unknown", None),
        ("run-not-finished", "reusable", "", "skipped", HERE, {}, "not-comparable lookup=reusable rule=- actual=skipped" + v2 + "-", 0),
        ("a-no", "not-reusable", "pending", "success", HERE, {}, "would-miss lookup=not-reusable rule=pending actual=success" + v2 + "-", 0),
        ("unreadable", "unreadable", "", "failure", HERE, {}, "would-miss lookup=unreadable rule=- actual=failure" + v2 + "-", 0),
        ("a-yes-with-a-rule", "reusable", "red", "failure", HERE, {}, "would-miss lookup=unreadable rule=- actual=failure" + v2 + "-", 0),
        ("a-no-without-a-rule", "not-reusable", "", "failure", HERE, {}, "would-miss lookup=unreadable rule=- actual=failure" + v2 + "-", 0),
        ("hostile-runner", "reusable", "", "success", HERE, {"hostile_workspace": True, "extra": {"PYTHONPATH": str(hostile_modules)}}, "agree lookup=reusable rule=- actual=success" + v2 + "same", 19),
    ):
        job = shadowed(case, lookup, rule, actual, asked_in, **more)
        code, outputs = job.outcome
        check(code == 0 and outputs == {} and job.notices == [f"::notice title={chain.SHADOW_NOTICE_TITLE}::{expected}"] and f'"outcome": "{expected.split(" ", 1)[0]}"' in job.summary_text and (calls is None or len(job.calls) == calls)
              and not marker.exists(),
              f"shadow step, {case}: one notice states the outcome, the summary shows the report, and the step is not red ({code}, {job.notices}, {len(job.calls)} calls)")
        check(("::warning title=Stage B chain shadow::run-history: " in job.stdout) == case.startswith("disagree") and job.stdout.count("::warning") == (1 if case.startswith("disagree") else 0),
              f"shadow step, {case}: the warning is for a yes next to a red chain only, and says which mechanism it is of")
        stated = chain.parse_shadow_statement(job.notices[0].split("::", 2)[2]) if job.notices else None
        check(stated is not None and stated["authority"] == "run-history" and chain.parse_shadow_notice(job.notices[0].split("::", 2)[2]) is None,
              f"shadow step, {case}: the notice is a line of the run-history authority, read back as that and not as a line of the record mechanism")
    agreed = Path(tmp) / "runner-shadow-agree" / "stage-b-chain-shadow.json"
    report = json.loads(agreed.read_text(encoding="utf-8"))
    check((report["asked_in"], report["ran_in"], report["ran_in_why"], report["environment"]) == (HERE, HERE, "one environment", "same"), "P2.2: the report names the environment asked for and the one the chain's nine jobs reported")
    for actual in chain.ACTUAL_RESULTS:
        for lookup in ("none", ""):
            job = shadowed(f"not-asked-{lookup or 'nothing'}-{actual}", lookup, "", actual, take=False)
            line = chain.shadow_notice(authority.shadow(lookup, "", actual))
            check(job.outcome == (0, {}) and job.notices == [f"::notice title={chain.SHADOW_NOTICE_TITLE}::{line}"] and job.calls == [] and "::warning" not in job.stdout and job.code == "",
                  f"shadow step, nothing asked ({lookup or 'no word'}), the chain ended {actual}: the one line written without code is the line the tool writes for it, and GitHub is not asked")
    job = shadowed("no-result", "reusable", "", "", HERE)
    check(job.outcome[0] == 0 and job.notices == [] and "::warning" not in job.stdout, "shadow step, a chain without a result: nothing is stated, and the step is not red")
    job = shadowed("not-asked-no-result", "none", "", "", take=False)
    check(job.outcome == (0, {}) and job.notices == [] and job.calls == [], "shadow step, nothing asked and a chain without a result: nothing is stated")
    job = shadowed("yes-without-code", "reusable", "", "success", HERE, take=False)
    check(job.outcome == (0, {}) and job.notices == [] and job.calls == [] and "No report: the code of main is not at hand." in job.summary_text, "P2.1: shadow step, a yes to report and no code of main at hand: no report is made, and the step is not red")
    job = shadowed("yes-main-without-tool", "reusable", "", "failure", HERE, main=main_before_the_tool)
    check(job.outcome == (0, {}) and job.notices == [] and job.calls == [], "shadow step, main does not have the tool: no report is made")
    for label, spoil in (("one of the files was changed after it was taken", lambda code: (Path(code) / CODE_FILES[0]).write_bytes((Path(code) / CODE_FILES[0]).read_bytes() + b"\n")),
                         ("a module was put beside the files", lambda code: (Path(code) / "scripts" / "platform.py").write_text(HOSTILE, encoding="utf-8"))):
        answers = Path(tmp) / f"answers-spoiled-{label[:6].strip()}.json"
        answers.write_text(json.dumps(this_run(product, HERE)), encoding="utf-8")
        job = Job("shadow-spoiled-" + label.replace(" ", "-"), product, extra={"GH_MAP": str(answers)})
        job.take()
        spoil(job.code)
        check(job.shadow("reusable", "", "success", HERE) == (0, {}) and job.notices == [] and job.calls == [] and not marker.exists(), f"P2.1: shadow step, {label}: no report is made, and GitHub is not asked")
    check(not marker.exists(), "P2.1: in all of the above, no line of a candidate's file, of a module in the workspace or of one on the Python path ran")

    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "shadow-notice", "--report", str(agreed)], capture_output=True, text=True)
    check(proc.returncode == 0 and proc.stdout == "::notice title=stage-b-chain-shadow::agree lookup=reusable rule=- actual=success authority=run-history environment=same\n", "CLI: shadow-notice prints the workflow command and nothing else")
    record_report = Path(tmp) / "record-report.json"
    record_report.write_text(json.dumps({"outcome": "agree", "lookup": "reusable", "actual": "success", "rule": None, "ok": True, "source": None}), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "shadow-notice", "--report", str(record_report)], capture_output=True, text=True)
    check(proc.returncode == 0 and proc.stdout == "::notice title=stage-b-chain-shadow::agree lookup=reusable rule=- actual=success\n", "CLI: a report that names no authority is written as the record mechanism wrote it")
    # P2.3: the two mechanisms' lines are never read as each other.
    good = {"outcome": "agree", "lookup": "reusable", "actual": "success", "rule": None, "authority": "run-history", "environment": "same"}
    for label, bad in (
        ("agree where the chain ran elsewhere", {**good, "environment": "differs"}), ("agree where the chain's environment is not known", {**good, "environment": "unknown"}), ("agree with no word on the environment", {**good, "environment": None}),
        ("agree next to a red chain", {**good, "actual": "failure"}), ("not-comparable for a green chain in the asker's environment", {**good, "outcome": "not-comparable"}),
        ("disagree with no word on the environment", {**good, "outcome": "disagree", "actual": "failure", "environment": None}), ("would-miss with a word on the environment", {**good, "outcome": "would-miss", "lookup": "none"}),
        ("a chain that did not finish with a word on the environment", {**good, "outcome": "not-comparable", "actual": "skipped"}), ("an environment word that is not one", {**good, "environment": "probably"}),
        ("the record mechanism named as authority", {**good, "authority": "record", "environment": None}), ("an authority that is not one", {**good, "authority": "cache"}), ("no authority's name", {**good, "authority": None}),
        ("a no without a rule", {**good, "outcome": "would-miss", "lookup": "not-reusable", "environment": None}),
    ):
        check(refuses(lambda bad=bad: chain.shadow_notice(bad), "shadow report"), f"run-history notice: {label} is not written")
    for label, bad in (
        ("agree where the chain ran elsewhere", "agree lookup=reusable rule=- actual=success authority=run-history environment=differs"), ("agree with no word on the environment", "agree lookup=reusable rule=- actual=success authority=run-history environment=-"),
        ("the record mechanism named", "agree lookup=reusable rule=- actual=success authority=record environment=-"), ("no environment", "agree lookup=reusable rule=- actual=success authority=run-history"),
        ("text after", "agree lookup=reusable rule=- actual=success authority=run-history environment=same x"), ("a trailing newline", "agree lookup=reusable rule=- actual=success authority=run-history environment=same\n"),
        ("would-miss with an environment", "would-miss lookup=none rule=- actual=success authority=run-history environment=same"), ("disagree next to a green chain", "disagree lookup=reusable rule=- actual=success authority=run-history environment=same"),
        ("not text", 7), ("nothing", ""),
    ):
        check(chain.parse_shadow_statement(bad) is None, f"run-history notice: {label} is not read as a statement")
    old_line = "agree lookup=reusable rule=- actual=success"
    check(chain.parse_shadow_statement(old_line) == {"outcome": "agree", "lookup": "reusable", "rule": None, "actual": "success", "authority": "record", "environment": None}
          and chain.parse_shadow_statement(old_line + v2 + "same")["authority"] == "run-history" and chain.SHADOW_AUTHORITIES == ("record", "run-history") and chain.SHADOW_ENVIRONMENTS == ("same", "differs", "unknown"),
          "P2.3: a line without an authority is the record mechanism's and is read as that; a line that names the run-history authority is read as that; the words are pinned")
    for label, content in (("a missing file", None), ("an empty file", ""), ("a report that does not hang together", json.dumps({"outcome": "agree", "lookup": "none", "actual": "success", "rule": None}))):
        target = Path(tmp) / "bad-shadow-report.json"
        target.unlink(missing_ok=True)
        if content is not None:
            target.write_text(content, encoding="utf-8")
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "shadow-notice", "--report", str(target)], capture_output=True, text=True)
        check(proc.returncode == 2 and "::" not in proc.stdout, f"CLI: shadow-notice for {label} exits 2 and writes no notice")

# --- the required jobs are the workflow's jobs ----------------------------------------
# Read as code: a commented-out line must not satisfy a pin.
workflow = code_of(ROOT / ".github" / "workflows" / "_stage_b_slices.yml")
shards = re.findall(r"^          - name: ([a-z0-9-]+)\n            slice: (midchain|downstream)$", workflow, flags=re.MULTILINE)
check("  stage-b-admission:\n    name: stage-b-admission\n" in workflow, "the workflow has the admission job under its pinned name")
check("    name: stage-b-${{ matrix.name }}\n" in workflow, "shard jobs are named stage-b-<matrix name>")
check(len(shards) == 8, "the workflow matrix has eight shards")
check(("stage-b-admission", *(f"stage-b-{name}" for name, _ in shards)) == chain.REQUIRED_CHAIN_JOBS, "REQUIRED_CHAIN_JOBS is exactly the workflow's chain jobs, in order")
check(len(set(chain.REQUIRED_CHAIN_JOBS)) == len(chain.REQUIRED_CHAIN_JOBS), "no chain job is listed twice")
check(chain.VERDICT_KEYS[-1] == "verdict_sha256" and len(set(chain.VERDICT_KEYS)) == 12, "the verdict key set is pinned")
check(chain.DEFAULT_MAX_AGE_DAYS == 14 and chain.CLOCK_SKEW == timedelta(minutes=5), "the default age limit and clock skew are pinned")

# `--all-jobs` rests on this: the called workflow has the chain jobs and nothing else,
# so its result is `success` only when every one of them succeeded.
job_ids = re.findall(r"^  ([a-z0-9-]+):\n", workflow.split("\njobs:\n", 1)[1], flags=re.MULTILINE)
check(job_ids == ["stage-b-admission", "stage-b-shard"], "the called workflow has exactly the admission job and the shard matrix")
check("continue-on-error" not in workflow, "no chain job may fail without failing the called workflow")
check("      fail-fast: false\n" in workflow, "every shard runs to its own conclusion")

# --- 6. the shadow job and the asking job gate nothing (ADR-SYS-005 D15.16) -----------------
caller = code_of(ROOT / ".github" / "workflows" / "exact-head-qualification.yml")
job_names = re.findall(r"^  ([a-z0-9-]+):$", caller.split("\njobs:\n", 1)[1], flags=re.MULTILINE)


def job_text(name: str) -> str:
    """One job of the calling workflow: from the line after its name to the next job."""
    return re.split(r"\n  [a-z0-9-]+:\n", caller.split(f"\n  {name}:\n", 1)[1], maxsplit=1)[0] + "\n"


def needs_of(name: str) -> list[str]:
    found = re.search(r"^    needs: \[(.*)\]$", job_text(name), flags=re.MULTILINE)
    return found.group(1).split(", ") if found else []


check(job_names == ["exact-head-core", "release-class", "stage-b-slices", "stage-b-authority", "stage-b-verdict", "stage-b-chain-shadow", "legacy-merge-tree-equivalence"],
      "the caller has one asking job and one shadow job, and no job this test does not know")
check(not re.search(r"^    needs: (?!\[)", caller, flags=re.MULTILINE), "every needs in the caller is written as a list this test can read")
shadow_job, verdict_job, asking_job, slices_job = (job_text(name) for name in ("stage-b-chain-shadow", "stage-b-verdict", "stage-b-authority", "stage-b-slices"))
check(needs_of("stage-b-verdict") == ["release-class", "stage-b-slices"] and "shadow" not in verdict_job and "authority" not in verdict_job, "the required check depends on neither the shadow job nor the asking job")
check(needs_of("stage-b-slices") == ["release-class"] and "authority" not in slices_job and "shadow" not in slices_job, "D15.16: the chain neither waits for the asking job nor reads anything from it: the answer decides nothing")
check([name for name in job_names if "stage-b-chain-shadow" in needs_of(name)] == [] and "needs.stage-b-chain-shadow" not in caller, "no job waits for the shadow job or reads its result")
check([name for name in job_names if "stage-b-authority" in needs_of(name)] == ["stage-b-chain-shadow"] and all("needs.stage-b-authority" not in job_text(name) for name in job_names if name != "stage-b-chain-shadow"),
      "D15.16: only the shadow job waits for the asking job, and only it reads what the asking job said")
check(needs_of("stage-b-chain-shadow") == ["stage-b-authority", "stage-b-slices"], "the shadow job waits for the question and for the chain, and for nothing else")
check("needs.stage-b-slices.result == 'success' || needs.stage-b-slices.result == 'failure'" in shadow_job, "the shadow job only runs next to a chain that finished")


# Review 6542977432, P2.3: nothing in these jobs may make the run red, a hang included.
def gates_nothing(name: str, body: str, count: int) -> list[str]:
    head = body.split("\n    steps:\n", 1)[0]
    steps = [step.removeprefix("      - ") for step in re.split(r"\n      - ", body.split("\n    steps:\n", 1)[1])]
    limits = [re.findall(r"^        timeout-minutes: (\d+)$", step, flags=re.MULTILINE) for step in steps]
    job_limit = re.findall(r"^    timeout-minutes: (\d+)$", head, flags=re.MULTILINE)
    check(len(steps) == count and all("\n        continue-on-error: true\n" in "\n" + step for step in steps), f"every one of the {count} steps of {name} carries continue-on-error")
    check("exit 1" not in body, f"{name} has no explicit failure")
    check(all(len(limit) == 1 for limit in limits), f"every step of {name} has its own time limit, so a hang ends as a failed step and the job goes on")
    check(len(job_limit) == 1 and sum(int(limit[0]) for limit in limits if limit) < int(job_limit[0]) <= 30,
          f"the limit of {name} is longer than its steps' together, so it is never the limit that ends the job ({limits}, {job_limit})")
    check("\n    continue-on-error: true\n" in "\n" + head, f"{name} itself carries continue-on-error: what no step can catch does not make the run red")
    return steps


shadow_steps = gates_nothing("the shadow job", shadow_job, 3)
asking_steps = gates_nothing("the asking job", asking_job, 3)
ask_step, shadow_step = asking_steps[2], shadow_steps[2]

# Review 6579505844, P2.1: who may read runs and checks, and where the token is.
READS = "    permissions:\n      contents: read\n      actions: read\n      checks: read\n"
check("\npermissions:\n  contents: read\n" in caller and caller.count("permissions:") == 3 and READS + "    outputs:\n" in asking_job and READS + "    env:\n" in shadow_job
      and caller.count("actions: read") == 2 and caller.count("checks: read") == 2 and ": write" not in caller,
      "P2.1: the calling workflow grants contents: read; the asking job and the shadow job, and no other job, may also read Actions and checks; nothing may be written")
check("\npermissions:\n  contents: read\n" in workflow and workflow.count("permissions:") == 1 and "actions: " not in workflow and "checks: " not in workflow and "github.token" not in workflow and "GH_TOKEN" not in workflow,
      "the called workflow, where the candidate's tests run, has contents: read and no token in any step")
check(caller.count("github.token") == 2 and all(step.count("          GH_TOKEN: ${{ github.token }}\n") == 1 for step in (ask_step, shadow_step)) and "secrets." not in asking_job + shadow_job
      and all("GH_TOKEN" not in step and "github.token" not in step for step in asking_steps[:2] + shadow_steps[:2]),
      "P2.1: the token is handed to the asking step and to the reporting step, and to no other step of either job")
check("actions/checkout" not in asking_job + shadow_job and "persist-credentials" not in asking_job + shadow_job,
      "P2.1: neither job has a checkout: no candidate file is written to the runner, and no action stores the job's token in a git configuration")
check(all(step.startswith("uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0") and '          python-version: "3.12"\n          token: ""\n' in step + "\n" for step in (asking_steps[0], shadow_steps[0]))
      and (asking_job + shadow_job).count("uses: ") == 2,
      "P2.1: the one action in each job is setup-python, at its pin, and it is given no token")
check([step.split("\n", 1)[0].split("@", 1)[0].strip() for step in asking_steps] == ["uses: actions/setup-python", "name: Take the code of main", "name: Ask the run history"]
      and [step.split("\n", 1)[0].split("@", 1)[0].strip() for step in shadow_steps] == ["uses: actions/setup-python", "name: Take the code of main", "name: Shadow comparison"],
      "each job is the runner's Python, the taking of main's code, and its one step with the token, in that order")

# P2.1: the code that runs is main's, out of main's git objects, and it is all the code there is.
take_step = asking_steps[1]
check(take_step == shadow_steps[1] and "env:" not in take_step and "python" not in take_step and "${{" not in take_step, "P2.1: both jobs take main's code with the same step, word for word; it has no token, no expression and runs no Python")
check('          work="$(mktemp -d "$RUNNER_TEMP/stage-b-authority.XXXXXX")"\n          cd "$work"\n          git init --quiet .\n          git remote add origin "$GITHUB_SERVER_URL/$GITHUB_REPOSITORY"\n' in take_step,
      "P2.1: the code goes into a new, empty directory of its own, with a git repository made there")
check("          git fetch --quiet --no-tags --filter=blob:none origin '+refs/heads/main:refs/remotes/origin/main'\n" in take_step and "--depth" not in asking_job + shadow_job and authority.MAIN_REF == "refs/remotes/origin/main",
      "main's history is fetched whole, as commits and trees without file contents, into the ref the tool reads; nothing is fetched to a depth")
listed = re.search(r"^          for path in (.*); do$", take_step, flags=re.MULTILINE)
import ast  # noqa: E402


def imported_by(relative: str) -> set[str]:
    """The top-level modules one file of scripts/ imports."""
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    return {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names} | {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module and node.level == 0}


closure, queue = set(), ["scripts/stage_b_authority.py"]
while queue:
    relative = queue.pop()
    if relative in closure:
        continue
    closure.add(relative)
    queue.extend(f"scripts/{module}.py" for module in imported_by(relative) if (ROOT / "scripts" / f"{module}.py").is_file())
outside = sorted({module for relative in closure for module in imported_by(relative)} - set(sys.stdlib_module_names) - {Path(relative).stem for relative in closure})
check(listed is not None and sorted(listed.group(1).split()) == sorted(closure) == sorted(("scripts/stage_b_authority.py", "scripts/stage_b_chain.py", "scripts/release_fingerprint.py")) and outside == [],
      f"P2.1: the files taken from main are the tool and everything it imports from scripts/, and nothing in them imports anything else but the standard library ({outside})")
check('            entry="$(git ls-tree "$main" -- "$path")"\n' in take_step and '[ "$entry" != "100644 blob $oid"$\'\\t\'"$path" ] && [ "$entry" != "100755 blob $oid"$\'\\t\'"$path" ]' in take_step
      and '            git cat-file blob "$oid" > "$path"\n            test "$(git hash-object --no-filters "$path")" = "$oid"\n' in take_step and take_step.index("exit 0") < take_step.index("git cat-file blob") < take_step.index('echo "dir=$work"'),
      "P2.1: each file must be a plain file in main's tree; it is written from main's object, and its bytes must hash to the id main's tree names before the directory is handed on")
HELD = '''          ready=false
          if [ -n "$CODE" ] && [ -d "$CODE/.git" ] && [ "$(ls -A "$CODE/scripts" 2> /dev/null | sort | tr '\\n' ' ')" = "release_fingerprint.py stage_b_authority.py stage_b_chain.py " ]; then
            ready=true
            for path in scripts/stage_b_authority.py scripts/stage_b_chain.py scripts/release_fingerprint.py; do
              if [ -L "$CODE/$path" ] || [ "$(git -C "$CODE" hash-object --no-filters "$path")" != "$(git -C "$CODE" rev-parse --verify --quiet "refs/remotes/origin/main:$path")" ]; then
                ready=false
              fi
            done
          fi
          if [ "$ready" != "true" ]; then
'''
check(ask_step.count(HELD) == 1 and shadow_step.count(HELD) == 1 and ask_step.index(HELD) < ask_step.index("python3") and shadow_step.index(HELD) < shadow_step.index("python3")
      and all("          CODE: ${{ steps.code.outputs.dir }}\n" in step for step in (ask_step, shadow_step)) and "        id: code\n" in take_step,
      "P2.1: where the code is used it is held against main once more, the same way in both jobs and before the first line of Python: three plain files, nothing beside them, each the bytes main's tip has")
pythons = re.findall(r"python3[^\n]*", asking_job + shadow_job)
check(len(pythons) == 4 and all(call.startswith("python3 -I ") for call in pythons) and sum(call.startswith("python3 -I -B scripts/") for call in pythons) == 3 and "python " not in asking_job + shadow_job,
      f"P2.1: every Python in the two jobs runs isolated (-I): the working directory and the environment add no module; the three that run a file run main's, and write no bytecode beside it ({pythons})")
check(ask_step.index('          cd "$CODE"\n') < ask_step.index('git fetch --quiet --no-tags --filter=blob:none origin "$EXPECTED_SHA"') < ask_step.index("python3")
      and 'if ! git fetch --quiet --no-tags --filter=blob:none origin "$EXPECTED_SHA" || [ "$(git rev-parse --verify --quiet "$EXPECTED_SHA^{commit}")" != "$EXPECTED_SHA" ]; then' in ask_step
      and "checkout" not in ask_step and "git show" not in ask_step and "git archive" not in ask_step,
      "P2.1: the commit asked about is fetched as git objects into the code's own repository and must be that commit; nothing of it is checked out or written out")
key = "${ImageOS:-}-py$(python3 -I -c 'import platform; print(platform.python_version())')"
check(ask_step.count(key) == 1 and caller.count(key) == 1 and workflow.count(key) == 2 and "ImageOS:-unknown" not in caller + workflow,
      "P2.2: the asking job names its environment with the very expression the chain jobs report theirs with, and none of them has a word to fall back on for an image that is not known")
check("    runs-on: ubuntu-latest\n" in asking_job and workflow.count("    runs-on: ubuntu-latest\n") == 2 and '          python-version: "3.12"\n' in asking_job and workflow.count('          python-version: "3.12"\n') == 2,
      "the asking job runs on the runner image and the Python the chain jobs run on, so the environment it asks for is the one the chain is to run in")
check('          timeout 420 python3 -I -B scripts/stage_b_authority.py ask "$EXPECTED_SHA" --environment="$environment" --outputs "$GITHUB_OUTPUT" > "$RUNNER_TEMP/stage-b-authority.json" || {\n' in ask_step
      and 'echo "lookup=unreadable" >> "$GITHUB_OUTPUT"' in ask_step and ask_step.count("scripts/stage_b_authority.py") == 2 and ask_step.count("python3") == 2,
      "the question is the tool's ask, about the qualified commit; a tool that gives no answer is unreadable, and the step is not red")
check(420 < 60 * int(re.search(r"^        timeout-minutes: (\d+)$", ask_step, flags=re.MULTILINE).group(1)) and 240 < 60 * int(re.search(r"^        timeout-minutes: (\d+)$", shadow_step, flags=re.MULTILINE).group(1)),
      "the question and the report are each bounded below their step's own limit, so one that hangs is an answer that did not come, not a step that said nothing")
check("    outputs:\n      lookup: ${{ steps.ask.outputs.lookup }}\n      rule: ${{ steps.ask.outputs.rule }}\n      environment: ${{ steps.ask.outputs.environment }}\n" in asking_job and "        id: ask\n" in ask_step
      and "      LOOKUP: ${{ needs.stage-b-authority.outputs.lookup }}\n      RULE: ${{ needs.stage-b-authority.outputs.rule }}\n      ASKED_IN: ${{ needs.stage-b-authority.outputs.environment }}\n" in shadow_job
      and "outputs." not in slices_job.replace("needs.release-class.outputs.docs_only", ""),
      "P2.2: what the asking job says reaches the shadow job as two words and the environment it asked for, through that job's own outputs, and reaches the chain not at all")

# D15.6: each chain job says which environment it ran in, where the tool reads it.
notice_step = ("      - name: Report the environment of this job\n        shell: bash\n        run: echo \"::notice title=" + authority.ENVIRONMENT_NOTICE_TITLE + "::" + key + "\"\n")
admission_job, shard_job = workflow.split("\n  stage-b-shard:\n", 1)
check(admission_job.count(notice_step) == 1 and shard_job.count(notice_step) == 1 and workflow.count("::notice") == 2 and authority.ENVIRONMENT_NOTICE_TITLE == "stage-b-environment",
      "D15.6: the admission job and the shard job each report their environment in one notice, under the title the tool reads; the chain writes no other notice")
for label, body in (("the admission job", admission_job), ("a shard", shard_job)):
    ahead = body.split(notice_step, 1)[0]
    check(ahead.rstrip().endswith('python-version: "3.12"') and ahead.count("\n      - ") == 3 and "if:" not in ahead.split("\n    steps:\n", 1)[1],
          f"D15.6: {label} reports right after the checkout, its check and the runner's Python: before the cache, and under no condition")


# Review 6542977432, P2.2: the conditions are evaluated, not read. A small
# evaluator for the part of GitHub's expression language these conditions use:
# strings, context values, == and !=, &&, ||, !, parentheses and cancelled().
def evaluate(expression: str, context: dict[str, str], *, cancelled: bool = False):
    tokens = re.findall(r"\s*(&&|\|\||==|!=|!|\(|\)|'[^']*'|[A-Za-z_][\w.-]*)", expression)
    if "".join(tokens) != re.sub(r"\s+", "", expression):
        raise ValueError(f"cannot read the expression: {expression!r}")
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else None

    def take(expected=None):
        nonlocal position
        token = peek()
        if token is None or (expected is not None and token != expected):
            raise ValueError(f"unexpected {token!r} in {expression!r}")
        position += 1
        return token

    def atom():
        token = take()
        if token == "(":
            value = either()
            take(")")
            return value
        if token.startswith("'"):
            return token[1:-1]
        if token == "cancelled":
            take("(")
            take(")")
            return cancelled
        if token not in context:
            raise ValueError(f"unknown value {token!r} in {expression!r}")
        return context[token]

    def unary():
        if peek() == "!":
            take()
            return not unary()
        return atom()

    def compare():
        left = unary()
        if peek() in ("==", "!="):
            operator = take()
            right = unary()
            return (left == right) if operator == "==" else (left != right)
        return left

    def both():
        value = compare()
        while peek() == "&&":
            take()
            right = compare()
            value = value and right
        return value

    def either():
        value = both()
        while peek() == "||":
            take()
            right = both()
            value = value or right
        return value

    result = either()
    if peek() is not None:
        raise ValueError(f"trailing {peek()!r} in {expression!r}")
    return bool(result)


check(evaluate("a == 'x' && (b != 'y' || !cancelled())", {"a": "x", "b": "y"}) and not evaluate("a == 'x' && (b != 'y' || !cancelled())", {"a": "x", "b": "y"}, cancelled=True)
      and not evaluate("a == 'x' || b == 'x' && a == 'z'", {"a": "y", "b": "x"}) and evaluate("(a == 'x' || b == 'x') && a == 'y'", {"a": "y", "b": "x"}),
      "the evaluator reads comparisons, && before ||, parentheses and cancelled()")
check('--sha "$EXPECTED_SHA" > "$RUNNER_TEMP/stage-b-chain-shadow.json" || status=$?\n' in shadow_job and "          status=0\n" in shadow_job, "exit 3 does not end the comparison step before it has reported (the runner's bash has -e)")
check('--actual="$ACTUAL"' in shadow_job and "      ACTUAL: ${{ needs.stage-b-slices.result == 'failure' && needs.stage-b-slices.outputs.admission_prefix == 'failure' && 'skipped' || needs.stage-b-slices.result }}\n" in shadow_job, "the comparison is against the chain's result; a red admission prefix is not held against a chain verdict")
check("    outputs:\n      admission_prefix:\n" in workflow and "        value: ${{ jobs.stage-b-admission.outputs.prefix }}\n" in workflow and "    outputs:\n      prefix: ${{ steps.admission_prefix.outcome }}\n" in workflow, "the called workflow reports the outcome of the admission prefix step")
prefix_step = workflow.split("      - name: Run Stage-B admission prefix\n", 1)[1].split("\n\n", 1)[0]
chain_step = workflow.split("      - name: Run Stage-B admission chain and publish canonical cache root\n", 1)[1].split("\n\n", 1)[0]
check("        id: admission_prefix\n" in prefix_step and "          MODELRIG_STAGE_B_PART: prefix\n" in prefix_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in prefix_step and "CACHE_ROOT" not in prefix_step, "the prefix step runs the prefix part of the admission slice and publishes nothing")
check("          MODELRIG_STAGE_B_PART: chain\n" in chain_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in chain_step and "MODELRIG_STAGE_B_CACHE_ROOT: ${{ runner.temp }}/modelrig-stage-b-cache\n" in chain_step, "the chain step runs the chain part and publishes the cache root")
check(workflow.index("Run Stage-B admission prefix") < workflow.index("Run Stage-B admission chain"), "the prefix runs before the chain")
check(workflow.count("MODELRIG_STAGE_B_PART:") == 2 and all("        if: steps.stage_b_shared_cache.outputs.cache-hit != 'true'\n" in step for step in (prefix_step, chain_step)), "both parts run under the same condition as the undivided slice did, and no shard sets a part")
# Which jobs run on which event is worked out from each job's own condition, with the evaluator: a condition
# written over several lines is one condition (29/12: a test that read only the line after a job's name took
# release-class for a push job).
def job_condition(name: str) -> str | None:
    """The ``if:`` of a job of the calling workflow as one line, or None when it has none."""
    body = re.split(r"\n  [a-z0-9-]+:\n", caller.split(f"\n  {name}:\n", 1)[1], maxsplit=1)[0]
    found = re.search(r"^    if: (.*)$", body, flags=re.MULTILINE)
    if found is None:
        return None
    if found.group(1).strip() not in (">-", ">"):
        return found.group(1).strip()
    lines = []
    for line in body[found.end():].split("\n")[1:]:
        if not (line.startswith("      ") and line.strip()):
            break
        lines.append(line.strip())
    return " ".join(lines)


check(all(job_condition(name) is not None for name in job_names), "every job of the calling workflow has a condition this test can read")
asking_if, slices_if = job_condition("stage-b-authority"), job_condition("stage-b-slices")
check(asking_if == slices_if, "D15.16: the asking job runs under the condition of the chain, word for word")
for label, event, runs in (
    ("a push to main", {"github.event_name": "push", "github.event.action": "", "github.event.pull_request.draft": "", "needs.release-class.outputs.docs_only": ""}, True),
    ("a dispatch", {"github.event_name": "workflow_dispatch", "github.event.action": "", "github.event.pull_request.draft": "", "needs.release-class.outputs.docs_only": ""}, True),
    ("a pull request that is ready", {"github.event_name": "pull_request", "github.event.action": "synchronize", "github.event.pull_request.draft": "false", "needs.release-class.outputs.docs_only": "false"}, True),
    ("a draft", {"github.event_name": "pull_request", "github.event.action": "synchronize", "github.event.pull_request.draft": "true", "needs.release-class.outputs.docs_only": "false"}, False),
    ("a pull request of documentation only", {"github.event_name": "pull_request", "github.event.action": "opened", "github.event.pull_request.draft": "false", "needs.release-class.outputs.docs_only": "true"}, False),
    ("a pull request that was closed", {"github.event_name": "pull_request", "github.event.action": "closed", "github.event.pull_request.draft": "false", "needs.release-class.outputs.docs_only": "false"}, False),
    ("a merge group", {"github.event_name": "merge_group", "github.event.action": "checks_requested", "github.event.pull_request.draft": "", "needs.release-class.outputs.docs_only": "false"}, True),
    ("a merge group of documentation only", {"github.event_name": "merge_group", "github.event.action": "checks_requested", "github.event.pull_request.draft": "", "needs.release-class.outputs.docs_only": "true"}, False),
):
    context = {**event, "true": "true"}
    check(evaluate(asking_if, context) is runs and evaluate(slices_if, context) is runs and not evaluate(asking_if, context, cancelled=True),
          f"D15.16: {label}: the question is asked exactly when the chain runs ({'both' if runs else 'neither'}), and never in a cancelled run")
shadow_head = shadow_job.split("\n    steps:\n", 1)[0]
shadow_if = " ".join(line.strip() for line in shadow_head.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0].split("\n") if line.strip())
RESULTS = ("success", "failure", "cancelled", "skipped")
check(all(evaluate(shadow_if, {"needs.stage-b-slices.result": result}) == (result in ("success", "failure")) for result in RESULTS)
      and not any(evaluate(shadow_if, {"needs.stage-b-slices.result": result}, cancelled=True) for result in RESULTS) and "stage-b-authority" not in shadow_if,
      "the shadow job runs next to a chain that ended green or red, whatever the asking job ended as, and not in a cancelled run")
check(all(word not in caller for word in ("verdict-create", "verdict-verify", "--allowed-ref", "modelrig-stage-b-chain-verdict", "actions/cache/save", "actions/cache/restore"))
      and "cache" not in shadow_job and "cache" not in asking_job and "mint" not in caller.lower(),
      "D15.1: nothing is minted, stored or looked up in the calling workflow: there is no record")
check("actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in workflow, "the Stage B workflow's own cache action keeps its pin")


# ADR-SYS-005 D4: every chain process runs in a directory that holds the listed files only.
materialize_line = '        run: python3 scripts/stage_b_chain.py materialize --dest "$RUNNER_TEMP/modelrig-stage-b-chain" "$EXPECTED_SHA"\n'
thin_dir = "        working-directory: ${{ runner.temp }}/modelrig-stage-b-chain\n"
shard_step = workflow.split("      - name: Run bounded Stage-B shard\n", 1)[1]
check(workflow.count(materialize_line) == 2 and workflow.count(thin_dir) == 2, "admission and shards each materialize the chain inputs and run the chain there")
check(thin_dir in chain_step and thin_dir in shard_step and "working-directory" not in prefix_step, "the chain step and the shard step run in the materialized directory; the prefix runs in the checkout")
check(workflow.index(materialize_line) < workflow.index("Run Stage-B admission chain") and workflow.rindex(materialize_line) < workflow.index("Run bounded Stage-B shard"), "the inputs are materialized before the chain starts")
check(workflow.count("          EXPECTED_SHA: ${{ inputs.head_sha }}\n") >= 4, "the materialized commit is the qualified head")

# --- 9. the shadow job states its outcome where it can be counted ---------------------
notice_call = '          python3 -I -B scripts/stage_b_chain.py shadow-notice --report "$RUNNER_TEMP/stage-b-chain-shadow.json" || true\n'
shadow_call = ('          timeout 240 python3 -I -B scripts/stage_b_authority.py shadow --lookup="$LOOKUP" --rule="$RULE" --actual="$ACTUAL" --asked-in="$ASKED_IN" --run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT" '
               '--sha "$EXPECTED_SHA" > "$RUNNER_TEMP/stage-b-chain-shadow.json" || status=$?\n')
check(shadow_step.count("shadow-notice") == 1 and notice_call in shadow_step and caller.count("shadow-notice") == 1 and shadow_call in shadow_step and "          status=0\n" in shadow_step
      and shadow_step.index(shadow_call) < shadow_step.index("shadow-notice") < shadow_step.index('if [ "$status" = "3" ]; then'),
      "the shadow step compares, with this run and its commit named so the chain's own reports can be read (P2.2), writes one notice after that and before the warning; exit 3 does not end the step, and a notice that cannot be written does not either")
by_hand = '                echo "::notice title=stage-b-chain-shadow::would-miss lookup=none rule=- actual=$ACTUAL authority=run-history environment=-"\n'
check(shadow_step.count("::notice") == 1 and by_hand in shadow_step and '          if [ -z "$LOOKUP" ] || [ "$LOOKUP" = "none" ]; then\n' in shadow_step and "              success|failure|cancelled|skipped)\n" in shadow_step
      and shadow_step.index(by_hand) < shadow_step.index("            exit 0\n") < shadow_step.index(HELD) and "python" not in shadow_step[:shadow_step.index(HELD)],
      "when nothing was asked the one line that says so is written by the step itself, for a result GitHub gives and no other, and the step ends there: before any code is used")
check('echo "::warning title=Stage B chain shadow::run-history: ' in shadow_step and shadow_step.count("::warning") == 1, "P2.3: the warning says which mechanism it is of, so a disagreement without a readable notice is still counted where it belongs")
check(chain.SHADOW_NOTICE_TITLE == "stage-b-chain-shadow" and chain.SHADOW_OUTCOMES == ("agree", "disagree", "would-miss", "not-comparable")
      and chain.SHADOW_LOOKUPS == ("reusable", "not-reusable", "none", "unreadable"), "the notice's title and words are pinned")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
