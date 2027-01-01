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
    for relative in ("devcontrol/core.py", "scripts/stage_b_chain.py", "scripts/release_fingerprint.py", ".github/workflows/_stage_b_slices.yml", ".github/workflows/exact-head-qualification.yml", "android/App.kt"):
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
    for name in ("stage_b_chain.py", "release_fingerprint.py"):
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
    shadow_script = Path(tmp) / "shadow.sh"
    shadow_script.write_text(step_script("Shadow comparison", caller_text), encoding="utf-8")
    for case, kwargs, actual, expected, lookup in (
        ("agree", dict(sha=same_inputs, verdict_file=fresh), "success", "agree lookup=reusable rule=- actual=success", "reusable"),
        ("disagree", dict(sha=same_inputs, verdict_file=fresh), "failure", "disagree lookup=reusable rule=- actual=failure", "reusable"),
        ("nothing-stored", dict(sha=same_inputs), "success", "would-miss lookup=none rule=- actual=success", "none"),
        ("other-inputs", dict(sha=other_inputs, verdict_file=fresh), "success", "would-miss lookup=not-reusable rule=fingerprint actual=success", "not-reusable"),
        ("run-not-finished", dict(sha=same_inputs, verdict_file=fresh), "skipped", "not-comparable lookup=reusable rule=- actual=skipped", "reusable"),
        ("unreadable", dict(sha=same_inputs, verdict_file=garbage), "failure", "would-miss lookup=unreadable rule=- actual=failure", "unreadable"),
    ):
        code, outputs, summary = run_step(shadow_script, f"shadow-{case}", extra={"ACTUAL": actual}, **kwargs)
        notices = [line for line in run_step.stdout.splitlines() if line.startswith("::notice")]
        check(code == 0 and outputs == {"lookup": lookup} and notices == [f"::notice title={chain.SHADOW_NOTICE_TITLE}::{expected}"],
              f"shadow step, {case}: one notice states the outcome, and the step is not red ({code}, {notices})")
        check(("::warning title=Stage B chain shadow::" in run_step.stdout) == (case == "disagree"), f"shadow step, {case}: the warning is for a disagreement only")
        check(chain.parse_shadow_notice(notices[0].split("::", 2)[2]) is not None if notices else False, f"shadow step, {case}: the notice is a line the tool reads back")
    report_file = Path(tmp) / "runner-shadow-agree" / "stage-b-chain-shadow.json"
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "shadow-notice", "--report", str(report_file)], capture_output=True, text=True)
    check(proc.returncode == 0 and proc.stdout == "::notice title=stage-b-chain-shadow::agree lookup=reusable rule=- actual=success\n", "CLI: shadow-notice prints the workflow command and nothing else")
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

# --- 6. the shadow job gates nothing ------------------------------------------------------
caller = code_of(ROOT / ".github" / "workflows" / "exact-head-qualification.yml")
check(caller.count("\n  stage-b-chain-shadow:\n") == 1, "the caller has one shadow job")
shadow_job = caller.split("\n  stage-b-chain-shadow:\n", 1)[1].split("\n  legacy-merge-tree-equivalence:\n", 1)[0]
verdict_job = caller.split("\n  stage-b-verdict:\n", 1)[1].split("\n  stage-b-chain-shadow:\n", 1)[0]
check("    needs: [release-class, stage-b-slices]\n" in verdict_job and "shadow" not in verdict_job, "the required check does not depend on the shadow job")
check(not re.search(r"^\s*needs:.*stage-b-chain-shadow", caller, flags=re.MULTILINE), "no job waits for the shadow job")
check("    needs: [exact-head-core, exact-head-suite, release-class, stage-b-slices, stage-b-verdict]\n" in shadow_job, "the shadow job waits for the chain and for every other job of a push run")
check("needs.stage-b-slices.result == 'success' || needs.stage-b-slices.result == 'failure'" in shadow_job, "the shadow job only runs next to a chain that finished")
steps = re.split(r"\n      - ", shadow_job.split("\n    steps:\n", 1)[1])
check(len(steps) == 7 and all("\n        continue-on-error: true\n" in "\n" + step for step in steps), "every one of the seven shadow steps carries continue-on-error")
check("exit 1" not in shadow_job, "the shadow job has no explicit failure")

# Review 6542977432, P2.3: nothing in this job may make the run red, a hang included.
shadow_head = shadow_job.split("\n    steps:\n", 1)[0]
step_limits = [re.findall(r"^        timeout-minutes: (\d+)$", step, flags=re.MULTILINE) for step in steps]
job_limit = re.findall(r"^    timeout-minutes: (\d+)$", shadow_head, flags=re.MULTILINE)
check(all(len(limit) == 1 for limit in step_limits), "every shadow step has its own time limit, so a hang ends as a failed step and the job goes on")
check(len(job_limit) == 1 and sum(int(limit[0]) for limit in step_limits if limit) < int(job_limit[0]) <= 30,
      f"the job's limit is longer than the steps' together, so it is never the limit that ends the job ({step_limits}, {job_limit})")
check("\n    continue-on-error: true\n" in "\n" + shadow_head, "the job itself carries continue-on-error: what no step can catch does not make the run red")
check(not re.search(r"^    needs:.*\bstage-b-chain-shadow\b", caller, flags=re.MULTILINE) and "needs.stage-b-chain-shadow" not in caller, "no job waits for the shadow job or reads its result")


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
check(shadow_job.count("--allowed-ref refs/heads/main ") == 1 and shadow_job.count("--allowed-ref") == 1, "only main may have minted a verdict the shadow job accepts")
check('--actual "$ACTUAL" > "$RUNNER_TEMP/stage-b-chain-shadow.json" || status=$?\n' in shadow_job and "          status=0\n" in shadow_job, "exit 3 does not end the comparison step before it has reported (the runner's bash has -e)")
check('--actual "$ACTUAL"' in shadow_job and "      ACTUAL: ${{ needs.stage-b-slices.result == 'failure' && needs.stage-b-slices.outputs.admission_prefix == 'failure' && 'skipped' || needs.stage-b-slices.result }}\n" in shadow_job, "the comparison is against the chain's result; a red admission prefix is not held against a chain verdict")
check("    outputs:\n      admission_prefix:\n" in workflow and "        value: ${{ jobs.stage-b-admission.outputs.prefix }}\n" in workflow and "    outputs:\n      prefix: ${{ steps.admission_prefix.outcome }}\n" in workflow, "the called workflow reports the outcome of the admission prefix step")
prefix_step = workflow.split("      - name: Run Stage-B admission prefix\n", 1)[1].split("\n\n", 1)[0]
chain_step = workflow.split("      - name: Run Stage-B admission chain and publish canonical cache root\n", 1)[1].split("\n\n", 1)[0]
check("        id: admission_prefix\n" in prefix_step and "          MODELRIG_STAGE_B_PART: prefix\n" in prefix_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in prefix_step and "CACHE_ROOT" not in prefix_step, "the prefix step runs the prefix part of the admission slice and publishes nothing")
check("          MODELRIG_STAGE_B_PART: chain\n" in chain_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in chain_step and "MODELRIG_STAGE_B_CACHE_ROOT: ${{ runner.temp }}/modelrig-stage-b-cache\n" in chain_step, "the chain step runs the chain part and publishes the cache root")
check(workflow.index("Run Stage-B admission prefix") < workflow.index("Run Stage-B admission chain"), "the prefix runs before the chain")
check(workflow.count("MODELRIG_STAGE_B_PART:") == 2 and all("        if: steps.stage_b_shared_cache.outputs.cache-hit != 'true'\n" in step for step in (prefix_step, chain_step)), "both parts run under the same condition as the undivided slice did, and no shard sets a part")
mint_block = [step for step in steps if step.startswith("name: Mint a chain verdict\n")][0]
mint_if = " ".join(line.strip() for line in mint_block.split("        if: >-\n", 1)[1].split("        continue-on-error: true\n", 1)[0].split("\n") if line.strip())
other_jobs = [name for name in re.findall(r"^  ([a-z0-9-]+):$", caller.split("\njobs:\n", 1)[1], flags=re.MULTILINE) if name != "stage-b-chain-shadow"]


# 29/12, the first green push to main after the landing (run 52592624922) minted nothing. The condition asked
# release-class for success, and release-class does not run on a push: its own condition is for pull requests and
# merge groups. This test had taken it for a push job, because it only looked at the line after the job's name and
# that job's condition is written over several lines. Which jobs a push runs is now worked out from each job's own
# condition, with the evaluator.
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


PUSH = {"github.event_name": "push", "github.ref": "refs/heads/main", "github.event.action": "", "github.event.pull_request.draft": "", "true": "true",
        "needs.release-class.outputs.docs_only": "", "needs.release-class.result": "skipped", "needs.stage-b-slices.result": "success"}
runs_on_push = {name: (job_condition(name) is None or bool(evaluate(job_condition(name), PUSH))) for name in other_jobs}
push_jobs = [name for name in other_jobs if runs_on_push[name]]
not_on_push = [name for name in other_jobs if not runs_on_push[name]]
check(all(job_condition(name) is not None for name in other_jobs), "every job of the calling workflow has a condition this test can read")
check(sorted(push_jobs) == ["exact-head-core", "exact-head-suite", "stage-b-slices", "stage-b-verdict"] and sorted(not_on_push) == ["legacy-merge-tree-equivalence", "release-class"],
      f"by their own conditions a push to main runs four of the jobs; release-class and the merge-tree check are for pull requests ({runs_on_push})")
shadow_needs = re.search(r"^    needs: \[(.*)\]$", shadow_job, flags=re.MULTILINE).group(1).split(", ")
check(sorted(shadow_needs) == ["exact-head-core", "exact-head-suite", "release-class", "stage-b-slices", "stage-b-verdict"], "the shadow job needs these five")
RESULTS = ("success", "failure", "cancelled", "skipped")
wrong = []
for event in ("push", "pull_request", "workflow_dispatch", "merge_group", "schedule"):
    for ref in ("refs/heads/main", "refs/heads/other", "refs/pull/7/merge", "refs/tags/v1"):
        for lookup in ("", "reusable", "none", "rejected"):
            for core in RESULTS:
                for klass in RESULTS:
                    for slices in RESULTS:
                        for verdict in RESULTS:
                            for suite in RESULTS:
                                got = evaluate(mint_if, {"github.event_name": event, "github.ref": ref, "steps.shadow.outputs.lookup": lookup, "needs.exact-head-core.result": core,
                                                         "needs.exact-head-suite.result": suite,
                                                         "needs.release-class.result": klass, "needs.stage-b-slices.result": slices, "needs.stage-b-verdict.result": verdict})
                                want = (event == "push" and ref == "refs/heads/main" and lookup not in ("", "reusable") and (core, suite, slices, verdict) == ("success",) * 4
                                        and klass in ("success", "skipped"))
                                if got != want:
                                    wrong.append((event, ref, lookup, core, suite, klass, slices, verdict))
check(not wrong, f"a verdict is minted only by a push to main whose every job that ran is green and none is red, and only when none can be reused: {wrong[:3]}")
check(all(f"needs.{name}.result == 'success'" in mint_if and f"needs.{name}.result == 'skipped'" not in mint_if for name in push_jobs),
      "each job a push runs is asked for success by name, and for nothing less, so a new job cannot be left out unnoticed")
check(all(f"(needs.{name}.result == 'success' || needs.{name}.result == 'skipped')" in mint_if for name in shadow_needs if name not in push_jobs),
      "a needed job that a push does not run may be skipped, and may not be red")
green_push = {"github.event_name": "push", "github.ref": "refs/heads/main", "steps.shadow.outputs.lookup": "none",
              **{f"needs.{name}.result": ("success" if name in push_jobs else "skipped") for name in shadow_needs}}
check(evaluate(mint_if, green_push) is True,
      f"the results a green push to main really has, worked out from the jobs' own conditions, mint a verdict: {green_push}")
# What GitHub reported for run 52592624922 on fa7354d85c0fabfe2c100ceff5a42dc5dbf7ff7d, the push that should have minted the first verdict.
# The suite's shards were not a job of their own then; they are part of what exact-head-core reported green.
seen_on_main = {"github.event_name": "push", "github.ref": "refs/heads/main", "steps.shadow.outputs.lookup": "none", "needs.exact-head-core.result": "success",
                "needs.exact-head-suite.result": "success",
                "needs.release-class.result": "skipped", "needs.stage-b-slices.result": "success", "needs.stage-b-verdict.result": "success"}
as_landed = ("github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.exact-head-core.result == 'success' && needs.release-class.result == 'success' && "
             "needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success' && steps.shadow.outputs.lookup != '' && steps.shadow.outputs.lookup != 'reusable'")
check(evaluate(mint_if, seen_on_main) is True and evaluate(as_landed, seen_on_main) is False,
      "the first green push to main after the landing mints with this condition; with the condition as it landed it did not")
for name, result in (("exact-head-core", "failure"), ("stage-b-slices", "failure"), ("stage-b-verdict", "failure"), ("release-class", "failure"), ("release-class", "cancelled"),
                     ("exact-head-core", "skipped"), ("stage-b-slices", "skipped"), ("stage-b-verdict", "skipped"), ("stage-b-verdict", "cancelled"),
                     ("exact-head-suite", "failure"), ("exact-head-suite", "skipped"), ("exact-head-suite", "cancelled")):
    check(evaluate(mint_if, {**seen_on_main, f"needs.{name}.result": result}) is False, f"that push with {name} {result} does not mint")
shadow_if = " ".join(line.strip() for line in shadow_head.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0].split("\n") if line.strip())
check(all(evaluate(shadow_if, {"needs.stage-b-slices.result": result}) == (result in ("success", "failure")) for result in RESULTS)
      and not any(evaluate(shadow_if, {"needs.stage-b-slices.result": result}, cancelled=True) for result in RESULTS),
      "the shadow job runs next to a chain that ended green or red, whatever the other jobs ended as, and not in a cancelled run")
check("          github.event_name == 'push' && github.ref == 'refs/heads/main' &&\n          needs.exact-head-core.result == 'success' && needs.exact-head-suite.result == 'success' &&\n"
      "          (needs.release-class.result == 'success' || needs.release-class.result == 'skipped') &&\n"
      "          needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success' &&\n          steps.shadow.outputs.lookup != '' && steps.shadow.outputs.lookup != 'reusable'\n" in shadow_job, "a verdict is minted only on a green push to main with no reusable verdict stored")
check('--ref "$GITHUB_REF"' in shadow_job and '--all-jobs "$ACTUAL"' in shadow_job and '--run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT"' in shadow_job, "the minted verdict names the ref, the run and the chain result as GitHub reports them")
check("        if: steps.mint.outcome == 'success'\n" in shadow_job, "a verdict is stored only when minting succeeded")
prefix = "modelrig-stage-b-chain-verdict-v1-${{ steps.chain.outputs.environment }}-${{ steps.chain.outputs.fingerprint }}-"
check(shadow_job.count(prefix) == 3, "lookup, restore-keys and store share one key prefix: environment and fingerprint")
check(f"          key: {prefix}lookup\n" in shadow_job and f"          restore-keys: |\n            {prefix}\n" in shadow_job, "the lookup matches by prefix, so a newer verdict replaces an expired one")
check(f"          key: {prefix}${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}\n" in shadow_job, "the stored key ends in the minting run")
check(shadow_job.count("actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9") == 1 and shadow_job.count("actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9") == 1, "the cache actions are pinned to the commit the repository already uses")
check("actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in workflow, "...which is the pin of the Stage B workflow itself")

# ADR-SYS-005 D4: every chain process runs in a directory that holds the listed files only.
materialize_line = '        run: python3 scripts/stage_b_chain.py materialize --dest "$RUNNER_TEMP/modelrig-stage-b-chain" "$EXPECTED_SHA"\n'
thin_dir = "        working-directory: ${{ runner.temp }}/modelrig-stage-b-chain\n"
shard_step = workflow.split("      - name: Run bounded Stage-B shard\n", 1)[1]
check(workflow.count(materialize_line) == 2 and workflow.count(thin_dir) == 2, "admission and shards each materialize the chain inputs and run the chain there")
check(thin_dir in chain_step and thin_dir in shard_step and "working-directory" not in prefix_step, "the chain step and the shard step run in the materialized directory; the prefix runs in the checkout")
check(workflow.index(materialize_line) < workflow.index("Run Stage-B admission chain") and workflow.rindex(materialize_line) < workflow.index("Run bounded Stage-B shard"), "the inputs are materialized before the chain starts")
check(workflow.count("          EXPECTED_SHA: ${{ inputs.head_sha }}\n") >= 4, "the materialized commit is the qualified head")

# --- 9. the shadow job states its outcome where it can be counted ---------------------
shadow_step = shadow_job.split("      - name: Shadow comparison\n", 1)[1].split("      - name: Mint a chain verdict\n", 1)[0]
notice_call = '          python3 scripts/stage_b_chain.py shadow-notice --report "$RUNNER_TEMP/stage-b-chain-shadow.json" || true\n'
check(shadow_step.count("shadow-notice") == 1 and notice_call in shadow_step and caller.count("shadow-notice") == 1
      and shadow_step.index('echo "lookup=$lookup" >> "$GITHUB_OUTPUT"') < shadow_step.index("shadow-notice") < shadow_step.index('if [ "$status" = "3" ]; then'),
      "the shadow step writes one notice, after its output and before the warning, and a notice that cannot be written does not end the step")
check(chain.SHADOW_NOTICE_TITLE == "stage-b-chain-shadow" and chain.SHADOW_OUTCOMES == ("agree", "disagree", "would-miss", "not-comparable")
      and chain.SHADOW_LOOKUPS == ("reusable", "not-reusable", "none", "unreadable"), "the notice's title and words are pinned")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
