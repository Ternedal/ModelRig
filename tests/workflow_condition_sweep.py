#!/usr/bin/env python3
"""Contract for scripts/workflow_condition_sweep.py.

On 29/12/2026 the step that mints a Stage B chain verdict could never run: its
condition asked ``release-class`` for success, and GitHub skips that job on a
push. The tests of the day computed 20,480 combinations against the rule as it
was written, not against what GitHub delivers; the review accepted it; the
first green run on ``main`` minted nothing.

This test pins the sweep that finds that kind of defect, and then runs it on
the workflows of this checkout:

* the sweep's picture of which jobs GitHub runs is held against four real runs
  of exact-head-qualification, job by job;
* the workflow as it stood on ``main`` that evening is reported as DEAD, and
  the same defect one level down (inside an ``||``) as DEAD-SIDE;
* the sweep's own reader of workflow files stops rather than guess;
* no workflow here has a condition on another job's result that can never hold.

Run: python3 tests/workflow_condition_sweep.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import workflow_condition_sweep as tool  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
U = tool.UNKNOWN
passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {label}")


def kinds(findings: list[dict]) -> list[str]:
    return sorted(finding["kind"] for finding in findings)


def sweep(text: str) -> tuple[list[dict], list[tuple], dict]:
    return tool.sweep_workflow("fixture.yml", text)


# --------------------------------------------------------------------------
print("== the expression language ==")


def value(expression: str, **known: object) -> object:
    return tool.truth(tool.evaluate(tool.parse(expression), lambda key: known.get(key.replace(".", "_").replace("-", "_"), U), lambda name, arguments: U))


for expression, known, want in (
    ("a == 'x'", {"a": "x"}, True),
    ("a == 'X'", {"a": "x"}, True),
    ("a != 'x'", {"a": "x"}, False),
    ("a == 'x' && b == 'y'", {"a": "x", "b": "y"}, True),
    ("a == 'x' && b == 'y'", {"a": "x", "b": "z"}, False),
    ("a == 'x' && b == 'y'", {"a": "x"}, U),
    ("a == 'x' && b == 'y'", {"b": "z"}, False),
    ("a == 'x' || b == 'y'", {"b": "y"}, True),
    ("a == 'x' || b == 'y'", {"b": "z"}, U),
    ("a == 'x' || b == 'y'", {"a": "q", "b": "z"}, False),
    ("!(a == 'x')", {"a": "x"}, False),
    ("!(a == 'x')", {}, U),
    ("a != true", {"a": None}, True),
    ("a != true", {"a": True}, False),
    ("a != 'closed'", {"a": None}, True),
    ("a == ''", {"a": None}, True),
    ("a", {"a": ""}, False),
    ("a", {"a": "false"}, True),
    ("a == 'it''s'", {"a": "it's"}, True),
    ("(a == 'x' || a == 'y') && b == 'z'", {"a": "y", "b": "z"}, True),
    ("a == 'x' && (b == 'y' || c == 'z')", {"a": "x", "b": "n", "c": "n"}, False),
):
    check(value(expression, **known) is want, f"{expression} with {known} is {want!r}")
for broken in ("a ==", "a == 'x", "(a == 'x'", "a == 'x' b", "", "a @ b"):
    try:
        tool.parse(broken)
        check(False, f"{broken!r} is refused")
    except tool.Unreadable:
        check(True, f"{broken!r} is refused")
check(tool.condition_text("${{ a ==\n   'x' }}") == "a == 'x'", "the ${{ }} wrapper and line breaks are taken off")
check(tool.show(tool.parse("!a && (b == 'x' || c != true)")) == "(!a && (b == 'x' || c != true))", "a condition is shown the way it reads")

# --------------------------------------------------------------------------
print("== the reader of workflow files ==")

STYLES = """\
name: styles
"on":
  push:
    branches:
      - main
    tags: ['v*']
  pull_request:
    types: [opened, closed]   # a comment
  workflow_call:
    inputs:
      tags:
        type: string
jobs:
  first:
    runs-on: ubuntu-latest
    steps:
    - name: same indent as steps
      if: github.ref == 'refs/heads/main'  # trailing comment
      run: |
        echo "name: not a key"
        echo done
    - uses: actions/checkout@v4
      with:
        list:
          - if-looking: value
      if: >-
        github.event_name == 'push' &&
        github.ref == 'refs/heads/main'
  second:
    needs: first
    if: ${{ needs.first.result == 'success' }}
    uses: ./.github/workflows/other.yml
  third:
    needs:
      - first
      - second
    if: github.event_name == 'push' &&
      needs.first.result == 'success'
    steps:
      - id: only
        if: "needs.second.result != 'failure'"
        run: 'true'
  fourth:
    needs: [first, 'third']
    strategy:
      matrix:
        include:
          - name: not a step
"""
styles = tool.read_workflow(STYLES)
check(styles["on"] == {"push": {"branches": ["main"], "tags": ["v*"]}, "pull_request": {"types": ["opened", "closed"]}, "workflow_call": {}},
      "events are read with their branches, tags and types; an input named tags is not the event's tags")
check(list(styles["jobs"]) == ["first", "second", "third", "fourth"], "jobs are read in order")
check([body["needs"] for body in styles["jobs"].values()] == [[], ["first"], ["first", "second"], ["first", "third"]], "needs are read as a name, a block list and an inline list")
check(styles["jobs"]["first"]["steps"] == [
    {"name": "same indent as steps", "id": None, "uses": None, "if": "github.ref == 'refs/heads/main'"},
    {"name": None, "id": None, "uses": "actions/checkout@v4", "if": "github.event_name == 'push' && github.ref == 'refs/heads/main'"},
], "steps at the indent of steps:, a trailing comment, a script and a folded condition are read")
check(styles["jobs"]["second"]["if"] == "${{ needs.first.result == 'success' }}" and styles["jobs"]["second"]["uses"] == "./.github/workflows/other.yml",
      "a job that calls another workflow is read")
check(styles["jobs"]["third"]["if"] == "github.event_name == 'push' && needs.first.result == 'success'" and styles["jobs"]["third"]["steps"][0]["if"] == "needs.second.result != 'failure'",
      "a condition over two plain lines and a quoted one are read")
check(styles["jobs"]["fourth"]["steps"] == [], "a list elsewhere in a job is not taken for steps")
check(kinds(sweep(STYLES)[0]) == [], "and the sweep places every 'if:' and 'needs:' line of that file")
check(kinds(sweep(STYLES.replace("\n", "\r\n"))[0]) == [], "also when its lines end the Windows way")
for label, text in (
    ("a condition where the reader does not look", STYLES.replace("          - name: not a step", "          - name: not a step\n            if: needs.first.result == 'success'")),
    ("a line that only looks like needs:, inside a script", STYLES.replace('        echo done', '        needs: nothing')),
    ("a job named twice", STYLES + "  first:\n    runs-on: ubuntu-latest\n"),
    ("a tab in the indentation", STYLES.replace("  second:", "\tsecond:")),
    ("a line that is neither a key nor a list item", STYLES.replace("  second:", "  second")),
    ("needs in a circle", STYLES.replace("    runs-on: ubuntu-latest\n    steps:\n    - name: same", "    needs: fourth\n    steps:\n    - name: same")),
):
    check(text != STYLES and kinds(sweep(text)[0]) == ["UNREADABLE"], f"{label}: the sweep stops and says so")
if importlib.util.find_spec("yaml") is not None:
    import yaml  # noqa: E402

    def as_list(found: object) -> list[str]:
        return [] if found is None else [str(item) for item in found] if isinstance(found, list) else [str(found)]

    def as_text(found: object) -> str | None:
        return None if found is None else tool.condition_text(str(found).lower() if isinstance(found, bool) else found)

    differing = []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        events = document.get("on", document.get(True))
        events = {events: {}} if isinstance(events, str) else {name: {} for name in events} if isinstance(events, list) else {name: spec if isinstance(spec, dict) else {} for name, spec in (events or {}).items()}
        want = {
            "on": {str(name): {key: as_list(spec[key]) for key in ("types", "branches", "tags") if spec.get(key) is not None} for name, spec in events.items()},
            "jobs": {str(job): {"needs": as_list(body.get("needs")), "if": as_text(body.get("if")), "uses": body.get("uses"),
                                "steps": [{"name": None if step.get("name") is None else str(step["name"]), "id": step.get("id"), "uses": step.get("uses"), "if": as_text(step.get("if"))} for step in body.get("steps") or []]}
                     for job, body in (document.get("jobs") or {}).items()},
        }
        got = tool.read_workflow(path.read_text(encoding="utf-8"))
        got = {"on": got["on"], "jobs": {job: {"needs": body["needs"], "if": as_text(body["if"]), "uses": body["uses"], "steps": [{**step, "if": as_text(step["if"])} for step in body["steps"]]} for job, body in got["jobs"].items()}}
        if got != want or list(got["jobs"]) != list(want["jobs"]):
            differing.append(path.name)
    check(differing == [], f"the reader and PyYAML read every workflow here alike (differing: {differing})")
else:
    print("  note: PyYAML is not installed here; the reader is not held against it in this run")

# --------------------------------------------------------------------------
print("== which jobs GitHub runs: the sweep against four real runs ==")

MINT_AS_LANDED = ("github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.exact-head-core.result == 'success' && "
                  "needs.release-class.result == 'success' && needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success' && "
                  "steps.shadow.outputs.lookup != '' && steps.shadow.outputs.lookup != 'reusable'")
MINT_FIXED = MINT_AS_LANDED.replace("needs.release-class.result == 'success'", "(needs.release-class.result == 'success' || needs.release-class.result == 'skipped')")
RELEASE_CLASS = "(github.event_name == 'pull_request' && github.event.action != 'closed') || github.event_name == 'merge_group'"
SHADOW_NEEDS = "[exact-head-core, release-class, stage-b-slices, stage-b-verdict]"


def qualification(mint: str = MINT_AS_LANDED, release_class: str = RELEASE_CLASS, shadow_needs: str = SHADOW_NEEDS, extra_step: str = "") -> str:
    """The job graph of exact-head-qualification.yml as it stood on main at fa7354d8."""
    return f"""\
name: exact-head-qualification
on:
  push:
    branches: [main]
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review, closed]
  merge_group:
    types: [checks_requested]
  workflow_dispatch:
jobs:
  exact-head-core:
    if: github.event_name != 'pull_request' || github.event.action != 'closed'
    runs-on: ubuntu-latest
  release-class:
    if: {release_class}
    runs-on: ubuntu-latest
  stage-b-slices:
    needs: [release-class]
    if: >-
      !cancelled() && (
        (github.event_name != 'pull_request' && github.event_name != 'merge_group') ||
        (github.event_name == 'merge_group' && needs.release-class.outputs.docs_only != 'true') ||
        (github.event_name == 'pull_request' && github.event.action != 'closed' && github.event.pull_request.draft != true && needs.release-class.outputs.docs_only != 'true')
      )
    uses: ./.github/workflows/_stage_b_slices.yml
  stage-b-verdict:
    needs: [release-class, stage-b-slices]
    if: "!cancelled() && (github.event_name != 'pull_request' || github.event.action != 'closed')"
    runs-on: ubuntu-latest
  stage-b-chain-shadow:
    needs: {shadow_needs}
    if: "!cancelled() && (needs.stage-b-slices.result == 'success' || needs.stage-b-slices.result == 'failure')"
    runs-on: ubuntu-latest
    steps:
      - name: Mint a chain verdict
        id: mint
        if: >-
          {mint}
        run: echo mint
{extra_step}  legacy-merge-tree-equivalence:
    if: github.event_name == 'pull_request' && github.event.action != 'closed'
    runs-on: ubuntu-latest
"""


JOBS = ("exact-head-core", "legacy-merge-tree-equivalence", "release-class", "stage-b-chain-shadow", "stage-b-slices", "stage-b-verdict")
# What GitHub did, read from the runs' jobs on 29/12/2026.
SEEN = {
    "push main": ("run 52592624922 on fa7354d8", ("success", "skipped", "skipped", "success", "success", "success")),
    "PR opened draft": ("run 52622990866 on 903efff1, a draft", ("success", "success", "success", "skipped", "skipped", "success")),
    "PR opened": ("run 52551186698 on 2fd8508c, ready for review", ("success", "success", "success", "success", "success", "success")),
    "PR closed": ("run 52592620846 on 2fd8508c, closed", ("skipped", "skipped", "skipped", "skipped", "skipped", "skipped")),
}
findings, table, predicted = sweep(qualification())
for case, (run, results) in SEEN.items():
    for job, actual in zip(JOBS, results):
        said = predicted[case][job]
        check(said is U or said == actual, f"{case}, {job}: GitHub {actual} ({run}), the sweep says {said!r}")
definite = sum(predicted[case][job] is not U for case in SEEN for job in JOBS)
check(definite == 22, f"and it is sure of 22 of those 24 outcomes: the two it leaves open hang on an output of release-class ({definite})")
check(predicted["push main"]["release-class"] == "skipped" and predicted["workflow_dispatch"]["release-class"] == "skipped" and predicted["merge_group"]["release-class"] == "success",
      "release-class runs for a pull request and a merge group, and neither on a push nor on a dispatched run")

# --------------------------------------------------------------------------
print("== the defect of 29/12 and its relatives ==")

check(kinds(findings) == ["DEAD"] and findings[0]["job"] == "stage-b-chain-shadow" and findings[0]["where"] == "step Mint a chain verdict",
      "the workflow as it stood on main that evening: the mint step is DEAD")
mint_cases = {case: value_ for job, where, case, value_ in table if where == "step Mint a chain verdict"}
check(mint_cases["push main"] is False and all(value_ is False for value_ in mint_cases.values()), "it is false on a green push to main, and everywhere else")
fixed_findings, fixed_table, _ = sweep(qualification(MINT_FIXED))
fixed_cases = {case: value_ for job, where, case, value_ in fixed_table if where == "step Mint a chain verdict"}
check(tool.failing(fixed_findings) == [] and fixed_cases["push main"] is U and all(value_ is False for case, value_ in fixed_cases.items() if case != "push main"),
      "with release-class allowed to be skipped: nothing is found, and only a push to main can mint")
check(kinds(fixed_findings) == ["TOLERATED-SIDE"], "the side 'release-class is green' never holds there and is tolerated beside 'is skipped'")
on_push_too = sweep(qualification(MINT_FIXED, release_class="github.event_name != 'pull_request' || github.event.action != 'closed'"))[0]
check(kinds(on_push_too) == ["TOLERATED-SIDE"] and on_push_too[0]["detail"].endswith("needs.release-class.result == 'skipped'"),
      "if release-class one day runs on a push, it is the other side that never holds: the pair keeps minting alive either way")
check(kinds(sweep(qualification(MINT_FIXED, shadow_needs="[exact-head-core, stage-b-slices, stage-b-verdict]"))[0]) == ["DEAD", "NOT-NEEDED"],
      "reading a job that is not in the job's needs is found, and makes the condition dead: such a result is empty")

RECORD = """      - name: Record a full chain run
        if: >-
          github.ref == 'refs/heads/main' && steps.chain.outputs.environment != '' &&
          ((needs.exact-head-core.result == 'success' && {klass} &&
          needs.stage-b-slices.result == 'success' && needs.stage-b-verdict.result == 'success') ||
          (needs.stage-b-slices.result == 'failure' && needs.stage-b-slices.outputs.admission_prefix == 'success'))
        run: echo record
"""
record_dead = sweep(qualification(MINT_FIXED, extra_step=RECORD.format(klass="needs.release-class.result == 'success'")))[0]
check(kinds(tool.failing(record_dead)) == ["DEAD-SIDE"] and tool.failing(record_dead)[0]["where"] == "step Record a full chain run",
      "the same defect inside an ||: the green side never holds, though the red side keeps the condition alive")
record_fixed = sweep(qualification(MINT_FIXED, extra_step=RECORD.format(klass="(needs.release-class.result == 'success' || needs.release-class.result == 'skipped')")))[0]
check(kinds(record_fixed) == ["TOLERATED-SIDE", "TOLERATED-SIDE"] and {finding["where"] for finding in record_fixed} == {"step Mint a chain verdict", "step Record a full chain run"},
      "with release-class allowed to be skipped nothing is found; its green side is seen as dead there too, two levels down, and tolerated")

CHAIN = """\
on:
  push:
    branches: [main]
  pull_request:
jobs:
  only-pr:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
  after:
    needs: only-pr
    {condition}runs-on: ubuntu-latest
    steps:
      - name: on a push
        if: github.event_name == 'push' && {reads}
        run: echo x
"""
check(kinds(sweep(CHAIN.format(condition="", reads="needs.only-pr.result == 'skipped'"))[0]) == ["DEAD"],
      "a job without a condition of its own is skipped when a job it needs is skipped: its step cannot run on a push")
check(kinds(sweep(CHAIN.format(condition="if: github.ref != 'x'\n    ", reads="needs.only-pr.result == 'skipped'"))[0]) == ["DEAD"],
      "and so is a job whose condition names no status function")
check(kinds(sweep(CHAIN.format(condition="if: \"!cancelled()\"\n    ", reads="needs.only-pr.result == 'skipped'"))[0]) == [],
      "with !cancelled() the job runs, and the step can")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="needs.only-pr.result == 'success'"))[0]) == ["DEAD"],
      "but it cannot ask a job that a push skips for success")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="steps.x.outputs.y == 'a' && needs.only-pr.outputs.z == ''"))[0]) == [],
      "what the sweep cannot know never makes a condition dead, and an output of a skipped job is empty")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="needs.only-pr.outputs.z == 'a'"))[0]) == ["DEAD"],
      "so asking a skipped job's output for a value is dead")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="(needs.only-pr.result == 'success' || steps.x.outputs.y == 'a')"))[0]) == ["DEAD-SIDE"],
      "a side that never holds is found, though the other side keeps the condition alive")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="(needs.only-pr.result == 'success' || needs.only-pr.result == 'skipped')"))[0]) == ["TOLERATED-SIDE"],
      "unless the other side says that the same job is skipped")
TWO = CHAIN.replace("  after:\n    needs: only-pr\n", "  every-time:\n    runs-on: ubuntu-latest\n  after:\n    needs: [only-pr, every-time]\n")
check(TWO != CHAIN and kinds(sweep(TWO.format(condition="if: always()\n    ", reads="(needs.only-pr.result == 'success' || needs.every-time.result == 'skipped' || steps.x.outputs.y == 'a')"))[0]) == ["DEAD-SIDE", "DEAD-SIDE"],
      "'one job is green' beside 'another job is skipped' is no such pair: both dead sides are found")
ON_RED = CHAIN.format(condition="if: failure()\n    ", reads="needs.only-pr.result == 'failure'").replace("github.event_name == 'push' && ", "")
check(kinds(sweep(ON_RED)[0]) == [], "a job that runs on failure() runs when a job it needs is red: its step can hold")
check(kinds(sweep(ON_RED.replace("needs.only-pr.result == 'failure'", "needs.only-pr.result == 'success'"))[0]) == ["DEAD"], "and cannot ask that job for success")
TAGS = CHAIN.replace("    branches: [main]\n  pull_request:\n", "    tags: ['v*']\n").replace("if: github.event_name == 'pull_request'", "if: startsWith(github.ref, 'refs/tags/')")
check(TAGS != CHAIN and kinds(sweep(TAGS.format(condition="", reads="needs.only-pr.result == 'success'"))[0]) == [], "a workflow that only listens to tags is tried with a tag push")
check(kinds(sweep(TAGS.format(condition="", reads="github.ref == 'refs/heads/main' && needs.only-pr.result == 'success'"))[0]) == ["DEAD"], "and with nothing else: there a condition that asks for main is dead")
RED_ONLY = CHAIN.format(condition="if: always()\n    ", reads="needs.only-pr.result == 'failure'").replace("github.event_name == 'push' && ", "")
check(kinds(sweep(RED_ONLY)[0]) == [], "a condition that only holds when a job is red is alive: every job is tried red, one at a time")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="needs.only-pr.result === 'skipped'"))[0]) == ["UNREADABLE"],
      "a condition the sweep cannot read is a finding, not a silence")
check(kinds(sweep(CHAIN.format(condition="if: always()\n    ", reads="startsWith(github.ref, 'refs/tags/') && needs.only-pr.result == 'skipped'"))[0]) == ["DEAD"],
      "startsWith on a known ref is worked out: a push to main is not a tag")

# --------------------------------------------------------------------------
print("== the workflows of this checkout ==")

real, tables, count = tool.sweep_directory(WORKFLOWS)
for finding in tool.failing(real):
    print(f"  {finding['kind']} {finding['file']} {finding['job']} / {finding['where']}: {finding['detail']}")
check(tool.failing(real) == [], "no condition on another job's result is dead, half dead, misdirected or unreadable")
check(count >= 50 and "exact-head-qualification.yml" in tables, f"all {count} workflows are swept, the qualification workflow among them")
check(all(finding["kind"] == "TOLERATED-SIDE" and finding["detail"].endswith("needs.release-class.result == 'success'") for finding in real),
      "what is tolerated is only 'release-class is green' beside 'release-class is skipped'")
mint_now = {case: value_ for job, where, case, value_ in tables.get("exact-head-qualification.yml", []) if job == "stage-b-chain-shadow" and where == "step Mint a chain verdict"}
check(mint_now.get("push main") is U and all(value_ is False for case, value_ in mint_now.items() if case != "push main"),
      "the mint step of exact-head-qualification can hold on a push to main, and nowhere else")
qualification_text = (WORKFLOWS / "exact-head-qualification.yml").read_text(encoding="utf-8")
real_predicted = tool.sweep_workflow("exact-head-qualification.yml", qualification_text)[2]
for case, (run, results) in SEEN.items():
    wrong = [job for job, actual in zip(JOBS, results) if real_predicted[case][job] is not U and real_predicted[case][job] != actual]
    check(wrong == [], f"{case}: the workflow as it is now still runs the jobs GitHub ran ({run}); differing: {wrong}")
for label, old, new, want in (
    ("the fix taken out again", "(needs.release-class.result == 'success' || needs.release-class.result == 'skipped')", "needs.release-class.result == 'success'", ["DEAD"]),
    ("the mint step asked for a tag", "github.event_name == 'push' && github.ref == 'refs/heads/main' &&", "github.event_name == 'push' && github.ref == 'refs/tags/v1' &&", ["DEAD"]),
    ("release-class taken out of the shadow job's needs", "needs: [exact-head-core, release-class, stage-b-slices, stage-b-verdict]", "needs: [exact-head-core, stage-b-slices, stage-b-verdict]", ["NOT-NEEDED"]),
):
    mutated = qualification_text.replace(old, new)
    found = kinds(tool.failing(tool.sweep_workflow("exact-head-qualification.yml", mutated)[0]))
    check(mutated != qualification_text and all(kind in found for kind in want), f"{label}: the sweep goes red ({found})")

# --------------------------------------------------------------------------
print("== the command ==")


def run(arguments: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = tool.main(arguments)
    return code, out.getvalue() + err.getvalue()


with tempfile.TemporaryDirectory() as temp:
    folder = Path(temp)
    (folder / "a.yml").write_text(qualification(MINT_FIXED), encoding="utf-8")
    code, text = run([str(folder)])
    check(code == 0 and text.splitlines()[-1] == "swept 1 workflows, 1 with conditions that read needs: 0 finding(s), 1 tolerated", "a clean directory: exit 0 and the count")
    code, text = run(["--table", str(folder)])
    check(code == 0 and any(line.strip().startswith("a.yml stage-b-chain-shadow / step Mint a chain verdict: push main=?") for line in text.splitlines()), "--table shows where each condition can hold")
    (folder / "b.yaml").write_text(qualification(), encoding="utf-8")
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    code, text = run([str(folder)])
    check(code == 1 and text.startswith("TOLERATED-SIDE a.yml") and "\nDEAD b.yaml stage-b-chain-shadow / step Mint a chain verdict: never true in any case: " in text, "a directory with the defect: exit 1, and the finding names file, job and step")
    check({path.name: path.read_bytes() for path in folder.iterdir()} == before, "it only reads")
    check(run([str(folder / "missing")])[0] == 2 and run(["--fix"])[0] == 2 and run([str(folder), str(folder)])[0] == 2, "a missing directory, an unknown option and two directories: exit 2")
code, text = run([])
check(code == 0 and text.splitlines()[-1].startswith(f"swept {count} workflows"), "without a directory it sweeps this checkout's workflows")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
