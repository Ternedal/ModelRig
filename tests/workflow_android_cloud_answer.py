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
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of  # noqa: E402

ANDROID = ROOT / "android"


def production_sources(android: pathlib.Path) -> dict[str, str]:
    """All Kotlin and Java in the Android project except its test source sets and build output.

    What is left out is named, not what is read: a new package, build variant or module is read
    from its first file. "build" counts as output only above "src"; below it, it is a package.
    """
    out = {}
    for p in sorted(android.rglob("*")):
        rel = p.relative_to(android)
        if p.suffix.lower() not in (".kt", ".java") or not p.is_file():
            continue
        at = rel.parts.index("src") if "src" in rel.parts else len(rel.parts)
        if {"build", ".gradle"} & set(rel.parts[:at]):
            continue
        if re.match(r"(test|androidTest)(?![a-z])", "".join(rel.parts[at + 1:at + 2])):
            continue
        out[rel.as_posix()] = code_of(p)
    return out


FILES = production_sources(ANDROID)
PKG = "app/src/main/java/dk/ternedal/modelrig/"
APP = PKG + "ui/AppUi.kt"
# Sources from outside the project would not be read above.
for gradle in ANDROID.rglob("*.gradle*"):
    if gradle.is_file():
        assert not re.search(r"\bsrcDirs?\b|\bincludeBuild\b", gradle.read_text(encoding="utf-8")), f"{gradle}: read its extra sources here too"


NAMES = re.compile(r"\b(CloudClient|CloudWords)\b")
CHAT = "CloudClient(key).chatStream(cModel, cloudHistory, registerCall = "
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
    (PKG + "net/CloudClient.kt", "class CloudClient(private val apiKey: String, ", 1),
    (PKG + "net/CloudClient.kt", "onDelta: dk.ternedal.modelrig.logic.CloudWords, ) {", 1),
    (PKG + "logic/CloudAnswer.kt", "class CloudWords( private val fallback: Boolean, ", 1),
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
    marks = re.findall(
        r"val onCloud: \(dk\.ternedal\.modelrig\.logic\.CloudAnswer\) -> Unit = \{ by -> turnCloud = by scope\.launch \{ "
        r"val cur = \(if \(shown\(\)\) messages\.getOrNull\((idx|i)\) else null\) \?: return@launch; "
        r"messages\[\1\] = cur\.copy\(cloud = by\) \} \}", re.sub(r"\s+", " ", app))
    if sorted(marks) != ["i", "idx"]:
        out.append("onCloud must put the mark on the bubble in send and retry")
    if app.count("turnCloud = by") != 2 or len(re.findall(r"db\.addReplyAndNote\([^\n]*, turnCloud\)", app)) != 2:
        out.append("the mark must be saved with the reply in send and retry")
    if app.count("r.cloud?.let { by -> messages[messages.lastIndex] = messages.last().copy(cloud = by) }") != 1:
        out.append("a reopened conversation must show the saved mark")
    stored = "turnCloud?.let { db.cloudReplyIsOnRig(%s, dk.ternedal.modelrig.net.ConversationClient.replyMessageId(userMessageId), reply, it) }"
    if [app.count(stored % cid) for cid in ("cid", "cidNow")] != [1, 1]:
        out.append("send and retry must keep the mark of an answer the rig stored as new")
    # Voice: the rig's closing line says who answered, and the turn is saved in two ways.
    flat = re.sub(r"\s+", " ", app)
    for part in (
        "onDone = { reply, m, cloud -> if (playbackStop.get()) return@voiceConverseStream usedModel = m "
        "val finalText = stripEmojis(reply.trim().ifEmpty { replyBuilder.toString() }) "
        "cloudReply = dk.ternedal.modelrig.logic.CloudAnswer.ofVoice(cloud, m, finalText)?.let { finalText to it }",
        "cloudReply?.let { (words, by) -> db.cloudReplyIsOnRig(turnConv, "
        "dk.ternedal.modelrig.net.ConversationClient.replyMessageId(voiceUserId), words, by) }",
        "db.addCompletedVoiceTurn(turnConv, transcriptText, finalReply, cloud = cloudReply?.second)",
    ):
        if flat.count(part) != 1:
            out.append(f"a spoken cloud answer must be marked where it is saved: {part[:60]}")
    if len(re.findall(r"\bcloudReply\b", flat)) != 4:
        out.append("cloudReply is set once and read in the two saves only")
    if app.count('cloud = c.source == "cloud" || c.cloudAnswered,') != 1:
        out.append("the conversation list must show that the cloud has answered")
    if app.count("val viaCloud = useCloud") != 2 or 'val viaCloud = mode == "cloud"' in app:
        out.append("a tool turn must use the plan it was sent with")
    if app.count("CloudAnswer.shown(m.cloud, m.error, m.text)?.let { add(it) }") != 1:
        out.append("the mark is not shown")
    if app.count("remaining, prop.confirmationId, decidedFor = toolDecisionSentFor, workingOn = toolInFlightFor,") != 1 or "Udløber om" in app:
        out.append("the card's line about time must come from ToolConfirmationPolicy")
    return out


found = problems(FILES)
assert not found, "\n".join(found)

CLOUD = "                            CloudClient(key).chatStream(cModel, cloudHistory, registerCall = hook, onDelta = fromCloud(false))\n"
assert FILES[APP].count(CLOUD) == 1
swapped = FILES[APP].replace("fromCloud(false)", "\0").replace("fromCloud(true)", "fromCloud(false)").replace("\0", "fromCloud(true)")
assert problems({**FILES, APP: swapped}), "not caught: choice and fallback swapped in all four"
MUTATIONS = {
    "a fifth request, unmarked": (CLOUD, CLOUD + CLOUD.replace("fromCloud(false)", "onDelta")),
    "a fifth request, marked": (CLOUD, CLOUD + CLOUD),
    "another key variable": (CLOUD, CLOUD + CLOUD.replace("(key)", "(otherKey)").replace("fromCloud(false)", "onDelta")),
    "over several lines": (CLOUD, CLOUD + "CloudClient(\n    key,\n)\n    .chatStream(\n        cModel, cloudHistory,\n        onDelta = onDelta,\n    )\n"),
    "a trailing lambda": (CLOUD, CLOUD + "CloudClient(key).chatStream(cModel, cloudHistory) { onDelta(it) }\n"),
    "a client in a variable": (CLOUD, CLOUD + "val c = CloudClient(key)\nc.chatStream(cModel, cloudHistory, onDelta = onDelta)\n"),
    "a mark thrown away": ("CloudWords(fallback, onCloud, onDelta)", "CloudWords(fallback, {}, onDelta)"),
    "a tool answer marked by the chosen source": ("CloudAnswer.ofTool(turn, cModel)?.let(onCloud)", "if (useCloud) onCloud(CloudAnswer(cModel, false))"),
    "the switch instead of the plan": ("val viaCloud = useCloud", 'val viaCloud = mode == "cloud"'),
    "a mark on error text": ("CloudAnswer.shown(m.cloud, m.error, m.text)", "CloudAnswer.shown(m.cloud, false, m.text)"),
    "a mark that is not saved": ("plan.note, turnCloud)", "plan.note)"),
    "a mark never handed to the save": ("turnCloud = by", ""),
    "a reopened answer without its mark": ("r.cloud?.let { by ->", "null?.let { by ->"),
    "an onCloud that never finds its bubble": ("(if (shown()) messages.getOrNull(idx) else null) ?: return@launch; messages[idx] = cur.copy(cloud", "(if (!shown()) messages.getOrNull(idx) else null) ?: return@launch; messages[idx] = cur.copy(cloud"),
    "a retry whose mark is lost at the next sync": ("db.cloudReplyIsOnRig(cidNow, ", "db.hasClientMessage(cidNow, "),
    "a spoken answer marked by the switch": ("ofVoice(cloud, m, finalText)", "ofVoice(voiceUsesCloud, m, finalText)"),
    "a recorded spoken answer without a mark": ("replyMessageId(voiceUserId), words, by)", "replyMessageId(voiceUserId), \"\", by)"),
    "an unrecorded spoken answer without a mark": ("finalReply, cloud = cloudReply?.second)", "finalReply)"),
    "a list that shows only where it began": (' || c.cloudAnswered,', ","),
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
    assert problems({**FILES, PKG + "net/New.kt": code}), f"not caught: {what}"
# A second use inside a file that defines a name, and the names in comments only.
for file in (PKG + "net/CloudClient.kt", PKG + "logic/CloudAnswer.kt"):
    assert problems({**FILES, file: FILES[file] + "\nfun again(k: String) = CloudClient(k)"}), f"not caught in {file}"
assert not problems({**FILES, PKG + "net/New.kt": "val text = 1"})

# The collection itself, on a project made for it.
with tempfile.TemporaryDirectory() as tmp:
    use = "val c = CloudClient(k)"
    read = [
        "app/src/main/java/dk/ternedal/modelrig/New.kt", "app/src/main/java/com/other/New.kt",
        "app/src/main/kotlin/New.kt", "app/src/main/java/Old.java", "app/src/a425f/java/New.kt",
        "app/src/debug/java/New.kt", "app/src/testing/java/New.kt", "app/src/main/java/dk/build/New.kt",
        "app/src/main/java/dk/test/New.kt", "newmodule/src/main/java/New.kt", "loose/New.kt",
    ]
    left_out = [
        "app/src/test/java/A.kt", "app/src/testDebug/java/A.kt", "app/src/androidTest/java/A.kt",
        "app/src/androidTestDebug/java/A.kt", "app/build/generated/A.kt", ".gradle/A.kt", "app/src/main/res/a.xml",
    ]
    for f in read + left_out:
        path = pathlib.Path(tmp, f)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(use, encoding="utf-8")
    seen = production_sources(pathlib.Path(tmp))
    assert sorted(seen) == sorted(read), f"collection: {sorted(set(seen) ^ set(read))}"
    for f in read:
        assert problems({**FILES, f + ".new": seen[f]}), f"not caught in {f}"
# On the real project: every package of main, and the build variant.
for part in (PKG, "app/src/a425f/"):
    assert any(f.startswith(part) for f in FILES), f"nothing read under {part}"

print(f"OK: 4 typed cloud requests and 2 tool turns; {len(MUTATIONS) + len(NEW_FILES) + 3} mutations caught; {len(FILES)} production files read")
