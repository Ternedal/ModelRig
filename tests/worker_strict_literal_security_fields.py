"""#2595 (owner decision 17/12): authority and activation pins refuse numbers everywhere.

    PYTHONPATH=worker python3 tests/worker_strict_literal_security_fields.py

Pydantic validates Literal[False] by equality, so 0 and 0.0 passed a field pinned to false.
The 11 pins in consciousness_core/contracts.py were fixed first (#2604). This covers every
field under worker/app pinned to a boolean whose name carries ``authority`` anywhere, or is
``production_activation``, ``confirm`` or ``confirm_*`` (the operator's explicit confirmation
of a permission approve/revoke or a grant revoke: review 6390409282):

- structure: none of them is annotated with a bare Literal[False]/Literal[True] (AST of the
  source via code_of), so a new one cannot come back unnoticed;
- behaviour: every such field of every pydantic model in those modules refuses 0, 0.0, 1,
  1.0, "false" and None, and accepts the boolean it pins;
- the other boolean literals (not security fields) are not part of this decision and stay
  as they are.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import re
import sys
from pathlib import Path
from typing import get_args

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tests"))

from pydantic import BaseModel, TypeAdapter, ValidationError  # noqa: E402

from support.source_code import code_of  # noqa: E402

# Review 6390409282: the security fields by meaning, not only by suffix -- a grant or an
# authority claim anywhere in the name, and the operator's explicit confirmations.
FIELD = re.compile(r"^(\w*authority\w*|production_activation|confirm|confirm_\w+)$")
APP = ROOT / "worker" / "app"

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL: {label}")


def bare_bool_literal(annotation: ast.expr) -> bool:
    if not (isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name)
            and annotation.value.id == "Literal"):
        return False
    s = annotation.slice
    return isinstance(s, ast.Constant) and isinstance(s.value, bool)


print("== structure: no bare boolean Literal on a security field ==")
modules_with_pins: set[str] = set()
for path in sorted(APP.rglob("*.py")):
    tree = ast.parse(code_of(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and FIELD.match(node.target.id):
            rel = path.relative_to(ROOT / "worker").with_suffix("")
            if bare_bool_literal(node.annotation):
                check(False, f"{rel}:{node.lineno} {node.target.id} is a bare Literal[bool]")
            elif isinstance(node.annotation, ast.Name) and node.annotation.id in ("StrictFalse", "StrictTrue"):
                modules_with_pins.add(".".join(rel.parts))
                check(True, "")
print(f"  {len(modules_with_pins)} modules carry security pins")
check(len(modules_with_pins) >= 74, f"the pins are where #2595 found them (>= 74 modules, {len(modules_with_pins)})")

print("== behaviour: every pinned security field refuses numbers ==")
WRONG = [0, 0.0, 1, 1.0, "false", "true", None]
fields_checked = 0
for name in sorted(modules_with_pins):
    mod = importlib.import_module(name)
    for _, model in vars(mod).items():
        if not (inspect.isclass(model) and issubclass(model, BaseModel) and model.__module__ == mod.__name__):
            continue
        for fname, field in model.model_fields.items():
            if not FIELD.match(fname):
                continue
            args = get_args(field.annotation)
            if len(args) != 1 or not isinstance(args[0], bool):
                continue
            pinned = args[0]
            adapter = TypeAdapter(field.rebuild_annotation())
            fields_checked += 1
            try:
                ok = adapter.validate_python(pinned, strict=True) is pinned
            except ValidationError:
                ok = False
            check(ok, f"{name}.{model.__name__}.{fname} accepts {pinned}")
            for wrong in WRONG + [not pinned]:
                try:
                    adapter.validate_python(wrong, strict=True)
                    check(False, f"{name}.{model.__name__}.{fname} accepted {wrong!r}")
                except ValidationError:
                    check(True, "")
print(f"  {fields_checked} fields checked")
check(fields_checked >= 416, f"all the pinned fields were reached (>= 416, {fields_checked})")

print(f"\n===== STRICT LITERAL SECURITY FIELDS: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
