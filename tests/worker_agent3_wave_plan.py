"""G04: bounded wave planning for Agent 3 (pure; no execution, no wiring).

Run: PYTHONPATH=worker python3 tests/worker_agent3_wave_plan.py
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from app.agent3.core import AgentStep, RiskClass
from app.agent3.wave_plan import WavePlanError, plan_waves

ROOT = Path(__file__).resolve().parents[1]
FAILS = 0
PASSES = 0


def check(cond: bool, label: str) -> None:
    global FAILS, PASSES
    if cond:
        PASSES += 1
        print("  ok   " + label)
    else:
        FAILS += 1
        print("  FAIL " + label)


def refused(reason: str, **kw) -> bool:
    try:
        plan_waves(**kw)
    except WavePlanError as e:
        return e.reason == reason
    return False


READ = {"rig_status", "list_documents", "current_datetime", "job_status"}


def step(i: str, tool: str = "rig_status", risk: RiskClass = RiskClass.READ) -> AgentStep:
    return AgentStep(tool=tool, args={}, risk=risk, id=i)


print("\n-- waves")
a, b, c, d = step("a"), step("b", "list_documents"), step("c", "current_datetime"), step("d", "job_status")
p = plan_waves([a, b, c, d], {"c": ["a", "b"], "d": ["c"]}, allowed_tools=READ)
check(p.waves == (("a", "b"), ("c",), ("d",)), "dependencies give ordered waves")
check(p.total_cost == 4 and p.step_ids == ("a", "b", "c", "d"), "cost and order are reported")
again = plan_waves([a, b, c, d], {"d": ["c"], "c": ["b", "a"]}, allowed_tools=READ)
check(again.waves == p.waves, "deterministic: the dependency order does not change the waves")
many = [step(f"s{i}") for i in range(7)]
p = plan_waves(many, {}, allowed_tools=READ, max_parallel=3)
check(p.waves == (("s0", "s1", "s2"), ("s3", "s4", "s5"), ("s6",)), "a wide wave is split in plan order")
check(all(len(w) <= 3 for w in p.waves), "never more than max_parallel per wave")
p = plan_waves([step("x")], {}, allowed_tools=READ)
check(p.waves == (("x",),), "a single step is one wave")
deps_in = {"c": ["a", "b"]}
plan_waves([a, b, c], deps_in, allowed_tools=READ)
check(deps_in == {"c": ["a", "b"]} and a.state.value == "pending", "inputs are not mutated")

print("\n-- refusals (fail closed)")
check(refused("cycle", steps=[a, b], dependencies={"a": ["b"], "b": ["a"]}, allowed_tools=READ), "a cycle")
check(refused("cycle", steps=[a, b, c], dependencies={"a": ["c"], "b": ["a"], "c": ["b"]}, allowed_tools=READ),
      "a longer cycle")
check(refused("dependency", steps=[a], dependencies={"a": ["a"]}, allowed_tools=READ), "self dependency")
check(refused("dependency", steps=[a, b], dependencies={"b": ["zz"]}, allowed_tools=READ), "unknown dependency")
check(refused("dependency", steps=[a, b], dependencies={"b": ["a", "a"]}, allowed_tools=READ), "duplicate dependency")
check(refused("dependency", steps=[a, b], dependencies={"b": "a"}, allowed_tools=READ), "dependencies as a string")
check(refused("unknown_step", steps=[a], dependencies={"ghost": []}, allowed_tools=READ), "dependencies for a missing step")
check(refused("duplicate_step", steps=[a, step("a")], dependencies={}, allowed_tools=READ), "duplicate step id")
check(refused("capability", steps=[step("w", "web_search")], dependencies={}, allowed_tools=READ),
      "a tool outside the allowlist")
check(refused("capability", steps=[a], dependencies={}, allowed_tools=[]), "an empty allowlist allows nothing")
for risk in (RiskClass.WRITE, RiskClass.DESTRUCTIVE, RiskClass.ADMIN, RiskClass.DESKTOP):
    check(refused("risk", steps=[step("w", "rig_status", risk)], dependencies={}, allowed_tools=READ),
          f"a {risk} step, even with an allowed tool")
check(refused("too_many_steps", steps=[step(f"s{i}") for i in range(13)], dependencies={}, allowed_tools=READ),
      "more steps than the orchestrator's default (12)")
check(refused("budget", steps=[a, b], dependencies={}, allowed_tools=READ, costs={"a": 20, "b": 5}),
      "one budget across all waves")
check(not refused("budget", steps=[a, b], dependencies={}, allowed_tools=READ, costs={"a": 20, "b": 4}),
      "exactly the budget is allowed")
p = plan_waves([a, b, c, d], {"c": ["a", "b"], "d": ["c"]}, allowed_tools=READ,
               costs={"a": 6, "b": 6, "c": 6, "d": 6}, max_cost=24)
check(p.total_cost == 24 and p.waves == (("a", "b"), ("c",), ("d",)),
      "exactly the budget, spread over three dependent waves, is accepted")
check(refused("budget", steps=[a, b, c, d], dependencies={"c": ["a", "b"], "d": ["c"]}, allowed_tools=READ,
              costs={"a": 6, "b": 6, "c": 6, "d": 7}, max_cost=24),
      "one unit over, in the LAST dependent wave, is refused: the budget spans all waves")
check(refused("cost", steps=[a], dependencies={}, allowed_tools=READ, costs={"a": -1}), "negative cost")
check(refused("capability", steps=[a], dependencies={}, allowed_tools="rig_status"), "allowlist as a string")
check(refused("capability", steps=[a], dependencies={}, allowed_tools=["rig_status", ""]), "empty name in the allowlist")
check(refused("dependency", steps=[a, b], dependencies=[("b", ["a"])], allowed_tools=READ), "dependencies not a mapping")
check(refused("dependency", steps=[a, b], dependencies={"b": 5}, allowed_tools=READ), "dependency value not a list")
check(refused("dependency", steps=[a, b], dependencies={"b": [1]}, allowed_tools=READ), "dependency id not text")
check(refused("cost", steps=[a], dependencies={}, allowed_tools=READ, costs=[("a", 1)]), "costs not a mapping")
pulled = []


def endless():
    i = 0
    while True:
        pulled.append(i)
        yield step(f"e{i}")
        i += 1


check(refused("too_many_steps", steps=endless(), dependencies={}, allowed_tools=READ),
      "an endless step iterable is refused")
check(len(pulled) == 13, f"and read only one step past the cap ({len(pulled)} pulled)")
check(refused("cost", steps=[a], dependencies={}, allowed_tools=READ, costs={"a": True}), "boolean cost")
check(refused("unknown_step", steps=[a], dependencies={}, allowed_tools=READ, costs={"ghost": 1}), "cost for a missing step")
check(refused("empty", steps=[], dependencies={}, allowed_tools=READ), "an empty plan")
for name, value in (("max_parallel", 0), ("max_steps", 0), ("max_cost", -1), ("max_parallel", True)):
    check(refused("limits", steps=[a], dependencies={}, allowed_tools=READ, **{name: value}), f"limit {name}={value!r}")
check(refused("step", steps=[{"tool": "rig_status"}], dependencies={}, allowed_tools=READ), "a non-AgentStep")

print("\n-- no new authority and no wiring")
src = (ROOT / "worker/app/agent3/wave_plan.py").read_text(encoding="utf-8")
tree = ast.parse(src)
imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
    a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
check(imported <= {"__future__", "collections.abc", "dataclasses", "itertools", "core"},
      f"imports only types and stdlib, no store/approval/executor/network ({sorted(imported)})")
users = [p.relative_to(ROOT).as_posix() for p in (ROOT / "worker").rglob("*.py")
         if p.name != "wave_plan.py" and "wave_plan" in p.read_text(encoding="utf-8", errors="ignore")]
check(users == [], f"nothing in the worker imports wave_plan yet: linear execution unchanged ({users})")

print(f"\n===== AGENT3 WAVE PLAN: {PASSES} passed, {FAILS} failed =====")
sys.exit(1 if FAILS else 0)
