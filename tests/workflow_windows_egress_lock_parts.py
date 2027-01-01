#!/usr/bin/env python3
"""Contract for running the Windows egress lock contract in parts.

tests/support/windows_ollama_egress_lock_parts.py runs the contract with some of its
sections left out, on four machines at once. The contract itself only runs on Windows;
everything that decides what a part runs, and what counts as a part having passed, is
plain Python and is held here on any OS:

  * the table of parts against the contract's real text,
  * the names a section takes from an earlier one (a part may not leave out the binder),
  * a part's text: the contract with whole sections blank, and nothing else touched,
  * the counting of the contract's own PASS and FAIL lines, and the judgement of a part,
  * the judgement of the four parts together,
  * a small stand-in contract run through the real runner, part by part,
  * and the wiring in _tests.yml, read as code.

Run: python3 tests/workflow_windows_egress_lock_parts.py
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from support.source_code import code_of  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "windows_ollama_egress_lock_parts", HERE / "support" / "windows_ollama_egress_lock_parts.py")
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


@contextlib.contextmanager
def table(**changes):
    """The module's tables, changed for the length of a with-block."""
    saved = {name: getattr(P, name) for name in changes}
    for name, value in changes.items():
        setattr(P, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(P, name, value)


SOURCE = P.CONTRACT.read_text(encoding="utf-8")
NAMES = [name for name, _ in P.SECTIONS]
LEAST = dict(P.SECTIONS)

print("-- 1. the table of parts against the contract's text")
check(P.check(SOURCE) == [], f"the table is consistent with the contract as it is ({P.check(SOURCE)})")
sections = P.sections_of(SOURCE)
check([s.name for s in sections] == NAMES and len(NAMES) == 21, "SECTIONS names the contract's 21 sections in the contract's order")
check(sorted(n for own in P.PARTS.values() for n in own) == sorted(NAMES),
      "every section is the own section of exactly one part")
check(set(P.PARTS) == {"rules", "watchdog", "pull", "lease"} and set(P.NEEDS) == set(P.PARTS), "four parts, each with its needs")
check(all(P.runs(part) == [n for n in NAMES if n in set(P.PARTS[part]) | set(P.NEEDS[part])] for part in P.PARTS),
      "a part runs its sections in the contract's order")
check(sum(LEAST[n] for own in P.PARTS.values() for n in own) == 183,
      "the least numbers add up to the 183 section checks of the whole contract")
block = P.main_block(__import__("ast").parse(SOURCE))
check(sections[0].first == block.body[0].lineno and sections[-1].last == block.body[-1].end_lineno
      and all(a.last < b.first for a, b in zip(sections, sections[1:])),
      "the sections cover the main block from its first statement to its last, without overlap")
check(sum(len(s.statements) for s in sections) == len(block.body), "every statement of the main block is in a section")

print("\n-- 2. a wrong table is refused")


def problems_with(**changes) -> str:
    with table(**changes):
        return " | ".join(P.check(SOURCE))


lease_section = P.PARTS["lease"][0]
check("must be of exactly one part" in problems_with(PARTS={**P.PARTS, "lease": ()}) and "no section of its own" in problems_with(PARTS={**P.PARTS, "lease": ()}),
      "a section that no part owns is refused")
check("must be of exactly one part" in problems_with(PARTS={**P.PARTS, "pull": P.PARTS["pull"] + (lease_section,)}),
      "a section owned by two parts is refused")
check("binds ['_t', 'pull_args', 'saved_home']" in problems_with(NEEDS={**P.NEEDS, "lease": P.NEEDS["lease"][:-1]})
      or "pull_args" in problems_with(NEEDS={**P.NEEDS, "lease": P.NEEDS["lease"][:-1]}),
      "the lease part without the first Pull section (which binds pull_args) is refused")
check("env_file" in problems_with(NEEDS={**P.NEEDS, "watchdog": P.NEEDS["watchdog"][:2]}),
      "the watchdog part without the env-file section (which binds env_file and wport) is refused")
check("sites_before" in problems_with(NEEDS={**P.NEEDS, "pull": P.NEEDS["pull"][1:]}),
      "the pull part without the controls (which bind sites_before) is refused")
tray = "the rig's real tree (measured 10/12): the tray app's children are not Ollama"
moved = {**P.PARTS, "watchdog": tuple(n for n in P.PARTS["watchdog"] if n != tray), "rules": P.PARTS["rules"] + (tray,)}
check("binds ['r']" in problems_with(PARTS=moved),
      "a part that runs 'a stale attestation' without the section whose last pass it reads (r) is refused")
check("not the contract's sections in order" in problems_with(SECTIONS=P.SECTIONS[1:]), "a section missing from SECTIONS is refused")
check("not the contract's sections in order" in problems_with(SECTIONS=(P.SECTIONS[1], P.SECTIONS[0]) + P.SECTIONS[2:]),
      "SECTIONS in another order than the contract is refused")
check("least number of checks" in problems_with(SECTIONS=((NAMES[0], 0),) + P.SECTIONS[1:]), "a least number of 0 is refused")
check("does not have" in problems_with(NEEDS={**P.NEEDS, "pull": P.NEEDS["pull"] + ("no such section",)}),
      "a needed section the contract does not have is refused")
check("both as its own and as needed" in problems_with(NEEDS={**P.NEEDS, "pull": P.NEEDS["pull"] + (P.PARTS["pull"][0],)}),
      "a section named both as own and as needed is refused")
check("do not name the same parts" in problems_with(NEEDS={k: v for k, v in P.NEEDS.items() if k != "lease"}),
      "PARTS and NEEDS with different parts are refused")
added = SOURCE.replace('    print("\\n-- missing directory")', '    print("\\n-- a new section")\n    check(True, "x")\n    print("\\n-- missing directory")')
check(added != SOURCE and "not the contract's sections in order" in " | ".join(P.check(added)),
      "a section added to the contract and not to the table is refused (the part would never start)")
dynamic = SOURCE.replace('    print("\\n-- idempotency")', '    print(f"\\n-- idempotency {port}")')
check(dynamic != SOURCE and "must be a plain string" in " | ".join(P.check(dynamic)), "a header that is not a plain string is refused")
renamed = SOURCE.replace('"cleanup: the temporary directory is removed"', 'f"{base}"')
check(renamed != SOURCE and "cannot be told" in " | ".join(P.check(renamed)),
      "a cleanup check whose label does not begin with fixed text is refused")

print("\n-- 3. the names a section takes from an earlier one")


def needs_of(body: str) -> dict:
    return P.name_needs("import os\nhelper = 1\ntry:\n" + body + "finally:\n    pass\n")


n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    y = x + helper\n')
check(n["b"] == {"a": {"x"}} and n["a"] == {}, "a name read before the section binds it comes from the earlier section; a module name needs none")
n = needs_of('    print("\\n-- a")\n    for i in range(2):\n        print(i)\n    print("\\n-- b")\n    for i in range(2):\n        print(i)\n')
check(n["b"] == {}, "a loop variable bound and read in the same loop is not taken from an earlier section")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    x = 2\n    print("\\n-- c")\n    print(x)\n')
check(n["c"] == {"b": {"x"}}, "the value comes from the latest earlier section that binds the name")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    if os.name:\n        x = 2\n    print("\\n-- c")\n    print(x)\n')
check(n["c"] == {"a": {"x"}, "b": {"x"}}, "a binder that binds only on some paths needs the one before it too")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    if os.name:\n        x = 2\n    y = x\n')
check(n["b"] == {"a": {"x"}}, "a name the section binds in one branch only may still be the earlier section's when it is read")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    def f():\n        return x\n    print("\\n-- c")\n    f()\n')
check(n["b"] == {"a": {"x"}} and n["c"] == {"b": {"f"}}, "a read inside a function counts where the function is defined")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    x = 2\n    y = x\n')
check(n["b"] == {}, "a name the section binds before it reads it needs no earlier section")
n = needs_of('    print("\\n-- a")\n    x = 1\n    print("\\n-- b")\n    y = [x for x in range(3)]\n')
check(n["b"] == {}, "a comprehension's own variable is not a read of the section's name")
n = P.name_needs('try:\n    print("\\n-- a")\n    gone = 1\n    print("\\n-- b")\n    y = 2\nfinally:\n    print(gone)\n')
check(n[P.CLEANUP] == {"a": {"gone"}}, "what the finally block reads from a section is found")
real = P.name_needs(SOURCE)
check(real[P.CLEANUP] == {}, "the contract's own cleanup reads no name that a section binds")
check(real[lease_section].keys() == {P._WATCHDOG, P._PULL} and {"pull_args", "saved_home"} <= real[lease_section][P._PULL],
      "in the real contract the lease section takes pull_args and saved_home from the first Pull section")
check(real["a stale attestation and removal"].get(tray) == {"r"}, "and 'a stale attestation' takes the last pass (r) from the tray section")

print("\n-- 4. a part's text is the contract with whole sections blank")
lines = SOURCE.split("\n")
for part in P.PARTS:
    text = P.part_text(SOURCE, part)
    out = text.split("\n")
    kept = set(P.runs(part))
    blank = {number for s in sections if s.name not in kept for number in range(s.first, s.last + 1)}
    check(len(out) == len(lines) and all(out[i] == ("" if i + 1 in blank else lines[i]) for i in range(len(lines))),
          f"{part}: the same number of lines; the left-out sections' lines are blank and every other line is unchanged")
    check(all(f'print("\\n-- {name}")' in text for name in kept) and not any(f'print("\\n-- {name}")' in text for name in NAMES if name not in kept),
          f"{part}: exactly its sections' headers are left")
    tail_from = block.handlers[0].lineno
    check(out[tail_from - 1:] == lines[tail_from - 1:] and out[:sections[0].first - 1] == lines[:sections[0].first - 1],
          f"{part}: everything before the first section and from the except handler on is untouched")
check(P.part_text(SOURCE, "rules").count("\n") == SOURCE.count("\n"), "line numbers in a traceback are the contract's own")

print("\n-- 5. counting the contract's lines")
LABELS = P.cleanup_labels(SOURCE)
check(LABELS == ["cleanup: the Public firewall profile is verified on again", "cleanup: the test task '",
                 "cleanup: all test rules removed (", "cleanup: the temporary directory is removed"],
      "the cleanup's four check labels are read from the contract's finally block")


def tally_of(text: str) -> "P.Tally":
    t = P.Tally(io.StringIO(), set(NAMES), LABELS)
    t.write(text)
    return t


def output(part: str | None, change=None) -> str:
    """What a passing run prints: each section's header and its least number of PASS lines."""
    rows: list[str] = []
    for name in (P.runs(part) if part else NAMES):
        rows.append("")
        rows.append(f"-- {name}")
        rows += [f"  PASS: check {i} of {name[:20]}" for i in range(LEAST[name])]
    rows += ["  PASS: cleanup: all test rules removed ([])", "  PASS: cleanup: the temporary directory is removed"]
    if change:
        rows = change(rows)
    return "\n".join(rows) + "\n"


t = tally_of(output(None))
check(t.order == NAMES and all(t.counts[n] == [LEAST[n], 0] for n in NAMES) and t.counts[P.CLEANUP] == [2, 0],
      "PASS lines are counted under the header they follow; the cleanup's under the cleanup")
t = tally_of(f"\n-- {tray}\n  PASS: cleanup: exactly the child this test started is gone ([1])\n  PASS: cleanup: the test task 'x' is gone\n")
check(t.counts[tray] == [1, 0] and t.counts[P.CLEANUP] == [1, 0],
      "a section's own check that begins 'cleanup:' stays with the section; the contract's cleanup labels go to the cleanup")
t = tally_of(f"-- {NAMES[0]}\n  FAIL: something\n  PASS: other\n")
check(t.counts[NAMES[0]] == [1, 1], "FAIL lines are counted too")
t = tally_of("  PASS: before any header\n")
check(t.outside == 1 and not t.counts, "a check line before any header is counted as outside")
t = tally_of("-- not a section of the contract\n  PASS: x\n")
check(t.order == [] and t.outside == 1, "a header the contract does not have opens no section")
t = P.Tally(io.StringIO(), set(NAMES), LABELS)
for piece in (f"-- {NAMES[0]}", "\n  PA", "SS: split over writes\r\n", "  PASS: no newline yet"):
    t.write(piece)
check(t.counts[NAMES[0]] == [1, 0], "a line is counted when it is complete, also when written in pieces or with CRLF")
t = tally_of(f"-- {NAMES[0]}\r\n  PASS: x\r\n")
check(t.order == [NAMES[0]] and t.counts[NAMES[0]] == [1, 0], "a header that ends in CRLF, as on Windows, opens its section")
sink = io.StringIO()
P.Tally(sink, set(NAMES), LABELS).write("anything\n  PASS: x\n")
check(sink.getvalue() == "anything\n  PASS: x\n", "everything written is passed on unchanged")

print("\n-- 6. judging one part")
for part in list(P.PARTS) + [None]:
    check(P.judge(part, tally_of(output(part)), 0) == [], f"{part or 'the whole contract'}: the least number in every section passes")


def drop_one(name: str):
    def change(rows):
        index = rows.index(f"-- {name}")
        return rows[:index + 1] + rows[index + 2:]
    return change


def drop_section(name: str):
    def change(rows):
        index = rows.index(f"-- {name}")
        return rows[:index] + rows[index + 1 + LEAST[name]:]
    return change


judged = P.judge("lease", tally_of(output("lease", drop_one(lease_section))), 0)
check(len(judged) == 1 and "4 checks passed, at least 5 expected" in judged[0], "one check fewer in the part's own section fails the part")
judged = P.judge("lease", tally_of(output("lease", drop_one(P._WATCHDOG))), 0)
check(len(judged) == 1 and "38 checks passed, at least 39 expected" in judged[0], "one check fewer in a needed section fails the part too")
judged = P.judge("pull", tally_of(output("pull", drop_section(P._ENV_FILE))), 0)
check(any("not the part's sections in order" in p for p in judged), "a section that did not run fails the part")
judged = P.judge("pull", tally_of(output("lease")), 0)
check(any("not the part's sections in order" in p for p in judged), "another part's sections fail the part")
judged = P.judge("rules", tally_of(output("rules") + "  FAIL: cleanup: all test rules removed (['x'])\n"), 0)
check(judged == ["cleanup: 1 failed"], "a failed cleanup check fails the part")
judged = P.judge("rules", tally_of(output("rules", lambda rows: rows[:-2])), 0)
check(judged == ["cleanup: 0 checks passed, at least 2 expected"], "a run without the cleanup's checks fails the part")
judged = P.judge("rules", tally_of(output("rules")), 1)
check(judged == ["the contract ended with status 1"], "the contract's own failing status fails the part")
judged = P.judge("rules", tally_of(output("rules", lambda rows: rows + [f"  FAIL: late in {NAMES[0]}"])), 0)
check(any("1 failed" in p for p in judged), "a FAIL line fails the part even when the count is reached")
check(P.judge("rules", tally_of(output("rules", lambda rows: rows + ["  PASS: one more"])), 0) == [], "more checks than the least number pass")
judged = P.judge("rules", tally_of(output("rules", lambda rows: ["  PASS: before the first header"] + rows)), 0)
check(judged == ["1 check lines came before any section header"], "a check line before any section header fails the part")

print("\n-- 7. judging the parts together")
SHA = hashlib.sha256(SOURCE.encode("utf-8")).hexdigest()


def summary(part: str, **changes) -> dict:
    t = tally_of(output(part))
    item = {"schema": P.SUMMARY_SCHEMA, "part": part, "contract_sha256": SHA, "status": 0,
            "order": t.order, "counts": t.counts, "problems": []}
    item.update(changes)
    return item


good = [summary(part) for part in P.PARTS]
check(P.verdict(good, SHA) == [], "four passing summaries of this contract text pass")
check(any("no summary from part 'lease'" in p for p in P.verdict(good[:-1] if good[-1]["part"] == "lease" else [g for g in good if g["part"] != "lease"], SHA)),
      "a missing part is refused")
check(any("two summaries" in p for p in P.verdict(good + [summary("rules")], SHA)), "two summaries of one part are refused")
check(any("did not run the same contract text" in p for p in P.verdict([summary("rules", contract_sha256="0" * 64)] + good[1:], SHA)),
      "parts that ran different contract texts are refused")
check(any("another contract text than this checkout's" in p for p in P.verdict(good, "1" * 64)),
      "summaries of another contract text than the checkout's are refused")
check(any("reported" in p for p in P.verdict([summary("rules", problems=["x"])] + good[1:], SHA)), "a part that reported a problem is refused")
check(any("status 1" in p for p in P.verdict([summary("rules", status=1)] + good[1:], SHA)), "a part that ended with a failing status is refused")
weak = summary("lease")
weak["counts"] = {**weak["counts"], lease_section: [4, 0]}
check(any("is not proven in part 'lease'" in p for p in P.verdict([g for g in good if g["part"] != "lease"] + [weak], SHA)),
      "a section with too few checks in the part that owns it is refused")
check(any("did not run its sections in order" in p for p in P.verdict([summary("rules", order=NAMES[:3])] + good[1:], SHA)),
      "a part whose sections are not its own list is refused")
check(any("not in the known form" in p for p in P.verdict(good + [{"schema": "other"}], SHA)), "a summary in another form is refused")
check(any("unknown part" in p for p in P.verdict(good + [{**summary("rules"), "part": "all"}], SHA)), "a summary of an unknown part is refused")
check(len(P.verdict([], SHA)) == 4, "no summaries at all: every part is missing")

print("\n-- 8. a stand-in contract through the real runner")
STAND_IN = '''import os
import sys
passed = failed = 0
log = open(os.environ["STAND_IN_LOG"], "a")


def check(condition, name):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name}")


try:
    print("\\n-- first")
    base = 10
    check(base == 10, "the first section's own check")
    log.write("first\\n")

    print("\\n-- second")
    doubled = base * 2
    check(doubled == 20, "the second section reads what the first bound")
    if os.environ.get("STAND_IN_SHORT") != "1":
        check(True, "a check that a short run loses")
    log.write("second\\n")

    print("\\n-- third")
    check(doubled + base == 30, "the third section reads from both")
    log.write("third\\n")
finally:
    check(True, "cleanup: all test rules removed ([])")
    check(True, "cleanup: the temporary directory is removed")
    log.write("finally\\n")
    log.close()

print(f"\\n===== STAND-IN: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
'''
with tempfile.TemporaryDirectory() as tmp:
    import os
    tmp_path = Path(tmp)
    stand_in = tmp_path / "stand_in_contract.py"
    stand_in.write_text(STAND_IN, encoding="utf-8")
    log = tmp_path / "ran.log"
    os.environ["STAND_IN_LOG"] = str(log)
    os.environ.pop("STAND_IN_SHORT", None)
    stand_sections = (("first", 1), ("second", 2), ("third", 1))
    stand_parts = {"one": ("first", "second"), "two": ("third",)}
    stand_needs = {"one": (), "two": ("first", "second")}

    def run_part(part, summary_name, **changes):
        log.write_text("")
        captured = io.StringIO()
        with table(**{"CONTRACT": stand_in, "SECTIONS": stand_sections, "PARTS": stand_parts, "NEEDS": stand_needs, **changes}):
            with contextlib.redirect_stdout(captured):
                code = P.run(part, tmp_path / "summaries" / summary_name)
        return code, captured.getvalue(), log.read_text().split()

    code, text, ran = run_part("one", "one.json")
    check(code == 0 and ran == ["first", "second", "finally"] and "part one: OK; 3 checks passed in its own sections" in text,
          "a part runs its sections and the contract's own finally, and passes")
    check("===== STAND-IN: 5 passed, 0 failed =====" in text, "the contract's own summary line is printed by the contract")
    code, text, ran = run_part("two", "two.json")
    check(code == 0 and ran == ["first", "second", "third", "finally"] and "part two: OK; 1 checks passed in its own sections" in text,
          "a part runs the sections it needs before its own")
    code, text, ran = run_part(None, "whole.json")
    check(code == 0 and ran == ["first", "second", "third", "finally"] and "6 passed, 0 failed" in text,
          "with no part the whole contract runs")
    with table(CONTRACT=stand_in, SECTIONS=stand_sections, PARTS=stand_parts, NEEDS=stand_needs):
        files = sorted((tmp_path / "summaries").glob("*.json"))
        items = [json.loads(f.read_text()) for f in files if f.name != "whole.json"]
        check(P.verdict(items, hashlib.sha256(STAND_IN.encode()).hexdigest()) == [], "the two parts' real summaries pass together")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            (tmp_path / "only").mkdir()
            for f in files:
                if f.name != "whole.json":
                    (tmp_path / "only" / f.name).write_text(f.read_text())
            code = P.main(["verdict", str(tmp_path / "only")])
        check(code == 0 and "IN PARTS: OK; 2 summaries, 4 checks passed" in shown.getvalue(), "the verdict command passes on them")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            (tmp_path / "only" / "one.json").unlink()
            code = P.main(["verdict", str(tmp_path / "only")])
        check(code == 1 and "no summary from part 'one'" in shown.getvalue(), "and fails when a part's summary is not there")
    code, text, ran = run_part("two", "bad.json", NEEDS={"one": (), "two": ("first",)})
    check(code == 2 and ran == [] and "leaves out 'second', which binds ['doubled']" in text,
          "a part that leaves out a section it reads from never starts")
    os.environ["STAND_IN_SHORT"] = "1"
    code, text, ran = run_part("one", "short.json")
    os.environ.pop("STAND_IN_SHORT", None)
    check(code == 1 and "section 'second': 1 checks passed, at least 2 expected" in text and "part one: NOT OK" in text,
          "a section that runs fewer checks than in the whole contract fails the part, though no check failed")
    broken = tmp_path / "broken_contract.py"
    broken.write_text(STAND_IN.replace('check(doubled + base == 30', 'check(doubled + base == 31'), encoding="utf-8")
    code, text, ran = run_part("two", "red.json", CONTRACT=broken)
    check(code == 1 and "the contract ended with status 1" in text and ran[-1] == "finally",
          "a failing check fails the part, and the finally block still ran")
    crash = tmp_path / "crash_contract.py"
    crash.write_text(STAND_IN.replace("    doubled = base * 2\n", "    doubled = base * 2\n    raise RuntimeError('boom')\n"), encoding="utf-8")
    log.write_text("")
    raised = False
    with table(CONTRACT=crash, SECTIONS=stand_sections, PARTS=stand_parts, NEEDS=stand_needs):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                P.run("one", None)
        except RuntimeError:
            raised = True
    check(raised and log.read_text().split() == ["first", "finally"] and sys.stdout is sys.__stdout__,
          "an exception in the contract ends the run as it would alone: the finally ran, the error is raised, stdout is restored")
    mine, before = io.StringIO(), sys.stdout
    sys.stdout = mine
    try:
        with table(CONTRACT=stand_in, SECTIONS=stand_sections, PARTS=stand_parts, NEEDS=stand_needs):
            P.run("one", None)
        after = sys.stdout
    finally:
        sys.stdout = before
    check(after is mine and "part one: OK" in mine.getvalue(), "after a run, standard output is the one the run was given")
    os.environ["KALIV_FROZEN_WORKER_EXE"] = "C:/x.exe"
    code, text, ran = run_part("one", "frozen.json")
    os.environ.pop("KALIV_FROZEN_WORKER_EXE", None)
    check(code == 2 and ran == [] and "not run in parts" in text, "the frozen-worker run of the contract is not run in parts")
    os.environ.pop("STAND_IN_LOG", None)

print("\n-- 9. the wiring, read as code")
workflow = code_of(ROOT / ".github" / "workflows" / "_tests.yml")
parts_job = workflow.split("\n  test-windows-egress-lock:\n", 1)[-1].split("\n  test-windows-tool-isolation:\n", 1)[0]
tool_job = workflow.split("\n  test-windows-tool-isolation:\n", 1)[-1].split("\n  test-windows-recovery-soak:\n", 1)[0]
check(parts_job != workflow and tool_job != workflow and len(tool_job) < len(workflow), "both jobs are there")
check(f"part: [{', '.join(P.PARTS)}]" in parts_job, "the matrix is exactly the runner's parts")
check("fail-fast: false" in parts_job and "continue-on-error" not in parts_job and "runs-on: windows-latest" in parts_job,
      "the parts run on Windows, all of them, and a failure is a failure")
step = parts_job.split("- name: One part of the Ollama egress lock contract", 1)[-1].split("\n      - name:", 1)[0]
check("PART: ${{ matrix.part }}" in step
      and 'python -u tests/support/windows_ollama_egress_lock_parts.py run --part $env:PART --summary "$env:RUNNER_TEMP/egress-lock-parts/$env:PART.json"' in step
      and "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }" in step and '$env:PYTHONPATH = "worker;devcontrol/src"' in step,
      "each part is run by the runner, with the part's own summary, and its status is the step's")
keep = parts_job.split("- name: Keep the summary of the part", 1)[-1]
check("if: always()" in keep and "name: egress-lock-part-${{ matrix.part }}" in keep and "if-no-files-found: error" in keep,
      "the summary is kept also when the part failed, and a part without one fails")
head = tool_job.split("\n    steps:\n", 1)[0]
check("needs: [test-windows-egress-lock]" in head and "if: ${{ !cancelled() }}" in head,
      "the required job needs the parts and runs also when one failed (a skipped job would count as passed)")
first = tool_job.split("- name: Every part of the Ollama egress lock contract succeeded", 1)[-1].split("\n      - name:", 1)[0]
check("PARTS_RESULT: ${{ needs.test-windows-egress-lock.result }}" in first
      and 'if ($env:PARTS_RESULT -ne "success") { throw' in first and "continue-on-error" not in tool_job,
      "its first step fails unless the parts' result is success")
fetch = tool_job.split("- name: Fetch the summaries of the parts", 1)[-1].split("\n      - name:", 1)[0]
judge_step = tool_job.split("- name: The parts together prove the whole Ollama egress lock contract", 1)[-1].split("\n      - name:", 1)[0]
check("pattern: egress-lock-part-*" in fetch and "merge-multiple: true" in fetch
      and 'python tests/support/windows_ollama_egress_lock_parts.py verdict "$env:RUNNER_TEMP/egress-lock-parts"' in judge_step
      and "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }" in judge_step,
      "then it fetches the four summaries and judges them together")
order = [tool_job.find(mark) for mark in ("Every part of the Ollama egress lock contract succeeded", "Fetch the summaries of the parts",
                                         "The parts together prove the whole Ollama egress lock contract",
                                         "Native Job Object, AppContainer, environment and ToolHost contracts")]
check(order == sorted(order) and -1 not in order, "the three steps come before the job's own contracts")
check("python tests/support/windows_ollama_egress_lock_contract.py" not in workflow,
      "the whole contract is no longer run in one piece in this workflow")
ci = code_of(ROOT / ".github" / "workflows" / "ci.yml")
check("python tests/support/windows_ollama_egress_lock_contract.py" in ci and "KALIV_FROZEN_WORKER_EXE" in ci,
      "the frozen-worker run in the package job still runs the contract itself")
runner = code_of(HERE / "support" / "windows_ollama_egress_lock_parts.py")
check('CONTRACT = Path(__file__).resolve().with_name("windows_ollama_egress_lock_contract.py")' in runner,
      "the runner is bound to the contract file beside it")

print(f"\n===== EGRESS LOCK CONTRACT IN PARTS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
