#!/usr/bin/env python3
"""Generate the platform token sources from the design token JSON.

One Kotlin source per Compose module (Android, desktop) and one CSS file for
every web surface (kaliv-ui-tokens.css).

The design guide ships assets/design/kaliv-ui-guide/kaliv-ui-tokens.json as the
authority. Before this script the values were retyped by hand in three places
(desktop Brand.kt, desktop KalivScreens.kt, android theme/Theme.kt), which is
why a measurement on 27/07-2026 found all 18 colour tokens present on desktop
and only 2 on Android: there was no shared source to inherit from.

This does NOT migrate call sites. It creates the source they can migrate TO,
and a --check that fails when the generated files drift from the JSON, so the
checklist item "semantic dark/light tokens implemented centrally" becomes a
test instead of an agreement.

The CSS file used to be a hand-kept "mirror" of the JSON. Measured 13/12-2026,
8 of its 34 roles with a JSON counterpart had drifted (dark elevated/ok/warn/
danger, light border/ok/warn/danger), 18 further colour variables carried
values that exist nowhere in the JSON, and it lacked 6 of the 10 radii and all
typography. No gate read it. It is generated here for the same reason the
Kotlin files are.

  python3 scripts/design_tokens.py           # write the Kotlin and CSS files
  python3 scripts/design_tokens.py --check   # exit 1 on drift
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKENS = ROOT / "assets" / "design" / "kaliv-ui-guide" / "kaliv-ui-tokens.json"

TARGETS = {
    "dk.ternedal.modelrig.desktop":
        ROOT / "desktop/composeApp/src/main/kotlin/dk/ternedal/modelrig/desktop/KalivTokens.kt",
    "dk.ternedal.modelrig.ui.theme":
        ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui/theme/KalivTokens.kt",
}

CSS_TARGET = ROOT / "assets" / "design" / "kaliv-ui-guide" / "kaliv-ui-tokens.css"

# Platform detail, like `.sp` in the Kotlin output: the JSON names the family,
# the web needs a fallback stack. A family that is not listed here stops the
# generator instead of shipping a stack nobody chose.
CSS_FONT_FALLBACK = {
    "Inter": 'ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    "EB Garamond": 'Georgia, "Times New Roman", serif',
}

BANNER = (
    "// GENERERET af scripts/design_tokens.py fra\n"
    "// assets/design/kaliv-ui-guide/kaliv-ui-tokens.json -- rediger ikke i haanden.\n"
    "// Aendr JSON'en og koer generatoren; CI fejler paa drift.\n"
)


def _argb(hexv: str) -> str:
    """6-cifret hex er opak (FF-praefiks); 8-cifret baerer sin egen alpha (AARRGGBB)."""
    h = hexv.lstrip("#").upper()
    return "0x" + h if len(h) == 8 else "0xFF" + h


def _ident(key: str) -> str:
    """JSON keys are numeric for spacing (1, 2, 4 ...); Kotlin needs a name."""
    return f"s{key}" if key.isdigit() else key


def render(package: str, tok: dict) -> str:
    out: list[str] = [BANNER, f"package {package}", ""]
    out += [
        "import androidx.compose.ui.graphics.Color",
        "import androidx.compose.ui.unit.Dp",
        "import androidx.compose.ui.unit.TextUnit",
        "import androidx.compose.ui.unit.dp",
        "import androidx.compose.ui.unit.sp",
        "",
        "/** Single source of truth for the Kaliv design tokens. */",
        "object KalivTokens {",
        f"    const val VERSION: String = \"{tok['meta']['version']}\"",
        f"    val BASE_GRID: Dp = {tok['meta']['baseGrid']}.dp",
        "",
    ]

    for group in ("dark", "light", "gold", "brand", "semantic"):
        out.append(f"    object {group.capitalize()} {{")
        for name, hexv in tok["color"][group].items():
            out.append(f"        val {name}: Color = Color({_argb(hexv)})")
        out += ["    }", ""]

    for group, unit in (("spacing", "dp"), ("radius", "dp"), ("layout", "dp")):
        out.append(f"    object {group.capitalize()} {{")
        for name, val in tok[group].items():
            out.append(f"        val {_ident(name)}: Dp = {val}.{unit}")
        out += ["    }", ""]

    out.append("    object Motion {")
    for name, val in tok["motion"].items():
        out.append(f"        const val {name}: Int = {val}")
    out += ["    }", ""]

    out.append("    object Typography {")
    for role, spec in tok["typography"].items():
        out.append(f"        object {role.capitalize()} {{")
        for k, v in spec.items():
            if k == "family":
                out.append(f"            const val {k}: String = \"{v}\"")
            elif k == "size":
                out.append(f"            val {k}: TextUnit = {v}.sp")
            elif isinstance(v, float):
                out.append(f"            const val {k}: Float = {v}f")
            else:
                out.append(f"            const val {k}: Int = {v}")
        out.append("        }")
    out += ["    }", "}", ""]
    return "\n".join(out)


CSS_BANNER = (
    "/* GENERERET af scripts/design_tokens.py fra\n"
    "   assets/design/kaliv-ui-guide/kaliv-ui-tokens.json -- rediger ikke i haanden.\n"
    "   Aendr JSON'en og koer generatoren; CI fejler paa drift. */\n"
)


def _kebab(key: str) -> str:
    """surfaceDim -> surface-dim; numeric spacing keys stay as they are."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", key).lower()


def _css_color(hexv: str) -> str:
    """The JSON carries alpha first (AARRGGBB, as Android does); CSS wants it last."""
    h = hexv.lstrip("#").upper()
    return f"#{h[2:]}{h[:2]}" if len(h) == 8 else f"#{h}"


def _css_number(val) -> str:
    return f"{val:g}"


def render_css(tok: dict) -> str:
    """Every token as a custom property, named after its JSON path.

    `--kaliv-dark-*` / `--kaliv-light-*` are the two palettes. `--kaliv-<role>`
    is the themed alias a stylesheet should use: dark unless the document sets
    data-theme="light". The names follow the JSON keys one to one, so a role is
    called the same thing in Kotlin (KalivTokens.Dark.surfaceDim) and in CSS
    (--kaliv-dark-surface-dim).
    """
    color = tok["color"]
    dark, light = color["dark"], color["light"]
    if list(dark) != list(light):
        raise SystemExit(
            "color.dark og color.light skal have de samme roller i samme "
            "raekkefoelge; ellers har et tema en rolle det andet mangler"
        )

    out: list[str] = [CSS_BANNER, ":root {"]
    out.append(f"  /* Kaliv UI tokens, skema {tok['meta']['version']} */")
    for group in ("dark", "light", "gold"):
        out.append(f"  /* color.{group} */")
        for name, hexv in color[group].items():
            out.append(f"  --kaliv-{group}-{_kebab(name)}: {_css_color(hexv)};")
    for group in ("brand", "semantic"):
        out.append(f"  /* color.{group} -- deprecated (DDR-001): brug gold.* og de tematiserede ok/warn/danger */")
        for name, hexv in color[group].items():
            out.append(f"  --kaliv-{group}-{_kebab(name)}: {_css_color(hexv)};")

    for group, prefix in (("spacing", "space"), ("radius", "radius"), ("layout", "layout")):
        out.append(f"  /* {group} */")
        for name, val in tok[group].items():
            out.append(f"  --kaliv-{prefix}-{_kebab(name)}: {_css_number(val)}px;")

    out.append("  /* motion */")
    for name, val in tok["motion"].items():
        out.append(f"  --kaliv-motion-{_kebab(name).removesuffix('-ms')}: {_css_number(val)}ms;")

    out.append("  /* typography */")
    for role, spec in tok["typography"].items():
        base = f"  --kaliv-type-{_kebab(role)}"
        for k, v in spec.items():
            if k == "family":
                if v not in CSS_FONT_FALLBACK:
                    raise SystemExit(f"ingen CSS-fallback valgt for fontfamilien {v!r}")
                out.append(f'{base}-family: "{v}", {CSS_FONT_FALLBACK[v]};')
            elif k == "size":
                out.append(f"{base}-size: {_css_number(v)}px;")
            elif k == "weight":
                out.append(f"{base}-weight: {_css_number(v)};")
            elif k == "trackingEm":
                out.append(f"{base}-tracking: {_css_number(v)}em;")
            elif k == "lineHeight":
                out.append(f"{base}-line-height: {_css_number(v)};")
            elif k == "lineHeightSp":
                out.append(f"{base}-line-height: {_css_number(v)}px;")
            else:
                raise SystemExit(f"ukendt typografi-noegle {k!r} i rollen {role!r}")
    out += ["}", ""]

    for theme, selector in (("dark", ':root,\n[data-theme="dark"]'), ("light", '[data-theme="light"]')):
        out.append(f"{selector} {{")
        out.append(f"  color-scheme: {theme};")
        for name in color[theme]:
            k = _kebab(name)
            out.append(f"  --kaliv-{k}: var(--kaliv-{theme}-{k});")
        out += ["}", ""]
    return "\n".join(out)


def main() -> int:
    check = "--check" in sys.argv
    if not TOKENS.is_file():
        print(f"token-kilden mangler: {TOKENS}")
        return 1
    tok = json.loads(TOKENS.read_text(encoding="utf-8"))

    drift = []
    wanted = {path: render(package, tok) for package, path in TARGETS.items()}
    wanted[CSS_TARGET] = render_css(tok)
    for path, want in wanted.items():
        have = path.read_text(encoding="utf-8") if path.is_file() else None
        if check:
            if have != want:
                drift.append(path.relative_to(ROOT))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(want, encoding="utf-8")
            print(f"skrev {path.relative_to(ROOT)}")

    if check:
        if drift:
            for d in drift:
                print(f"DRIFTET: {d}")
            print("koer: python3 scripts/design_tokens.py")
            return 1
        print("token-kilderne matcher JSON'en")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
