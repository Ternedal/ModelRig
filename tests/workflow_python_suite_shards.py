#!/usr/bin/env python3
"""Contract for running the exact-head Python suite in shards.

exact-head-qualification runs the repository's Python suite on five machines: the same
loop over the same files, each machine taking every fifth file, and exact-head-core, the
required check, needs the shards and judges their records. Held here:

  * scripts/python_suite_shards.py: the judgement goes by the tests' names, on the
    commit under test; every way a record can be short, doubled or foreign is refused,
  * the shard step's own script, taken from the workflow and run with bash on a small
    stand-in tree: the five shards run every file once; a failing test, and a shard
    number that is not one, are failures,
  * the guard step's own script, run with every result a needed job can have,
  * and the wiring, read as code.

Run: python3 tests/workflow_python_suite_shards.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from support.source_code import code_of  # noqa: E402

SPEC = importlib.util.spec_from_file_location("python_suite_shards", ROOT / "scripts" / "python_suite_shards.py")
S = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(S)

WORKFLOW_PATH = ROOT / ".github" / "workflows" / "exact-head-qualification.yml"
RAW = WORKFLOW_PATH.read_text(encoding="utf-8")
CODE = code_of(WORKFLOW_PATH)
SHARDS = 5
SHA = "a" * 40
GLOBS = "tests/backend_*.py tests/e2e.py tests/worker_*.py tests/workflow_*.py"
DELEGATED = "tests/workflow_stage_b_physical_gate.py"

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


def job(name: str, text: str = CODE) -> str:
    return re.split(r"\n  [a-z0-9-]+:\n", text.split(f"\n  {name}:\n", 1)[1], maxsplit=1)[0]


def script(job_name: str, step: str) -> str:
    """The `run: |` script of a step, as the workflow file has it."""
    body = job(job_name, RAW).split(f"      - name: {step}\n", 1)[1]
    lines = body.split("        run: |\n", 1)[1].split("\n")
    out = []
    for line in lines:
        if line.strip() and not line.startswith("          "):
            break
        out.append(line[10:])
    return "\n".join(out).rstrip("\n") + "\n"


print("-- 1. the judgement goes by the tests' names")
TESTS = [f"tests/workflow_t{i:02d}.py" for i in range(12)]


def records(tmp: Path, plan: dict[int, list[tuple[str, str]]], *, sha: str = SHA, shards: int = SHARDS, header: dict | None = None) -> list[Path]:
    out = []
    for shard, rows in plan.items():
        path = tmp / f"shard-{shard}-of-{shards}.tsv"
        first = (header or {}).get(shard, f"#\t{sha}\t{shard}\t{shards}")
        path.write_text(first + "\n" + "".join(f"{name}\t{status}\t3\n" for name, status in rows), encoding="utf-8")
        out.append(path)
    return out


def good_plan() -> dict[int, list[tuple[str, str]]]:
    return {shard: [(name, "0") for index, name in enumerate(TESTS) if index % SHARDS + 1 == shard] for shard in range(1, SHARDS + 1)}


def judged(plan, **kwargs) -> str:
    expected = kwargs.pop("expected", TESTS)
    with tempfile.TemporaryDirectory() as tmp:
        problems, _ = S.verdict(records(Path(tmp), plan, **kwargs), expected, SHARDS, SHA)
    return " | ".join(problems)


check(judged(good_plan()) == "", "five records that together ran every test once, on the commit, pass")
plan = good_plan()
plan[3] = plan[3][:-1]
check("was not run by any shard" in judged(plan), "a test that no shard ran is refused")
plan = good_plan()
plan[3] = plan[3][:-1] + [("tests/workflow_other.py", "0")]
check("was not run by any shard" in judged(plan) and "is not a file of the suite" in judged(plan),
      "the right number of tests, one of them another test, is refused")
plan = good_plan()
plan[2] = plan[2] + [plan[1][0]]
check("was run 2 times (shards [1, 2])" in judged(plan), "a test run by two shards is refused")
plan = good_plan()
plan[2] = plan[2] + [plan[2][0]]
check("was run 2 times" in judged(plan), "a test run twice by one shard is refused")
plan = good_plan()
plan[4] = [(plan[4][0][0], "1")] + plan[4][1:]
check("ended 1 in shard 4" in judged(plan), "a test that ended 1 is refused")
plan = {1: [(name, "0") for name in TESTS], 2: [], 3: [], 4: [], 5: []}
check("tests/workflow_t01.py: was run by shard 1; the loop gives it to shard 2" in judged(plan) and judged(plan).count("the loop gives it to") == 9,
      "every test run once, but all by shard 1 next to four records with no tests, is refused (review 6584065008, note A)")
plan = good_plan()
plan[1], plan[2] = [plan[2][0]] + plan[1][1:], [plan[1][0]] + plan[2][1:]
check("tests/workflow_t00.py: was run by shard 2; the loop gives it to shard 1" in judged(plan) and "tests/workflow_t01.py: was run by shard 1" in judged(plan),
      "two tests that changed shards are refused")
check(judged(good_plan(), expected=list(reversed(TESTS))).count("the loop gives it to") > 0,
      "the shard a test belongs to follows the order the suite's files are given in")
plan = good_plan()
plan[4] = [(plan[4][0][0], "124")] + plan[4][1:]
check("ended 124 in shard 4" in judged(plan), "a test that timed out is refused")
plan = good_plan()
plan[4] = [(plan[4][0][0], "")] + plan[4][1:]
check("ended  in shard 4" in judged(plan), "a test with no exit status is refused")
plan = good_plan()
del plan[5]
check("no record from shard 5" in judged(plan) and "was not run by any shard" in judged(plan), "a missing shard is refused")
check("is of commit" in judged(good_plan(), sha="b" * 40), "records of another commit are refused")
check("is of commit" in judged(good_plan(), header={2: f"#\t{'c' * 40}\t2\t{SHARDS}"}), "one record of another commit is refused")
check("says 4 shards, 5 expected" in judged(good_plan(), header={2: f"#\t{SHA}\t2\t4"}), "a record that says another number of shards is refused")
check("two records from shard 1" in judged(good_plan(), header={2: f"#\t{SHA}\t1\t{SHARDS}"}) and "no record from shard 2" in judged(good_plan(), header={2: f"#\t{SHA}\t1\t{SHARDS}"}),
      "two records that both say shard 1 are refused")
check("is not one of 1 to 5" in judged(good_plan(), header={2: f"#\t{SHA}\t6\t{SHARDS}"}), "a shard number outside 1 to 5 is refused")
check("the first line is not" in judged(good_plan(), header={2: "tests/workflow_t01.py\t0\t3"}), "a record without its first line is refused")
plan = good_plan()
plan[1] = [("tests/workflow_t00.py", "0\tx")] + plan[1][1:]
check("not 'path<TAB>exit<TAB>seconds'" in judged(plan), "a line that is not three fields is refused")
check("the suite's list is empty" in judged(good_plan(), expected=[]), "an empty list of the suite is refused")
check("names a file twice" in judged(good_plan(), expected=TESTS + TESTS[:1]), "a list that names a file twice is refused")
with tempfile.TemporaryDirectory() as tmp:
    empty = Path(tmp) / "shard-1-of-5.tsv"
    empty.write_text("")
    problems, _ = S.verdict([empty], TESTS, SHARDS, SHA)
check(any("is empty" in p for p in problems), "an empty record is refused")
check(S.verdict([], TESTS, 0, SHA)[0] == ["0 shards is not a number of shards"], "0 shards is refused")
check(len(S.verdict([], TESTS, SHARDS, SHA)[0]) == SHARDS + len(TESTS), "no records at all: every shard and every test is missing")

print("\n-- 2. the verdict command, on a tree")
with tempfile.TemporaryDirectory() as tmp:
    tree = Path(tmp)
    (tree / "tests").mkdir()
    for name in TESTS + [DELEGATED]:
        (tree / name).write_text("print('x')\n")
    recs = tree / "records"
    recs.mkdir()
    records(recs, good_plan())
    before = os.getcwd()
    os.chdir(tree)
    try:
        arguments = ["verdict", "--records", str(recs), "--shards", "5", "--sha", SHA, "--delegated", DELEGATED, "--"]
        files = sorted(str(p) for p in Path("tests").glob("workflow_*.py")) + ["tests/e2e.py"]
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = S.main(arguments + files)
        check(code == 0 and "IN SHARDS: OK; 5 records, 12 tests run, 12 in the suite" in shown.getvalue(),
              "the delegated file and a glob that matched nothing are not part of the suite, as in the loop")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = S.main(["verdict", "--records", str(recs), "--shards", "5", "--sha", SHA, "--"] + files)
        check(code == 1 and f"{DELEGATED}: was not run by any shard" in shown.getvalue(), "without --delegated the delegated file is missed, and the command fails")
        (tree / "tests" / "workflow_new.py").write_text("print('x')\n")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = S.main(arguments + files + ["tests/workflow_new.py"])
        check(code == 1 and "tests/workflow_new.py: was not run by any shard" in shown.getvalue(), "a test on the commit that no shard ran fails the command")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            code = S.main(["verdict", "--records", str(tree / "nowhere"), "--shards", "5", "--sha", SHA, "--"] + files)
        check(code == 1 and "no record from shard 1" in shown.getvalue(), "a records directory that is not there fails the command")
    finally:
        os.chdir(before)

print("\n-- 3. the shard step's own script, run on a stand-in tree")
SHARD_STEP = "Full repository Python suite on exact head, one shard"
shard_script = script("exact-head-suite", SHARD_STEP)
check("for f in " + GLOBS + "; do" in shard_script and "${{" not in shard_script, "the script is the loop over the suite's globs and takes nothing from an expression")


def run_shards(tree: Path, shard_values=range(1, SHARDS + 1), shards: str = "5"):
    out = {}
    for shard in shard_values:
        env = {**os.environ, "RUNNER_TEMP": str(tree / "temp"), "EXPECTED_SHA": SHA, "SHARD": str(shard), "SHARDS": shards,
               "MODELRIG_BIN": "/nonexistent", "PYTHONUNBUFFERED": "1"}
        done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", shard_script], cwd=tree, env=env,
                              capture_output=True, text=True, timeout=120)
        out[shard] = done
    return out


def stand_in(tree: Path, failing: str | None = None) -> list[str]:
    (tree / "tests").mkdir()
    names = ([f"tests/backend_{c}.py" for c in "abc"] + ["tests/e2e.py"] + [f"tests/worker_{c}.py" for c in "abcd"]
             + [f"tests/workflow_{c}.py" for c in "abcdefg"] + [DELEGATED])
    for name in names:
        (tree / name).write_text(f"import sys\nprint('ran {name}')\nsys.exit({1 if name == failing else 0})\n")
    (tree / "tests" / "not_in_the_suite.py").write_text("raise SystemExit(9)\n")
    return [n for n in names if n != DELEGATED]


with tempfile.TemporaryDirectory() as tmp:
    tree = Path(tmp)
    suite = stand_in(tree)
    results = run_shards(tree)
    check(all(r.returncode == 0 for r in results.values()), f"the five shards end 0 ({[r.returncode for r in results.values()]}; {results[1].stderr[-200:]})")
    found = sorted((tree / "temp" / "exact-head-suite").glob("*.tsv"))
    check([p.name for p in found] == [f"shard-{k}-of-5.tsv" for k in range(1, 6)], "each shard wrote its own record")
    problems, seen = S.verdict(found, suite, SHARDS, SHA)
    check(problems == [] and seen["ran"] == len(suite) == 15, f"together they ran each of the 15 files once, and the verdict passes ({problems})")
    ran_by = {k: [line.split("\t")[0] for line in p.read_text().split("\n")[1:] if line] for k, p in zip(range(1, 6), found)}
    check(all(ran_by[k] == [name for index, name in enumerate(suite) if index % 5 + 1 == k] for k in ran_by),
          "a shard runs every fifth file, counted in the loop's own order, and the delegated file takes no number")
    check(all(f"DELEGATED: {DELEGATED} -> _stage_b_slices.yml" in r.stdout for r in results.values())
          and not any("not_in_the_suite" in r.stdout for r in results.values()), "the delegated file is named and not run; a file outside the globs is not touched")
    check("SHARD: 1 of 5 ran 3 of the 15 tests of the suite (exit 0)" in results[1].stdout and "TIMING: tests/backend_a.py" in results[1].stdout
          and "TIMEOUT_BOUND: tests/backend_a.py 1200s" in results[1].stdout, "the shard says what it ran, with the loop's timing and bound lines")
    first_line = found[2].read_text().split("\n")[0]
    check(first_line == f"#\t{SHA}\t3\t5", "the record's first line names the commit and the shard")

with tempfile.TemporaryDirectory() as tmp:
    tree = Path(tmp)
    suite = stand_in(tree, failing="tests/worker_a.py")  # index 4 -> shard 5; the shard's later files: workflow_b (9), workflow_g (14)
    results = run_shards(tree)
    check(results[5].returncode == 1 and all(results[k].returncode == 0 for k in (1, 2, 3, 4)), "the shard with a failing test ends with that test's status; the others end 0")
    check("FAILED: tests/worker_a.py (exit 1)" in results[5].stdout and "tests/workflow_b.py" not in results[5].stdout, "it stops at the first failure, as the loop did")
    found = sorted((tree / "temp" / "exact-head-suite").glob("*.tsv"))
    problems, _ = S.verdict(found, suite, SHARDS, SHA)
    check(any("tests/worker_a.py: ended 1 in shard 5" in p for p in problems) and any("tests/workflow_b.py: was not run by any shard" in p for p in problems),
          "and the records say so: the failed test by name, and the ones the shard did not reach")

# Review 6584065008, P2.1. This test runs the shard's own script, and the suite runs this test: with a log at a fixed path
# the run inside emptied the log of the run it was part of and wrote its made-up failures there. A shard's script is run
# here over a tree with a test that passes, a test that itself runs the script on a tree with a failing test, and a test
# that fails. The outer log must hold the first test's output and the real failure, and not the inner run's failure.
with tempfile.TemporaryDirectory() as tmp:
    outer = Path(tmp) / "outer"
    inner = Path(tmp) / "inner"
    for tree in (outer, inner):
        (tree / "tests").mkdir(parents=True)
    (outer / "shard.sh").write_text(shard_script)
    (outer / "tests" / "backend_a.py").write_text("print('the earlier test ran')\n")
    (outer / "tests" / "workflow_m_inner.py").write_text(
        "import os, subprocess, sys\n"
        f"env = {{**os.environ, 'RUNNER_TEMP': {str(inner / 'temp')!r}, 'SHARD': '1', 'SHARDS': '1'}}\n"
        f"done = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', open({str(outer / 'shard.sh')!r}).read()],\n"
        f"                      cwd={str(inner)!r}, env=env, capture_output=True, text=True)\n"
        "print('the inner run ended', done.returncode)\n"
        "sys.exit(0 if done.returncode == 1 else 1)\n")
    (outer / "tests" / "workflow_z_real_failure.py").write_text("import sys\nprint('the real failure')\nsys.exit(1)\n")
    (inner / "tests" / "workflow_fixture_fails.py").write_text("import sys\nprint('a made-up failure')\nsys.exit(1)\n")
    env = {**os.environ, "RUNNER_TEMP": str(outer / "temp"), "EXPECTED_SHA": SHA, "SHARD": "1", "SHARDS": "1", "MODELRIG_BIN": "/nonexistent"}
    done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", shard_script], cwd=outer, env=env, capture_output=True, text=True, timeout=120)
    outer_log = outer / "temp" / "exact-head-python.log"
    inner_log = inner / "temp" / "exact-head-python.log"
    kept = outer_log.read_text() if outer_log.exists() else ""
    check(done.returncode == 1 and "the inner run ended 1" in done.stdout, "the outer run fails on its real failure, and the run inside it ran and failed as made up")
    check("the earlier test ran" in kept and "===== tests/backend_a.py =====" in kept, "the outer log still holds the test that ran before the run inside it")
    check("FAILED: tests/workflow_z_real_failure.py (exit 1)" in kept and "the real failure" in kept, "and the real failure that came after")
    check("workflow_fixture_fails" not in kept and "a made-up failure" not in kept, "and nothing of the made-up failure of the run inside")
    check(inner_log.exists() and "FAILED: tests/workflow_fixture_fails.py (exit 1)" in inner_log.read_text(), "which is in the inner run's own log")
    rows = [line.split("\t")[:2] for line in (outer / "temp" / "exact-head-suite" / "shard-1-of-1.tsv").read_text().split("\n")[1:] if line]
    check(rows == [["tests/backend_a.py", "0"], ["tests/workflow_m_inner.py", "0"], ["tests/workflow_z_real_failure.py", "1"]], "the outer record is the outer run's three tests")
check("/tmp" not in shard_script and shard_script.count('log="$RUNNER_TEMP/exact-head-python.log"') == 1 and shard_script.count('tee -a "$log"') == 6
      and shard_script.count(': > "$log"') == 1,
      "the shard's script names no fixed path: its log and its record are under its own RUNNER_TEMP")

with tempfile.TemporaryDirectory() as tmp:
    tree = Path(tmp)
    stand_in(tree)
    for shard, shards in (("0", "5"), ("6", "5"), ("", "5"), ("1", ""), ("1", "12"), ("x", "5"), ("2", "1")):
        done = run_shards(tree, [shard], shards)[shard]
        check(done.returncode == 1 and "TIMING" not in done.stdout, f"SHARD={shard!r} SHARDS={shards!r} is refused before any test runs")
    check(not (tree / "temp").exists() or not list((tree / "temp").rglob("*.tsv")), "and no record is written")

print("\n-- 4. the guard step's own script")
guard = script("exact-head-core", "Every shard of the Python suite succeeded")
for result in ("success", "failure", "cancelled", "skipped", ""):
    done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", guard], env={**os.environ, "SUITE_RESULT": result},
                          capture_output=True, text=True, timeout=30)
    check((done.returncode == 0) == (result == "success"), f"the shards' result {result!r} {'passes' if result == 'success' else 'fails'} the guard")

print("\n-- 5. the wiring, read as code")
suite_job = job("exact-head-suite")
core_job = job("exact-head-core")
check("shard: [1, 2, 3, 4, 5]" in suite_job and 'SHARDS: "5"' in suite_job and "SHARD: ${{ matrix.shard }}" in suite_job and "--shards 5" in core_job,
      "five shards: the matrix, the loop and the verdict say the same number")
check("fail-fast: false" in suite_job and "continue-on-error" not in suite_job and "continue-on-error" not in core_job, "every shard runs, and a failure is a failure")
check("    if: github.event_name != 'pull_request' || github.event.action != 'closed'\n" in suite_job and "draft" not in suite_job.split("    steps:\n", 1)[0],
      "the shards run when exact-head-core ran before: on drafts too, not on a closed pull request")
sha_expr = "${{ github.event_name == 'pull_request' && github.event.pull_request.head.sha || github.sha }}"
check(suite_job.count(f"ref: {sha_expr}") == 1 and suite_job.count(f"EXPECTED_SHA: {sha_expr}") == 2 and 'test "$actual" = "$EXPECTED_SHA"' in suite_job,
      "a shard checks out the exact head, asserts it, and writes that commit in its record")
check("pip install -r worker/requirements.txt --break-system-packages" in suite_job and "go build -o /tmp/modelrig-server ./cmd/modelrig-server" in suite_job
      and "build==1.3.0 wheel==0.46.2 setuptools==75.8.2" in suite_job and "MODELRIG_BIN: /tmp/modelrig-server" in suite_job,
      "a shard is set up as the job was before the suite: worker deps, the packaging toolchain, the backend")
loop = code_of(WORKFLOW_PATH).split(SHARD_STEP, 1)[1].split("      - name:", 1)[0]
marks = ['[ -e "$f" ] || continue', f'if [ "$f" = "{DELEGATED}" ]; then', "index=$((index + 1))", 'if [ $(( (index - 1) % SHARDS + 1 )) -ne "$SHARD" ]; then',
         'timeout --signal=TERM --kill-after=30s "${timeout_seconds}s" env PYTHONPATH=worker PYTHONUNBUFFERED=1 python3 -u "$f" 2>&1 | tee -a "$log"',
         "test_status=${PIPESTATUS[0]}", "printf '%s\\t%s\\t%s\\n' \"$f\" \"$test_status\" \"$elapsed\" >> \"$record\"", 'if [ "$test_status" -ne 0 ]; then', "break",
         'exit "$status"']
places = [loop.find(mark) for mark in marks]
check(-1 not in places and places == sorted(places),
      "the loop is the one that was there: a missing or delegated file takes no number, the test runs under the same bound, its line is recorded before a failure stops the shard")
check(CODE.count("for f in tests/") == 1 and "for f in tests/" not in core_job and "Full repository Python suite on exact head\n" not in CODE,
      "the suite is run by the shards only; exact-head-core no longer runs it in one piece")
failed_log = suite_job.split("- name: Upload exact-head failed Python log", 1)[1].split("\n      - name:", 1)[0]
check("if: failure()" in failed_log and "path: ${{ runner.temp }}/exact-head-python.log" in failed_log and "if-no-files-found: error" in failed_log
      and "name: exact-head-python-failure-${{ matrix.shard }}" in failed_log and "/tmp/exact-head-python.log" not in CODE,
      "the log a failed shard uploads is the one its script wrote, under the runner's temp")
keep = suite_job.split("- name: Keep the record of what the shard ran", 1)[1]
check("if: always()" in keep and "name: exact-head-suite-${{ matrix.shard }}" in keep and "if-no-files-found: error" in keep,
      "the record is kept also when the shard failed, and a shard without one fails")
head = core_job.split("    steps:\n", 1)[0]
check("    needs: [exact-head-suite]\n" in head and "    if: >-\n      !cancelled() &&\n      (github.event_name != 'pull_request' || github.event.action != 'closed')\n" in head,
      "exact-head-core needs the shards and runs also when one failed (a skipped job would count as passed)")
guard_step = core_job.split("- name: Every shard of the Python suite succeeded", 1)[1].split("\n      - name:", 1)[0]
check("SUITE_RESULT: ${{ needs.exact-head-suite.result }}" in guard_step, "the guard reads the shards' result")
fetch = core_job.split("- name: Fetch the records of the shards", 1)[1].split("\n      - name:", 1)[0]
verdict_step = core_job.split("- name: The shards together ran every test of the suite once, on this commit", 1)[1].split("\n      - name:", 1)[0]
check("pattern: exact-head-suite-*" in fetch and "merge-multiple: true" in fetch, "the five records are fetched")
check('python3 scripts/python_suite_shards.py verdict --records "$RUNNER_TEMP/exact-head-suite" --shards 5 --sha "$EXPECTED_SHA"' in verdict_step
      and f"--delegated {DELEGATED} --" in verdict_step and GLOBS in verdict_step and f"EXPECTED_SHA: {sha_expr}" in verdict_step,
      "the verdict is given the commit, the delegated file and the loop's own globs")
order = [core_job.find(mark) for mark in ("Assert exact checkout authority", "Every shard of the Python suite succeeded", "Fetch the records of the shards",
                                         "The shards together ran every test of the suite once, on this commit", "Version sites match VERSION",
                                         "DevControl DC-L01 through DC-L13 tests on exact head")]
check(-1 not in order and order == sorted(order), "the three steps come right after the checkout is asserted, before the job's own work")
shadow = job("stage-b-chain-shadow")
check("    needs: [exact-head-core, exact-head-suite, release-class, stage-b-slices, stage-b-verdict]\n" in shadow
      and "needs.exact-head-suite.result == 'success'" in shadow,
      "the shadow job, which asks every job a push runs for success by name, asks the shards too")
tool = code_of(ROOT / "scripts" / "python_suite_shards.py")
check("import subprocess" not in tool and "urllib" not in tool and "open(" not in tool.replace("path.read_text", ""),
      "the verdict tool only reads the records it is given")

print(f"\n===== PYTHON SUITE IN SHARDS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
