#!/usr/bin/env python3
"""#1278 integration guard for the desktop chrome, after the #2646 redesign.

The redesign (#2646) removed the old sidebar cards and the unbound computer-use
wrapper that forced `onRunningChange(false)`. The properties that wrapper protected
are kept here, measured on the new code instead of on text that no longer exists
(Claude 3 review N1, #2646 comment 7895290619):

- the simulated, live computer-use screen (`KalivComputerUse`) is not reachable from
  any non-test desktop source; computer use appears only as the fail-closed status
  from `presentComputerUse()`, which claims no live control;
- the chrome invents no telemetry and offers no approval or live viewport;
- the chrome takes its light/dark roles from the theme, not from literals.

It must fail if any of these regress.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop" / "composeApp" / "src" / "main" / "kotlin" / "dk" / "ternedal" / "modelrig" / "desktop"
ADAPTER = DESKTOP / "KalivPkt8IntegrationChrome.kt"
POLICY = DESKTOP / "KalivComputerUsePolicy.kt"
EXPERIENCE = DESKTOP / "DesktopExperience.kt"

src = code_of(ADAPTER)
policy = code_of(POLICY)
experience = code_of(EXPERIENCE)
sources = {p.name: code_of(p) for p in sorted(DESKTOP.rglob("*.kt"))}

# Every call of the live computer-use screen, outside its own definition.
live_calls = [
    name for name, text in sources.items()
    for _ in re.finditer(r"(?<!fun )\bKalivComputerUse\s*\(", text)
]
status_calls = sum(text.count("presentComputerUse()") for name, text in sources.items() if name != POLICY.name)


def policy_flag(flag: str) -> bool:
    return re.search(rf"\b{flag}\s*=\s*false\b", policy) is not None


checks = {
    "live computer-use screen is not reachable": live_calls == [],
    "computer use is shown only as fail-closed status": status_calls >= 1,
    "status claims no live control": all(policy_flag(f) for f in (
        "executionEnabled", "showLiveViewport", "showApproval", "claimsLiveControl")),
    "chrome exposes no live viewport": "LiveViewport(" not in src,
    "chrome exposes no approval action": "onApprove" not in src and "Godkend" not in src,
    "no reference-rig VRAM numbers": "6.2" not in src and "12.0" not in src and "VRAM ikke målt" not in src,
    "rail derives from theme": ".background(c.ShellRail)" in src,
    "active state derives from Signal": "c.Signal.copy(alpha" in experience,
    "composer and panels derive from theme surface and border": ".background(c.Surface)" in src and "c.Border" in src,
}

failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(f"  {'PASS' if ok else 'FAIL'}: {name}")
if live_calls:
    print(f"  live computer-use calls found in: {sorted(set(live_calls))}")

if failed:
    raise SystemExit("Agent 3 pkt. 8 integration chrome failed: " + ", ".join(failed))

print(f"\nAgent 3 pkt. 8 integration chrome: {len(checks)} passed")
