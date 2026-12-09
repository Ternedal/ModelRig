#!/usr/bin/env python3
"""#910 guard: the desktop shell takes its surfaces and title text from the
theme's Shell* tokens, so light mode never shows dark-theme literals.

Dark keeps its exact look (the tokens hold the old literal values in
KalivDark); light gets its own roles. A dark literal is still allowed where it
is explicitly gated on `c.isDark`.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop" / "composeApp" / "src" / "main" / "kotlin" / "dk" / "ternedal" / "modelrig" / "desktop"
DARK_SHELL_LITERALS = ("0x990B0A09", "0x8C14110E", "0x8014110E", "0xFFE9DFCE", "0xFFD09A55", "0xFFC3B8A8", "0xFF6F665C")

failures: list[str] = []
for path in sorted(DESKTOP.glob("*.kt")):
    if path.name in ("Brand.kt", "KalivTokens.kt"):  # token definitions themselves
        continue
    for number, line in enumerate(code_of(path).splitlines(), 1):
        for literal in DARK_SHELL_LITERALS:
            # A risk pill is a semantic badge, not shell chrome.
            if literal in line and "isDark" not in line and "RiskLevel." not in line:
                failures.append(f"{path.name}:{number}: ungated dark shell literal {literal}")

screens = code_of(DESKTOP / "KalivScreens.kt")
title_bar = re.search(r"fun KalivTitleBar\(.*?\n}\n", screens, re.S)
checks = {
    "no ungated dark shell literal outside Brand.kt": not failures,
    "title bar background uses ShellTitleBar": bool(title_bar) and ".background(c.ShellTitleBar)" in title_bar.group(0),
    "title text uses ShellTitleText": bool(title_bar) and "color = c.ShellTitleText" in title_bar.group(0),
    "subtitle uses ShellSubtitleText": bool(title_bar) and "color = c.ShellSubtitleText" in title_bar.group(0),
    "live text uses ShellLiveText": bool(title_bar) and "color = c.ShellLiveText" in title_bar.group(0),
    "inactive nav label uses ShellInactiveText": "else KalivTheme.colors.ShellInactiveText" in screens,
    "nav rail uses ShellRail": ".background(KalivTheme.colors.ShellRail)" in screens,
    "context panel uses ShellPanel": ".background(KalivTheme.colors.ShellPanel)" in screens,
    "privacy seal text uses ShellTitleText": 'Text("100 % lokal", color = KalivTheme.colors.ShellTitleText' in screens,
    "cockpit log column uses ShellPanel": ".background(KalivTheme.colors.ShellPanel)" in code_of(DESKTOP / "KalivAgentCockpitA3.kt"),
}
for failure in failures:
    print(f"  {failure}")
failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
raise SystemExit(1 if failed else 0)
