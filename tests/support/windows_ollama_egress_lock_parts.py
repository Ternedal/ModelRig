#!/usr/bin/env python3
"""The Windows egress lock contract, run in parts on separate machines.

The contract (windows_ollama_egress_lock_contract.py) is one script of 21 sections that
runs for 20 to 24 minutes on a hosted Windows runner, and the job it runs in sets how long
every push waits. This file runs the same script with some of its sections left out, so
that four machines can each run a part at the same time.

Nothing in the contract is rewritten. A part is the contract's own text with the lines of
the sections it leaves out made blank; line numbers stay, and Python runs the contract's
own try, except and finally. What a part runs is:

  * its own sections, which are the ones it is there to prove, and
  * the sections those need: every earlier section that binds a name they read, and the
    ones named in NEEDS because they leave the machine in the state the later ones start
    from (the lock applied, the watchdog installed).

Three things are checked, and a part fails on any of them:

  1. Before anything runs (`check`, also run on Linux by the repository's tests): the
     table below names every section of the contract, in the contract's order; every
     section is the own section of exactly one part; and no part leaves out a section
     that binds a name one of its sections reads.
  2. While a part runs: every section it runs must run at least the number of checks it
     ran in the full contract, with none failed. A section that runs fewer is a section
     that was cut short.
  3. After all parts (`verdict`): one summary from each part, all of the same contract
     text, each without a problem, and every section proven in the part that owns it.

With no part named the whole contract runs, as `python windows_ollama_egress_lock_contract.py`
does. The frozen-worker run of the contract (KALIV_FROZEN_WORKER_EXE) is not run in parts.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import hashlib
import json
import os
import sys
from pathlib import Path

CONTRACT = Path(__file__).resolve().with_name("windows_ollama_egress_lock_contract.py")
CLEANUP = "(cleanup)"
SUMMARY_SCHEMA = "kaliv-egress-contract-part/v1"

# Every section of the contract, by the header it prints, in the contract's order, with the
# number of checks it ran in the full contract on a hosted runner (run 53125067424, 187 in
# all with the four of the cleanup). A section may run more (a check was added: raise the
# number here); it may not run fewer.
SECTIONS: tuple[tuple[str, int], ...] = (
    ("before the lock (positive controls)", 3),
    ("Apply", 8),
    ("runtime: Check (no -Offline) binds to the daemon that actually listens", 14),
    ("idempotency", 2),
    ("Check refuses every restricted rule (and Apply repairs it)", 20),
    ("the policy around the rules", 2),
    ("reparse points are refused and existing rules stay", 4),
    ("binding to what actually runs", 3),
    ("Check is bound to Kaliv's own endpoint (-EnvFile)", 6),
    ("Apply fails closed in the middle of rule creation", 2),
    ("watchdog: a real SYSTEM task attests; Kaliv's admission binds it live (never a kill)", 39),
    ("#2584: the dedicated parent and the task are verified on every pass, not only at install", 23),
    ("#2555: Pull opens a watchdog-coordinated maintenance window", 14),
    ("#2555: Pull refuses a disabled watchdog and an undrained Ollama port", 6),
    ("#2555: a Pull killed inside the window re-locks after the lease expires", 5),
    ("#2562 P1.3: a delay before the client starts is taken from the client, not from the re-lock budget", 6),
    ("#2555: the lease is honoured only while it is valid (a crash re-locks)", 10),
    ("the rig's real tree (measured 10/12): the tray app's children are not Ollama", 4),
    ("a stale attestation and removal", 7),
    ("with no marker: forged attestations on a real NTFS ACL", 4),
    ("missing directory", 1),
)
CLEANUP_AT_LEAST = 2  # the rules and the temporary directory; two more once a watchdog task was made

_CONTROLS = "before the lock (positive controls)"
_APPLY = "Apply"
_ENV_FILE = "Check is bound to Kaliv's own endpoint (-EnvFile)"
_WATCHDOG = "watchdog: a real SYSTEM task attests; Kaliv's admission binds it live (never a kill)"
_PULL = "#2555: Pull opens a watchdog-coordinated maintenance window"

# The sections each part is there to prove. Every section is in exactly one.
PARTS: dict[str, tuple[str, ...]] = {
    "rules": (
        _CONTROLS,
        _APPLY,
        "runtime: Check (no -Offline) binds to the daemon that actually listens",
        "idempotency",
        "Check refuses every restricted rule (and Apply repairs it)",
        "the policy around the rules",
        "reparse points are refused and existing rules stay",
        "binding to what actually runs",
        _ENV_FILE,
        "Apply fails closed in the middle of rule creation",
        "missing directory",
    ),
    "watchdog": (
        _WATCHDOG,
        "#2584: the dedicated parent and the task are verified on every pass, not only at install",
        "the rig's real tree (measured 10/12): the tray app's children are not Ollama",
        "a stale attestation and removal",
        "with no marker: forged attestations on a real NTFS ACL",
    ),
    "pull": (
        _PULL,
        "#2555: Pull refuses a disabled watchdog and an undrained Ollama port",
        "#2562 P1.3: a delay before the client starts is taken from the client, not from the re-lock budget",
        "#2555: the lease is honoured only while it is valid (a crash re-locks)",
    ),
    "lease": (
        "#2555: a Pull killed inside the window re-locks after the lease expires",
    ),
}

# The earlier sections a part runs first, in the contract's order and unchanged. The names
# they bind are found from the contract's text (name_needs); the state they leave is said
# here: the controls measure what is reachable before the lock, Apply puts the lock on, the
# env-file section writes the file and picks the port the watchdog is installed with, the
# watchdog section installs the task and leaves it attesting 'locked', and the first Pull
# section defines how every later Pull is called.
NEEDS: dict[str, tuple[str, ...]] = {
    "rules": (),
    "watchdog": (_CONTROLS, _APPLY, _ENV_FILE),
    "pull": (_CONTROLS, _APPLY, _ENV_FILE, _WATCHDOG),
    "lease": (_CONTROLS, _APPLY, _ENV_FILE, _WATCHDOG, _PULL),
}


# --- the contract's text ------------------------------------------------------------------

class Section:
    def __init__(self, name: str, statements: list[ast.stmt]) -> None:
        self.name = name
        self.statements = statements
        self.first = statements[0].lineno
        self.last = statements[-1].end_lineno or statements[-1].lineno


def _header(statement: ast.stmt) -> str | None:
    """The text of a `print("\\n-- ...")` that opens a section, or None."""
    if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)):
        return None
    call = statement.value
    if not (isinstance(call.func, ast.Name) and call.func.id == "print" and call.args):
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.startswith("\n-- "):
        return first.value[4:]
    if isinstance(first, ast.JoinedStr):
        parts = [v.value if isinstance(v, ast.Constant) else "{}" for v in first.values]
        text = "".join(str(p) for p in parts)
        if text.startswith("\n-- "):
            return text[4:]  # a header that is not a plain string: sections_of refuses it
    return None


def main_block(tree: ast.Module) -> ast.Try:
    blocks = [node for node in tree.body if isinstance(node, ast.Try)]
    if len(blocks) != 1:
        raise ValueError(f"the contract has {len(blocks)} top-level try blocks; exactly one is expected")
    return blocks[0]


def sections_of(source: str) -> list[Section]:
    """The sections of the contract's main block, in order. Every statement of the block is
    in one; the first statement of each is its header."""
    block = main_block(ast.parse(source))
    out: list[Section] = []
    current: list[ast.stmt] | None = None
    name = ""
    for statement in block.body:
        header = _header(statement)
        if header is not None:
            if "{}" in header or not isinstance(statement.value.args[0], ast.Constant):  # type: ignore[attr-defined]
                raise ValueError(f"line {statement.lineno}: a section header must be a plain string")
            if current:
                out.append(Section(name, current))
            name, current = header, []
        if current is None:
            raise ValueError(f"line {statement.lineno}: the main block does not begin with a section header")
        current.append(statement)
    if current:
        out.append(Section(name, current))
    return out


def _binds(statement: ast.AST) -> set[str]:
    """Names a statement binds in the module's scope."""
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {statement.name}
    out: set[str] = set()
    stack = [statement]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            out |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
        stack.extend(ast.iter_child_nodes(node))
    return out


def _reads(node: ast.AST) -> set[str]:
    """Names read from the module's scope. A read inside a function counts where the
    function is defined: the careful side, since it may be called at once."""
    out: set[str] = set()

    def visit(item: ast.AST, local: frozenset[str]) -> None:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            arguments = item.args
            for default in list(arguments.defaults) + [d for d in arguments.kw_defaults if d is not None]:
                visit(default, local)
            inner = set(local) | {a.arg for a in arguments.args + arguments.kwonlyargs + arguments.posonlyargs}
            if arguments.vararg:
                inner.add(arguments.vararg.arg)
            if arguments.kwarg:
                inner.add(arguments.kwarg.arg)
            body = item.body if isinstance(item.body, list) else [item.body]
            outer = {n for part in body for g in ast.walk(part)
                     if isinstance(g, (ast.Global, ast.Nonlocal)) for n in g.names}
            for part in body:
                for sub in ast.walk(part):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store) and sub.id not in outer:
                        inner.add(sub.id)
                    elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        inner.add(sub.name)
                    elif isinstance(sub, ast.ExceptHandler) and sub.name:
                        inner.add(sub.name)
            for part in body:
                visit(part, frozenset(inner))
            return
        if isinstance(item, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = set(local)
            for generator in item.generators:
                inner |= {n.id for n in ast.walk(generator.target) if isinstance(n, ast.Name)}
            for child in ast.iter_child_nodes(item):
                visit(child, frozenset(inner))
            return
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load) and item.id not in local:
            out.add(item.id)
        for child in ast.iter_child_nodes(item):
            visit(child, local)

    visit(node, frozenset())
    return out


def _walk(statements: list[ast.stmt], bound: set[str], read) -> None:
    """Statements in order: `read(names)` for what is read before this block bound it."""
    for statement in statements:
        if isinstance(statement, (ast.For, ast.AsyncFor)):
            read(_reads(statement.iter) - bound)
            bound |= {n.id for n in ast.walk(statement.target) if isinstance(n, ast.Name)}
            _walk(statement.body, bound, read)
            _walk(statement.orelse, bound, read)
        elif isinstance(statement, ast.While):
            read(_reads(statement.test) - bound)
            _walk(statement.body, bound, read)
            _walk(statement.orelse, bound, read)
        elif isinstance(statement, ast.If):
            read(_reads(statement.test) - bound)
            left, right = set(bound), set(bound)
            _walk(statement.body, left, read)
            _walk(statement.orelse, right, read)
            bound |= left & right  # bound for what follows only when both branches bind it
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            for item in statement.items:
                read(_reads(item.context_expr) - bound)
                if item.optional_vars is not None:
                    bound |= {n.id for n in ast.walk(item.optional_vars) if isinstance(n, ast.Name)}
            _walk(statement.body, bound, read)
        elif isinstance(statement, ast.Try):
            _walk(statement.body, bound, read)
            for handler in statement.handlers:
                if handler.type is not None:
                    read(_reads(handler.type) - bound)
                inner = set(bound)
                if handler.name:
                    inner.add(handler.name)
                _walk(handler.body, inner, read)
            _walk(statement.orelse, bound, read)
            _walk(statement.finalbody, bound, read)
        else:
            read(_reads(statement) - bound)
            bound |= _binds(statement)


def _top_level_binds(statement: ast.stmt) -> tuple[set[str], set[str]]:
    """(always, perhaps): names a statement of a section binds whenever it runs, and names
    it binds only on some paths (inside a loop, a branch or a try)."""
    every = _binds(statement) | {n.id for n in ast.walk(statement)
                                 if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                                 and not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    if isinstance(statement, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)):
        return set(), every
    return every, set()


def name_needs(source: str) -> dict[str, dict[str, set[str]]]:
    """For every section: the earlier sections whose value of a name it reads, with the names.

    A section reads a name from earlier when it reads it before it has bound it itself. The
    value then comes from the latest earlier section that binds the name, so that section is
    needed. Where that section binds it only on some paths, the one before it that binds it
    is needed too, and so on back to one that always binds it. A name bound before the main
    block and by no section needs no section. The cleanup and the except handler are read
    the same way, under the name CLEANUP."""
    tree = ast.parse(source)
    block = main_block(tree)
    module = set(dir(builtins)) | {"__file__", "__name__", "__builtins__"}
    for node in tree.body:
        if node is block:
            break
        module |= _binds(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            module |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    binders: dict[str, list[tuple[str, bool]]] = {}  # name -> (section, always) in the contract's order

    def sources(name: str) -> set[str]:
        found: set[str] = set()
        for section_name, always in reversed(binders.get(name, [])):
            found.add(section_name)
            if always:
                return found
        return found  # no section always binds it: every one that may have, or none (the module's own value)

    out: dict[str, dict[str, set[str]]] = {}
    for section in sections_of(source):
        needs: dict[str, set[str]] = {}

        def read(names: set[str], needs: dict[str, set[str]] = needs) -> None:
            for name in names:
                for earlier in sources(name):
                    needs.setdefault(earlier, set()).add(name)

        _walk(section.statements, set(), read)
        always: set[str] = set()
        perhaps: set[str] = set()
        for statement in section.statements:
            a, b = _top_level_binds(statement)
            always |= a
            perhaps |= b
        for name in always | perhaps:
            binders.setdefault(name, []).append((section.name, name in always))
        out[section.name] = needs
    final: dict[str, set[str]] = {}

    def read_final(names: set[str]) -> None:
        for name in names:
            for earlier in sources(name):
                final.setdefault(earlier, set()).add(name)

    _walk(block.finalbody, set(), read_final)
    for handler in block.handlers:
        _walk(handler.body, set(), read_final)
    out[CLEANUP] = final
    return out


def cleanup_labels(source: str) -> list[str]:
    """How the labels of the checks in the contract's finally block begin: the text before
    the first value put into them. A check line that begins like one of these was printed by
    the cleanup; a section may use the word for something of its own."""
    out: list[str] = []
    for statement in main_block(ast.parse(source)).finalbody:
        for node in ast.walk(statement):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "check"
                    and len(node.args) >= 2):
                continue
            label = node.args[1]
            while isinstance(label, ast.BinOp):  # "text" + (...)
                label = label.left
            if isinstance(label, ast.Constant) and isinstance(label.value, str):
                out.append(label.value)
            elif isinstance(label, ast.JoinedStr) and label.values and isinstance(label.values[0], ast.Constant):
                out.append(str(label.values[0].value))
            else:
                out.append("")
    return out


def runs(part: str) -> list[str]:
    """The sections a part runs, in the contract's order."""
    wanted = set(PARTS[part]) | set(NEEDS[part])
    return [name for name, _ in SECTIONS if name in wanted]


def check(source: str) -> list[str]:
    """Everything that can be said before a part runs. An empty list is a pass."""
    problems: list[str] = []
    try:
        sections = sections_of(source)
    except (ValueError, SyntaxError) as exc:
        return [f"the contract cannot be read as sections: {exc}"]
    found = [section.name for section in sections]
    listed = [name for name, _ in SECTIONS]
    if len(set(found)) != len(found):
        problems.append("two sections of the contract print the same header")
    if found != listed:
        problems.append(f"SECTIONS is not the contract's sections in order (only in the contract: "
                        f"{[n for n in found if n not in listed]}; only in SECTIONS: {[n for n in listed if n not in found]})")
        return problems
    for name, least in SECTIONS:
        if not isinstance(least, int) or least < 1:
            problems.append(f"section {name!r}: the least number of checks must be 1 or more")
    if set(PARTS) != set(NEEDS):
        problems.append("PARTS and NEEDS do not name the same parts")
        return problems
    owners: dict[str, list[str]] = {}
    for part, own in PARTS.items():
        if not own:
            problems.append(f"part {part!r} has no section of its own")
        for name in own:
            owners.setdefault(name, []).append(part)
            if name not in listed:
                problems.append(f"part {part!r} names a section the contract does not have: {name!r}")
        for name in NEEDS[part]:
            if name not in listed:
                problems.append(f"part {part!r} needs a section the contract does not have: {name!r}")
            if name in own:
                problems.append(f"part {part!r} names {name!r} both as its own and as needed")
    for name in listed:
        if len(owners.get(name, [])) != 1:
            problems.append(f"section {name!r} is the own section of {owners.get(name, [])}; it must be of exactly one part")
    labels = cleanup_labels(source)
    if not labels or any(len(label) < 12 for label in labels):
        problems.append(f"the cleanup's checks cannot be told from a section's by how their labels begin ({labels})")
    needs = name_needs(source)
    for part in PARTS:
        running = runs(part)
        for name in running:
            for earlier, names in needs[name].items():
                if earlier not in running:
                    problems.append(f"part {part!r} runs {name!r} but leaves out {earlier!r}, which binds {sorted(names)}")
        for earlier, names in needs[CLEANUP].items():
            if earlier not in running:
                problems.append(f"part {part!r} leaves out {earlier!r}, and the cleanup reads {sorted(names)} from it")
    return problems


def part_text(source: str, part: str) -> str:
    """The contract's text with the sections the part leaves out made blank. The number of
    lines and every kept line are unchanged."""
    keep = set(runs(part))
    lines = source.split("\n")
    for section in sections_of(source):
        if section.name not in keep:
            for number in range(section.first, section.last + 1):
                lines[number - 1] = ""
    text = "\n".join(lines)
    compile(text, str(CONTRACT), "exec")  # a part that does not parse never starts
    return text


# --- counting while a part runs ------------------------------------------------------------

class Tally:
    """Standard output, passed on unchanged, with the contract's PASS and FAIL lines counted
    under the section header they follow. A line of the cleanup is known by how its label
    begins (cleanup_labels)."""

    def __init__(self, inner, headers: set[str], cleanup: list[str]) -> None:
        self.inner = inner
        self.headers = headers
        self.cleanup = tuple(cleanup)
        self.pending = ""
        self.current: str | None = None
        self.order: list[str] = []
        self.counts: dict[str, list[int]] = {}
        self.outside = 0

    def write(self, text: str) -> int:
        self.inner.write(text)
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            self._line(line.rstrip("\r"))
        return len(text)

    def flush(self) -> None:
        self.inner.flush()

    def __getattr__(self, name: str):
        return getattr(self.inner, name)

    def _line(self, line: str) -> None:
        if line.startswith("-- ") and line[3:] in self.headers:
            self.current = line[3:]
            self.order.append(self.current)
            self.counts.setdefault(self.current, [0, 0])
            return
        for index, mark in enumerate(("  PASS: ", "  FAIL: ")):
            if line.startswith(mark):
                if self.cleanup and line[len(mark):].startswith(self.cleanup):
                    where = CLEANUP
                elif self.current is None:
                    self.outside += 1
                    return
                else:
                    where = self.current
                self.counts.setdefault(where, [0, 0])[index] += 1


def judge(part: str | None, tally: Tally, status: int) -> list[str]:
    """What is wrong with a finished run. An empty list is a pass."""
    problems: list[str] = []
    expected = runs(part) if part else [name for name, _ in SECTIONS]
    least = dict(SECTIONS)
    if status != 0:
        problems.append(f"the contract ended with status {status}")
    if tally.order != expected:
        problems.append(f"the sections that ran are not the part's sections in order (ran {len(tally.order)}, "
                        f"expected {len(expected)}; missing {[n for n in expected if n not in tally.order]}, "
                        f"extra {[n for n in tally.order if n not in expected]})")
    if tally.outside:
        problems.append(f"{tally.outside} check lines came before any section header")
    for name in expected:
        ran, failed = tally.counts.get(name, [0, 0])
        if failed:
            problems.append(f"section {name!r}: {failed} failed")
        if ran < least[name]:
            problems.append(f"section {name!r}: {ran} checks passed, at least {least[name]} expected")
    ran, failed = tally.counts.get(CLEANUP, [0, 0])
    if failed:
        problems.append(f"cleanup: {failed} failed")
    if ran < CLEANUP_AT_LEAST:
        problems.append(f"cleanup: {ran} checks passed, at least {CLEANUP_AT_LEAST} expected")
    return problems


def run(part: str | None, summary: Path | None) -> int:
    source = CONTRACT.read_text(encoding="utf-8")
    problems = check(source)
    if problems:
        for problem in problems:
            print(f"PARTS: {problem}")
        return 2
    for variable in ("KALIV_FROZEN_WORKER_EXE", "KALIV_EGRESS_CONTRACT_ONLY_FROZEN"):
        if part and os.environ.get(variable, "").strip():
            print(f"PARTS: {variable} is set; the frozen-worker run of the contract is not run in parts")
            return 2
    text = part_text(source, part) if part else source
    own = set(PARTS[part]) if part else {name for name, _ in SECTIONS}
    print(f"===== EGRESS LOCK CONTRACT, {'part ' + part if part else 'whole'}: "
          f"{len(runs(part)) if part else len(SECTIONS)} of {len(SECTIONS)} sections, {len(own)} of them its own =====")
    for name in (runs(part) if part else [n for n, _ in SECTIONS]):
        print(f"  {'own   ' if name in own else 'needed'}  {name}")
    sys.stdout.flush()
    tally = Tally(sys.stdout, {name for name, _ in SECTIONS}, cleanup_labels(source))
    namespace = {"__name__": "__main__", "__file__": str(CONTRACT), "__builtins__": builtins}
    saved_out, saved_argv = sys.stdout, sys.argv
    sys.stdout, sys.argv = tally, [str(CONTRACT)]
    status = 0
    try:
        exec(compile(text, str(CONTRACT), "exec"), namespace)  # the contract always ends with sys.exit
        status = 1  # it did not: treat as a failure
    except SystemExit as exc:
        status = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.stdout, sys.argv = saved_out, saved_argv
    problems = judge(part, tally, status)
    print(f"\n===== EGRESS LOCK CONTRACT, {'part ' + part if part else 'whole'}: what ran =====")
    least = dict(SECTIONS)
    for name in tally.order:
        ran, failed = tally.counts.get(name, [0, 0])
        print(f"  {ran:3d} passed (at least {least[name]:2d}) {failed:2d} failed  {'own   ' if name in own else 'needed'}  {name}")
    ran, failed = tally.counts.get(CLEANUP, [0, 0])
    print(f"  {ran:3d} passed (at least {CLEANUP_AT_LEAST:2d}) {failed:2d} failed          {CLEANUP}")
    for problem in problems:
        print(f"PARTS: {problem}")
    own_passed = sum(tally.counts.get(name, [0, 0])[0] for name in tally.order if name in own)
    print(f"===== part {part or 'whole'}: {'OK' if not problems else 'NOT OK'}; "
          f"{own_passed} checks passed in its own sections =====")
    if summary is not None:
        summary.parent.mkdir(parents=True, exist_ok=True)
        summary.write_text(json.dumps({
            "schema": SUMMARY_SCHEMA,
            "part": part or "whole",
            "contract_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
            "status": status,
            "order": tally.order,
            "counts": tally.counts,
            "problems": problems,
        }, indent=1) + "\n", encoding="utf-8")
    return 1 if problems else 0


# --- after all parts -----------------------------------------------------------------------

def verdict(summaries: list[dict], contract_sha256: str | None = None) -> list[str]:
    """What is wrong with the parts taken together. An empty list is a pass."""
    problems: list[str] = []
    by_part: dict[str, dict] = {}
    for item in summaries:
        if not isinstance(item, dict) or item.get("schema") != SUMMARY_SCHEMA:
            problems.append("a summary is not in the known form")
            continue
        part = item.get("part")
        if part not in PARTS:
            problems.append(f"a summary names an unknown part: {part!r}")
            continue
        if part in by_part:
            problems.append(f"two summaries for part {part!r}")
            continue
        by_part[part] = item
    for part in PARTS:
        if part not in by_part:
            problems.append(f"no summary from part {part!r}")
    hashes = {item.get("contract_sha256") for item in by_part.values()}
    if len(hashes) > 1:
        problems.append("the parts did not run the same contract text")
    if contract_sha256 is not None and hashes and hashes != {contract_sha256}:
        problems.append("the parts ran another contract text than this checkout's")
    least = dict(SECTIONS)
    for part, item in by_part.items():
        if item.get("status") != 0:
            problems.append(f"part {part!r} ended with status {item.get('status')}")
        if item.get("problems"):
            problems.append(f"part {part!r} reported: {item['problems']}")
        if item.get("order") != runs(part):
            problems.append(f"part {part!r} did not run its sections in order")
        counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
        for name in PARTS[part]:
            ran, failed = (counts.get(name) or [0, 0])[:2]
            if failed or not isinstance(ran, int) or ran < least[name]:
                problems.append(f"section {name!r} is not proven in part {part!r}, which owns it "
                                f"({ran} passed, {failed} failed, at least {least[name]} expected)")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="run one part of the contract, or the whole of it")
    one.add_argument("--part", choices=sorted(PARTS))
    one.add_argument("--summary", type=Path)
    sub.add_parser("check", help="check the table of parts against the contract's text")
    sub.add_parser("plan", help="print what each part runs")
    every = sub.add_parser("verdict", help="judge the parts' summaries together")
    every.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    source = CONTRACT.read_text(encoding="utf-8")
    if args.command == "run":
        return run(args.part, args.summary)
    if args.command == "check":
        problems = check(source)
        for problem in problems:
            print(f"PARTS: {problem}")
        print(f"parts table: {'OK' if not problems else 'NOT OK'} ({len(SECTIONS)} sections, {len(PARTS)} parts)")
        return 1 if problems else 0
    if args.command == "plan":
        least = dict(SECTIONS)
        for part in PARTS:
            running = runs(part)
            print(f"{part}: {len(running)} sections, {len(PARTS[part])} its own, "
                  f"at least {sum(least[n] for n in PARTS[part])} checks of its own")
            for name in running:
                print(f"  {'own   ' if name in PARTS[part] else 'needed'}  {name}")
        return 0
    files = sorted(args.directory.rglob("*.json"))
    summaries = []
    for path in files:
        try:
            summaries.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            summaries.append({"schema": "unreadable"})
    problems = verdict(summaries, hashlib.sha256(source.encode("utf-8")).hexdigest())
    least = dict(SECTIONS)
    proven = 0
    for item in summaries:
        if isinstance(item, dict) and item.get("part") in PARTS and isinstance(item.get("counts"), dict):
            own = sum((item["counts"].get(name) or [0, 0])[0] for name in PARTS[item["part"]])
            proven += own
            print(f"  part {item['part']}: {own} checks passed in its own sections "
                  f"(at least {sum(least[n] for n in PARTS[item['part']])})")
    for problem in problems:
        print(f"PARTS: {problem}")
    print(f"===== EGRESS LOCK CONTRACT IN PARTS: {'OK' if not problems else 'NOT OK'}; {len(files)} summaries, "
          f"{proven} checks passed in the sections' own parts (at least {sum(least.values())}) =====")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
