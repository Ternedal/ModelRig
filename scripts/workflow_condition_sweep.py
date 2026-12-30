#!/usr/bin/env python3
"""Can every workflow condition that reads another job's result ever hold?

A condition such as ``needs.release-class.result == 'success'`` is only worth
something where that job runs. On 29/12/2026 the step that mints a Stage B
chain verdict asked exactly that of a job GitHub skips on a push, inside a
condition that only a push can meet: no run on ``main`` could ever mint, every
test was green, and the review accepted it.

This sweep reads every workflow, works out for each event the workflow listens
to which jobs run when all is green and when exactly one job is red, and asks
of every condition that reads ``needs.``:

* DEAD        the condition is false in every case;
* DEAD-SIDE   one side of an ``||`` in it is never the side that holds;
* NOT-NEEDED  it reads a job that is not in its own job's ``needs``;
* UNREADABLE  the sweep cannot read the condition.

What the sweep cannot know (step outputs, variables, inputs) counts as
"possibly true": it reports only what is certain. One pair is tolerated:
``X is green || X is skipped`` says "X is not red", and which of its two sides
can hold depends on whether X runs there at all.

Run: python3 scripts/workflow_condition_sweep.py [--table] [directory]

Read-only. Exit 0: nothing found. Exit 1: findings. Exit 2: usage.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Callable, Iterable, Iterator



class _Unknown:
    """A value the sweep cannot know. It is never equal to anything."""

    def __repr__(self) -> str:
        return "<unknown>"


UNKNOWN = _Unknown()
FAILING = ("DEAD", "DEAD-SIDE", "NOT-NEEDED", "UNREADABLE")
_STATUS_FUNCTION = re.compile(r"\b(always|cancelled|failure|success)\s*\(")


class Unreadable(ValueError):
    """The sweep met something it does not read. It never guesses."""


# --------------------------------------------------------------------------
# Reading a workflow file. Only what the sweep needs: the events, and for
# every job its needs, its condition and its steps' conditions.

_KEY = re.compile(r"""^(?P<indent> *)(?P<dash>- +)?(?P<key>"[^"]+"|'[^']+'|[A-Za-z0-9_.-]+):(?: +(?P<rest>.*))?$""")
_BLOCK = re.compile(r"^[|>][+-]?[0-9]?[+-]?$")


def _leading(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _without_comment(text: str) -> str:
    quote = ""
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] in " \t"):
            return text[:index].rstrip()
    return text.rstrip()


def _unquoted(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return text


def _flow(text: str) -> list[str]:
    """``a``, ``[a, b]`` or nothing, as a list of names."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [_unquoted(part) for part in text[1:-1].split(",") if part.strip()]
    return [_unquoted(text)] if text else []


def _entries(text: str) -> Iterator[tuple]:
    """("key", indent, dash indent or None, key, value or None) and ("item", indent, text)."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        bare = line.strip()
        if not bare or bare.startswith("#") or bare == "---":
            index += 1
            continue
        if "\t" in line[: _leading(line) + 1]:
            raise Unreadable(f"line {index + 1}: a tab in the indentation")
        match = _KEY.match(line)
        if match is None:
            if bare == "-" or bare.startswith("- "):
                yield ("item", _leading(line), _unquoted(_without_comment(bare[1:].strip())))
                index += 1
                continue
            raise Unreadable(f"line {index + 1}: {bare[:60]!r}")
        dash = len(match["indent"]) if match["dash"] else None
        indent = len(match["indent"]) + len(match["dash"] or "")
        rest = _without_comment(match["rest"] or "")
        index += 1
        if _BLOCK.match(rest):
            parts = []
            while index < len(lines) and (not lines[index].strip() or _leading(lines[index]) > indent):
                parts.append(lines[index].strip())
                index += 1
            value: str | None = " ".join(part for part in parts if part)
        elif rest == "":
            value = None
        else:
            parts = [rest]
            while index < len(lines) and lines[index].strip() and _leading(lines[index]) > indent:
                if not lines[index].strip().startswith("#"):
                    parts.append(_without_comment(lines[index].strip()))
                index += 1
            value = _unquoted(" ".join(parts))
        yield ("key", indent, dash, _unquoted(match["key"]), value)


def read_workflow(text: str) -> dict:
    """``{"on": {event: {key: [..]}}, "jobs": {id: {"needs", "if", "uses", "steps"}}}``."""
    on: dict[str, dict[str, list[str]]] = {}
    jobs: dict[str, dict] = {}
    section = ""
    level: dict[str, int | None] = {}
    event = job = step = None
    gather: list[str] | None = None
    in_steps = False
    for entry in _entries(text):
        if entry[0] == "item":
            _, indent, value = entry
            if gather is not None:
                gather.append(value)
            elif section == "on" and event is None:
                on[value] = {}
            continue
        _, indent, dash, key, value = entry
        gather = None
        if indent == 0 and dash is None:
            section = "on" if key == "on" else "jobs" if key == "jobs" else ""
            level = {"first": None, "inner": None, "steps": None}
            event = job = step = None
            in_steps = False
            if section == "on" and value:
                for name in _flow(value):
                    on[name] = {}
            continue
        if section == "on":
            if level["first"] is None:
                level["first"] = indent
            if indent == level["first"] and dash is None:
                event = key
                on[event] = {}
                level["inner"] = None
                continue
            if level["inner"] is None:
                level["inner"] = indent
            if event is not None and indent == level["inner"] and key in ("types", "branches", "tags"):
                on[event][key] = _flow(value) if value else []
                if not value:
                    gather = on[event][key]
            continue
        if section != "jobs":
            continue
        if level["first"] is None:
            level["first"] = indent
        if indent == level["first"] and dash is None:
            job = key
            if job in jobs:
                raise Unreadable(f"job {job!r} appears twice")
            jobs[job] = {"needs": [], "has_needs": False, "if": None, "uses": None, "steps": []}
            level["inner"] = level["steps"] = None
            in_steps = False
            step = None
            continue
        if job is None:
            raise Unreadable(f"{key!r} under jobs, outside any job")
        if level["inner"] is None:
            level["inner"] = indent
        if indent == level["inner"] and dash is None:
            in_steps = key == "steps"
            step = None
            if key == "needs":
                jobs[job]["has_needs"] = True
                jobs[job]["needs"] = _flow(value) if value else []
                if not value:
                    gather = jobs[job]["needs"]
            elif key in ("if", "uses"):
                jobs[job][key] = value
            continue
        if not in_steps:
            continue
        if dash is not None:
            if level["steps"] is None:
                level["steps"] = dash
            if dash == level["steps"]:
                step = {"name": None, "id": None, "uses": None, "if": None, "at": indent}
                jobs[job]["steps"].append(step)
        if step is not None and indent == step["at"] and key in ("name", "id", "uses", "if"):
            step[key] = value
    for body in jobs.values():
        for step in body["steps"]:
            del step["at"]
    return {"on": on, "jobs": jobs}


def count_keys(text: str, key: str) -> int:
    """How many lines of the file start a ``key:`` entry, read without the reader.

    The reader must place exactly this many. A line that only looks like one,
    inside a script, makes the count too high: the sweep then stops rather
    than guess.
    """
    return len(re.findall(rf"^ *(?:- +)?{re.escape(key)}:(?: |$)", text, flags=re.M))


# --------------------------------------------------------------------------
# GitHub's expression language, as far as conditions use it. Three-valued:
# a value the sweep cannot know is UNKNOWN and never decides anything.


def _tokens(text: str) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif text.startswith(("&&", "||", "==", "!=", "<=", ">="), index):
            out.append(("op", text[index:index + 2]))
            index += 2
        elif char in "!()<>,":
            out.append(("op", char))
            index += 1
        elif char == "'":
            end, parts = index + 1, []
            while True:
                if end >= len(text):
                    raise Unreadable(f"an unclosed string in {text!r}")
                if text[end] == "'" and text[end + 1:end + 2] == "'":
                    parts.append("'")
                    end += 2
                elif text[end] == "'":
                    break
                else:
                    parts.append(text[end])
                    end += 1
            out.append(("str", "".join(parts)))
            index = end + 1
        elif char.isdigit():
            end = index
            while end < len(text) and (text[end].isdigit() or text[end] == "."):
                end += 1
            out.append(("num", float(text[index:end])))
            index = end
        else:
            match = re.match(r"[A-Za-z_][\w.*-]*(\[[^\]]*\][\w.*-]*)*", text[index:])
            if match is None:
                raise Unreadable(f"cannot read {text[index:index + 20]!r} in {text!r}")
            out.append(("name", match.group(0)))
            index += match.end()
    return out


def parse(text: str) -> tuple:
    """The condition as a tree of ("lit"|"ctx"|"call"|"not"|"cmp"|"and"|"or", ...)."""
    tokens = _tokens(text)
    position = 0

    def peek() -> tuple:
        return tokens[position] if position < len(tokens) else (None, None)

    def take(kind: str | None = None, value: object = None) -> tuple:
        nonlocal position
        found = peek()
        if found[0] is None or (kind and found[0] != kind) or (value is not None and found[1] != value):
            raise Unreadable(f"unexpected {found[1]!r} in {text!r}")
        position += 1
        return found

    def atom() -> tuple:
        kind, value = take()
        if (kind, value) == ("op", "("):
            node = either()
            take("op", ")")
            return node
        if kind in ("str", "num"):
            return ("lit", value)
        if kind == "name":
            if peek() == ("op", "("):
                take()
                arguments = []
                while peek() != ("op", ")"):
                    arguments.append(either())
                    if peek() == ("op", ","):
                        take()
                take("op", ")")
                return ("call", value, arguments)
            if value in ("true", "false"):
                return ("lit", value == "true")
            if value == "null":
                return ("lit", None)
            return ("ctx", value)
        raise Unreadable(f"unexpected {value!r} in {text!r}")

    def unary() -> tuple:
        if peek() == ("op", "!"):
            take()
            return ("not", unary())
        return atom()

    def compare() -> tuple:
        left = unary()
        if peek()[0] == "op" and peek()[1] in ("==", "!=", "<", ">", "<=", ">="):
            operator = take()[1]
            return ("cmp", operator, left, unary())
        return left

    def both() -> tuple:
        parts = [compare()]
        while peek() == ("op", "&&"):
            take()
            parts.append(compare())
        return parts[0] if len(parts) == 1 else ("and", parts)

    def either() -> tuple:
        parts = [both()]
        while peek() == ("op", "||"):
            take()
            parts.append(both())
        return parts[0] if len(parts) == 1 else ("or", parts)

    if not tokens:
        raise Unreadable("an empty condition")
    node = either()
    if position != len(tokens):
        raise Unreadable(f"trailing {peek()[1]!r} in {text!r}")
    return node


def truth(value: object) -> object:
    """True, False or UNKNOWN, the way GitHub reads a value as a condition."""
    if value is UNKNOWN:
        return UNKNOWN
    return not (value is None or value is False or value == "" or value == 0)


def _number(value: object) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("nan")


def _equal(left: object, right: object) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.lower() == right.lower()
    if type(left) is type(right):
        return left == right
    return _number(left) == _number(right)


def evaluate(node: tuple, look: Callable[[str], object], call: Callable[[str, list], object]) -> object:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "ctx":
        return look(node[1])
    if kind == "call":
        return call(node[1], [evaluate(argument, look, call) for argument in node[2]])
    if kind == "not":
        inner = truth(evaluate(node[1], look, call))
        return UNKNOWN if inner is UNKNOWN else (not inner)
    if kind == "cmp":
        left, right = evaluate(node[2], look, call), evaluate(node[3], look, call)
        if left is UNKNOWN or right is UNKNOWN:
            return UNKNOWN
        if node[1] == "==":
            return _equal(left, right)
        if node[1] == "!=":
            return not _equal(left, right)
        return UNKNOWN
    stop = kind == "or"
    unknown = False
    value: object = not stop
    for part in node[1]:
        value = evaluate(part, look, call)
        decided = truth(value)
        if decided is stop:
            return stop if unknown else value
        if decided is UNKNOWN:
            unknown = True
    return UNKNOWN if unknown else value


def condition_text(raw: object) -> str:
    text = str(raw).strip()
    match = re.fullmatch(r"\$\{\{(.*)\}\}", text, flags=re.S)
    return " ".join((match.group(1) if match else text).split())


def show(node: tuple) -> str:
    kind = node[0]
    if kind == "lit":
        return f"'{node[1]}'" if isinstance(node[1], str) else "null" if node[1] is None else str(node[1]).lower()
    if kind == "ctx":
        return node[1]
    if kind == "call":
        return f"{node[1]}({', '.join(show(argument) for argument in node[2])})"
    if kind == "not":
        return "!" + show(node[1])
    if kind == "cmp":
        return f"{show(node[2])} {node[1]} {show(node[3])}"
    return "(" + (" && " if kind == "and" else " || ").join(show(part) for part in node[1]) + ")"


def _sides(node: tuple, chain: tuple = ()) -> Iterator[tuple]:
    """Every side of every ``||``, with the choices that lead to it.

    A side is judged with every enclosing ``||`` narrowed to the side it sits
    in: otherwise a live neighbour further out would hide a dead side.
    """
    kind = node[0]
    if kind == "or":
        for part in node[1]:
            yield (part, chain + ((node, part),))
            yield from _sides(part, chain + ((node, part),))
        return
    children = node[1] if kind == "and" else [node[1]] if kind == "not" else [node[2], node[3]] if kind == "cmp" else node[2] if kind == "call" else []
    for child in children:
        yield from _sides(child, chain)


def _replace(node: tuple, target: tuple, by: tuple) -> tuple:
    if node is target:
        return by
    kind = node[0]
    if kind in ("and", "or"):
        return (kind, [_replace(part, target, by) for part in node[1]])
    if kind == "not":
        return ("not", _replace(node[1], target, by))
    if kind == "cmp":
        return ("cmp", node[1], _replace(node[2], target, by), _replace(node[3], target, by))
    if kind == "call":
        return ("call", node[1], [_replace(argument, target, by) for argument in node[2]])
    return node


def _narrowed(tree: tuple, chain: tuple) -> tuple:
    for whole, part in chain:
        tree = _replace(tree, whole, part)
    return tree


def _result_is(node: tuple, state: str) -> str | None:
    """The job, if the node says ``needs.<job>.result == '<state>'``."""
    if node[0] == "cmp" and node[1] == "==" and node[2][0] == "ctx" and node[3] == ("lit", state):
        match = re.fullmatch(r"needs\.([A-Za-z0-9_-]+)\.result", node[2][1])
        return match.group(1) if match else None
    return None


def _tolerated(part: tuple, chain: tuple) -> bool:
    """"X is green" beside "X is skipped": together they say that X is not red."""
    for mine, other in (("success", "skipped"), ("skipped", "success")):
        job = _result_is(part, mine)
        if job is not None and any(_result_is(side, other) == job for side in chain[-1][0][1]):
            return True
    return False


# --------------------------------------------------------------------------
# Which cases a workflow can meet, and which jobs run in each.


def scenarios(on: dict) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for name, spec in on.items():
        if name == "push":
            if spec.get("branches") or not spec.get("tags"):
                out.append(("push main", {"event_name": "push", "ref": "refs/heads/main"}))
            if spec.get("tags"):
                out.append(("push tag", {"event_name": "push", "ref": "refs/tags/v0.0.0"}))
        elif name in ("pull_request", "pull_request_target"):
            for action in spec.get("types") or ["opened"]:
                if action in ("synchronize", "reopened"):
                    continue  # the same jobs as "opened"
                for draft in ((True, False) if action == "opened" else (False,)):
                    out.append((f"PR {action}{' draft' if draft else ''}", {"event_name": name, "ref": "refs/pull/1/merge", "action": action, "draft": draft}))
        elif name == "workflow_call":
            out.append((name, {"event_name": UNKNOWN, "ref": UNKNOWN, "action": UNKNOWN, "draft": UNKNOWN}))
        elif name == "workflow_dispatch":
            out.append((name, {"event_name": name, "ref": "refs/heads/main"}))
            out.append((f"{name} tag", {"event_name": name, "ref": "refs/tags/v0.0.0"}))
        elif name == "schedule":
            out.append((name, {"event_name": name, "ref": "refs/heads/main"}))
        elif name == "merge_group":
            out.append((name, {"event_name": name, "ref": "refs/heads/gh-readonly-queue/main/pr-1-x"}))
        else:
            out.append((name, {"event_name": name, "ref": UNKNOWN, "action": UNKNOWN}))
    return out


def sweep_workflow(name: str, text: str) -> tuple[list[dict], list[tuple], dict]:
    """(findings, table, predicted) for one workflow file.

    ``table`` holds (job, where, case, True|False|UNKNOWN) for the all-green
    cases; ``predicted`` holds {case: {job: "success"|"skipped"|UNKNOWN}}.
    """
    findings: list[dict] = []
    table: list[tuple] = []
    predicted: dict[str, dict[str, object]] = {}

    def finding(kind: str, job: str, where: str, detail: str) -> None:
        findings.append({"kind": kind, "file": name, "job": job, "where": where, "detail": detail})

    text = text.replace("\r\n", "\n")
    try:
        workflow = read_workflow(text)
        placed = {
            "if": sum((body["if"] is not None) + sum(step["if"] is not None for step in body["steps"]) for body in workflow["jobs"].values()),
            "needs": sum(body["has_needs"] for body in workflow["jobs"].values()),
        }
        for key, found in placed.items():
            if found != count_keys(text, key):
                raise Unreadable(f"the file has {count_keys(text, key)} lines that start '{key}:', the sweep placed {found}")
    except Unreadable as error:
        finding("UNREADABLE", "-", "-", str(error))
        return findings, table, predicted
    jobs = workflow["jobs"]
    conditions: list[tuple[str, str, str, tuple]] = []
    for job, body in jobs.items():
        raw = [("job", body["if"])] + [(f"step {step['name'] or step['id'] or step['uses'] or number}", step["if"]) for number, step in enumerate(body["steps"])]
        for where, value in raw:
            if value is None:
                continue
            text_of = condition_text(value)
            try:
                conditions.append((job, where, text_of, parse(text_of)))
            except Unreadable as error:
                finding("UNREADABLE", job, where, str(error))
    wanted = [condition for condition in conditions if "needs." in condition[2]]
    for job, where, text_of, _ in wanted:
        for other in sorted(set(re.findall(r"needs\.([A-Za-z0-9_-]+)\.", text_of))):
            if other not in jobs[job]["needs"]:
                finding("NOT-NEEDED", job, where, f"reads needs.{other}, which is not in this job's needs")

    def ancestors(job: str, seen: set | None = None) -> set:
        seen = set() if seen is None else seen
        for parent in jobs[job]["needs"]:
            if parent in jobs and parent not in seen:
                seen.add(parent)
                ancestors(parent, seen)
        return seen

    order: list[str] = []
    while len(order) < len(jobs):
        ready = [job for job in jobs if job not in order and all(parent in order or parent not in jobs for parent in jobs[job]["needs"])]
        if not ready:
            finding("UNREADABLE", "-", "-", "the jobs' needs form a circle")
            return findings, table, predicted
        order.extend(ready)
    job_condition = {job: next((c for c in conditions if c[0] == job and c[1] == "job"), None) for job in jobs}
    sides = {id(c[3]): list(_sides(c[3])) for c in wanted}
    held = {id(c[3]): False for c in wanted}
    side_held = {(id(c[3]), id(part)): False for c in wanted for part, _ in sides[id(c[3])]}

    for case, base in scenarios(workflow["on"]):
        for red in [None, *jobs]:
            result: dict[str, object] = {}
            runs: dict[str, object] = {}

            def look_for(job: str) -> Callable[[str], object]:
                def look(key: str) -> object:
                    if key == "github.event_name":
                        return base.get("event_name")
                    if key == "github.ref":
                        return base.get("ref")
                    if key == "github.event.action":
                        return base.get("action")
                    if key == "github.event.pull_request.draft":
                        return base.get("draft")
                    if key.startswith("github.event.pull_request."):
                        return UNKNOWN if base.get("event_name") in ("pull_request", "pull_request_target", UNKNOWN) else None
                    if key.startswith("github.event.merge_group."):
                        return UNKNOWN if base.get("event_name") in ("merge_group", UNKNOWN) else None
                    match = re.fullmatch(r"needs\.([A-Za-z0-9_-]+)\.(result|outputs\..*)", key)
                    if match is None:
                        return UNKNOWN
                    if match.group(1) not in jobs[job]["needs"]:
                        return None
                    state = result.get(match.group(1), UNKNOWN)
                    if match.group(2) == "result":
                        return state
                    return None if state == "skipped" else UNKNOWN
                return look

            def call_for(job: str, in_step: bool) -> Callable[[str, list], object]:
                def call(function: str, arguments: list) -> object:
                    if function == "always":
                        return True
                    if function == "cancelled":
                        return False
                    if function in ("success", "failure") and not in_step:
                        states = [result.get(parent, UNKNOWN) for parent in ancestors(job)]
                        if function == "failure":
                            return True if "failure" in states else UNKNOWN if UNKNOWN in states else False
                        return False if any(state in ("failure", "skipped") for state in states) else UNKNOWN if UNKNOWN in states else True
                    if function in ("startsWith", "endsWith", "contains") and len(arguments) == 2 and all(isinstance(a, str) for a in arguments):
                        whole, piece = arguments[0].lower(), arguments[1].lower()
                        return whole.startswith(piece) if function == "startsWith" else whole.endswith(piece) if function == "endsWith" else piece in whole
                    return UNKNOWN
                return call

            def note(tree: tuple, look: Callable, call: Callable) -> object:
                value = truth(evaluate(tree, look, call))
                if value is not False:
                    held[id(tree)] = True
                for part, chain in sides[id(tree)]:
                    if truth(evaluate(_narrowed(tree, chain), look, call)) is not False:
                        side_held[(id(tree), id(part))] = True
                return value

            for job in order:
                condition = job_condition[job]
                gate: object = True
                if condition is None or not _STATUS_FUNCTION.search(condition[2]):
                    states = [result.get(parent, UNKNOWN) for parent in ancestors(job)]
                    gate = False if any(state in ("failure", "skipped") for state in states) else UNKNOWN if UNKNOWN in states else True
                value = True if condition is None else truth(evaluate(condition[3], look_for(job), call_for(job, False)))
                run = False if (gate is False or value is False) else UNKNOWN if (gate is UNKNOWN or value is UNKNOWN) else True
                runs[job] = run
                result[job] = "skipped" if run is False else UNKNOWN if run is UNKNOWN else "failure" if job == red else "success"
                if condition is not None and id(condition[3]) in held and gate is not False:
                    note(condition[3], look_for(job), call_for(job, False))
                    if red is None:
                        table.append((job, "job", case, value))
            if red is None:
                predicted[case] = dict(result)
            for job, where, _, tree in wanted:
                if where == "job" or runs[job] is False:
                    continue
                value = note(tree, look_for(job), call_for(job, True))
                if red is None:
                    table.append((job, where, case, value))

    for job, where, text_of, tree in wanted:
        if not held[id(tree)]:
            finding("DEAD", job, where, f"never true in any case: {text_of}")
            continue
        for part, chain in sides[id(tree)]:
            if not side_held[(id(tree), id(part))]:
                finding("TOLERATED-SIDE" if _tolerated(part, chain) else "DEAD-SIDE", job, where, f"this side of an || never holds: {show(part)}")
    return findings, table, predicted


def sweep_directory(root: Path) -> tuple[list[dict], dict[str, list[tuple]], int]:
    findings: list[dict] = []
    tables: dict[str, list[tuple]] = {}
    files = sorted([*root.glob("*.yml"), *root.glob("*.yaml")])
    for path in files:
        found, table, _ = sweep_workflow(path.name, path.read_text(encoding="utf-8"))
        findings.extend(found)
        if table:
            tables[path.name] = table
    return findings, tables, len(files)


def failing(findings: Iterable[dict]) -> list[dict]:
    return [finding for finding in findings if finding["kind"] in FAILING]


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    table = "--table" in arguments
    rest = [argument for argument in arguments if argument != "--table"]
    if len(rest) > 1 or any(argument.startswith("-") for argument in rest):
        print(__doc__.strip().splitlines()[-3], file=sys.stderr)
        return 2
    root = Path(rest[0]) if rest else Path(__file__).resolve().parents[1] / ".github" / "workflows"
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    findings, tables, count = sweep_directory(root)
    for finding in findings:
        print(f"{finding['kind']} {finding['file']} {finding['job']} / {finding['where']}: {finding['detail']}")
    if table:
        for name, rows in tables.items():
            cells: dict[tuple, list[str]] = {}
            for job, where, case, value in rows:
                cells.setdefault((job, where), []).append(f"{case}={'yes' if value is True else 'no' if value is False else '?'}")
            for (job, where), values in cells.items():
                print(f"  {name} {job} / {where}: {', '.join(values)}")
    bad = failing(findings)
    print(f"swept {count} workflows, {len(tables)} with conditions that read needs: {len(bad)} finding(s), {len(findings) - len(bad)} tolerated")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
