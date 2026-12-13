#!/usr/bin/env python3
"""KalivTokens.kt and kaliv-ui-tokens.css are generated, and must not drift from the token JSON.

The checklist item "semantic dark/light tokens implemented centrally" is an
agreement until something enforces it. This makes it a gate: if anyone edits a
generated token file by hand, or changes the JSON without regenerating, --check
goes red here.

Run: python3 tests/workflow_design_tokens.py
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
GEN = ROOT / "scripts" / "design_tokens.py"
TOKENS = ROOT / "assets" / "design" / "kaliv-ui-guide" / "kaliv-ui-tokens.json"
CSS = ROOT / "assets/design/kaliv-ui-guide/kaliv-ui-tokens.css"
# Each generated file with the canvas literal as it is written there: the
# sabotage below swaps exactly that literal, so it has to exist in the file.
GENERATED = {
    ROOT / "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/KalivTokens.kt": "0xFF0B0A09",
    ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui/theme/KalivTokens.kt": "0xFF0B0A09",
    CSS: "--kaliv-dark-canvas: #0B0A09;",
}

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
for g, canvas in GENERATED.items():
    original = g.read_text(encoding="utf-8")
    edited = original.replace(canvas, canvas.replace("0B0A09", "000000"))
    check(edited != original,
          f"{g.name} carries the canvas literal the sabotage edits")
    try:
        g.write_text(edited, encoding="utf-8")
        check(run_check() != 0,
              f"hand-editing {g.name} turns the check RED")
    finally:
        g.write_text(original, encoding="utf-8")

check(run_check() == 0, "with the files restored, the check returns to green")

# The web file has to say what the JSON says, role by role. The --check above
# proves the file is the generator's output; this proves the generator's output
# is the JSON, so a generator that wrote the wrong value for a role goes red
# here and not on somebody's screen.
tok = json.loads(TOKENS.read_text(encoding="utf-8"))
css = CSS.read_text(encoding="utf-8")
declared = dict(re.findall(r"(--kaliv-[a-z0-9-]+):\s*([^;]+);", css))


def kebab(key: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", key).lower()


def css_color(hexv: str) -> str:
    h = hexv.lstrip("#").upper()
    return f"#{h[2:]}{h[:2]}" if len(h) == 8 else f"#{h}"


missing = wrong = 0
for group, roles in tok["color"].items():
    for role, hexv in roles.items():
        name = f"--kaliv-{group}-{kebab(role)}"
        if name not in declared:
            missing += 1
            print(f"    mangler: {name}")
        elif declared[name] != css_color(hexv):
            wrong += 1
            print(f"    forkert: {name} = {declared[name]}, JSON siger {css_color(hexv)}")
check(missing == 0, "every colour role in the JSON is a custom property in the CSS")
check(wrong == 0, "every colour custom property carries the JSON value")
check(declared.get("--kaliv-dark-scrim") == "#050403A3",
      "an AARRGGBB token is written alpha-last, as CSS reads it")

for theme in ("dark", "light"):
    block = re.search(
        r'\[data-theme="%s"\]\s*\{([^}]*)\}' % theme, css)
    check(block is not None, f"the {theme} theme block exists")
    if block:
        aliases = dict(re.findall(r"(--kaliv-[a-z0-9-]+):\s*var\((--kaliv-[a-z0-9-]+)\);", block.group(1)))
        check(
            aliases == {f"--kaliv-{kebab(r)}": f"--kaliv-{theme}-{kebab(r)}" for r in tok["color"][theme]},
            f"the {theme} theme aliases every role to its own palette and nothing else",
        )
check(re.search(r':root,\s*\[data-theme="dark"\]', css) is not None,
      "a document without data-theme gets the dark theme")

colour_literals = set(re.findall(r"#[0-9A-Fa-f]{6,8}\b", css))
allowed = {css_color(v) for roles in tok["color"].values() for v in roles.values()}
check(colour_literals <= allowed,
      "the CSS carries no colour that is not in the JSON")

print(f"design token contracts: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
