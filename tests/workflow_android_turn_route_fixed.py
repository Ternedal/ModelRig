#!/usr/bin/env python3
"""A turn on Android goes where it was sent.

The route is planned from the rig/cloud switch when Send or Retry is pressed (TurnRouter).
Whatever the coroutine does later must use that plan. Both tool branches read the switch
again when the request was built, so a switch in between sent a turn planned for the rig,
with its history, on to the cloud model.

AppUi.kt is not run here: this reads the two handlers as tokens, so line breaks and spacing do
not matter. Once a handler has suspended, the names of the switch may not be mentioned at all,
and the names that carry the plan are declared once as a val, with exactly the value written
below, and used only in the expressions listed here. Each rule is checked against a mutation of the file. Not covered: a function defined outside the
handlers that reads the switch for them.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "support"))
from source_code import code_of, strip_comments  # noqa: E402

APP_UI = ROOT / "android/app/src/main/java/dk/ternedal/modelrig/ui/AppUi.kt"
HANDLERS = {
    "send": "    val onSend: () -> Unit = onSend@{\n",
    "retry": "    val retry: (Int) -> Unit = retry@{ i ->\n",
}
# The switch, where it is stored, and the planner: read once, before the coroutine.
SWITCH = ("mode", "chatMode", "toolsMode", "ragMode", "TurnRouter", "TurnInput")
PLANNED = {
    "turnPlan": "TurnRouter.plan(TurnInput(mode, toolsMode, ragMode, store.cloudKey != null, allowRagCloud))",
    "useCloud": "turnPlan.useCloud",
    "useRag": "turnPlan.useRag",
    "useTools": "turnPlan.useTools",
    "toolsWithRag": "turnPlan.toolsWithRag",
    "viaCloud": "useCloud",
}
# What a tool turn sends to the cloud model, only when its plan says so.
SENT = (
    'cloudBaseUrl = if (viaCloud) "https://ollama.com" else null,',
    "cloudKey = if (viaCloud) store.cloudKey else null,",
)
# Every other place a handler may use the planned names: they are only read there, once each. A
# later assignment, a parameter or a loop variable of the same name is not on the list.
READS = (
    "dk.ternedal.modelrig.logic.TurnMessages.of(store, useCloud, convo)",
    "when { useTools -> {",
    "useRag -> dk.ternedal.modelrig.logic.RecordedRigTurn.rag(",
    "} useCloud -> {",
    "turnPlan, turnStop,",
    "stop = turnStop, viaCloud = viaCloud,",
    "model = if (viaCloud) cModel else rigModel, binding",
    "model = if (viaCloud) cModel else rigModel,",
    "rag = toolsWithRag, ragSource = if (toolsWithRag) srcFilter else null,",
    # U4: what the model is told of where it runs follows the route it was sent on.
    "system = if (viaCloud) dk.ternedal.modelrig.logic.KalivPersona.forCloud(sys) else sys,",
    *SENT,
)
ONLY = {
    "send": (
        "if (useRag) null else taken.image",
        'source = if (useCloud) "cloud" else if (useRag) "rag" else "rig",',
        "model = if (useCloud) cModel else rigModel,",
        "if (err == null && !useTools && !useRag && (useCloud || didFallback)) {",
    ),
    "retry": ("if (err == null && !useTools && !useRag && (useCloud || retryFellBack)) {",),
}
TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"|`[^`\n]+`|\w+|\n|&&|\|\||\?:|\?\.|->|[=!<>]=|\S')


def tokens(text: str) -> list[str]:
    return [t.strip("`") for t in TOKEN.findall(text)]


def spelled(text: str) -> str:
    """The tokens with one space between, without line breaks."""
    return " " + " ".join(t for t in tokens(text) if t != "\n") + " "


def values(body: list[str], name: str) -> list[str]:
    """What each declaration of, or assignment to, [name] gives it, to the end of the expression."""
    out = []
    for k, t in enumerate(body):
        if t != name or k == 0 or body[k - 1] not in ("val", "var"):
            continue
        rest = body[k + 1:]
        if rest[:1] == [":"]:  # a stated type
            rest = rest[rest.index("="):]
        if rest[:1] != ["="]:
            out.append("?")
            continue
        value, depth = [], 0
        for n, x in enumerate(rest[1:], 1):
            if x == "\n" and depth == 0 and value:
                nxt = next((y for y in rest[n:] if y != "\n"), "}")
                # A line that starts like this goes on with the expression above it.
                if re.fullmatch(r"\w+|[}@]", nxt) and nxt not in ("as", "else"):
                    break
                continue
            if x == ";" and depth == 0:
                break
            depth += {"(": 1, "{": 1, "[": 1, ")": -1, "}": -1, "]": -1}.get(x, 0)
            if x != "\n":
                value.append(x)
        out.append(" ".join(value))
    return out


def problems(source: str) -> list[str]:
    source = strip_comments(source, ".kt")
    found = []
    for name, start in HANDLERS.items():
        if source.count(start) != 1:
            found.append(f"{name}: handler not found once")
            continue
        body = source[source.index(start) + len(start):]
        body = body[: body.index("\n    }\n")]
        before, launch, after = body.partition("\n        scope.launch {\n")
        if not launch:
            found.append(f"{name}: no coroutine found")
            continue
        for switch in SWITCH:
            # On the text, so that a string template counts too.
            if re.search(rf"\b{switch}\b", after):
                found.append(f"{name}: {switch} is mentioned after the turn was sent")
            if len(re.findall(rf"\b{switch}\b", before)) != len(re.findall(rf"\b{switch}\b", PLANNED["turnPlan"])):
                found.append(f"{name}: {switch} is read outside the plan")
        all_tokens = tokens(body)
        for value, planned in PLANNED.items():
            if values(all_tokens, value) != [" ".join(tokens(planned))]:
                found.append(f"{name}: {value} is not the plan's: {values(all_tokens, value)}")
            if re.search(rf"\bva[lr]\s*\([^)]*\b{value}\b", body):
                found.append(f"{name}: {value} is declared a second way")
        for value in ("turnPlan", "useCloud"):
            if value not in tokens(before):
                found.append(f"{name}: {value} is not fixed before the coroutine")
        rest = spelled(body)
        for value, planned in PLANNED.items():
            line = spelled(f"val {value} = {planned}")  # val: it cannot be given another value later
            if rest.count(line) != 1:
                found.append(f"{name}: {value} is not declared once as a val of the plan")
            rest = rest.replace(line, "  ")
        for read in READS + ONLY[name]:
            if rest.count(spelled(read)) != 1:
                found.append(f"{name}: expected once: {read}")
            rest = rest.replace(spelled(read), "  ", 1)
        for m in re.finditer(r"\b(" + "|".join(PLANNED) + r")\b", rest):
            found.append(f"{name}: {m[1]} is used outside the list: {rest[max(0, m.start() - 40):m.end() + 40]}")
    return found


def main() -> None:
    source = APP_UI.read_text(encoding="utf-8")
    assert problems(source) == [], problems(source)
    assert problems(code_of(APP_UI)) == []

    line = "val viaCloud = useCloud // as sent: a later switch cannot redirect the turn"
    assert source.count(line) == 2
    first = source.index(line)
    second = source.index(line, first + 1)

    def at(index: int, new: str) -> str:
        return source[:index] + new + source[index + len(line):]

    # A harmless-looking read beside the line, and a value that only starts like the plan's.
    reads = {
        "plainly": "store.chatMode",
        "over two lines": "store\n                                .chatMode",
        "with spaces": "store . chatMode",
        "around a comment": "store/* the switch */.chatMode",
        "in backticks": "store.`chatMode`",
        "through let": "store.let { it.chatMode }",
        "null-safe": "store?.chatMode",
        "in a string template": '"${store.chatMode}"',
        "of the state": "mode",
        "of the state, in a template": '"$mode"',
        "of the tools switch": "toolsMode",
    }
    tails = {
        "or": " || late", "and": " && late", "or, on the next line": "\n    || late",
        "and, after a blank line": "\n\n    && late", "or, on the line above": " ||\n    late",
        "infix": " or late", "a comparison": " == late", "a call": ".not()", "a call on the next line": "\n    .not()",
        "elvis": " ?: late", "after a comment": " /* c */ || late", "xor": ".xor(late)",
    }
    mutations = {
        "send reads the switch late": at(first, 'val viaCloud = mode == "cloud"'),
        "retry reads the switch late": at(second, 'val viaCloud = mode == "cloud"'),
        "send reads the stored switch": at(first, 'val viaCloud = store.chatMode == "cloud"'),
        "retry plans again": at(second, "val viaCloud = " + PLANNED["turnPlan"] + ".useCloud"),
        "send looks at the switch beside the plan": at(first, line.split(" //")[0] + ' || mode == "cloud"'),
        "retry is always local": at(second, "val viaCloud = false"),
        "send negates the plan": at(first, "val viaCloud = !useCloud"),
        "send declares it again": at(first, "val viaCloud = useCloud\n    run { val viaCloud = late }"),
        "send destructures it": at(first, "val viaCloud = useCloud\n    val (viaCloud, x) = late"),
        "a stated type hides nothing": at(first, "val viaCloud: Boolean = useCloud || late"),
        "the key without the plan": source.replace("cloudKey = if (viaCloud) store.cloudKey else null", "cloudKey = store.cloudKey", 1),
        "useCloud changed at the plan": source.replace("val useCloud = turnPlan.useCloud", "val useCloud = turnPlan.useCloud || late", 1),
    }
    for where, index in (("send", first), ("retry", second)):
        for how, read in reads.items():
            mutations[f"{where} reads the switch {how}"] = at(index, f"val viaCloud = useCloud\n    log({read})")
        for how, tail in tails.items():
            mutations[f"{where}: {how}"] = at(index, "val viaCloud = useCloud" + tail)
    # Each planned name, in each handler: a var changed later, and the same name for something else.
    starts = {where: source.index(start) for where, start in HANDLERS.items()}
    for where, begin in starts.items():
        for value, planned in PLANNED.items():
            decl = f"val {value} = {planned}"
            k = source.index(decl, begin)
            put = lambda new: source[:k] + new + source[k + len(decl):]
            for how, new in {
                "a var": f"var {value} = {planned}",
                "a var changed later": f"var {value} = {planned}\n    {value} = late",
                "a var changed on two lines": f"var {value} = {planned}\n    {value}\n        = late",
                "a var changed in a lambda": f"var {value} = {planned}\n    run {{ {value} = late }}",
                "changed through this": f"var {value} = {planned}\n    this.{value} = late",
                "a typed var changed later": f"var {value}: Boolean = {planned}; {value} = late",
                "a delegate": f"val {value} by late",
                "a lambda parameter": decl + f"\n    late.let {{ {value} -> use({value}) }}",
                "a typed lambda parameter": decl + f"\n    val f = {{ {value}: Boolean -> use(1) }}",
                "a loop variable": decl + f"\n    for ({value} in late) use(1)",
                "a function parameter": decl + f"\n    fun f({value}: Boolean) = 1",
                "a destructured value": decl + f"\n    val (a, {value}) = late",
                "a reference": decl + f"\n    use(::{value})",
                "in backticks": decl + f"\n    `{value}` = late",
            }.items():
                mutations[f"{where}: {value} as {how}"] = put(new)
    for name, mutated in mutations.items():
        assert mutated != source and problems(mutated), f"not caught: {name}"
    # The same meaning, laid out differently, is accepted.
    for same in ("val viaCloud=useCloud", "val viaCloud =\n    useCloud", "val viaCloud = useCloud;", "val viaCloud = useCloud // mode"):
        assert problems(at(first, same)) == [], (same, problems(at(first, same)))
    print(f"android turn route: send and retry follow the plan; {len(mutations)} mutations caught")


if __name__ == "__main__":
    main()
