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

# The web file has to say what the JSON says. The --check above proves the file
# is the generator's output; everything below proves the generator's output is
# the JSON. The expectation is derived here, from the JSON, without the
# generator: a generator that doubles every length, writes seconds for
# milliseconds, drops a role, adds one, or lets a later rule win the cascade
# stays green under --check and has to go red here.
tok = json.loads(TOKENS.read_text(encoding="utf-8"))
css = CSS.read_text(encoding="utf-8")


def kebab(key: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", key).lower()


def css_color(hexv: str) -> str:
    h = hexv.lstrip("#").upper()
    return f"#{h[2:]}{h[:2]}" if len(h) == 8 else f"#{h}"


# What CSS counts as whitespace: space, tab, line feed, carriage return, form
# feed. Python's isspace(), strip() and split() count more: a no-break space,
# an em space, a vertical tab, a line separator. To a browser those are part
# of the name they stand next to, so outside a string they are refused.
CSS_WHITESPACE = " \t\n\r\f"


def without_comments(text: str) -> tuple[str, str] | None:
    """(the text with comments blanked, the same with the inside of strings blanked too).

    A browser does not see a comment inside a quoted string: "In/*x*/ter" is
    a family called In/*x*/ter. And where it does see one, the comment still
    separates what stands on either side of it: 1/**/6px is not 16px. So a
    comment is only taken out where it cannot change a value, between
    declarations and between rules, and strings are left as they are.

    None when a comment stands anywhere else, when a string is not closed on
    its line, when a backslash stands outside a string, and when a character
    that Python takes for whitespace and CSS does not stands outside a string.
    """
    clean: list[str] = []
    shape: list[str] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char in "\"'":
            end = position + 1
            while end < len(text) and text[end] != char:
                if text[end] == "\n":
                    return None
                end += 2 if text[end] == "\\" else 1
            if end >= len(text):
                return None
            clean.append(text[position:end + 1])
            shape.append(char + "\0" * (end - position - 1) + char)
            position = end + 1
        elif text.startswith("/*", position):
            end = text.find("*/", position + 2)
            before = "".join(shape).rstrip()
            if end == -1 or (before and before[-1] not in "{;}"):
                return None
            clean.append(" " * (end + 2 - position))
            shape.append(" " * (end + 2 - position))
            position = end + 2
        elif char == "\\" or (char.isspace() and char not in CSS_WHITESPACE):
            return None
        else:
            clean.append(char)
            shape.append(char)
            position += 1
    return "".join(clean), "".join(shape)


def parse_css(text: str) -> list[tuple[str, list[tuple[str, str]]]] | None:
    """Blocks in source order as (selector, [(property, value), ...]).

    None when the file is anything but a flat list of `selector { declarations }`:
    an at-rule, a nested block, text outside a block, a declaration without a
    colon, or a comment where it could change a value. The cascade check below
    is exact only for a flat file.

    Braces, semicolons and colons are found in a copy where the inside of
    every string is blanked, so a string cannot pose as structure; the values
    are taken from the text itself.
    """
    read = without_comments(text)
    if read is None:
        return None
    text, shape = read
    blocks: list[tuple[str, list[tuple[str, str]]]] = []
    position = 0
    while True:
        open_at = shape.find("{", position)
        if open_at == -1:
            return blocks if not shape[position:].strip() else None
        close_at = shape.find("}", open_at)
        if close_at == -1 or "{" in shape[open_at + 1:close_at]:
            return None
        selector = squeezed(text[position:open_at], shape[position:open_at])
        if not selector or "@" in selector or "}" in selector:
            return None
        declarations: list[tuple[str, str]] = []
        start = open_at + 1
        while start < close_at:
            stop = shape.find(";", start, close_at)
            stop = close_at if stop == -1 else stop
            if shape[start:stop].strip():
                colon = shape.find(":", start, stop)
                if colon == -1:
                    return None
                name = text[start:colon].strip()
                value = squeezed(text[colon + 1:stop], shape[colon + 1:stop])
                if not name or not value:
                    return None
                declarations.append((name, value))
            start = stop + 1
        blocks.append((selector, declarations))
        position = close_at + 1


def squeezed(text: str, shape: str) -> str:
    """A value with runs of whitespace made one space, except inside strings: "Segoe  UI" is another family."""
    out: list[str] = []
    for char, kind in zip(text, shape):
        if kind != "\0" and char in CSS_WHITESPACE:
            if out and out[-1] != " ":
                out.append(" ")
        else:
            out.append(char)
    return "".join(out).strip()


def expected_palette() -> dict[str, tuple]:
    """Every custom property the first block must hold, from the JSON alone."""
    want: dict[str, tuple] = {}
    for group, roles in tok["color"].items():
        for role, hexv in roles.items():
            want[f"--kaliv-{group}-{kebab(role)}"] = ("literal", css_color(hexv))
    for group, prefix in (("spacing", "space"), ("radius", "radius"), ("layout", "layout")):
        for key, value in tok[group].items():
            want[f"--kaliv-{prefix}-{kebab(key)}"] = ("number", value, "px")
    for key, value in tok["motion"].items():
        assert key.endswith("Ms"), f"motion token without a unit in its name: {key}"
        want[f"--kaliv-motion-{kebab(key[:-2])}"] = ("number", value, "ms")
    suffix = {
        "size": ("size", "px"),
        "weight": ("weight", ""),
        "trackingEm": ("tracking", "em"),
        "lineHeight": ("line-height", ""),
        "lineHeightSp": ("line-height", "px"),
    }
    for role, spec in tok["typography"].items():
        for key, value in spec.items():
            base = f"--kaliv-type-{kebab(role)}"
            if key == "family":
                want[f"{base}-family"] = ("font", value)
            else:
                name, unit = suffix[key]
                want[f"{base}-{name}"] = ("number", value, unit)
    return want


# The fallback stack is not in the JSON: it belongs to the web target, and it is
# what a page shows wherever the family itself is not installed. This is where
# it is approved. The generator carries its own copy, so a change has to be made
# in both places, on purpose; a stack that only agrees with the generator is not
# held by anything.
FONT_STACK = {
    "Inter": ['"Inter"', "ui-sans-serif", "system-ui", "-apple-system", "BlinkMacSystemFont", '"Segoe UI"', "sans-serif"],
    "EB Garamond": ['"EB Garamond"', "Georgia", '"Times New Roman"', "serif"],
}
NUMBER = re.compile(r"(-?\d+(?:\.\d+)?)([a-z%]*)")


def holds(expectation: tuple, value: str) -> bool:
    kind = expectation[0]
    if kind == "literal":
        return value == expectation[1]
    if kind == "number":
        match = NUMBER.fullmatch(value)
        return bool(match) and float(match.group(1)) == float(expectation[1]) and match.group(2) == expectation[2]
    if kind == "font":
        return [part.strip() for part in value.split(",")] == FONT_STACK.get(expectation[1])
    return False


def compare(found: list[tuple[str, str]], want: dict[str, tuple], what: str) -> None:
    names = [name for name, _ in found]
    repeated = sorted({name for name in names if names.count(name) > 1})
    check(not repeated, f"{what}: no property is declared twice" + (f" (twice: {', '.join(repeated[:4])})" if repeated else ""))
    missing = sorted(set(want) - set(names))
    extra = sorted(set(names) - set(want))
    check(not missing, f"{what}: nothing the JSON holds is missing" + (f" (missing: {', '.join(missing[:4])})" if missing else ""))
    check(not extra, f"{what}: nothing is there that the JSON does not hold" + (f" (extra: {', '.join(extra[:4])})" if extra else ""))
    wrong = [f"{name}: {value}" for name, value in found if name in want and not holds(want[name], value)]
    check(not wrong, f"{what}: every value and unit is the JSON's, and every font stack the approved one" + (f" (wrong: {'; '.join(wrong[:3])})" if wrong else ""))


blocks = parse_css(css)
check(blocks is not None, "the CSS is a flat list of rules: no at-rule, no nesting, nothing outside a rule, no comment inside a declaration, no whitespace that CSS does not count as whitespace")
SELECTORS = [":root", ':root, [data-theme="dark"]', '[data-theme="light"]']
selectors = [selector for selector, _ in blocks or []]
check(selectors == SELECTORS,
      "the CSS is exactly three rules in this order: the palette, the dark theme with :root, the light theme")

families = sorted({spec["family"] for spec in tok["typography"].values() if "family" in spec})
unapproved = [family for family in families if family not in FONT_STACK]
check(not unapproved,
      "every font family in the JSON has a fallback stack approved in this file"
      + (f" (none for: {', '.join(unapproved)})" if unapproved else ""))

if blocks is not None and selectors == SELECTORS:
    compare(blocks[0][1], expected_palette(), "palette")
    check(dict(blocks[0][1]).get("--kaliv-dark-scrim") == "#050403A3",
          "an AARRGGBB token is written alpha-last, as CSS reads it")
    for (_, found), theme in zip(blocks[1:], ("dark", "light")):
        want = {"color-scheme": ("literal", theme)}
        for role in tok["color"][theme]:
            want[f"--kaliv-{kebab(role)}"] = ("literal", f"var(--kaliv-{theme}-{kebab(role)})")
        compare(found, want, f"{theme} theme")

    # What a browser ends up with. Every selector above is one pseudo-class or
    # one attribute selector, so all three rules have the same specificity and
    # the later rule wins; with the file held to those three rules, this is the
    # whole cascade.
    def effective(theme_attribute: str | None) -> dict[str, str]:
        applied: dict[str, str] = {}
        for selector, declarations in blocks:
            matches = any(
                part == ":root" or part == f'[data-theme="{theme_attribute}"]'
                for part in (item.strip() for item in selector.split(","))
            )
            if matches:
                applied.update(declarations)

        def resolve(value: str, depth: int = 0) -> str:
            reference = re.fullmatch(r"var\((--[a-z0-9-]+)\)", value)
            if not reference or depth > 8:
                return value
            return resolve(applied.get(reference.group(1), "<undefined>"), depth + 1)

        return {name: resolve(value) for name, value in applied.items()}

    for attribute, theme in ((None, "dark"), ("dark", "dark"), ("light", "light")):
        seen = effective(attribute)
        wrong = [
            f"--kaliv-{kebab(role)} is {seen.get(f'--kaliv-{kebab(role)}')}, not {css_color(hexv)}"
            for role, hexv in tok["color"][theme].items()
            if seen.get(f"--kaliv-{kebab(role)}") != css_color(hexv)
        ]
        described = "no data-theme" if attribute is None else f'data-theme="{attribute}"'
        check(not wrong and seen.get("color-scheme") == theme,
              f"a document with {described} resolves every role to the {theme} palette"
              + (f" ({wrong[0]})" if wrong else ""))

print(f"design token contracts: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
