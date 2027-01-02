#!/usr/bin/env python3
"""The in-app "Medier" entry must stay wired (#2275 C6 G1).

A Kotlin test proves MediaEntry builds the right intent. It does not prove the
menu uses it: delete the menu item and the Kotlin test stays green,
and the generate screen and the gallery are back to ADB only. So this checks
the call site, as workflow_client_capability_gates does for its gates:

- the menu (KalivMenu.kt, U5-V6e) has Medier under MediaEntry.LABEL, and picking it starts
  MediaEntry.intent(context), from that one place in AppUi.kt;
- it is shown for a paired rig that is the chosen source, as Opgaver is;
- MainActivity still routes EXTRA_MEDIA_GENERATE to MediaGenerateScreen.

Source is read through tests/support/source_code.code_of, so a commented-out
item does not count (workflow_gates_read_code).

Run: python3 tests/workflow_android_media_entry.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402  comments removed: a commented-out item must fail
APP = ROOT / "android/app/src/main/java/dk/ternedal/modelrig"
APP_UI = APP / "ui/AppUi.kt"
MAIN = APP / "MainActivity.kt"
ENTRY = APP / "ui/MediaEntry.kt"
MENU = APP / "ui/chat/KalivMenu.kt"

failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(("PASS: " if ok else "FAIL: ") + message)
    if not ok:
        failures.append(message)


ui = code_of(APP_UI)
menu = code_of(MENU)
check(len(re.findall(r"\bMediaEntry\.intent\(", ui)) == 1, "AppUi.kt opens the media screen from exactly one place")
check(re.search(r"KalivMenuItem\.MEDIA -> context\.startActivity\(MediaEntry\.intent\(context\)\)", ui) is not None,
      "picking Medier starts MediaEntry.intent(context)")
check(len(re.findall(r"\bMEDIA\(MediaEntry\.LABEL,", menu)) == 1, "the menu has Medier, by the entry's own label")
check("KalivMenuItem.TASKS, KalivMenuItem.MEDIA -> hasRig && rigChosen" in menu,
      "it is shown with a paired rig as the chosen source, like Opgaver")
check(ui.count("kalivMenuItems(hasRig = place.hasRig, rigChosen = place.rigChosen)") == ui.count("kalivMenuItems(") == 2
      and "place.hasRig = hasRig" in ui and 'place.rigChosen = mode == "rig"' in ui and "val hasRig = store.hasRig" in ui,
      "the chat gives the menu, and the tablet's rail, the rig it has and the source that is chosen")
# Dropping it where the list is drawn takes a word about it there (found in review of #2820). That it
# is really on screen, and opens, is MenuAndSettingsTest's to say: this only reads.
check(len(re.findall(r"\bitems\b", menu)) == 4 and "items.forEach { item ->" in menu,
      "the list is drawn as it is given, unfiltered")
check(len(re.findall(r"\bMEDIA\b", menu)) == 2 and len(re.findall(r"KalivMenuItem\.MEDIA\b", ui)) == 1,
      "Medier is mentioned only where it is listed, gated and opened")

entry = code_of(ENTRY)
check('const val LABEL = "Medier"' in entry, 'the label is "Medier"')
check("putExtra(MainActivity.EXTRA_MEDIA_GENERATE, true)" in entry, "MediaEntry opens the generate screen")

main = code_of(MAIN)
check(re.search(r"openMediaGenerate\s*=\s*intent\?\.getBooleanExtra\(EXTRA_MEDIA_GENERATE, false\)", main) is not None,
      "MainActivity reads EXTRA_MEDIA_GENERATE")
route = main.find("openMediaGenerate -> {")
check(route != -1 and "MediaGenerateScreen(" in main[route:route + 400],
      "MainActivity routes it to MediaGenerateScreen")

print(f"\n{len(failures)} failed")
sys.exit(1 if failures else 0)
