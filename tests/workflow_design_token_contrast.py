#!/usr/bin/env python3
"""WCAG-kontrast for designtokens -- maalt, ikke antaget.

Guidens tilgaengelighedsafsnit kraever "WCAG AA for al almindelig tekst og
interaktive kontroller" og navngiver en kontrasttest paa user bubble, muted meta
og disabled controls. Det er ren udregning paa tokenvaerdier, saa det behoever
ingen skaerm og hoerer til i CI.

Fire par er under AA i dag, alle i lyst tema. De er IKKE godkendt her -- de er
laast fast, saa de ikke kan glide videre ubemaerket og saa en rettelse ogsaa
bliver synlig. Testen fejler i BEGGE retninger: et nyt par under AA er en
regression, og et rettet par er en aendring der skal afspejles i listen.

At rette dem er en designbeslutning: brand.gold og brand.highlight ER brandet,
og at flytte dem er ikke en oprydning. Se ROADMAP.md.

Run: python3 tests/workflow_design_token_contrast.py
"""
from __future__ import annotations

import json
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKENS = ROOT / "assets" / "design" / "kaliv-ui-guide" / "kaliv-ui-tokens.json"

AA_TEXT = 4.5   # almindelig tekst
AA_UI = 3.0     # stor tekst, ikoner og UI-komponenter

# Maalt 27/07-2026. Hver linje er en KENDT defekt, ikke en accept.
# light.muted er RETTET 27/07 (#776D62 -> #6F665C): en neutral, ikke brandet,
# saa den kunne moerknes til 4,50 uden at roere Kalivs udtryk.
# semantic.warning er RETTET 29/07 (#B9823F -> #AA773A) efter Anders' beslutning:
# samme kuloer (H 33,0) og samme maetning (S 49,2%), kun lysheden fra 48,6% til
# 44,6%. Den er semantik og ikke brand -- en advarsel skal kunne laeses -- saa den
# kunne moerknes med samme indgreb som light.muted fik. Nu 3,11 paa surface,
# 3,51 paa canvas, 3,89 paa elevated.
# De TO der staar tilbage ER brandfarver. Beslutningen 29/07 er at de BLIVER
# staaende, og at guidens egen regel baerer dem: "Farve er aldrig eneste signal."
# gold.fill paa lys canvas er tilfoejet 12/08-2026 med DDR-001: 2,92:1 mod
# graensen 3,0 for non-text. Knappen identificeres af sin TEKST (gold.on paa
# gold.fill, 5,15:1 — maalt som par herunder), ikke af fladens kant mod canvas.
# De to brand-poster er deprecated med DDR-001 og udgaar naar Brand.kt migreres.
KNOWN_BELOW_AA = {
    "brand.gold on light.surface",
    "brand.highlight on light.surface",
    "gold.fill on light.canvas",
}

# Roller med egen alpha (scrim, gold.tint) kan ikke maales uden kompositering og indgaar ikke.
SURFACES = ("canvas", "surface", "elevated", "surfaceDim", "sheet", "userBubble", "selectedTint")
TEXT_ROLES = ("text", "muted", "faint", "caps", "accent", "accentSoft", "ok", "warn", "danger",
              "textSoft", "textBody", "userBubbleText")

CSS = TOKENS.with_suffix(".css")
# The CSS mirrors the JSON. EVERY variable is accounted for: either it is here with the value it must
# have in the JSON, or it is in CSS_ONLY with the reason. An unknown variable is an error.
CSS_MIRROR = {
    "gold-fill": "color.gold.fill", "gold-on": "color.gold.on",
    "gold-accent-dark": "color.dark.accent", "gold-accent-light": "color.light.accent",
    "gold-outline": "color.light.accent",
    **{f"{theme}-{name}": f"color.{theme}.{role}" for theme in ("dark", "light") for name, role in {
        "canvas": "canvas", "surface": "surface", "surface-elevated": "elevated", "surface-dim": "surfaceDim",
        "border": "border", "text-primary": "text", "text-secondary": "muted", "caps": "caps",
        "gold-accent": "accent", "ok": "ok", "warn": "warn", "danger": "danger"}.items()},
    "dark-sheet": "color.dark.sheet", "dark-divider": "color.dark.divider", "dark-text-muted": "color.dark.faint",
    "light-text-faint": "color.light.faint", "light-accent": "color.light.accent",
    "light-selected": "color.light.selectedTint",
    # Theme.kt draws its hairline with border. Neutral has had the value of muted all along.
    "light-hairline": "color.light.border", "light-neutral": "color.light.muted",
    "dark-gold-fill": "color.gold.fill", "light-gold-fill": "color.gold.fill",
    **{f"space-{n}": f"spacing.{n}" for n in ("1", "2", "3", "4", "5", "6", "8", "10", "12")},
    **{f"radius-{n}": f"radius.{n}" for n in ("control", "button", "bubble", "panel")},
    **{f"motion-{n}": f"motion.{n}Ms" for n in ("fast", "normal", "panel")},
}
_LEGACY = "older name kept for those who use it, with its old value; the file says so"
_NO_ROLE = "a role the JSON does not have"
CSS_ONLY = {
    **{n: _LEGACY for n in ("bronze", "gold", "gold-highlight", "success", "warning", "danger", "info")},
    **{f"dark-{n}": _NO_ROLE for n in (
        "deep", "drawer-hairline", "section-label", "status-live", "status-paused", "status-done",
        "status-blocked", "gold-soft", "warn-soft", "danger-soft")},
}
# What [data-theme] calls a colour is what the JSON calls it.
CSS_THEMED = ("canvas", "surface", "elevated", "border", "text", "muted", "faint", "caps", "accent")

passed = failed = 0


def check(condition: bool, message: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {message}")
    else:
        failed += 1
        print(f"  FAIL: {message}")


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hexv: str) -> float:
    h = hexv.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def pairs(color: dict) -> list[tuple[str, str, str, float]]:
    out = []
    for theme in ("dark", "light"):
        t = color[theme]
        # U5-V2: every role that is used as text must be readable on every surface it can be put
        # on. The old rule measured faint, caps and the status colours on one surface each, and
        # the status colours only as icons; the light "Udløber" label was 3.4:1 on its badge.
        for bg in SURFACES:
            for fg in TEXT_ROLES:
                out.append((f"{theme}.{fg} on {theme}.{bg}", t[fg], t[bg], AA_TEXT))
        # The status line of a running answer (AnswerStatus).
        ink = color["signal"]["soft" if theme == "dark" else "ink"]
        out.append((f"signal text on {theme}.canvas", ink, t["canvas"], AA_TEXT))
        out.append((f"gold.fill on {theme}.canvas", color["gold"]["fill"], t["canvas"], AA_UI))
        for group in ("brand", "semantic"):
            for name, hexv in color[group].items():
                out.append((f"{group}.{name} on {theme}.surface", hexv, t["surface"], AA_UI))
    out.append(("gold.on on gold.fill", color["gold"]["on"], color["gold"]["fill"], AA_TEXT))
    return out


_DECLARATION = r"\s*--kaliv-([\w-]+)\s*:\s*(#[0-9A-Fa-f]{6}|\d+(?:px|ms)|var\(--kaliv-[\w-]+\))\s*;"
_BLOCK = rf"\s*([^{{}};@]+?)\s*\{{((?:{_DECLARATION})*)\s*\}}"


def css_blocks(css: str) -> list[tuple[str, list[tuple[str, str]]]] | None:
    """The file as [(selector, [(name, value)])] in order, or None if it holds anything but plain
    blocks of plain --kaliv declarations (at-rules, nesting, !important, other properties).
    Python's \\s and \\w know characters that CSS reads as part of a name, or not at all, so the whole
    file must be printable ASCII and line breaks."""
    if re.search(r"[^\n\x20-\x7e]", css):
        return None
    css, blocks, at = re.sub(r"/\*.*?\*/", " ", css, flags=re.S), [], 0
    while css[at:].strip():
        block = re.compile(_BLOCK).match(css, at)
        if not block:
            return None
        blocks.append((block[1], re.findall(_DECLARATION, block[2])))
        at = block.end()
    return blocks


def css_differs(css: str, tokens: dict) -> list[str]:
    """What the CSS says that the JSON does not, by variable."""
    out, found_blocks = [], css_blocks(css)
    themes = {'[data-theme="dark"]': "dark", '[data-theme="light"]': "light"}
    if found_blocks is None:
        return ["something else than plain blocks of --kaliv declarations"]
    # A later or repeated block can win in a browser, so each may be there only once.
    if sorted(selector for selector, _ in found_blocks) != sorted([":root", *themes]):
        return [f"other blocks: {[selector for selector, _ in found_blocks]}"]
    blocks = dict(found_blocks)
    root: dict[str, list[str]] = {}
    for name, value in blocks[":root"]:
        root.setdefault(name, []).append(value)
    for name in CSS_MIRROR.keys() | CSS_ONLY.keys() | root.keys():
        found = root.get(name, [])
        if len(found) != 1:
            out.append(f"{name}: set {len(found)} times")
        elif name in CSS_MIRROR:
            want = tokens
            for step in CSS_MIRROR[name].split("."):
                want = want[step]
            want = f"{want}{'ms' if name.startswith('motion-') else 'px'}" if isinstance(want, int) else want
            if found[0].upper() != want.upper():
                out.append(f"{name}: {found[0]} != {want}")
        elif name not in CSS_ONLY:
            out.append(f"{name}: neither mirrored nor said to be the CSS's own")
    for selector, theme in themes.items():
        names = [name for name, _ in blocks[selector]]
        if sorted(names) != sorted(CSS_THEMED):
            out.append(f"{selector}: {names}")
        for name, value in blocks[selector]:
            target = re.fullmatch(r"var\(--kaliv-([\w-]+)\)", value)
            if not target or CSS_MIRROR.get(target[1]) != f"color.{theme}.{name}":
                out.append(f"{selector} {name}: {value}")
    return sorted(out)


tokens = json.loads(TOKENS.read_text(encoding="utf-8"))
color = tokens["color"]
css_text = CSS.read_text(encoding="utf-8")
differs = css_differs(css_text, tokens)
check(not differs, f"hver CSS-variabel er JSON'ens eller navngivet som CSS'ens egen ({differs or 'ingen afvigelser'})")
check(not CSS_MIRROR.keys() & CSS_ONLY.keys(), "ingen CSS-variabel er begge dele")
# Reviews 6558724945 and 6559005128 on #2687. Every mirrored variable, changed alone, must be caught.
missed = []
for name in CSS_MIRROR:
    changed, count = re.subn(rf"(--kaliv-{name}:\s*)[^;]+;", r"\g<1>#000000;", css_text)
    if count != 1 or len(css_differs(changed, tokens)) != 1:
        missed.append(name)
check(not missed, f"hver spejlet CSS-variabel fanges, naar den alene aendres ({len(CSS_MIRROR)} proevet, {missed or 'ingen sluppet'})")
line = "  --kaliv-light-warn: #7E641B;\n"
check(css_text.count(line) == 1, "linjen til de naeste proever findes")
for what, wrong in {
    "en dublet paa samme linje": line.replace(";\n", "; --kaliv-light-warn: #B87618;\n"),
    "en linje, der er kommenteret ud": f"  /*{line.strip()}*/\n",
    "en ny variabel, ingen har taget stilling til": line + "  --kaliv-light-new: #123456;\n",
    "en manglende variabel": "",
}.items():
    check(len(css_differs(css_text.replace(line, wrong), tokens)) == 1, f"CSS-proeven fanger {what}")
# Review 6559845306: what a browser would follow, the check must see, wherever it stands.
BLACK = "{ --kaliv-light-accent: #000000; }"
for what, extra in {
    "en :root-blok mere": f":root {BLACK}",
    "en :root-blok mere med !important": ":root { --kaliv-light-accent: #000000 !important; }",
    "en moerk temablok mere": '[data-theme="dark"] { --kaliv-accent: #000000; }',
    "en lys temablok mere": '[data-theme="light"] { --kaliv-accent: #000000; }',
    "en blok med en anden selektor": f"html {BLACK}",
    "en blok i en @media": f"@media screen {{ :root {BLACK} }}",
    "en @import": '@import "andet.css";',
    "en tom :root-blok mere": ":root {}",
}.items():
    caught = [bool(css_differs(changed, tokens)) for changed in (extra + "\n" + css_text, css_text + "\n" + extra)]
    check(all(caught), f"CSS-proeven fanger {what}, foer og efter resten")
# Review 6560434110: a character that Python calls a space and CSS does not makes another name.
SPOTS = {"foer kolon": ":", "efter kolon": ": ", "foer semikolon": ";", "foer navnet": "--kaliv"}
passed_by = []
for code in (0x00, 0x09, 0x0B, 0x1C, 0x1F, 0x7F, 0x85, 0xA0, 0x1680, 0x2003, 0x2028, 0x3000, 0xFEFF, 0x0660):
    for spot, mark in SPOTS.items():
        changed = css_text.replace(line, line.replace(mark, (mark + chr(code)) if spot == "efter kolon" else (chr(code) + mark), 1))
        if changed == css_text or not css_differs(changed, tokens):
            passed_by.append(f"U+{code:04X} {spot}")
check(not passed_by, f"CSS-proeven fanger tegn, som kun Python kalder mellemrum ({passed_by or 'ingen sluppet'})")
important = css_text.replace(line, line.replace(";", " !important;"))
check(important != css_text and bool(css_differs(important, tokens)), "CSS-proeven fanger !important inde i en blok")
swapped = css_text.replace("--kaliv-accent: var(--kaliv-light-gold-accent)", "--kaliv-accent: var(--kaliv-light-warn)")
check(len(css_differs(swapped, tokens)) == 1, "et tema, der peger paa en anden rolle, fanges")
all_pairs = pairs(color)
below = {name for name, fg, bg, need in all_pairs if contrast(fg, bg) < need}

check(bool(all_pairs), f"tokenparene kunne beregnes ({len(all_pairs)} par)")

new_failures = sorted(below - KNOWN_BELOW_AA)
check(not new_failures, f"ingen NYE par under AA ({new_failures or 'ingen'})")

fixed = sorted(KNOWN_BELOW_AA - below)
check(not fixed,
      "listen over kendte defekter er aktuel "
      f"(rettet, men stadig paa listen: {fixed or 'ingen'})")

# De kendte defekter skal blive ved med at vaere maalbare, ellers er listen doed vaegt.
for name in sorted(KNOWN_BELOW_AA):
    match = [p for p in all_pairs if p[0] == name]
    check(len(match) == 1, f"kendt defekt findes stadig som et maalt par: {name}")

# Sabotage: en gate der ikke kan blive roed er dekoration.
sab = json.loads(TOKENS.read_text(encoding="utf-8"))["color"]
sab["dark"]["text"] = sab["dark"]["canvas"]          # tekst = baggrund -> ratio 1.0
sab_below = {n for n, fg, bg, need in pairs(sab) if contrast(fg, bg) < need}
check("dark.text on dark.canvas" in sab_below,
      "tekst i baggrundsfarve fanges som under AA")
sab = json.loads(TOKENS.read_text(encoding="utf-8"))["color"]
sab["light"]["warn"] = "#957620"                     # the value before U5-V2
sab_below = {n for n, fg, bg, need in pairs(sab) if contrast(fg, bg) < need}
check("light.warn on light.elevated" in sab_below, "den gamle lyse advarselstekst fanges")

# #1270 er en desktop binding-kontrakt, ikke et nyt top-level testinventar.
# Koer den fokuserede suite herfra, saa CURRENT_STATE's genererede tests/*.py
# liste forbliver uændret, mens CI stadig ejer regressionen.
support_ok = False
try:
    runpy.run_path(
        str(ROOT / "tests" / "support" / "workflow_desktop_light_theme.py"),
        run_name="__main__",
    )
except SystemExit as exc:
    support_ok = exc.code in (None, 0)
except Exception as exc:
    print(f"  desktop light-theme support suite raised {type(exc).__name__}: {exc}")
check(support_ok, "desktop light-theme authority/contrast support gate passer")

print(f"\ndesign token contrast: {passed} passed, {failed} failed")
if failed:
    raise SystemExit(1)
