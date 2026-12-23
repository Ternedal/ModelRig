#!/usr/bin/env python3
"""U5-V5: a typed cloud answer is marked in send and in retry, and a tool answer by the rig's word.

The type does most of it: CloudClient.chatStream takes a CloudWords, which cannot be made without
saying where the mark goes. What the compiler does not see is a mark that is thrown away, or the
choice and the fallback mixed up. So the two names are closed: each may be mentioned only in the
expressions written out below, whole and in the stated number. Another call, a variable, an import
alias, a typealias or a function reference has to mention the name, however it is laid out, and
fails here. Reflection is not covered.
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


NAMES = re.compile(r"\b(CloudClient|CloudWords)\b")
CHAT = "CloudClient(key).chatStream(cModel, history, registerCall = "
# Every expression that may use the names, with the route it stands on: (file, code, times).
ALLOWED = [
    # The user's choice, in send and in retry (which has no picture).
    (APP, "useCloud -> { val key = store.cloudKey ?: throw UserFacingException(\"ingen cloud-n\u00f8gle\") "
          + CHAT + "hook, imageB64 = imageB64, onDelta = fromCloud(false)) }", 1),
    (APP, "useCloud -> { val key = store.cloudKey ?: throw UserFacingException(\"ingen cloud-n\u00f8gle\") "
          + CHAT + "hook, onDelta = fromCloud(false)) }", 1),
    # The opt-in fallback of a rig turn, in both.
    (APP, "cloud = cloudKey?.let { key -> { register -> " + CHAT + "sent(register), onDelta = fromCloud(true)) } }", 2),
    (APP, "val fromCloud = { fallback: Boolean -> dk.ternedal.modelrig.logic.CloudWords(fallback, onCloud, onDelta) }", 2),
    (APP, "runCatching { CloudClient(key).listModels() }", 1),
    (APP, "import dk.ternedal.modelrig.net.CloudClient import ", 1),
    ("net/CloudClient.kt", "class CloudClient(private val apiKey: String, ", 1),
    ("net/CloudClient.kt", "onDelta: dk.ternedal.modelrig.logic.CloudWords, ) {", 1),
    ("logic/CloudAnswer.kt", "class CloudWords( private val fallback: Boolean, ", 1),
]


def problems(files: dict[str, str]) -> list[str]:
    out = []
    for name, raw in files.items():
        src = re.sub(r"\s+", " ", raw)
        for file, code, times in ALLOWED:
            if file == name:
                if src.count(code) != times:
                    out.append(f"{name}: expected {times} of: {code}")
                src = src.replace(code, " ")
        for m in NAMES.finditer(src):
            out.append(f"{name}: {m[1]} outside the allowed expressions: {src[max(0, m.start() - 40):m.end() + 40]}")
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
swapped = FILES[APP].replace("fromCloud(false)", "\0").replace("fromCloud(true)", "fromCloud(false)").replace("\0", "fromCloud(true)")
assert problems({**FILES, APP: swapped}), "not caught: choice and fallback swapped in all four"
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
NEW_FILES = {
    "an import alias": "import dk.ternedal.modelrig.net.CloudClient as C\nfun f() = C(k).chatStream(m, h, onDelta = w)",
    "a typealias": "typealias C = dk.ternedal.modelrig.net.CloudClient\nfun f() = C(k).chatStream(m, h, onDelta = w)",
    "a compact typealias": "typealias C=dk.ternedal.modelrig.net.CloudClient\nfun f()=C(k).chatStream(m,h,onDelta=w)",
    "a typealias over lines": "typealias C\n  =\n  dk.ternedal.modelrig.net\n  .CloudClient",
    "the words under another name": "import dk.ternedal.modelrig.logic.CloudWords as W\nval w = W(false, {}, {})",
    "the words in a compact typealias": "typealias W=dk.ternedal.modelrig.logic.CloudWords\nval w=W(false,{},{})",
    "a constructor reference": "val make = ::CloudClient",
    "a name in backticks": "val c = `CloudClient`(k)",
    "a subclass or a parameter": "fun f(c: CloudClient) = c.chatStream(m, h, onDelta = w)",
    "a plain import": "import dk.ternedal.modelrig.net.CloudClient",
}
for what, code in NEW_FILES.items():
    assert problems({**FILES, "net/New.kt": code}), f"not caught: {what}"
# A second use inside a file that defines a name, and the names in comments only.
for file in ("net/CloudClient.kt", "logic/CloudAnswer.kt"):
    assert problems({**FILES, file: FILES[file] + "\nfun again(k: String) = CloudClient(k)"}), f"not caught in {file}"
assert not problems({**FILES, "net/New.kt": "val text = 1"})
print(f"OK: 4 typed cloud requests and 2 tool turns; {len(MUTATIONS) + len(NEW_FILES) + 3} mutations caught")
