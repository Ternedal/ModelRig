#!/usr/bin/env python3
"""#1278 integration guard for the desktop chrome, after the #2646 redesign.

The redesign removed the old sidebar cards and the unbound computer-use wrapper that
forced `onRunningChange(false)`. This guard keeps the properties that wrapper protected,
on the new code (Claude 3 N1, #2646; strengthened after ChatGPT review 6433022526 of
#2656, which bypassed the first version with an import alias, policy flags returned as
true and invented VRAM text):

- the simulated live computer-use screen (`KalivComputerUse`) is not reachable: its name
  occurs only in its own declaration, so no call, import alias or function reference;
- computer use is shown only as the fail-closed `presentComputerUse()` status, whose four
  flags are the literal `false`, no presentation is built or copied anywhere else, and the
  Kotlin policy test that asserts the same at runtime is present;
- no desktop string shows a VRAM or GB number of its own: such text comes only through a
  formatter of measured values;
- the chrome offers no approval or live viewport and takes its roles from the theme.

The behavioural side (every page rendered, no live computer-use text, no VRAM figures
with the rig unreachable) is DesktopChromeSafetyTest in the desktop suite.

The three bypasses from the review are kept below as regression cases: each must be
refused, or the guard itself fails.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))
from source_code import code_of  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop" / "composeApp" / "src" / "main" / "kotlin" / "dk" / "ternedal" / "modelrig" / "desktop"
TESTS = ROOT / "desktop" / "composeApp" / "src" / "test" / "kotlin" / "dk" / "ternedal" / "modelrig" / "desktop"

LIVE = re.compile(r"\bKalivComputerUse\b")  # not KalivComputerUsePresentation / ...Policy
FLAGS = ("executionEnabled", "showLiveViewport", "showApproval", "claimsLiveControl")
STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
TELEMETRY = "KalivTelemetryText.kt"


def violations(sources: dict[str, str], policy_test: str) -> list[str]:
    found = []
    # 1. The live screen is unreachable: one mention in all main sources, its declaration.
    mentions = [(name, m.start()) for name, text in sources.items() for m in LIVE.finditer(text)]
    declarations = [name for name, text in sources.items() if re.search(r"\bfun\s+KalivComputerUse\s*\(", text)]
    if len(mentions) != len(declarations):
        found.append(f"KalivComputerUse referenced outside its declaration: {sorted({n for n, _ in mentions})}")
    # 2. Fail-closed status only, structurally: one instance, no constructor, no copy().
    policy = sources.get("KalivComputerUsePolicy.kt", "")
    if not re.search(r"\binternal class KalivComputerUsePresentation private constructor\(", policy):
        found.append("KalivComputerUsePresentation is no longer a class with a private constructor")
    if re.search(r"\bdata\s+class\s+KalivComputerUsePresentation\b", policy):
        found.append("KalivComputerUsePresentation is a data class again (copy() would set its flags)")
    for flag in FLAGS:
        if not re.search(rf"\bval {flag}: Boolean get\(\) = false\b", policy):
            found.append(f"{flag} is not fixed to false")
        if re.search(rf"\b{flag}\s*=", policy):
            found.append(f"{flag} is assigned somewhere in the policy")
    if not re.search(r"fun presentComputerUse\(\): KalivComputerUsePresentation = KalivComputerUsePresentation\.Unavailable", policy):
        found.append("presentComputerUse() no longer returns the one Unavailable instance")
    for name, text in sources.items():
        if name == "KalivComputerUsePolicy.kt":
            continue
        if re.search(r"\bKalivComputerUsePresentation\s*\(", text):
            found.append(f"{name} builds a computer-use presentation")
    if not any(name != "KalivComputerUsePolicy.kt" and "presentComputerUse()" in t for name, t in sources.items()):
        found.append("computer use is not shown as its fail-closed status anywhere")
    for flag in FLAGS:
        if not re.search(rf"assertFalse\(\s*presentation\.{flag}\s*\)", policy_test):
            found.append(f"KalivComputerUsePolicyTest no longer asserts {flag} is false")
    # 3. VRAM and gigabyte text only in the telemetry file, only from measured values.
    for name, text in sources.items():
        for literal in STRING.findall(text):
            if "VRAM" not in literal and not re.search(r"\bGB\b", literal):
                continue
            if name != TELEMETRY:
                found.append(f"{name}: VRAM/GB text outside {TELEMETRY}: {literal}")
                continue
            bare = re.sub(r"\$\{[^}]*\}|\$\w+|%[-+ 0#]*\d*(?:\.\d+)?[a-zA-Z]", "", literal)
            if re.search(r"\d", bare):
                found.append(f"{name}: VRAM/GB figure in a string literal: {literal}")
        for m in re.finditer(r"\bfromRig\w*\(\s*-?[0-9.]", text):
            found.append(f"{name}: a literal number handed to MeasuredGigabytes")
    telemetry = sources.get(TELEMETRY, "")
    if not re.search(r"value class MeasuredGigabytes private constructor\(", telemetry):
        found.append("MeasuredGigabytes can be made without a rig value")
    # 4. Chrome: no approval or viewport, roles from the theme.
    chrome = sources.get("KalivPkt8IntegrationChrome.kt", "")
    experience = sources.get("DesktopExperience.kt", "")
    if "LiveViewport(" in chrome or "onApprove" in chrome or "Godkend" in chrome:
        found.append("chrome exposes approval or a live viewport")
    if (".background(c.ShellRail)" not in chrome or ".background(c.Surface)" not in chrome or "c.Border" not in chrome
            or ".background(c.ShellTitleBar)" not in chrome):
        found.append("chrome no longer takes rail, surface and border from the theme")
    # Status lines drawn on the backdrop keep their glass backing (BackdropTest assumes it).
    app = sources.get("App.kt", "")
    if len(re.findall(r"\.kalivReadingBacking\(\)", app)) < 4:
        found.append("a status line on the backdrop lost its glass backing (kalivReadingBacking)")
    if "c.Signal.copy(alpha" not in experience:
        found.append("active state no longer derives from Signal")
    # 5. #2646 Opfølgning A: the rail's ankh comes from the admitted turn's request at the rig
    #    (ChatGPT 6439849536 P2-A2: not the bubble, not busy) and the newest message; every
    #    request to the rig runs inside atRig (Codex 6439721799: also a confirmation's
    #    continuation); only the rail draws the presence mark.
    app = sources.get("App.kt", "")
    if not re.search(r"presence\s*=\s*messages\.lastOrNull\(\)\.let\s*\{\s*kalivPresenceOf\(\s*atRigTurn\s*,\s*it\?\.role\s*,"
                     r"\s*it\?\.streaming\s*==\s*true\s*,\s*it\?\.text\.orEmpty\(\)\s*\)\s*\}", app):
        found.append("the rail's presence is not derived from the request at the rig and the newest message")
    if not re.search(r"fun\s*<T>\s*atRig\(request:\s*\(\)\s*->\s*T\):\s*T\s*\{\s*atRigTurn\s*=\s*true\s*"
                     r"try\s*\{\s*return\s+request\(\)\s*\}\s*finally\s*\{\s*atRigTurn\s*=\s*false\s*\}", app):
        found.append("atRig no longer sets and always clears atRigTurn around the request")
    if len(re.findall(r"\batRigTurn\s*=", app)) != 2:
        found.append("atRigTurn is set outside atRig")
    for call in (r"\.toolsChatStream\(", r"\.toolsConfirm\(", r"\bDesktopRagTurn\.run\(", r"\bDesktopChatTurn\.run\("):
        for m in re.finditer(call, app):
            if not re.search(r"atRig\s*\{[^{}]*(?:\([^()]*\)[^{}]*)*$", app[max(0, m.start() - 240):m.start()]):
                found.append(f"a request to the rig outside atRig: {call}")
    marks = [n for n, t in sources.items() for _ in re.finditer(r"\bKalivPresenceMark\s*\(", t)]
    if sorted(marks) != ["KalivPkt8IntegrationChrome.kt", "KalivPresence.kt"]:
        found.append(f"KalivPresenceMark used outside the rail: {marks}")
    return found


def load() -> tuple[dict[str, str], str]:
    sources = {p.name: code_of(p) for p in sorted(DESKTOP.rglob("*.kt"))}
    return sources, code_of(TESTS / "KalivComputerUsePolicyTest.kt")


def mutate(sources: dict[str, str], name: str, old: str, new: str) -> dict[str, str]:
    assert old in sources[name], f"regression case no longer applies to {name}: {old!r}"
    copy = dict(sources)
    copy[name] = copy[name].replace(old, new, 1)
    return copy


sources, policy_test = load()
failed = violations(sources, policy_test)
for line in failed:
    print(f"  FAIL: {line}")

# Regression cases from ChatGPT review 6433022526: each bypass must be refused.
cases = {
    # ChatGPT review 6433022526
    "computer use enabled through an import alias": mutate(
        mutate(sources, "App.kt", "package dk.ternedal.modelrig.desktop\n",
               "package dk.ternedal.modelrig.desktop\nimport dk.ternedal.modelrig.desktop.KalivComputerUse as Cu\n"),
        "App.kt", "Text(presentComputerUse().title, color = c.TextHigh)",
        'Cu(baseUrl = "", bearer = null, model = "", system = null)'),
    "policy flag returned as true": mutate(sources, "KalivComputerUsePolicy.kt",
                                           "val executionEnabled: Boolean get() = false",
                                           "val executionEnabled: Boolean get() = !false"),
    "invented VRAM telemetry": mutate(sources, "KalivPkt8IntegrationChrome.kt", 'StudioAction("Kontrolcenter"',
                                      'Text("VRAM 8,4 / 12 GB"); StudioAction("Kontrolcenter"'),
    # ChatGPT review 6433145105
    "VRAM figure split over three text nodes": mutate(sources, "KalivPkt8IntegrationChrome.kt",
                                                      'StudioAction("Kontrolcenter"',
                                                      'Row { Text("VRAM "); Text("24 "); Text("GB") }; StudioAction("Kontrolcenter"'),
    "policy made a data class again (copy through a local)": mutate(
        sources, "KalivComputerUsePolicy.kt", "internal class KalivComputerUsePresentation private constructor(",
        "internal data class KalivComputerUsePresentation private constructor("),
    "presentation built outside the policy": mutate(sources, "App.kt", "presentComputerUse().title",
                                                    'KalivComputerUsePresentation("Live", "").title'),
    "a literal number made into a measurement": mutate(sources, "KalivSidebarStatusPolicy.kt",
                                                       "MeasuredGigabytes.fromRigTelemetry(telemetry.usedGb)",
                                                       "MeasuredGigabytes.fromRigTelemetry(24.0)"),
    # Codex 6439721799 and ChatGPT 6439849536 on #2658: presence from the request at the rig
    "presence from busy (shows a turn before admission)": mutate(sources, "App.kt", "kalivPresenceOf(atRigTurn, it?.role", "kalivPresenceOf(busy, it?.role"),
    "presence fixed in the rail": mutate(sources, "App.kt",
                                         "presence = messages.lastOrNull().let { kalivPresenceOf(atRigTurn, it?.role, it?.streaming == true, it?.text.orEmpty()) },",
                                         "presence = KalivPresence.Thinking,"),
    "a confirmation's continuation outside atRig": mutate(mutate(sources, "App.kt", """                            atRig {
                                ToolsClient(""", """                            run {
                                ToolsClient("""), "App.kt", "x", "x"),
    "atRig does not clear on failure": mutate(sources, "App.kt", "try { return request() } finally { atRigTurn = false }",
                                              "val r = request(); atRigTurn = false; return r"),
    "thinking set before admission": mutate(sources, "App.kt", "            busy = true\n            if (turnConfig.toolsMode) {",
                                            "            busy = true\n            atRigTurn = true\n            if (turnConfig.toolsMode) {"),
    "title bar glass removed": mutate(sources, "KalivPkt8IntegrationChrome.kt", ".background(c.ShellTitleBar)", ""),
    "notice backing removed": mutate(sources, "App.kt", "modifier = Modifier.padding(bottom = 8.dp).kalivReadingBacking())",
                                     "modifier = Modifier.padding(bottom = 8.dp))"),
}
regressions = []
for name, mutated in cases.items():
    refused = bool(violations(mutated, policy_test))
    print(f"  {'PASS' if refused else 'FAIL'}: regression case refused: {name}")
    if not refused:
        regressions.append(name)
weakened = policy_test.replace("assertFalse(presentation.showApproval)", "")
refused = bool(violations(sources, weakened))
print(f"  {'PASS' if refused else 'FAIL'}: regression case refused: Kotlin policy test weakened")
if not refused:
    regressions.append("Kotlin policy test weakened")

if failed or regressions:
    raise SystemExit("Agent 3 pkt. 8 integration chrome failed: " + "; ".join(failed + regressions))
print(f"\nAgent 3 pkt. 8 integration chrome: source checks clean, {len(cases) + 1} regression cases refused")
