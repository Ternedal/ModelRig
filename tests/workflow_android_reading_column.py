#!/usr/bin/env python3
"""U5-V7a: the chat really uses the reading column.

ReadingColumnTest.kt shows how the column behaves. This checks that AppUi.kt puts the messages and
the field in it, and that no part of the chat goes back to a share of the whole screen.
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


def problems(app: str, parts: dict[str, str]) -> list[str]:
    found = []
    if not re.search(r"\bReadingList\( state = listState,", app):
        found.append("the messages are not in ReadingList")
    if re.search(r"\bLazyColumn\( state = listState,", app):
        found.append("the messages are in a plain LazyColumn")
    if not re.search(r"WindowInsets\.navigationBars\)\) \.readingColumn\(\) \.padding\(horizontal = 12\.dp, vertical = 10\.dp\)", app):
        found.append("the field does not follow the column")
    for name, text in parts.items():
        if re.search(r"screenWidthDp \*", text):
            found.append(f"{name} takes a share of the whole screen")
    return found


app = flat(UI / "AppUi.kt")
parts = {n: flat(UI / "chat" / n) for n in ("ChatMessages.kt", "ImageJobBubble.kt", "VideoJobBubble.kt")}
check(problems(app, parts) == [], f"the chat follows the reading column {problems(app, parts)}")
for label, broken in {
    "a plain list": (app.replace("ReadingList( state = listState,", "LazyColumn( state = listState,"), parts),
    "a field across the screen": (app.replace(" .readingColumn()", ""), parts),
    "a bubble by the screen": (app, {**parts, "ChatMessages.kt": parts["ChatMessages.kt"] + " (screenWidthDp * 0.78f).dp"}),
}.items():
    check(bool(problems(*broken)), f"mutation caught: {label}")
sys.exit(1 if failed else 0)
