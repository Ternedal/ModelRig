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


def targets(back: str) -> dict[str, str]:
    """backFrom() as a table: screen -> screen, "" for out of the app."""
    body = back[back.index("= when (screen) {"):]
    table = {}
    for names, to in re.findall(r"((?:Screen\.\w+,? ?)+)-> (null|Screen\.\w+|if \(hasSource\(\)\) Screen\.Chat else null)", body):
        for name in re.findall(r"Screen\.(\w+)", names):
            table[name] = "" if to == "null" else re.search(r"Screen\.(\w+)", to).group(1)
    return table


def problems(app: str, back: str) -> list[str]:
    found = [f"missing: {want[:40]}" for want in (HANDLER, PICKER) if want not in app]
    if app.find("BackHandler(") > app.find("when (screen) { Screen.Splash"):
        found.append("the handler comes after the screens and would go before their own")
    start = app.index("when (screen) { Screen.Splash")
    parts = re.split(r" Screen\.(\w+) -> (?=[A-Z])", app[start:app.index("private fun SetupScreen")])
    arrows = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        arrow = re.search(r"\bon(?:Back|Close) = (?:\{ screen = Screen\.(\w+) \}|(leavePicker))", body)
        if arrow:
            arrows[name] = arrow.group(1) or "Chat"
    want = {k: v for k, v in targets(back).items() if v and k != "Setup"}
    if arrows != want:
        found.append(f"arrow and Back differ: {sorted(set(arrows.items()) ^ set(want.items()))}")
    return found


app, back = flat(UI / "AppUi.kt"), flat(UI / "ScreenBack.kt")
check(problems(app, back) == [], f"Back follows the arrows {problems(app, back)}")
for label, broken in {
    "no handler": (app.replace("BackHandler(enabled = back != null)", "BackHandler(enabled = false)"), back),
    "an arrow that goes elsewhere": (app.replace("ModelsScreen(store, onBack = { screen = Screen.Chat })", "ModelsScreen(store, onBack = { screen = Screen.Setup })"), back),
    "Back that goes elsewhere": (app, back.replace("Screen.QrScan, Screen.ControlCenter -> Screen.Setup", "Screen.QrScan, Screen.ControlCenter -> Screen.Chat")),
    "a voice picker that forgets the rig": (app.replace('if (screen == Screen.VoiceCloudPicker) store.chatMode = "rig" ', ""), back),
}.items():
    check(bool(problems(*broken)), f"mutation caught: {label}")
sys.exit(1 if failed else 0)
