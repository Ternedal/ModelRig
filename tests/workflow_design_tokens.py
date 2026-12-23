#!/usr/bin/env python3
"""KalivTokens.kt is generated, and must not drift from the token JSON.

The checklist item "semantic dark/light tokens implemented centrally" is an
agreement until something enforces it. This makes it a gate: if anyone edits a
generated token file by hand, or changes the JSON without regenerating, --check
goes red here.

Run: python3 tests/workflow_design_tokens.py
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
GEN = ROOT / "scripts" / "design_tokens.py"
TOKENS = ROOT / "assets" / "design" / "kaliv-ui-guide" / "kaliv-ui-tokens.json"
GENERATED = [
    ROOT / "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/KalivTokens.kt",
    ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui/theme/KalivTokens.kt",
]

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


def run_check() -> int:
    return subprocess.run(
        [sys.executable, str(GEN), "--check"],
        capture_output=True, text=True, cwd=str(ROOT),
    ).returncode


check(TOKENS.is_file(), "the design token JSON is the declared source and exists")
check(GEN.is_file(), "the generator exists")
for g in GENERATED:
    check(g.is_file(), f"generated source exists: {g.relative_to(ROOT)}")
    if g.is_file():
        head = g.read_text(encoding="utf-8")[:200]
        check("GENERERET af scripts/design_tokens.py" in head,
              f"{g.name} carries the do-not-edit banner")

check(run_check() == 0, "generated token sources match the JSON")

# Sabotage: a gate that cannot go red is decoration. Each generated file is
# perturbed in turn and the check must fail, then the file is restored.
for g in GENERATED:
    original = g.read_text(encoding="utf-8")
    try:
        g.write_text(original.replace("0xFF0B0A09", "0xFF000000"), encoding="utf-8")
        check(run_check() != 0,
              f"hand-editing {g.name} turns the check RED")
    finally:
        g.write_text(original, encoding="utf-8")

check(run_check() == 0, "with the files restored, the check returns to green")

# Ember and Signal (DDR-002) are one shared pair: every value is generated into both modules,
# and none is retyped by hand next to them, which is how the two apps drifted apart before.
import json  # noqa: E402
import re  # noqa: E402

sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

colours = json.loads(TOKENS.read_text(encoding="utf-8"))["color"]
shared = {**colours["ember"], **colours["signal"]}
check(sorted(shared) == ["core", "deep", "gold", "ink", "soft"], "Ember and Signal carry their five roles")
for g in GENERATED:
    text = code_of(g)
    for name, hexv in shared.items():
        check(f"val {name}: Color = Color(0xFF{hexv.lstrip('#').upper()})" in text,
              f"{g.relative_to(ROOT).parts[0]}: {name} is generated")


def retyped(source: str) -> list[str]:
    """The Ember/Signal values written as a literal in a hand-written source."""
    return [h for h in shared.values() if re.search(rf"0x[0-9A-F]{{2}}{h.lstrip('#')}\b", source, re.I)]


mains = [ROOT / "desktop/composeApp/src/main/kotlin", ROOT / "android/app/src/main/java"]
by_hand = [f"{p.relative_to(ROOT)}: {h}" for m in mains for p in sorted(m.rglob("*.kt"))
           if p not in GENERATED for h in retyped(p.read_text(encoding="utf-8"))]
check(not by_hand, f"no Ember or Signal value is retyped by hand {by_hand}")
check(retyped("val core = Color(0xFF48C7FF)") == ["#48C7FF"], "a retyped Signal value is caught")
check(retyped("val glow = Color(0x3348c7ff)") == ["#48C7FF"], "also with its own alpha, in lower case")

print(f"design token contracts: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
