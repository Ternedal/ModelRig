#!/usr/bin/env python3
"""U5-V5: every cloud request for a typed answer marks the bubble, in send and in retry.

A retry that fell back to the cloud, and an answer from a chosen cloud model, looked like the
rig's. AppUi.kt cannot be driven in a unit test, so its wiring is read here.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

APP = code_of(ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui/AppUi.kt")


def problems(src: str) -> list[str]:
    out = []
    calls = re.findall(r"CloudClient\(key\)\.chatStream\([^\n]*onDelta = ([^\n]*)\)\n", src)
    if sorted(calls) != ["fromCloud(false)"] * 2 + ["fromCloud(true)"] * 2:
        out.append(f"typed cloud requests: {calls}")
    if src.count("CloudClient(key).chatStream(") != 4:
        out.append("a new typed cloud request: mark its answer and update this")
    if src.count("(if (useCloud && turn.answer.isNotBlank()) fromCloud(false) else onDelta)(") != 2:
        out.append("a tool turn through the cloud must be marked in send and retry")
    if src.count("val viaCloud = useCloud") != 2 or 'val viaCloud = mode == "cloud"' in src:
        out.append("a tool turn must use the plan it was sent with")
    if src.count("m.cloud?.let { add(it.label) }") != 1:
        out.append("the mark is not shown")
    if src.count("error = true, cloud = null, text = friendlyError(err!!)") != 2:
        out.append("the app's own error text must not carry the cloud's mark")
    if src.count("ToolConfirmationPolicy.clockText(") != 1 or "Udløber om" in src:
        out.append("the card's line about time must come from ToolConfirmationPolicy")
    return out


found = problems(APP)
assert not found, "\n".join(found)
for old, new in (
    ("onDelta = fromCloud(true)", "onDelta = onDelta"),
    ("onDelta = fromCloud(false)", "onDelta = onDelta"),
    ("(if (useCloud && turn.answer.isNotBlank()) fromCloud(false) else onDelta)(", "onDelta("),
    ("val viaCloud = useCloud", 'val viaCloud = mode == "cloud"'),
    ("m.cloud?.let { add(it.label) }", ""),
    ("cloud = null, text = friendlyError", "text = friendlyError"),
):
    assert old in APP and problems(APP.replace(old, new, 1)), f"not caught: {old}"
print("OK: 4 cloud requests and 2 tool turns mark their answer; 6 mutations caught")
