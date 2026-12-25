"""Bounded wave planning for Agent 3 (G04, ModelRig #2541; design from #2261).

A pure function. It answers one question about a set of Agent 3 steps and the
dependencies between them: in which waves could they run, and does the whole
plan stay inside its budget? It executes nothing, stores nothing, grants
nothing and is wired into nothing. The orchestrator's linear execution is
unchanged; using these waves for execution is a later, separately reviewed
step that also needs Agent 3 to be activated after rig validation.

Fail-closed rules (ChatGPT review on #2541, issuecomment-7566987676):

- deterministic: the same input gives the same waves, in the plan's order;
- unknown, duplicate or self dependencies and cycles are refused;
- a capability (tool) outside the explicit allowlist is refused;
- only read steps: a write/destructive/admin/desktop step is refused, so a
  wave can never hold two side effects that race;
- one budget across all waves; a cap on steps and on steps per wave.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import islice

from .core import AgentStep, RiskClass

DEFAULT_MAX_STEPS = 12  # the orchestrator's own default
DEFAULT_MAX_PARALLEL = 3
DEFAULT_MAX_COST = 24


class WavePlanError(ValueError):
    """The plan is refused. ``reason`` is a short, stable code."""

    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


@dataclass(frozen=True)
class WavePlan:
    waves: tuple[tuple[str, ...], ...]
    total_cost: int
    max_parallel: int

    @property
    def step_ids(self) -> tuple[str, ...]:
        return tuple(step_id for wave in self.waves for step_id in wave)


def plan_waves(
    steps: Iterable[AgentStep],
    dependencies: Mapping[str, Iterable[str]],
    *,
    allowed_tools: Iterable[str],
    costs: Mapping[str, int] | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    max_parallel: int = DEFAULT_MAX_PARALLEL,
    max_cost: int = DEFAULT_MAX_COST,
) -> WavePlan:
    if not isinstance(dependencies, Mapping):
        raise WavePlanError("dependency", "dependencies must be a mapping")
    if costs is not None and not isinstance(costs, Mapping):
        raise WavePlanError("cost", "costs must be a mapping")
    if isinstance(allowed_tools, (str, bytes)):
        raise WavePlanError("capability", "allowed_tools must be a collection of names, not a string")
    for name, value, low in (("max_steps", max_steps, 1), ("max_parallel", max_parallel, 1),
                             ("max_cost", max_cost, 0)):
        if isinstance(value, bool) or not isinstance(value, int) or value < low:
            raise WavePlanError("limits", f"{name} must be an integer >= {low}")
    # Bounded materialisation: never read more than one step past the cap.
    steps = list(islice(steps, max_steps + 1))
    if not steps:
        raise WavePlanError("empty", "a plan needs at least one step")
    if len(steps) > max_steps:
        raise WavePlanError("too_many_steps", f"{len(steps)} steps, limit {max_steps}")

    allowed = frozenset(allowed_tools)
    if not all(isinstance(t, str) and t for t in allowed):
        raise WavePlanError("capability", "allowed_tools must hold non-empty names")
    ids: list[str] = []
    for step in steps:
        if not isinstance(step, AgentStep):
            raise WavePlanError("step", "every step must be an AgentStep")
        if not isinstance(step.id, str) or not step.id:
            raise WavePlanError("step", "every step needs a non-empty id")
        if step.id in ids:
            raise WavePlanError("duplicate_step", step.id)
        if step.tool not in allowed:
            raise WavePlanError("capability", f"{step.id}: tool {step.tool!r} is not allowed")
        if step.risk != RiskClass.READ:
            raise WavePlanError("risk", f"{step.id}: only read steps can be planned in waves, not {step.risk}")
        ids.append(step.id)
    known = set(ids)

    unknown_keys = set(dependencies) - known
    if unknown_keys:
        raise WavePlanError("unknown_step", f"dependencies name steps not in the plan: {sorted(unknown_keys)}")
    deps: dict[str, tuple[str, ...]] = {}
    for step_id in ids:
        raw = dependencies.get(step_id, ())
        if isinstance(raw, str):
            raise WavePlanError("dependency", f"{step_id}: dependencies must be a list, not a string")
        try:
            listed = tuple(raw)
        except TypeError as exc:
            raise WavePlanError("dependency", f"{step_id}: dependencies must be a list") from exc
        if not all(isinstance(d, str) for d in listed):
            raise WavePlanError("dependency", f"{step_id}: dependencies must be step ids")
        if len(set(listed)) != len(listed):
            raise WavePlanError("dependency", f"{step_id}: duplicate dependency")
        for dep in listed:
            if dep == step_id:
                raise WavePlanError("dependency", f"{step_id}: depends on itself")
            if dep not in known:
                raise WavePlanError("dependency", f"{step_id}: unknown dependency {dep!r}")
        deps[step_id] = listed

    costs = costs or {}
    unknown_costs = set(costs) - known
    if unknown_costs:
        raise WavePlanError("unknown_step", f"costs name steps not in the plan: {sorted(unknown_costs)}")
    total = 0
    for step_id in ids:
        cost = costs.get(step_id, 1)
        if isinstance(cost, bool) or not isinstance(cost, int) or cost < 0:
            raise WavePlanError("cost", f"{step_id}: cost must be a non-negative integer")
        total += cost
    if total > max_cost:
        raise WavePlanError("budget", f"total cost {total} exceeds the budget {max_cost}")

    done: set[str] = set()
    remaining = list(ids)
    waves: list[tuple[str, ...]] = []
    while remaining:
        ready = [i for i in remaining if set(deps[i]) <= done]
        if not ready:
            raise WavePlanError("cycle", f"cyclic dependencies among {sorted(remaining)}")
        # A wider ready set is split in plan order: never more than max_parallel at once.
        wave = tuple(ready[:max_parallel])
        waves.append(wave)
        done.update(wave)
        remaining = [i for i in remaining if i not in done]
    return WavePlan(waves=tuple(waves), total_cost=total, max_parallel=max_parallel)
