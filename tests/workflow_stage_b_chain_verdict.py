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

    # --- 7. step 3: the receipt is read as well as the exit code ---------------------------
    receipt = chain.verify_verdict(repo, verdict, git_sha=same_inputs, environment=ENV, allowed_refs=(MAIN,), now=NOW)
    check(chain.receipt_run(receipt, git_sha=same_inputs) == 51387960843, "receipt: an accepted verdict names the main run that minted it")
    check(chain.receipt_run({**receipt, "source": {**receipt["source"], "run_id": 1}}, git_sha=same_inputs) == 1, "receipt: run 1 is a run")
    for label, bad in (
        ("not an object", [receipt]),
        ("reuse false", {**receipt, "reuse": False}),
        ("reuse as a string", {**receipt, "reuse": "true"}),
        ("ok false", {**receipt, "ok": False}),
        ("ok missing", {k: v for k, v in receipt.items() if k != "ok"}),
        ("a refusal", {"ok": True, "reuse": False, "rule": "age", "reason": "x"}),
        ("no source", {k: v for k, v in receipt.items() if k != "source"}),
        ("source not an object", {**receipt, "source": "main"}),
        ("run id zero", {**receipt, "source": {**receipt["source"], "run_id": 0}}),
        ("run id as text", {**receipt, "source": {**receipt["source"], "run_id": "51387960843"}}),
        ("run id true", {**receipt, "source": {**receipt["source"], "run_id": True}}),
    ):
        check(refuses(lambda bad=bad: chain.receipt_run(bad, git_sha=same_inputs), "receipt"), f"receipt: {label} is refused")
    check(refuses(lambda: chain.receipt_run(receipt, git_sha=other_inputs), "another commit"), "receipt: a receipt for another commit is refused")
    stored_receipt = Path(tmp) / "receipt.json"
    stored_receipt.write_text(json.dumps(receipt), encoding="utf-8")
    proc = subprocess.run([*cli, "receipt-run", "--receipt", str(stored_receipt), "--git-sha", same_inputs], capture_output=True, text=True)
    check(proc.returncode == 0 and proc.stdout == "51387960843\n", "CLI receipt-run prints the minting run and nothing else")
    for label, path, sha in (("another commit", stored_receipt, other_inputs), ("a missing file", Path(tmp) / "no-receipt.json", same_inputs), ("garbage", garbage, same_inputs)):
        proc = subprocess.run([*cli, "receipt-run", "--receipt", str(path), "--git-sha", sha], capture_output=True, text=True)
        check(proc.returncode == 2 and '"ok": false' in proc.stdout, f"CLI receipt-run exits 2 on {label}")

    # --- 8. step 3: the workflow's own decision step, run the way the runner runs it -------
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
    decide_script = Path(tmp) / "decide.sh"
    decide_script.write_text(step_script("Decide whether the chain verdict may stand in"), encoding="utf-8")
    identity_script = Path(tmp) / "identity.sh"
    identity_script.write_text(step_script("Chain fingerprint and environment"), encoding="utf-8")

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

    code, outputs, summary = run_step(decide_script, "reuse", sha=same_inputs, verdict_file=fresh)
    check(code == 0 and outputs == {"reuse": "true", "source_run": "7"}, f"decision step: a verified verdict for the same chain inputs gives reuse=true ({code}, {outputs})")
    check("verdict reused from main run 7" in summary, "decision step: the job summary names the run that minted the verdict")
    for case, kwargs in (
        ("nothing stored", dict(sha=same_inputs)),
        ("other chain inputs", dict(sha=other_inputs, verdict_file=fresh)),
        ("another environment", dict(sha=same_inputs, environment="ubuntu26-py3.13.1", verdict_file=fresh)),
        ("an unreadable verdict", dict(sha=same_inputs, verdict_file=garbage)),
        ("an expired verdict", dict(sha=same_inputs, verdict_file=Path(tmp) / "dated-age.json")),
        ("a verdict from the future", dict(sha=same_inputs, verdict_file=Path(tmp) / "dated-time.json")),
    ):
        code, outputs, summary = run_step(decide_script, case.replace(" ", "-"), **kwargs)
        check(code == 0 and outputs == {"reuse": "false", "source_run": ""} and "runs in full" in summary,
              f"decision step: {case} means the chain runs, and the step is not red ({code}, {outputs})")
    forged_verdict = Path(tmp) / "forged-ref.json"
    forged_verdict.write_text(json.dumps(forged(json.loads(fresh.read_text(encoding="utf-8")), ref="refs/pull/7/merge")), encoding="utf-8")
    code, outputs, _ = run_step(decide_script, "pr-minted", sha=same_inputs, verdict_file=forged_verdict)
    check(code == 0 and outputs.get("reuse") == "false", "decision step: a verdict minted anywhere but main is not reused")
    code, outputs, _ = run_step(identity_script, "identity", sha=same_inputs)
    check(code == 0 and outputs.get("fingerprint") == chain.compute(repo, same_inputs)["chain_fingerprint"]
          and re.fullmatch(r"ubuntu24-py\d+\.\d+\.\d+", outputs.get("environment", "")) is not None,
          f"identity step: the fingerprint is the tool's, the environment is image and Python patch ({code}, {outputs})")
    code, outputs, _ = run_step(identity_script, "identity-bad", sha="0" * 40)
    check(code != 0 and "fingerprint" not in outputs, "identity step: a commit that cannot be fingerprinted is a red step, not an empty key")

    # --- 10. D10: a failed full run is recorded, and the record ends the reuse -------------
    red = dict(GREEN, **{"stage-b-downstream-3": "failure"})
    failure = mint(jobs=red, record_failure=True)
    check(sorted(failure) == sorted(chain.VERDICT_KEYS) and failure["mode"] == chain.MODE_FULL and failure["jobs"]["stage-b-downstream-3"] == "failure",
          "a failure record has the verdict's shape and names the job that did not succeed")
    check(rule_of(repo, failure, sha=same_inputs) == "jobs" and rule_of(repo, failure, sha=minted_on) == "jobs",
          "the verifier rejects a failure record under the jobs rule, also for the commit it was written on")
    check(rule_of(repo, mint(jobs={name: "failure" for name in chain.REQUIRED_CHAIN_JOBS}, record_failure=True), sha=same_inputs) == "jobs",
          "a record where every job failed is rejected the same way")
    check(refuses(lambda: mint(record_failure=True), "is a verdict, not a failure record"), "a green run cannot be written as a failure record")
    check(refuses(lambda: mint(jobs=red), "did not succeed"), "and a red run still cannot be written as a verdict")
    for bad in ("", "Failure", "failed!", "x" * 41, None, 3):
        check(refuses(lambda bad=bad: mint(jobs=dict(GREEN, **{"stage-b-admission": bad}), record_failure=True), "a job conclusion must be"),
              f"a failure record takes no conclusion like {bad!r}")
    for good in ("failure", "cancelled", "skipped", "timed_out", "x" * 40):
        check(mint(jobs=dict(GREEN, **{"stage-b-admission": good}), record_failure=True)["jobs"]["stage-b-admission"] == good,
              f"a failure record keeps the conclusion {good[:12]!r}")
    check(refuses(lambda: mint(jobs={k: v for k, v in red.items() if k != "stage-b-admission"}, record_failure=True), "exactly the required chain jobs")
          and refuses(lambda: mint(jobs=red, record_failure=True, ref="refs/tags/v1"), "ref must be")
          and refuses(lambda: mint(jobs=red, record_failure=True, run_id=0), "run id"),
          "a failure record is held to the same shape rules as a verdict")
    recorded = Path(tmp) / "recorded-failure.json"
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "--repository-root", str(repo), "verdict-create", "--record-failure",
                           "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "9", "--run-attempt", "1",
                           "--all-jobs", "failure", "--out", str(recorded)], capture_output=True, text=True)
    answer = json.loads(proc.stdout) if proc.returncode == 0 else {}
    check(proc.returncode == 0 and answer.get("record") == "failure" and recorded.is_file(), f"CLI: --record-failure writes the record and says so ({proc.returncode})")
    written_text = recorded.read_text(encoding="utf-8")
    check(written_text.startswith('{\n  "chain_fingerprint": "') and written_text.endswith('"\n}\n') and list(json.loads(written_text)) == sorted(json.loads(written_text)),
          "CLI: the record is written sorted, indented by two, ending in one newline")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "--repository-root", str(repo), "verdict-create", "--record-failure",
                           "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "9", "--run-attempt", "1",
                           "--all-jobs", "success", "--out", str(Path(tmp) / "never.json")], capture_output=True, text=True)
    check(proc.returncode == 2 and not (Path(tmp) / "never.json").exists(), "CLI: --record-failure refuses a green run and writes nothing")
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stage_b_chain.py"), "--repository-root", str(repo), "verdict-create",
                           "--git-sha", minted_on, "--ref", MAIN, "--environment", ENV, "--run-id", "9", "--run-attempt", "1",
                           "--all-jobs", "success", "--out", str(Path(tmp) / "plain.json")], capture_output=True, text=True)
    check(proc.returncode == 0 and "record" not in json.loads(proc.stdout), "CLI: an ordinary verdict is answered as before")
    code, outputs, summary = run_step(decide_script, "failure-record", sha=same_inputs, verdict_file=recorded)
    check(code == 0 and outputs == {"reuse": "false", "source_run": ""} and "runs in full" in summary,
          f"decision step: when the newest record is a failure, the chain runs in full ({code}, {outputs})")

    # The daily workflow's own record step, run the way the runner runs it.
    daily_text = code_of(ROOT / ".github" / "workflows" / "stage-b-chain-daily.yml")
    record_script = Path(tmp) / "record.sh"
    record_script.write_text(step_script("Record the chain result", daily_text), encoding="utf-8")
    head = git(repo, "rev-parse", "HEAD")
    run_env = {"GITHUB_REF": MAIN, "GITHUB_RUN_ID": "4242", "GITHUB_RUN_ATTEMPT": "2"}

    def stored(case: str) -> Path:
        return Path(tmp) / f"runner-{case}" / "stage-b-chain-verdict" / "verdict.json"

    def verify_cli(path: Path) -> tuple[int, dict]:
        proc = subprocess.run([sys.executable, str(repo / "scripts" / "stage_b_chain.py"), "verdict-verify", "--verdict", str(path),
                               "--git-sha", head, "--environment", ENV, "--allowed-ref", MAIN], capture_output=True, text=True, cwd=str(repo))
        return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})

    code, outputs, summary = run_step(record_script, "daily-green", sha=head, extra={**run_env, "RESULT": "success", "CHAIN_RAN": "success"})
    check(code == 0 and outputs.get("kind") == "verdict" and outputs.get("fingerprint") == chain.compute(repo, head)["chain_fingerprint"],
          f"daily record step: a green full run records a verdict under the commit's fingerprint ({code}, {outputs})")
    written = json.loads(stored("daily-green").read_text(encoding="utf-8")) if stored("daily-green").is_file() else {}
    check(written.get("run_id") == 4242 and written.get("run_attempt") == 2 and written.get("ref") == MAIN and written.get("environment") == ENV
          and written.get("git_sha") == head and set(written.get("jobs", {}).values()) == {"success"},
          "daily record step: the verdict names this run, main, the chain's runner and the commit")
    status, receipt = verify_cli(stored("daily-green"))
    check(status == 0 and receipt.get("reuse") is True, f"daily record step: that verdict is one the verifier accepts ({status})")
    check("verdict recorded" in summary and "runs the chain in full" not in summary, "daily record step: the summary says a verdict was recorded")

    code, outputs, summary = run_step(record_script, "daily-red", sha=head, extra={**run_env, "RESULT": "failure", "CHAIN_RAN": "failure"})
    written = json.loads(stored("daily-red").read_text(encoding="utf-8")) if stored("daily-red").is_file() else {}
    check(code == 0 and outputs.get("kind") == "failure" and set(written.get("jobs", {}).values()) == {"failure"} and written.get("run_id") == 4242,
          f"daily record step: a red chain records a failure, and the step itself is not red ({code}, {outputs})")
    status, receipt = verify_cli(stored("daily-red"))
    check(status == 1 and receipt.get("rule") == "jobs", f"daily record step: the verifier rejects that record under the jobs rule ({status}, {receipt.get('rule')})")
    check("failure recorded" in summary and "runs the chain in full" in summary, "daily record step: the summary says what the failure record does")
    code, outputs, _ = run_step(record_script, "daily-red-shard", sha=head, extra={**run_env, "RESULT": "failure", "CHAIN_RAN": "success"})
    check(code == 0 and outputs.get("kind") == "failure", "daily record step: a red shard after a green admission chain is a failure too")

    for case, extra in (
        ("green-without-chain", {"RESULT": "success", "CHAIN_RAN": "skipped"}),
        ("green-chain-unknown", {"RESULT": "success", "CHAIN_RAN": ""}),
        ("cancelled", {"RESULT": "cancelled", "CHAIN_RAN": "success"}),
        ("skipped", {"RESULT": "skipped", "CHAIN_RAN": ""}),
        ("empty", {"RESULT": "", "CHAIN_RAN": ""}),
    ):
        code, outputs, _ = run_step(record_script, f"daily-{case}", sha=head, extra={**run_env, **extra})
        check(code != 0 and "kind" not in outputs and not stored(f"daily-{case}").exists(), f"daily record step: {case} records nothing and is a red step ({code})")
    code, outputs, _ = run_step(record_script, "daily-no-environment", sha=head, environment="", extra={**run_env, "RESULT": "success", "CHAIN_RAN": "success"})
    check(code != 0 and "kind" not in outputs, "daily record step: without the chain's runner key nothing is recorded")
    code, outputs, _ = run_step(record_script, "daily-other-head", sha=same_inputs, extra={**run_env, "RESULT": "success", "CHAIN_RAN": "success"})
    check(code != 0 and "kind" not in outputs, "daily record step: a checkout that is not the commit of the run records nothing")
    leftover = Path(tmp) / "runner-daily-stale" / "stage-b-chain-verdict"
    leftover.mkdir(parents=True)
    (leftover / "old.json").write_text("{}", encoding="utf-8")
    proc_env = {**os.environ, "RUNNER_TEMP": str(leftover.parent), "GITHUB_OUTPUT": str(leftover.parent / "output.txt"), "GITHUB_STEP_SUMMARY": str(leftover.parent / "summary.md"),
                "EXPECTED_SHA": head, "ENVIRONMENT": ENV, "RESULT": "success", "CHAIN_RAN": "success", **run_env}
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(record_script)], cwd=str(repo), env=proc_env, capture_output=True, text=True)
    check(proc.returncode == 0 and sorted(p.name for p in leftover.iterdir()) == ["verdict.json"], "daily record step: the stored directory holds this run's record and nothing else")

    # --- 12. the shadow outcome as one notice line, written and read by the tool -----------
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
    failure_file = Path(tmp) / "recorded-failure.json"
    for case, kwargs, actual, expected, lookup in (
        ("agree", dict(sha=same_inputs, verdict_file=fresh), "success", "agree lookup=reusable rule=- actual=success", "reusable"),
        ("disagree", dict(sha=same_inputs, verdict_file=fresh), "failure", "disagree lookup=reusable rule=- actual=failure", "reusable"),
        ("nothing-stored", dict(sha=same_inputs), "success", "would-miss lookup=none rule=- actual=success", "none"),
        ("other-inputs", dict(sha=other_inputs, verdict_file=fresh), "success", "would-miss lookup=not-reusable rule=fingerprint actual=success", "not-reusable"),
        ("run-not-finished", dict(sha=same_inputs, verdict_file=fresh), "skipped", "not-comparable lookup=reusable rule=- actual=skipped", "reusable"),
        ("unreadable", dict(sha=same_inputs, verdict_file=garbage), "failure", "would-miss lookup=unreadable rule=- actual=failure", "unreadable"),
        ("failure-record", dict(sha=same_inputs, verdict_file=failure_file), "success", "would-miss lookup=not-reusable rule=jobs actual=success", "not-reusable"),
    ):
        code, outputs, summary = run_step(shadow_script, f"shadow-{case}", extra={"ACTUAL": actual}, **kwargs)
        notices = [line for line in run_step.stdout.splitlines() if line.startswith("::notice")]
        check(code == 0 and outputs == {"lookup": lookup} and notices == [f"::notice title={chain.SHADOW_NOTICE_TITLE}::{expected}"],
              f"shadow step, {case}: one notice states the outcome, and the step is not red ({code}, {notices})")
        check(("::warning title=Stage B chain shadow::" in run_step.stdout) == (case == "disagree"), f"shadow step, {case}: the warning is for a disagreement only")
        check(chain.parse_shadow_notice(notices[0].split("::", 2)[2]) is not None if notices else False, f"shadow step, {case}: the notice is a line the tool reads back")
    # D10 in the qualification workflow: the step that records a failed full run on main.
    failure_step = Path(tmp) / "record-failure.sh"
    failure_step.write_text(step_script("Record a failed chain run on main", caller_text), encoding="utf-8")
    code, outputs, _ = run_step(failure_step, "main-red", sha=head, extra={"GITHUB_REF": MAIN, "GITHUB_RUN_ID": "5151", "GITHUB_RUN_ATTEMPT": "1"}, verdict_file=fresh)
    left = Path(tmp) / "runner-main-red" / "stage-b-chain-verdict"
    record = json.loads((left / "verdict.json").read_text(encoding="utf-8")) if (left / "verdict.json").is_file() else {}
    check(code == 0 and sorted(p.name for p in left.iterdir()) == ["verdict.json"] and set(record.get("jobs", {}).values()) == {"failure"}
          and record.get("run_id") == 5151 and record.get("ref") == MAIN and record.get("git_sha") == head,
          f"record-failure step: the stored directory holds this run's failure record and not the verdict that was looked up ({code})")
    status, receipt = verify_cli(left / "verdict.json")
    check(status == 1 and receipt.get("rule") == "jobs", "record-failure step: the verifier rejects what it wrote")
    code, outputs, _ = run_step(failure_step, "main-red-other-head", sha=same_inputs, extra={"GITHUB_REF": MAIN, "GITHUB_RUN_ID": "5151", "GITHUB_RUN_ATTEMPT": "1"})
    check(code == 0 and json.loads((Path(tmp) / "runner-main-red-other-head" / "stage-b-chain-verdict" / "verdict.json").read_text(encoding="utf-8"))["git_sha"] == same_inputs,
          "record-failure step: the record is for the commit the run qualified")
    code, outputs, _ = run_step(failure_step, "main-red-no-environment", sha=head, environment="", extra={"GITHUB_REF": MAIN, "GITHUB_RUN_ID": "5151", "GITHUB_RUN_ATTEMPT": "1"})
    check(code != 0 and not (Path(tmp) / "runner-main-red-no-environment" / "stage-b-chain-verdict" / "verdict.json").exists(), "record-failure step: without the runner key nothing is written")
    code, outputs, _ = run_step(failure_step, "pr-ref", sha=head, extra={"GITHUB_REF": "refs/tags/v1", "GITHUB_RUN_ID": "5151", "GITHUB_RUN_ATTEMPT": "1"})
    check(code != 0 and not (Path(tmp) / "runner-pr-ref" / "stage-b-chain-verdict" / "verdict.json").exists(), "record-failure step: a ref the tool does not know writes nothing")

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
check("    needs: [exact-head-core, release-class, stage-b-slices, stage-b-verdict]\n" in shadow_job, "the shadow job waits for the chain and for every other job of a push run")
check("needs.stage-b-slices.result == 'success' || needs.stage-b-slices.result == 'failure'" in shadow_job, "the shadow job only runs next to a chain that finished")
steps = re.split(r"\n      - ", shadow_job.split("\n    steps:\n", 1)[1])
check(len(steps) == 8 and all("\n        continue-on-error: true\n" in "\n" + step for step in steps), "every one of the eight shadow steps carries continue-on-error")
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
check('--actual "$ACTUAL"' in shadow_job and "      ACTUAL: ${{ (needs.stage-b-slices.outputs.chain_reused == 'true' || (needs.stage-b-slices.result == 'failure' && needs.stage-b-slices.outputs.admission_prefix == 'failure')) && 'skipped' || needs.stage-b-slices.result }}\n" in shadow_job, "the comparison is against the chain's result; a red admission prefix and a reused verdict are not held against a chain verdict")
check("    outputs:\n      admission_prefix:\n" in workflow and "        value: ${{ jobs.stage-b-admission.outputs.prefix }}\n" in workflow and "    outputs:\n      prefix: ${{ steps.admission_prefix.outcome }}\n" in workflow, "the called workflow reports the outcome of the admission prefix step")
prefix_step = workflow.split("      - name: Run Stage-B admission prefix\n", 1)[1].split("\n\n", 1)[0]
chain_step = workflow.split("      - name: Run Stage-B admission chain and publish canonical cache root\n", 1)[1].split("\n\n", 1)[0]
check("        id: admission_prefix\n" in prefix_step and "          MODELRIG_STAGE_B_PART: prefix\n" in prefix_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in prefix_step and "CACHE_ROOT" not in prefix_step, "the prefix step runs the prefix part of the admission slice and publishes nothing")
check("          MODELRIG_STAGE_B_PART: chain\n" in chain_step and "          MODELRIG_STAGE_B_SLICE: admission\n" in chain_step and "MODELRIG_STAGE_B_CACHE_ROOT: ${{ runner.temp }}/modelrig-stage-b-cache\n" in chain_step, "the chain step runs the chain part and publishes the cache root")
check(workflow.index("Run Stage-B admission prefix") < workflow.index("Run Stage-B admission chain"), "the prefix runs before the chain")
NOT_CACHED = "steps.stage_b_shared_cache.outputs.cache-hit != 'true'"
NOT_REUSED = "steps.chain_decision.outputs.reuse != 'true'"
check(workflow.count("MODELRIG_STAGE_B_PART:") == 2 and f"        if: {NOT_CACHED}\n" in prefix_step and f"        if: {NOT_CACHED} && {NOT_REUSED}\n" in chain_step,
      "the prefix runs as the undivided slice did; the chain also stands back for a verified verdict; no shard sets a part")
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
check(sorted(push_jobs) == ["exact-head-core", "stage-b-slices", "stage-b-verdict"] and sorted(not_on_push) == ["legacy-merge-tree-equivalence", "release-class"],
      f"by their own conditions a push to main runs three of the jobs; release-class and the merge-tree check are for pull requests ({runs_on_push})")
shadow_needs = re.search(r"^    needs: \[(.*)\]$", shadow_job, flags=re.MULTILINE).group(1).split(", ")
check(sorted(shadow_needs) == ["exact-head-core", "release-class", "stage-b-slices", "stage-b-verdict"], "the shadow job needs these four")
RESULTS = ("success", "failure", "cancelled", "skipped")
wrong = []
for event in ("push", "pull_request", "workflow_dispatch", "merge_group", "schedule"):
    for ref in ("refs/heads/main", "refs/heads/other", "refs/pull/7/merge", "refs/tags/v1"):
        for lookup in ("", "reusable", "none", "rejected"):
            for core in RESULTS:
                for klass in RESULTS:
                    for slices in RESULTS:
                        for verdict in RESULTS:
                            for chain_ran in ("success", "failure", "skipped", ""):
                                got = evaluate(mint_if, {"github.event_name": event, "github.ref": ref, "steps.shadow.outputs.lookup": lookup, "needs.exact-head-core.result": core,
                                                         "needs.release-class.result": klass, "needs.stage-b-slices.result": slices, "needs.stage-b-verdict.result": verdict,
                                                         "needs.stage-b-slices.outputs.chain_ran": chain_ran})
                                want = (event == "push" and ref == "refs/heads/main" and lookup not in ("", "reusable") and (core, slices, verdict) == ("success",) * 3
                                        and klass in ("success", "skipped") and chain_ran == "success")
                                if got != want:
                                    wrong.append((event, ref, lookup, core, klass, slices, verdict, chain_ran))
check(not wrong, f"a verdict is minted only by a push to main whose every job that ran is green and none is red, where the chain itself ran, and only when none can be reused: {wrong[:3]}")
check(all(f"needs.{name}.result == 'success'" in mint_if and f"needs.{name}.result == 'skipped'" not in mint_if for name in push_jobs),
      "each job a push runs is asked for success by name, and for nothing less, so a new job cannot be left out unnoticed")
check(all(f"(needs.{name}.result == 'success' || needs.{name}.result == 'skipped')" in mint_if for name in shadow_needs if name not in push_jobs),
      "a needed job that a push does not run may be skipped, and may not be red")
green_push = {"github.event_name": "push", "github.ref": "refs/heads/main", "steps.shadow.outputs.lookup": "none", "needs.stage-b-slices.outputs.chain_ran": "success",
              **{f"needs.{name}.result": ("success" if name in push_jobs else "skipped") for name in shadow_needs}}
check(evaluate(mint_if, green_push) is True,
      f"the results a green push to main really has, worked out from the jobs' own conditions, mint a verdict: {green_push}")
# What GitHub reported for run 52592624922 on fa7354d85c0fabfe2c100ceff5a42dc5dbf7ff7d, the push that should have minted the first verdict.
seen_on_main = {"github.event_name": "push", "github.ref": "refs/heads/main", "steps.shadow.outputs.lookup": "none", "needs.exact-head-core.result": "success",
                "needs.release-class.result": "skipped", "needs.stage-b-slices.result": "success", "needs.stage-b-verdict.result": "success",
                "needs.stage-b-slices.outputs.chain_ran": "success"}
as_landed = ("github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.exact-head-core.result == 'success' && needs.release-class.result == 'success' && "
             "needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success' && steps.shadow.outputs.lookup != '' && steps.shadow.outputs.lookup != 'reusable'")
check(evaluate(mint_if, seen_on_main) is True and evaluate(as_landed, seen_on_main) is False,
      "the first green push to main after the landing mints with this condition; with the condition as it landed it did not")
for name, result in (("exact-head-core", "failure"), ("stage-b-slices", "failure"), ("stage-b-verdict", "failure"), ("release-class", "failure"), ("release-class", "cancelled"),
                     ("exact-head-core", "skipped"), ("stage-b-slices", "skipped"), ("stage-b-verdict", "skipped"), ("stage-b-verdict", "cancelled")):
    check(evaluate(mint_if, {**seen_on_main, f"needs.{name}.result": result}) is False, f"that push with {name} {result} does not mint")
check(evaluate(mint_if, {**seen_on_main, "needs.stage-b-slices.outputs.chain_ran": "skipped"}) is False, "that push with a chain that did not itself run (a reused verdict) does not mint")
shadow_if = " ".join(line.strip() for line in shadow_head.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0].split("\n") if line.strip())
check(all(evaluate(shadow_if, {"needs.stage-b-slices.result": result}) == (result in ("success", "failure")) for result in RESULTS)
      and not any(evaluate(shadow_if, {"needs.stage-b-slices.result": result}, cancelled=True) for result in RESULTS),
      "the shadow job runs next to a chain that ended green or red, whatever the other jobs ended as, and not in a cancelled run")
check("          github.event_name == 'push' && github.ref == 'refs/heads/main' &&\n          needs.exact-head-core.result == 'success' &&\n"
      "          (needs.release-class.result == 'success' || needs.release-class.result == 'skipped') &&\n"
      "          needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success' &&\n          needs.stage-b-slices.outputs.chain_ran == 'success' &&\n"
      "          steps.shadow.outputs.lookup != '' && steps.shadow.outputs.lookup != 'reusable'\n" in shadow_job, "a verdict is minted only on a green push to main where the chain itself ran, with no reusable verdict stored")
failure_block = [step for step in steps if step.startswith("name: Record a failed chain run on main\n")][0]
failure_if = " ".join(line.strip() for line in failure_block.split("        if: >-\n", 1)[1].split("        continue-on-error: true\n", 1)[0].split("\n") if line.strip())
wrong = [(ref, slices, prefix, hit, lookup) for ref in ("refs/heads/main", "refs/heads/other", "refs/pull/7/merge") for slices in RESULTS for prefix in ("success", "failure", "skipped", "")
         for hit in ("", "true", "false") for lookup in ("", "reusable", "none", "rejected")
         if evaluate(failure_if, {"github.ref": ref, "needs.stage-b-slices.result": slices, "needs.stage-b-slices.outputs.admission_prefix": prefix,
                                  "needs.stage-b-slices.outputs.admission_cache_hit": hit, "steps.shadow.outputs.lookup": lookup})
         != (ref == "refs/heads/main" and slices == "failure" and (prefix == "success" or hit == "true") and lookup == "reusable")]
check(not wrong, f"a failure is recorded only on main, for a red run behind a green prefix or behind a prefix taken from this head's cache, while a verdict could still be reused: {wrong[:3]}")
check(not evaluate(failure_if, {"github.ref": "refs/heads/main", "needs.stage-b-slices.result": "failure", "needs.stage-b-slices.outputs.admission_prefix": "failure",
                                "needs.stage-b-slices.outputs.admission_cache_hit": "", "steps.shadow.outputs.lookup": "reusable"})
      and evaluate(failure_if, {"github.ref": "refs/heads/main", "needs.stage-b-slices.result": "failure", "needs.stage-b-slices.outputs.admission_prefix": "skipped",
                                "needs.stage-b-slices.outputs.admission_cache_hit": "true", "steps.shadow.outputs.lookup": "reusable"}),
      "a red prefix (product code) records nothing; a run started again on main, whose prefix came from the cache and whose shards went red, does")
check("    outputs:\n      admission_prefix:\n" in workflow and "      admission_cache_hit:\n" in workflow and "        value: ${{ jobs.stage-b-admission.outputs.cache_hit }}\n" in workflow
      and "      cache_hit: ${{ steps.stage_b_shared_cache.outputs.cache-hit }}\n" in workflow and workflow.count("        id: stage_b_shared_cache\n") == 1,
      "the called workflow reports whether the admission job took this head's cache from an earlier run")
check("      CHAIN_ENVIRONMENT: ${{ needs.stage-b-slices.outputs.chain_environment }}\n" in shadow_job and 'environment="${CHAIN_ENVIRONMENT:-${ImageOS:-unknown}-py$(python3 -c \'import platform; print(platform.python_version())\')}"\n' in shadow_job,
      "a minted verdict carries the environment of the runner the chain ran on")
check('--ref "$GITHUB_REF"' in shadow_job and '--all-jobs "$ACTUAL"' in shadow_job and '--run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT"' in shadow_job, "the minted verdict names the ref, the run and the chain result as GitHub reports them")
check("        if: steps.mint.outcome == 'success' || steps.record_failure.outcome == 'success'\n" in shadow_job and shadow_job.count("steps.mint.outcome") == 1,
      "a record is stored only when minting or recording a failure succeeded")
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

# --- 9. step 3: only a verified verdict skips the chain, and only where the caller allows it ---
REUSE_ALLOWED = "inputs.allow_chain_reuse && steps.chain_identity.outputs.fingerprint != ''"
check("      allow_chain_reuse:\n        required: false\n        type: boolean\n        default: false\n" in workflow, "reuse is an input of the called workflow and is off unless the caller turns it on")
identity_step = workflow.split("      - name: Chain fingerprint and environment\n", 1)[1].split("\n\n", 1)[0]
lookup_step = workflow.split("      - name: Look up a chain verdict minted on main\n", 1)[1].split("      - name: Decide whether the chain verdict may stand in\n", 1)[0]
decision_step = workflow.split("      - name: Decide whether the chain verdict may stand in\n", 1)[1].split("      - name: Materialize the chain inputs\n", 1)[0]
check("        id: chain_identity\n" in identity_step and f"        if: {NOT_CACHED}\n" in identity_step and "set -euo pipefail" in identity_step,
      "the fingerprint and environment are computed in the admission job itself, and a failure there is a red step")
check(f"        if: {REUSE_ALLOWED}\n" in lookup_step and f"        if: {REUSE_ALLOWED}\n" in decision_step and "        id: chain_decision\n" in decision_step,
      "the lookup and the decision run only where the caller allowed reuse and a fingerprint exists")
slices_prefix = "modelrig-stage-b-chain-verdict-v1-${{ steps.chain_identity.outputs.environment }}-${{ steps.chain_identity.outputs.fingerprint }}-"
check(f"          key: {slices_prefix}lookup\n" in lookup_step and f"          restore-keys: |\n            {slices_prefix}\n" in lookup_step
      and "actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in lookup_step and workflow.count("actions/cache/save@") == 0,
      "the lookup reads by environment and fingerprint and can never hit an exact key; the called workflow stores no verdict")
check(slices_prefix.replace("steps.chain_identity.", "steps.chain.") == prefix, "the lookup key is the key the shadow job stores under")
check(workflow.count("--allowed-ref refs/heads/main ") == 1 and workflow.count("--allowed-ref") == 1 and '--git-sha "$EXPECTED_SHA" --environment "$ENVIRONMENT"' in decision_step,
      "the decision accepts only a verdict minted on main, for this commit and this environment")
check('> "$RUNNER_TEMP/stage-b-chain-decision.json" || status=$?\n' in decision_step and "          status=0\n" in decision_step and "set -uo pipefail" in decision_step,
      "a refusal does not end the decision step: it is an answer, not an error")
check(decision_step.count("reuse=true") == 1 and workflow.count("reuse=true") == 1
      and '          if [ "$status" = "0" ]; then\n            source_run="$(python3 scripts/stage_b_chain.py receipt-run --receipt "$RUNNER_TEMP/stage-b-chain-decision.json" --git-sha "$EXPECTED_SHA")" && reuse=true || reuse=false\n          fi\n' in decision_step
      and "          reuse=false\n" in decision_step,
      "reuse becomes true in one place only: the verifier exited 0 and its receipt names this commit and a minting run")
check('          echo "reuse=$reuse" >> "$GITHUB_OUTPUT"\n' in decision_step and "      chain_reused: ${{ steps.chain_decision.outputs.reuse }}\n" in workflow
      and "        value: ${{ jobs.stage-b-admission.outputs.chain_reused }}\n" in workflow, "the decision is the job's and the called workflow's output")
check("      chain_ran: ${{ steps.admission_chain.outcome }}\n" in workflow and "        id: admission_chain\n" in chain_step
      and "      chain_environment: ${{ steps.chain_identity.outputs.environment }}\n" in workflow, "the caller is told whether the chain itself ran here, and on which runner")
guarded = {name: workflow.split(f"      - name: {name}\n", 1)[1].split("\n", 2)[:2] for name in (
    "Materialize the chain inputs", "Seal exact-head Stage-B shared cache", "Verify exact-head Stage-B shared cache", "Upload exact-head Stage-B cache")}
check(f"        if: {NOT_CACHED} && {NOT_REUSED}" in guarded["Materialize the chain inputs"] and f"        if: {NOT_CACHED} && {NOT_REUSED}" in guarded["Seal exact-head Stage-B shared cache"]
      and f"        if: {NOT_REUSED}" in guarded["Verify exact-head Stage-B shared cache"] and f"        if: {NOT_REUSED}" in guarded["Upload exact-head Stage-B cache"],
      "with a verdict standing in, nothing is materialized, sealed, verified or uploaded")
check(workflow.count(NOT_REUSED) == 5 and workflow.index("Run Stage-B admission prefix") < workflow.index("Chain fingerprint and environment") < workflow.index("Decide whether the chain verdict may stand in") < workflow.index("Materialize the chain inputs"),
      "the prefix runs first on every head; the decision comes before anything the chain needs")
shard_head = workflow.split("\n  stage-b-shard:\n", 1)[1].split("    name: stage-b-${{ matrix.name }}\n", 1)[0]
check([line for line in shard_head.split("\n") if line.strip()] == ["    needs: stage-b-admission", "    if: needs.stage-b-admission.outputs.chain_reused != 'true'"],
      "the shards are skipped only when the admission job reports a verified verdict; a failed admission still stops them")
check("continue-on-error" not in workflow, "nothing in the called workflow may fail quietly, the reuse steps included")
slices_call = caller.split("\n  stage-b-slices:\n", 1)[1].split("\n  stage-b-verdict:\n", 1)[0]
check("      allow_chain_reuse: ${{ vars.KALIV_STAGE_B_REUSE == '1' && github.event_name != 'workflow_dispatch' }}\n" in slices_call and caller.count("allow_chain_reuse") == 1,
      "the exact-head qualification allows reuse only when the owner's switch is 1, and never on a dispatched run")
for other in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
    text = code_of(other)
    if other.name not in {"_stage_b_slices.yml", "exact-head-qualification.yml"}:
        # The daily run reads the switch to decide whether its schedule runs the
        # chain at all (section 11 pins where). It passes no reuse on.
        reads_switch = other.name == "stage-b-chain-daily.yml"
        check("allow_chain_reuse" not in text and (reads_switch or "KALIV_STAGE_B_REUSE" not in text), f"{other.name} never allows reuse")
check("          CHAIN_REUSED: ${{ needs.stage-b-slices.outputs.chain_reused }}\n          CHAIN_VERDICT_RUN: ${{ needs.stage-b-slices.outputs.chain_verdict_run }}\n" in verdict_job,
      "the required check is told when a verdict stood in, and which run minted it")

# --- 13. the shadow job states its outcome where it can be counted --------------------
shadow_step = shadow_job.split("      - name: Shadow comparison\n", 1)[1].split("      - name: Mint a chain verdict\n", 1)[0]
notice_call = '          python3 scripts/stage_b_chain.py shadow-notice --report "$RUNNER_TEMP/stage-b-chain-shadow.json" || true\n'
check(shadow_step.count("shadow-notice") == 1 and notice_call in shadow_step and caller.count("shadow-notice") == 1
      and shadow_step.index('echo "lookup=$lookup" >> "$GITHUB_OUTPUT"') < shadow_step.index("shadow-notice") < shadow_step.index('if [ "$status" = "3" ]; then'),
      "the shadow step writes one notice, after its output and before the warning, and a notice that cannot be written does not end the step")
check(chain.SHADOW_NOTICE_TITLE == "stage-b-chain-shadow" and chain.SHADOW_OUTCOMES == ("agree", "disagree", "would-miss", "not-comparable")
      and chain.SHADOW_LOOKUPS == ("reusable", "not-reusable", "none", "unreadable"), "the notice's title and words are pinned")
reuse_titles = re.findall(r"::notice title=([a-z-]+)::", code_of(ROOT / "scripts" / "stage_b_verdict.sh"))
check(reuse_titles == ["stage-b-chain-verdict-reused"] and chain.SHADOW_NOTICE_TITLE not in reuse_titles,
      "the shadow notice and the reuse notice have titles of their own")

# --- 14. D10 in the qualification workflow: a red full run on main ends the reuse ------
record_failure_step = shadow_job.split("      - name: Record a failed chain run on main\n", 1)[1].split("      - name: Store the chain verdict\n", 1)[0]
check("        id: record_failure\n        if: >-\n          github.ref == 'refs/heads/main' &&\n          needs.stage-b-slices.result == 'failure' &&\n"
      "          (needs.stage-b-slices.outputs.admission_prefix == 'success' || needs.stage-b-slices.outputs.admission_cache_hit == 'true') &&\n          steps.shadow.outputs.lookup == 'reusable'\n        continue-on-error: true\n" in record_failure_step,
      "a failure is recorded only on main, only when the run was red behind a prefix that passed here or earlier on this head, and only next to a verdict that is still reusable")
check(record_failure_step.count("verdict-create --record-failure ") == 1 and "--all-jobs failure --out" in record_failure_step and '--ref "$GITHUB_REF"' in record_failure_step
      and '          rm -rf "$RUNNER_TEMP/stage-b-chain-verdict"\n' in record_failure_step and "          set -euo pipefail\n" in record_failure_step,
      "it writes a failure record for this run, in a directory emptied of the verdict that was looked up")
store_verdict_step = shadow_job.split("      - name: Store the chain verdict\n", 1)[1]
check("        if: steps.mint.outcome == 'success' || steps.record_failure.outcome == 'success'\n" in store_verdict_step and shadow_job.count("actions/cache/save@") == 1,
      "one store step saves whichever record was written, under the key that ends in this run")
check(shadow_job.count("--record-failure") == 1 and caller.count("--record-failure") == 1 and "steps.record_failure" not in verdict_job,
      "the failure record is written in the shadow job only, and the required check does not depend on it")
mint_step = shadow_job.split("      - name: Mint a chain verdict\n", 1)[1].split("      - name: Record a failed chain run on main\n", 1)[0]
check("needs.stage-b-slices.result == 'success'" in mint_step and "--record-failure" not in mint_step and "steps.shadow.outputs.lookup != 'reusable'" in mint_step,
      "minting and recording a failure exclude each other: one needs a green run, the other a red one")

# --- 11. D8: the daily full run on main -----------------------------------------------
daily = code_of(ROOT / ".github" / "workflows" / "stage-b-chain-daily.yml")
check("\non:\n  schedule:\n    - cron: \"17 3 * * *\"\n  workflow_dispatch:\n\n" in daily and daily.count("cron:") == 1
      and not re.search(r"^  (push|pull_request|pull_request_target|merge_group|workflow_run):", daily, flags=re.MULTILINE),
      "the daily run starts once a day and by hand, and on nothing a pull request can trigger")
check("\npermissions:\n  contents: read\n\njobs:\n" in daily and daily.count("permissions:") == 1, "it reads the repository and holds no other permission")
check("\nconcurrency:\n  group: stage-b-chain-daily-${{ github.ref }}\n  cancel-in-progress: false\n" in daily, "two daily runs on one ref do not cancel each other")
daily_jobs = re.findall(r"^  ([a-z0-9-]+):\n", daily.split("\njobs:\n", 1)[1], flags=re.MULTILINE)
check(daily_jobs == ["stage-b-slices", "record-chain-result"], f"it has the chain and the record job, nothing else: {daily_jobs}")
daily_call = daily.split("\n  stage-b-slices:\n", 1)[1].split("\n  record-chain-result:\n", 1)[0]
check(daily_call.strip("\n") == "    if: github.event_name == 'workflow_dispatch' || vars.KALIV_STAGE_B_REUSE == '1'\n"
                                 "    uses: ./.github/workflows/_stage_b_slices.yml\n    with:\n      head_sha: ${{ github.sha }}\n      fresh_admission: true",
      "the chain runs on the commit of the run, from scratch and with no reuse; on the schedule only while the reuse is switched on, by hand always")
check("allow_chain_reuse" not in daily and daily.count("KALIV_STAGE_B_REUSE") == 1,
      "the daily run cannot reuse a verdict; the switch only decides whether the schedule runs the chain")
check("      fresh_admission:\n        required: false\n        type: boolean\n        default: false\n" in workflow, "a fresh admission is off unless the caller asks for it")
restore_step = workflow.split("      - name: Restore exact-head Stage-B shared cache\n", 1)[1].split("\n\n", 1)[0]
check(restore_step.startswith("        id: stage_b_shared_cache\n        if: ${{ !inputs.fresh_admission }}\n        uses: actions/cache@") and workflow.count("fresh_admission") == 2,
      "with a fresh admission the per-SHA cache is neither read nor written, and nothing else changes")
for other in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
    if other.name not in {"_stage_b_slices.yml", "stage-b-chain-daily.yml"}:
        check("fresh_admission" not in code_of(other), f"{other.name} keeps the per-SHA admission cache")
record_job = daily.split("\n  record-chain-result:\n", 1)[1]
check("    needs: [stage-b-slices]\n    if: >-\n      !cancelled() && github.ref == 'refs/heads/main' &&\n      needs.stage-b-slices.outputs.admission_prefix == 'success' &&\n"
      "      (needs.stage-b-slices.result == 'success' || needs.stage-b-slices.result == 'failure')\n" in record_job,
      "only main records, only after a green prefix, and only a run that ended green or red")
check("      EXPECTED_SHA: ${{ github.sha }}\n      RESULT: ${{ needs.stage-b-slices.result }}\n      CHAIN_RAN: ${{ needs.stage-b-slices.outputs.chain_ran }}\n"
      "      ENVIRONMENT: ${{ needs.stage-b-slices.outputs.chain_environment }}\n" in record_job,
      "the record is written from the called workflow's own result and the chain's runner key")
check("continue-on-error" not in daily and "          set -euo pipefail\n" in record_job, "a record that cannot be written is a red job")
check(record_job.count("verdict-create") == 2 and record_job.count("--record-failure") == 1 and record_job.count('--ref "$GITHUB_REF"') == 2
      and record_job.count('--run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT"') == 2
      and '          if [ "$RESULT" = "success" ] && [ "$CHAIN_RAN" = "success" ]; then\n' in record_job
      and '          elif [ "$RESULT" = "failure" ]; then\n' in record_job
      and "--all-jobs success --out" in record_job and "--record-failure" in record_job.split('elif [ "$RESULT" = "failure" ]; then', 1)[1].split("else", 1)[0]
      and "--all-jobs failure --out" in record_job,
      "a verdict is written only for a green run whose chain ran here, a failure only for a red run")
daily_prefix = "modelrig-stage-b-chain-verdict-v1-${{ needs.stage-b-slices.outputs.chain_environment }}-${{ steps.record.outputs.fingerprint }}-"
store_step = record_job.split("      - name: Store the record\n", 1)[1]
check(f"          key: {daily_prefix}${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}\n" in store_step
      and "        uses: actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9" in store_step and "if:" not in store_step,
      "the record is stored under the lookup's prefix, ending in this run")
check(re.sub(r"\$\{\{ [a-z_.-]+ \}\}", "<>", daily_prefix) == re.sub(r"\$\{\{ [a-z_.-]+ \}\}", "<>", slices_prefix) == re.sub(r"\$\{\{ [a-z_.-]+ \}\}", "<>", prefix),
      "the daily run, the shadow job and the lookup share one key layout")
verdict_dir = "          path: ${{ runner.temp }}/stage-b-chain-verdict\n"
check(verdict_dir in store_step and verdict_dir in lookup_step and caller.count(verdict_dir) == 2,
      "every lookup and every store names the same directory, so the cache version is the same")
check(daily.count("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1") == 1 and daily.count("actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0") == 1
      and "        with:\n          ref: ${{ github.sha }}\n" in record_job, "the record job checks out the commit of the run with the pinned actions")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
