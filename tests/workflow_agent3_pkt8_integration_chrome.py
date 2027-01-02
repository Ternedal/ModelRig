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
# Functions whose numeric arguments become a shown gigabyte figure (#2656 review N1).
FIGURE_SINKS = ("fromRigBytes", "fromRigTelemetry", "Measured", "KalivNavRail", "ActiveModelCard",
                "LightShellActiveModelCard")
PROPERTY_PATH = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
NUMBER = re.compile(r"(?<![\w.])-?\d[\d_]*(?:\.\d+)?(?:[eE][-+]?\d+)?[LlFfDd]?\b")


def call_args(text: str, open_paren: int) -> str:
    """The argument text of the call whose "(" is at open_paren (balanced, strings skipped)."""
    depth, i = 0, open_paren
    while i < len(text):
        ch = text[i]
        if ch == '"':
            m = STRING.match(text, i)
            i = m.end() if m else i + 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return text[open_paren + 1:i]
        i += 1
    return text[open_paren + 1:]


def strip_blocks(text: str) -> str:
    """text without string literals and without {...} lambda bodies (a callback's own numbers)."""
    text = STRING.sub('""', text)
    out, depth = [], 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def top_level_args(args: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in args:
        if ch in "([<" :
            depth += 1
        elif ch in ")]>":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur)); cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def numeric_names(sources: dict[str, str]) -> set[str]:
    """Names bound to a number anywhere: (const) val/var, class properties, parameter defaults."""
    names = set()
    for text in sources.values():
        names |= {m.group(1) for m in re.finditer(r"\b(?:val|var)\s+(\w+)\s*(?::\s*[\w?]+)?\s*=\s*-?\.?\d", text)}
        names |= {m.group(1) for m in re.finditer(r"[(,]\s*(?:val\s+|var\s+)?(\w+)\s*:\s*[\w?]+\s*=\s*-?\.?\d", text)}
    return names


def figure_violations(name: str, text: str, constants: set[str]) -> list[str]:
    """A gigabyte figure may only come from a rig value: every argument to fromRig* is a plain
    property path (not a literal, a named literal, arithmetic, a call, or a name bound to a number,
    qualified or not), and no numeric value is handed to the composables and types that turn a
    value into a figure (numbers inside a callback's body or a Modifier are not such a value)."""
    found = []
    for m in re.finditer(r"\b(" + "|".join(FIGURE_SINKS) + r")\s*\(", text):
        before = text[max(0, m.start() - 80):m.start()]
        if (re.search(r"\bfun\s+(?:<[^>]*>\s*)?(?:[\w.<>?, ]+\.)?$", before)
                or re.search(r"\bclass\s+$", before)):
            continue  # a declaration (also an extension's), not a call
        args = call_args(text, m.end() - 1)
        sink = m.group(1)
        if sink.startswith("fromRig"):
            arg = re.sub(r"^\s*\w+\s*=(?!=)\s*", "", args).strip()  # a named argument's value
            if not PROPERTY_PATH.fullmatch(arg):
                found.append(f"{name}: {sink}({args.strip()}) is not a plain rig value")
            elif any(part in constants for part in arg.split(".")):
                found.append(f"{name}: {sink}({arg}) hands a name bound to a number to MeasuredGigabytes")
            continue
        for value in top_level_args(strip_blocks(args)):
            value = re.sub(r"^\w+\s*=(?!=)\s*", "", value)
            if value.startswith("Modifier") or value.startswith("::"):
                continue
            if NUMBER.search(re.sub(r"\d+(?:\.\d+)?\.(?:dp|sp|em)\b", "", value)):
                found.append(f"{name}: a numeric value handed to {sink}(...): {value}")
    return found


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
    constants = numeric_names(sources)
    for name, text in sources.items():
        found += figure_violations(name, text, constants)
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
    # 5. #2646 Opfølgning A: one lifecycle (ChatGPT 6439849536/6439908603/6440059147/6440338800).
    #    The rail's ankh comes from AnswerTurn.answering and the newest message. Exactly the
    #    answering requests run in it, after the binding check, preflight and marks: the tools
    #    turn and a confirmation's continuation (Codex 6439721799) in answerTurn.during; the chat
    #    request in OllamaClient's answering wrapper, passed by ChatRouter (local and cloud); the RAG request in
    #    DesktopRagTurn's. Each turn coroutine ends in catch (failure) and finally (busy); the
    #    rig's answer decides the card before anything is stored (P2-A3b). P2-A5: deterministic
    #    checks on whitespace-collapsed code (substrings, brace scanning), no backtracking
    #    patterns; the behaviour is KalivPresenceTest's.
    found += presence_violations(sources)
    marks = [n for n, t in sources.items() for _ in re.finditer(r"\bKalivPresenceMark\s*\(", t)]
    if sorted(marks) != ["KalivPkt8IntegrationChrome.kt", "KalivPresence.kt"]:
        found.append(f"KalivPresenceMark used outside the rail: {marks}")
    return found


def load() -> tuple[dict[str, str], str]:
    sources = {p.name: code_of(p) for p in sorted(DESKTOP.rglob("*.kt"))}
    return sources, code_of(TESTS / "KalivComputerUsePolicyTest.kt")


def collapse(text: str) -> str:
    """Code with every run of whitespace one space, around punctuation none: spacing never matters."""
    out = " ".join(text.split())
    for p in "(){}[],.=:;<>?!+-*/&|":
        out = out.replace(" " + p, p).replace(p + " ", p)
    return out


def enclosing_block_head(text: str, at: int) -> str:
    """The text just before the innermost unclosed { that contains position at (strings skipped)."""
    depth, i = 0, at - 1
    while i >= 0:
        ch = text[i]
        if ch == '"':
            j = text.rfind('"', 0, i)
            i = j - 1 if j >= 0 else -1
            continue
        if ch == "}":
            depth += 1
        elif ch == "{":
            if depth == 0:
                return text[max(0, i - 40):i]
            depth -= 1
        i -= 1
    return ""


def presence_violations(sources: dict[str, str]) -> list[str]:
    found = []
    app = collapse(sources.get("App.kt", ""))
    router = collapse(sources.get("ChatRouter.kt", ""))
    ollama = collapse(sources.get("OllamaClient.kt", ""))
    authority = collapse(sources.get("ConversationAuthority.kt", ""))
    presence = collapse(sources.get("KalivPresence.kt", ""))
    if "presence=messages.lastOrNull().let{kalivPresenceOf(answerTurn.answering,it?.role,it?.streaming==true,it?.text.orEmpty())}" not in app:
        found.append("the rail's presence is not derived from the answering request and the newest message")
    if app.count("AnswerTurn()") != 1:
        found.append("the answering lifecycle is not the one AnswerTurn")
    if ("synchronized(lock){active++;state.value=true}" not in presence
            or "finally{synchronized(lock){active--;state.value=active>0}}" not in presence):
        found.append("AnswerTurn does not change its count and state together under one lock")
    for call, n in ((".toolsChatStream(", 1), (".toolsConfirm(", 1)):
        hits = [i for i in range(len(app)) if app.startswith(call, i)]
        wrapped = [i for i in hits if enclosing_block_head(app, i).endswith("answerTurn.during")]
        if len(hits) != n or len(wrapped) != n:
            found.append(f"{call} {len(wrapped)} of {len(hits)} calls in answerTurn.during (expected {n})")
    if app.count("answering={answerTurn.during(it)}") != 2:
        found.append("the chat and RAG turns are not given answerTurn.during as their answering wrapper")
    if ("val record=if(t==Target.LOCAL)localRecordNow()else null client.chatStream(model,messagesFor(t,messages),record=record,answering=answering,onPerson=if(t==Target.LOCAL)onPerson else{_->})" not in router
            or "requireLocalModel(model)answering{streamAnswer(model,messages,record,onPerson,onDelta)}" not in ollama
            or "private fun streamAnswer(" not in ollama):
        found.append("chat answering lifecycle must be passed after rig preflight and entered only after local model proof")
    if "if(!stillWritable())throw ConversationGoneException(fromRig=false)answering{client.chatStream(" not in authority:
        found.append("DesktopRagTurn's answering wrapper is not exactly around the request, after the marks")
    ending = ("}catch(e:Exception){if(e is kotlinx.coroutines.CancellationException)throw e endTurnAfterFailure(",
              # The chat and tool turns also end their answer's updates (N11 on #2668); the card has none.
              (")}finally{streamed.end()busy=false}", ")}finally{toolTurn.end()busy=false}", ")}finally{busy=false}"))
    ended = []
    at = app.find(ending[0])
    while at >= 0:
        close = app.find(")", at + len(ending[0]))
        ended += [e for e in ending[1] if close >= 0 and app.startswith(e, close)]
        at = app.find(ending[0], at + 1)
    if sorted(ended) != sorted(ending[1]):
        found.append(f"{len(ended)} of 3 turns end in catch (failure) and finally (own updates, busy)")
    # P2-A3b: the card follows the rig's answer before any save of the same branch.
    first = app.find("pendingCard=turn")
    if first < 0 or app.find("QUEUED_BEFORE_CARD_TEXT", app.rfind("val queued=turn.mediaJobRefs()", 0, first)) < first:
        found.append("the first card is not set before its media is saved")
    timers = app.find("TimerConfirmLine.deliver(")
    if timers < 0 or not (0 <= app.find("pendingCard=next") < timers and 0 <= app.find("pendingCard=null", app.find("pendingCard=next")) < timers):
        found.append("a confirmation's card is not decided before its timer line is saved")
    released = app.find("val jobs=failure.jobs")
    if released < 0 or app.find("pendingCard=null", released) > app.find("messages.add(", released):
        found.append("a card the rig no longer holds is not released before its line is saved")
    return found


def without_busy_after(sources: dict[str, str], anchor: str) -> dict[str, str]:
    """The first `busy = false` after anchor in App.kt removed (comments are not in sources)."""
    app = sources["App.kt"]
    at = app.index("busy = false", app.index(anchor))
    return dict(sources, **{"App.kt": app[:at] + app[at + len("busy = false"):]})


def first_card_after_save(sources: dict[str, str]) -> dict[str, str]:
    """The first card's media saved before the card is set (the order before ChatGPT 6440338800)."""
    app = sources["App.kt"]
    store = app.index("if (queued.isNotEmpty()) withContext(Dispatchers.IO) {")
    end = app.index("}", app.index("encodeRefs(queued))", store)) + 1
    state = app.rindex("pendingCardError = null", 0, store)
    return dict(sources, **{"App.kt": app[:state] + app[store:end] + "\n" + app[state:store] + app[end:]})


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
    # ChatGPT review 6436131335 (N1): the same figure spelled other ways
    "a literal through a named argument": mutate(sources, "KalivSidebarStatusPolicy.kt",
                                                 "MeasuredGigabytes.fromRigTelemetry(telemetry.usedGb)",
                                                 "MeasuredGigabytes.fromRigTelemetry(gigabytes = 24.0)"),
    "a literal through a named argument (bytes)": mutate(sources, "App.kt", "MeasuredGigabytes.fromRigBytes(m.sizeVramBytes)",
                                                         "MeasuredGigabytes.fromRigBytes(bytes = 24_000_000_000L)"),
    "arithmetic on a literal": mutate(sources, "App.kt", "MeasuredGigabytes.fromRigBytes(m.sizeBytes)",
                                      "MeasuredGigabytes.fromRigBytes(0L + 8_400_000_000)"),
    "a numeric constant": mutate(mutate(sources, "KalivTelemetryText.kt", 'internal const val VRAM_NOT_MEASURED',
                                        'internal const val FAKE_USED = 24.0\ninternal const val VRAM_NOT_MEASURED'),
                                 "KalivSidebarStatusPolicy.kt", "MeasuredGigabytes.fromRigTelemetry(telemetry.usedGb)",
                                 "MeasuredGigabytes.fromRigTelemetry(FAKE_USED)"),
    "invented telemetry for the VRAM meter": mutate(sources, "App.kt", "        KalivBackdrop(motion,",
                                                     "        presentVram(KalivVramTelemetry.Measured(usedGb = 8.4, totalGb = 12.0))\n"
                                                     "        KalivBackdrop(motion,"),
    # ChatGPT review 6437695152 (non-blocking): qualified constants, class properties, defaults
    "a qualified constant": mutate(mutate(sources, "KalivTelemetryText.kt", "internal const val VRAM_NOT_MEASURED",
                                          "internal object FakeRig { const val USED = 24.0 }\ninternal const val VRAM_NOT_MEASURED"),
                                   "KalivSidebarStatusPolicy.kt", "MeasuredGigabytes.fromRigTelemetry(telemetry.usedGb)",
                                   "MeasuredGigabytes.fromRigTelemetry(FakeRig.USED)"),
    "a class property": mutate(mutate(sources, "KalivTelemetryText.kt", "internal const val VRAM_NOT_MEASURED",
                                      "internal class Fake { private val used = 24.0\n fun shown() = MeasuredGigabytes.fromRigTelemetry(used) }\n"
                                      "internal const val VRAM_NOT_MEASURED"),
                               "KalivTelemetryText.kt", "x", "x"),
    "a default parameter": mutate(sources, "KalivTelemetryText.kt", "internal const val VRAM_NOT_MEASURED",
                                  "internal fun fakeVram(shownGb: Double = 24.0) = MeasuredGigabytes.fromRigTelemetry(shownGb)\n"
                                  "internal const val VRAM_NOT_MEASURED"),
    # Codex 6439721799, ChatGPT 6439849536, 6439908603 and 6440059147 on #2658: one lifecycle
    "presence from busy (shows a turn before admission)": mutate(sources, "App.kt", "kalivPresenceOf(answerTurn.answering, it?.role", "kalivPresenceOf(busy, it?.role"),
    "presence fixed in the rail": mutate(sources, "App.kt",
                                         "presence = messages.lastOrNull().let { kalivPresenceOf(answerTurn.answering, it?.role, it?.streaming == true, it?.text.orEmpty()) },",
                                         "presence = KalivPresence.Thinking,"),
    "a confirmation's continuation outside the lifecycle": mutate(sources, "App.kt", """                                answerTurn.during {
                                    ToolsClient(""", """                                run {
                                    ToolsClient("""),
    "a second lifecycle": mutate(sources, "App.kt", "        val answerTurn = remember { AnswerTurn() }\n",
                                 "        val answerTurn = remember { AnswerTurn() }\n        val otherTurn = remember { AnswerTurn() }\n"),
    "the chat turn without the answering wrapper": mutate(sources, "App.kt", """                                    answering = { answerTurn.during(it) },
                                ) { src, delta ->""", """                                ) { src, delta ->"""),
    "the rig preflight no longer before the answer request": mutate(sources, "ChatRouter.kt", """val record = if (t == Target.LOCAL) localRecordNow() else null
                client.chatStream(model, messagesFor(t, messages), record = record, answering = answering,""", """client.chatStream(model, messagesFor(t, messages), record = localRecordNow(), answering = answering,"""),
    "the local model proof inside the answering phase": mutate(sources, "OllamaClient.kt", """        requireLocalModel(model)
        answering { streamAnswer(model, messages, record, onPerson, onDelta) }""", """        answering { requireLocalModel(model); streamAnswer(model, messages, record, onPerson, onDelta) }"""),
    "the chat request without the answering wrapper": mutate(sources, "OllamaClient.kt",
        "answering { streamAnswer(model, messages, record, onPerson, onDelta) }", "streamAnswer(model, messages, record, onPerson, onDelta)"),
    "the RAG mark inside the answering phase": mutate(sources, "ConversationAuthority.kt", """        if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        answering { client.chatStream(""", """        answering { if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        client.chatStream("""),
    # N-A5: a valid Kotlin spelling with a space before the call's parenthesis is no way around it
    "a spaced continuation outside the lifecycle": mutate(mutate(sources, "App.kt", """                                answerTurn.during {
                                    ToolsClient(""", """                                run {
                                    ToolsClient("""), "App.kt", ").toolsConfirm(id, approve,", ").toolsConfirm (id, approve,"),
    "a turn without its failure catch": mutate(sources, "App.kt", "endTurnAfterFailure(assistantIdx, e)", "Unit"),
    "a chat turn not ended in finally": mutate(sources, "App.kt", "streamed.end() \n", "\n"),
    "a turn without busy in finally": without_busy_after(sources, "endTurnAfterFailure(assistantIdx, e)"),
    # ChatGPT 6440338800: the card before the save (P2-A3b), one lock (P2-A4)
    "the first card set after its media is saved": first_card_after_save(sources),
    # U1-S3f-2 (#2663 rev. 1): the released card also lets go of its record (cardChain.release()).
    "a released card kept until its line is saved": mutate(sources, "App.kt", """                                pendingCard = null
                                pendingCardTurnConfig = null
                                cardChain.release()
                                pendingCardError = null
                                pendingCardJobs = emptyList()
                                messages.add(UiMessage("assistant", text, mediaJobs = jobs, source = toolsReplySource()))""",
                                """                                messages.add(UiMessage("assistant", text, mediaJobs = jobs, source = toolsReplySource()))
                                pendingCard = null
                                pendingCardTurnConfig = null
                                cardChain.release()
                                pendingCardError = null
                                pendingCardJobs = emptyList()"""),
    "a timer line saved before the card is decided": mutate(sources, "App.kt", "val timerActions = next.clientActions()",
                                                            "val timerActions = next.clientActions(); TimerConfirmLine.deliver(early)"),
    "AnswerTurn's state set outside its lock": mutate(sources, "KalivPresence.kt",
                                                      "synchronized(lock) { active++; state.value = true }",
                                                      "synchronized(lock) { active++ }; state.value = true"),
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
# Benign changes the guard must accept (ChatGPT review 6437695152: false positives).
accepted = {
    "an extension declaration named like a factory": mutate(
        sources, "KalivTelemetryText.kt", "internal const val VRAM_NOT_MEASURED",
        "internal fun String.fromRigBytes(bytes: Long): String = this + bytes\ninternal const val VRAM_NOT_MEASURED"),
    "a number inside a callback handed to the rail": mutate(
        sources, "App.kt", "onAudit = { showAudit = true },", "onAudit = { showAudit = 1 > 0 },"),
}
for name, mutated in accepted.items():
    extra = sorted(set(violations(mutated, policy_test)) - set(failed))
    print(f"  {'PASS' if not extra else 'FAIL'}: benign change accepted: {name}" + (f" -> {extra}" if extra else ""))
    if extra:
        regressions.append(f"benign change refused: {name}")
weakened = policy_test.replace("assertFalse(presentation.showApproval)", "")
refused = bool(violations(sources, weakened))
print(f"  {'PASS' if refused else 'FAIL'}: regression case refused: Kotlin policy test weakened")
if not refused:
    regressions.append("Kotlin policy test weakened")

if failed or regressions:
    raise SystemExit("Agent 3 pkt. 8 integration chrome failed: " + "; ".join(failed + regressions))
print(f"\nAgent 3 pkt. 8 integration chrome: source checks clean, {len(cases) + 1} regression cases refused, "
      f"{len(accepted)} benign changes accepted")
