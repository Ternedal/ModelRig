#!/usr/bin/env python3
"""U5-V5: a typed cloud answer is marked in send and in retry, and a tool answer by the rig's word.

The type does most of it: CloudClient.chatStream takes a CloudWords, which cannot be made without
saying where the mark goes. What the compiler does not see is a CloudWords whose mark is thrown
away, and a client kept in a variable and used elsewhere. So every place in the app that makes a
CloudClient must use it on the spot, and every CloudWords must hand its mark to the bubble.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

MAIN = ROOT / "android/app/src/main/java/dk/ternedal/modelrig"
FILES = {p.relative_to(MAIN).as_posix(): code_of(p) for p in MAIN.rglob("*.kt")}
APP = "ui/AppUi.kt"


def call_end(src: str, opened: int) -> int:
    """The index after the parenthesis that closes the one before `opened`."""
    depth = 1
    while depth:
        depth += {"(": 1, ")": -1}.get(src[opened], 0)
        opened += 1
    return opened


def problems(files: dict[str, str]) -> list[str]:
    out, typed = [], []
    for name, raw in files.items():
        src = re.sub(r"\s+", " ", raw)
        if re.search(r"CloudClient as |typealias \w+ = [\w.]*CloudClient|::CloudClient", src):
            out.append(f"{name}: CloudClient under another name")
        for m in re.finditer(r"\bCloudClient ?\(", src):
            if src[max(0, m.start() - 6):m.start()] == "class ":
                continue
            rest = src[call_end(src, m.end()):]
            use = re.match(r" ?\??\. ?(\w+) ?(\()?", rest)
            if not use or use[1] not in ("chatStream", "listModels"):
                out.append(f"{name}: a CloudClient that is not used on the spot")
            elif use[1] == "chatStream":
                args = rest[use.end():call_end(rest, use.end())] if use[2] else ""
                mark = re.search(r"onDelta = fromCloud\((true|false)\) ?\)$", args)
                typed.append(mark[1] if mark else None)
                if not mark:
                    out.append(f"{name}: a typed cloud request that does not mark its answer")
        made = len(re.findall(r"\bCloudWords ?\(", src)) - src.count("class CloudWords(")
        good = src.count("dk.ternedal.modelrig.logic.CloudWords(fallback, onCloud, onDelta)")
        if made != good or (made and name != APP):
            out.append(f"{name}: a CloudWords that does not mark the bubble")
    if sorted(map(str, typed)) != ["false", "false", "true", "true"]:
        out.append(f"typed cloud requests in send and retry (choice, fallback): {typed}")
    app = files[APP]
    if app.count("CloudAnswer.ofTool(turn, cModel)?.let(onCloud)") != 2:
        out.append("a tool answer must be marked by what the rig says, in send and retry")
    if len(re.findall(r"messages\[(?:idx|i)\] = cur\.copy\(cloud = by\)", app)) != 2:
        out.append("onCloud must put the mark on the bubble in send and retry")
    if app.count("turnCloud = by") != 2 or len(re.findall(r"db\.addReplyAndNote\([^\n]*, turnCloud\)", app)) != 2:
        out.append("the mark must be saved with the reply in send and retry")
    if app.count("r.cloud?.let { by -> messages[messages.lastIndex] = messages.last().copy(cloud = by) }") != 1:
        out.append("a reopened conversation must show the saved mark")
    if app.count("val viaCloud = useCloud") != 2 or 'val viaCloud = mode == "cloud"' in app:
        out.append("a tool turn must use the plan it was sent with")
    if app.count("CloudAnswer.shown(m.cloud, m.error, m.text)?.let { add(it) }") != 1:
        out.append("the mark is not shown")
    if app.count("remaining, prop.confirmationId, decidedFor = toolDecisionSentFor, workingOn = toolInFlightFor,") != 1 or "Udløber om" in app:
        out.append("the card's line about time must come from ToolConfirmationPolicy")
    return out


found = problems(FILES)
assert not found, "\n".join(found)

CLOUD = "                            CloudClient(key).chatStream(cModel, history, registerCall = hook, onDelta = fromCloud(false))\n"
assert FILES[APP].count(CLOUD) == 1
MUTATIONS = {
    "a fifth request, unmarked": (CLOUD, CLOUD + CLOUD.replace("fromCloud(false)", "onDelta")),
    "a fifth request, marked": (CLOUD, CLOUD + CLOUD),
    "another key variable": (CLOUD, CLOUD + CLOUD.replace("(key)", "(otherKey)").replace("fromCloud(false)", "onDelta")),
    "over several lines": (CLOUD, CLOUD + "CloudClient(\n    key,\n)\n    .chatStream(\n        cModel, history,\n        onDelta = onDelta,\n    )\n"),
    "a trailing lambda": (CLOUD, CLOUD + "CloudClient(key).chatStream(cModel, history) { onDelta(it) }\n"),
    "a client in a variable": (CLOUD, CLOUD + "val c = CloudClient(key)\nc.chatStream(cModel, history, onDelta = onDelta)\n"),
    "a mark thrown away": ("CloudWords(fallback, onCloud, onDelta)", "CloudWords(fallback, {}, onDelta)"),
    "a tool answer marked by the chosen source": ("CloudAnswer.ofTool(turn, cModel)?.let(onCloud)", "if (useCloud) onCloud(CloudAnswer(cModel, false))"),
    "the switch instead of the plan": ("val viaCloud = useCloud", 'val viaCloud = mode == "cloud"'),
    "a mark on error text": ("CloudAnswer.shown(m.cloud, m.error, m.text)", "CloudAnswer.shown(m.cloud, false, m.text)"),
    "a mark that is not saved": ("plan.note, turnCloud)", "plan.note)"),
    "a mark never handed to the save": ("turnCloud = by", ""),
    "a reopened answer without its mark": ("r.cloud?.let { by ->", "null?.let { by ->"),
    "an onCloud that does nothing": ("cur.copy(cloud = by)", "cur"),
}
for what, (old, new) in MUTATIONS.items():
    assert old in FILES[APP], f"mutation no longer applies: {what}"
    assert problems({**FILES, APP: FILES[APP].replace(old, new, 1)}), f"not caught: {what}"
assert problems({**FILES, "net/New.kt": "import dk.ternedal.modelrig.net.CloudClient as C\nfun f() = C(k).chatStream(m, h, onDelta = w)"})
assert problems({**FILES, "net/New.kt": "fun f() = CloudClient(k).chatStream(m, h, onDelta = w)"})
print(f"OK: 4 typed cloud requests and 2 tool turns; {len(MUTATIONS) + 2} mutations caught")
