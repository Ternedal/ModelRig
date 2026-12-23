#!/usr/bin/env python3
"""U5-V3: the chat bubble says "thinking" only once a request for the answer is sent.

AppUi.kt cannot be driven in a unit test, so its wiring is read here: both turns (send and
retry) start as PREPARING, and every answering request reports through `hook` or `sent(...)`.
A new route that forgets it would stand on "Gør klar" for the whole answer. What reporting does,
Stop included, is AnswerSending's and is tested in AnswerSendingTest.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

MAIN = ROOT / "android/app/src/main"
APP = code_of(MAIN / "java/dk/ternedal/modelrig/ui/AppUi.kt")
CALL = re.compile(r"\.(toolsChatStream|ragChatStream|chatStream)\(")
EXPECTED = 10  # send and retry, each: tools, documents, cloud, rig, cloud reserve


def problems(src: str) -> list[str]:
    out = []
    calls = list(CALL.finditer(src))
    if len(calls) != EXPECTED:
        out.append(f"{len(calls)} answering requests, expected {EXPECTED}: wire the new one and update this")
    for m in calls:
        depth, end = 1, m.end()
        while depth and end < len(src):
            depth += {"(": 1, ")": -1}.get(src[end], 0)
            end += 1
        if not re.search(r"registerCall = (hook\b|sent\(register\))", src[m.end():end]):
            out.append(f"line {src.count(chr(10), 0, m.start()) + 1}: {m.group(1)} does not report that it is sent")
    if src.count("status = TurnStatus.PREPARING)") != 2:
        out.append("send and retry must both start as PREPARING")
    if "TurnStatus.forPlan(" in src:
        out.append("forPlan is used directly: the status must come from onSent")
    for line in ("val hook = sending.sent {", "val sent = sending::sent", "val onPhase = sending::phase",
                 "isCurrent = { activeStop === turnStop && shown() }", "turnPlan, turnStop,"):
        if src.count(line) != 2:
            out.append(f"send and retry must both have: {line}")
    if len(re.findall(r"logic\.AnswerSending\(", src)) != 2:
        out.append("send and retry must each build their own AnswerSending")
    if "TurnStatus.onSent(" in src or "TurnStatus.forPhase(" in src:
        out.append("the status is changed past AnswerSending, which knows about Stop")
    return out


found = problems(APP)
assert not found, "\n".join(found)

# The guard sees each mistake it is there for.
for old, new in (
    ("registerCall = sent(register)", "registerCall = register"),
    ("registerCall = hook", "registerCall = { activeCall = it }"),
    ("status = TurnStatus.PREPARING)", "status = TurnStatus.THINKING)"),
    ("val hook = sending.sent {", "val hook: (okhttp3.Call) -> Unit = {"),
    ("activeStop === turnStop && shown()", "shown()"),
    ("turnPlan, turnStop,", "turnPlan, RecordedRigTurn.Stop(),"),
    ("val onPhase = sending::phase", "val onPhase: (String) -> Unit = {}"),
):
    assert old in APP and problems(APP.replace(old, new, 1)), f"not caught: {old}"

assert not (MAIN / "res/drawable-nodpi/kaliv_thinking.webp").exists(), "the animated WebP hid the status in words"
print("OK: 10 answering requests report when they are sent; 7 mutations caught; AnswerSendingTest covers what sending does")
