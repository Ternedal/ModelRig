#!/usr/bin/env python3
"""U5-V6d: Android's Back and the arrow on the screen lead to the same place.

ScreenBackTest.kt checks backFrom() itself. Most screens need a paired rig and cannot be opened
there, so this reads AppUi.kt: the handler is in use, and each screen's own arrow goes where
backFrom() says.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

UI = ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui"
failed = 0


def check(ok: bool, label: str) -> None:
    global failed
    failed += not ok
    print(("PASS: " if ok else "FAIL: ") + label)


def flat(path: Path) -> str:
    return re.sub(r"\s+", " ", code_of(path))


HANDLER = ("BackHandler(enabled = back != null) { if (screen == Screen.CloudPicker || screen == Screen.VoiceCloudPicker) "
           "leavePicker() else back?.let { screen = it } }")
PICKER = 'val leavePicker = { if (screen == Screen.VoiceCloudPicker) store.chatMode = "rig" cloudModelTick++ screen = Screen.Chat }'


CONDITIONAL = "if (hasSource) Screen.Chat else null"
# Screens without an arrow, on purpose. Any other must have one that this file can read.
NO_ARROW = {"Splash", "Chat", "Onboarding"}


def targets(back: str) -> dict[str, str]:
    """backFrom() as a table: screen -> the text after its arrow, one entry for every branch."""
    body = back[back.index("= when (screen) {") + 17:]
    table = {}
    for names, to in re.findall(r"((?:Screen\.\w+,? ?)+)-> (.*?) (?=Screen\.\w+,? (?:Screen|->)|\})", body):
        for name in re.findall(r"Screen\.(\w+)", names):
            table[name] = to
    return table


def problems(app: str, back: str) -> list[str]:
    found = [f"missing: {want[:40]}" for want in (HANDLER, PICKER) if want not in app]
    start = app.index("when (screen) { Screen.Splash")
    if app.find("BackHandler(") > start:
        found.append("the handler comes after the screens and would go before their own")
    names = re.findall(r"\w+", re.search(r"enum class Screen \{([^}]*)\}", back).group(1))
    table = targets(back)
    parts = re.split(r" Screen\.(\w+) -> (?=[A-Z])", app[start:app.index("private fun SetupScreen")])
    bodies = dict(zip(parts[1::2], parts[2::2]))
    if len(names) < 15 or len(set(names)) != len(names):
        found.append(f"the list of screens is not read ({names})")
    for name in sorted(set(names) | set(table) | set(bodies)):
        if name not in names or name not in table or name not in bodies:
            found.append(f"{name}: not in all of the list, the table and the app")
            continue
        body, to = bodies[name], table[name]
        arrow = re.search(r"\bon(?:Back|Close) = (.*)", body)
        if name in NO_ARROW:
            if arrow or to != "null":
                found.append(f"{name}: has no arrow, so Back must leave the app")
        elif name == "Setup":
            setup = app[app.index("private fun SetupScreen"):app.index("private fun CloudCard")]
            if (arrow or to != CONDITIONAL or "onDone = { screen = Screen.Chat }" not in body
                    or "access = access, onAccessChanged = { accessChanged++ }" not in body
                    or "if (access.any) TextButton(onClick = onDone)" not in setup
                    or "backFrom(screen, hasSource = access.any)" not in app):
                found.append("Setup: the way to the chat and Back do not rest on the same access")
        else:
            goes = arrow and re.match(r"(?:\{ screen = (Screen\.\w+) \}|(leavePicker))", arrow.group(1))
            if not goes:
                found.append(f"{name}: its arrow cannot be read")
            elif (goes.group(1) or "Screen.Chat") != to:
                found.append(f"{name}: the arrow goes to {goes.group(1) or 'Screen.Chat'}, Back to {to}")
    return found


app, back = flat(UI / "AppUi.kt"), flat(UI / "ScreenBack.kt")
check(problems(app, back) == [], f"Back follows the arrows {problems(app, back)}")


def with_new(call: str, to: str) -> tuple[str, str]:
    """A new screen in the list, the table and the app."""
    return (app.replace(" Screen.Audit -> AuditScreen(", f" Screen.Extra -> {call} Screen.Audit -> AuditScreen("),
            back.replace("QrScan, Onboarding }", "QrScan, Onboarding, Extra }").replace("= when (screen) {", f"= when (screen) {{ Screen.Extra -> {to}"))


good = with_new("ExtraScreen(onBack = { screen = Screen.Chat })", "Screen.Chat")
check(problems(*good) == [], f"a new screen that agrees is accepted {problems(*good)}")
for label, broken in {
    "no handler": (app.replace("BackHandler(enabled = back != null)", "BackHandler(enabled = false)"), back),
    "an arrow that goes elsewhere": (app.replace("RigStatusScreen(store, onBack = { screen = Screen.Chat })", "RigStatusScreen(store, onBack = { screen = Screen.Setup })"), back),
    "Back that goes elsewhere": (app, back.replace("Screen.QrScan, Screen.ControlCenter -> Screen.Setup", "Screen.QrScan, Screen.ControlCenter -> Screen.Chat")),
    "a voice picker that forgets the rig": (app.replace('if (screen == Screen.VoiceCloudPicker) store.chatMode = "rig" ', ""), back),
    "Setup that asks only once": (app.replace("onAccessChanged = { accessChanged++ }", "onAccessChanged = { }"), back),
    "Setup that always goes to the chat": (app, back.replace(CONDITIONAL, "Screen.Chat")),
    "a new screen, Back leaves the app": with_new("ExtraScreen(onBack = { screen = Screen.Chat })", "null"),
    "a new screen, an arrow that cannot be read": with_new("ExtraScreen(onBack = ::leaveExtra)", "null"),
    "a new screen without an arrow": with_new("ExtraScreen(store)", "null"),
    "a new screen, Back goes elsewhere": with_new("ExtraScreen(onBack = { screen = Screen.Setup })", "Screen.Chat"),
    "a new screen missing in the table": (good[0], back.replace("QrScan, Onboarding }", "QrScan, Onboarding, Extra }")),
}.items():
    check(broken != (app, back) and bool(problems(*broken)), f"mutation caught: {label} {problems(*broken)[:1]}")
sys.exit(1 if failed else 0)
