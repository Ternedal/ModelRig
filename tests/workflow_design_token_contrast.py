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
# The CSS says it mirrors the two themes. These are the roles both files have; the variables that
# only the CSS has (status, soft, hairline ...) are not in the contract and not measured here.
CSS_ROLES = {
    "dark": {"canvas": "canvas", "surface": "surface", "surface-elevated": "elevated", "surface-dim": "surfaceDim",
             "sheet": "sheet", "border": "border", "divider": "divider", "text-primary": "text",
             "text-secondary": "muted", "text-muted": "faint", "caps": "caps", "gold-accent": "accent",
             "ok": "ok", "warn": "warn", "danger": "danger"},
    "light": {"canvas": "canvas", "surface": "surface", "surface-elevated": "elevated", "surface-dim": "surfaceDim",
              "border": "border", "text-primary": "text", "text-secondary": "muted", "text-faint": "faint",
              "caps": "caps", "gold-accent": "accent", "ok": "ok", "warn": "warn", "danger": "danger"},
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


def css_differs(css: str, color: dict) -> list[str]:
    """The roles whose CSS variable is missing, set twice or not the JSON's value."""
    out = []
    for theme, roles in CSS_ROLES.items():
        for name, role in roles.items():
            found = re.findall(rf"^\s*--kaliv-{theme}-{name}:\s*([^;]+);", css, re.M)
            if [v.strip().upper() for v in found] != [color[theme][role].upper()]:
                out.append(f"{theme}.{role}: {found} != {color[theme][role]}")
    return out


color = json.loads(TOKENS.read_text(encoding="utf-8"))["color"]
css_text = CSS.read_text(encoding="utf-8")
differs = css_differs(css_text, color)
check(not differs, f"CSS har de samme farver som JSON ({differs or 'ingen afvigelser'})")
# Review 6558724945 on #2687: the three the CSS kept, and the four it had. Each alone must be caught.
for theme, name, old in (("dark", "ok", "#32C76C"), ("light", "warn", "#B87618"), ("light", "danger", "#B83A3A"),
                         ("dark", "text-muted", "#8A8073"), ("dark", "caps", "#857A6C"),
                         ("light", "text-faint", "#776D62"), ("light", "caps", "#776D62")):
    changed, count = re.subn(rf"(--kaliv-{theme}-{name}:\s*)[^;]+;", rf"\g<1>{old};", css_text)
    check(count == 1 and len(css_differs(changed, color)) == 1, f"en gammel CSS-farve fanges: {theme}-{name}")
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
