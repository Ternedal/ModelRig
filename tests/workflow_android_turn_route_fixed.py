#!/usr/bin/env python3
"""A turn on Android goes where it was sent.

The route is planned from the rig/cloud switch when Send or Retry is pressed (TurnRouter).
Whatever the coroutine does later must use that plan. Both tool branches read the switch
again when the request was built, so a switch in between sent a turn planned for the rig,
with its history, on to the cloud model.

AppUi.kt is not run here: this reads the two handlers and refuses a second look at the
switch once they have suspended. Each rule is checked against a mutation of the file.
"""
from __future__ import annotations

import re
from pathlib import Path

APP_UI = Path(__file__).resolve().parents[1] / "android/app/src/main/java/dk/ternedal/modelrig/ui/AppUi.kt"
HANDLERS = {
    "send": "    val onSend: () -> Unit = onSend@{\n",
    "retry": "    val retry: (Int) -> Unit = retry@{ i ->\n",
}
PLAN = "TurnRouter.plan(TurnInput(mode, toolsMode, ragMode, store.cloudKey != null, allowRagCloud))"
VIA_CLOUD = "val viaCloud = useCloud"


def code(text: str) -> str:
    """Without line comments; string literals keep their place but lose their words."""
    text = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', text)
    return re.sub(r"//[^\n]*", "", text)


def problems(source: str) -> list[str]:
    found = []
    for name, start in HANDLERS.items():
        if source.count(start) != 1:
            found.append(f"{name}: handler not found once")
            continue
        body = source[source.index(start) + len(start):]
        body = code(body[: body.index("\n    }\n")])
        before, launch, after = body.partition("\n        scope.launch {\n")
        if not launch:
            found.append(f"{name}: no coroutine found")
            continue
        if before.count(PLAN) != 1 or "val useCloud = turnPlan.useCloud" not in before:
            found.append(f"{name}: the route is not planned before the coroutine")
        for switch in ("mode", "store.chatMode", "toolsMode", "ragMode"):
            if re.search(rf"(?<![\w.]){re.escape(switch)}\b(?!\s*=[^=])", after):
                found.append(f"{name}: {switch} is read after the turn was sent")
        if after.count(VIA_CLOUD) != 1 or len(re.findall(r"\bval viaCloud\b", after)) != 1:
            found.append(f"{name}: the tool turn does not follow the plan")
    return found


def main() -> None:
    source = APP_UI.read_text(encoding="utf-8")
    assert problems(source) == [], problems(source)

    line = "val viaCloud = useCloud // as sent: a later switch cannot redirect the turn"
    assert source.count(line) == 2
    first = source.index(line)
    second = source.index(line, first + 1)

    def at(index: int, new: str) -> str:
        return source[:index] + new + source[index + len(line):]

    mutations = {
        "send reads the switch late": at(first, 'val viaCloud = mode == "cloud"'),
        "retry reads the switch late": at(second, 'val viaCloud = mode == "cloud"'),
        "send reads the stored switch": at(first, 'val viaCloud = store.chatMode == "cloud"'),
        "retry plans again": at(second, "val viaCloud = " + PLAN + ".useCloud"),
        "send looks at the switch beside the plan": at(first, line.split(" //")[0] + ' || mode == "cloud"'),
        "retry is always local": at(second, "val viaCloud = false"),
    }
    for name, mutated in mutations.items():
        assert mutated != source and problems(mutated), f"not caught: {name}"
    print(f"android turn route: send and retry follow the plan; {len(mutations)} mutations caught")


if __name__ == "__main__":
    main()
