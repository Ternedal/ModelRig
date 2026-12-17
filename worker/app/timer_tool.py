"""#2166 option A: ``set_timer`` -- the rig proposes, the client's own OS rings.

The rig never schedules anything. The tool is a WRITE so ToolGate shows the
confirmation card (an ASR mishearing never starts a timer by itself); once the
human approves, the run validates the arguments again and returns a
*client action*: a one-line JSON reference that ``main_impl`` lifts into the
turn result as ``client_actions``. The device that receives it sets the alarm
with its own OS and reports, in its own UI, whether that worked.

Honesty: the rig cannot know whether the device accepted the alarm, so the
text handed to the model forbids it from saying the timer is set or will ring.
The client says that, after its OS answered.

Contract ``kaliv-client-action/timer/v1`` (first line of the result)::

    {"schema": "kaliv-client-action/timer/v1", "kind": "timer",
     "action_id": "<32 lowercase hex>", "duration_s": 1..86400,
     "label": "<0..60 chars, no control characters>"}

``action_id`` is minted per execution. ToolGate consumes a confirmation once,
so a replayed confirm cannot mint a second action; the client additionally
refuses an ``action_id`` it has already acted on.

Gate: ``KALIV_TIMER_TOOL_ENABLED=1`` (literal). Default off: no tool, no
system rule, nothing in the turn.

The answer text is not the model's (#2535 review P2.1): whenever a turn carries
a timer action, ``main_impl`` replaces the model's prose with
:func:`honest_answer`, which never says the timer is set. A prompt rule alone
is not enforcement.

Where the label goes: the process log never carries it (only the duration).
The ToolGate **audit database** records every proposal with its arguments, so
the label is stored there, like any other tool argument, under the audit DB's
own retention and access rules.

Label rules: at most 60 characters after whitespace is collapsed; no control,
format (bidi overrides such as U+202E, zero-width characters), line/paragraph
separator, surrogate, private-use or unassigned code points -- the card must
read the same as what is stored.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import unicodedata
import uuid
from typing import Any

from .tools import Tool

_logger = logging.getLogger(__name__)

TOOL_NAME = "set_timer"
TIMER_TOOL_FLAG = "KALIV_TIMER_TOOL_ENABLED"
SCHEMA = "kaliv-client-action/timer/v1"
MIN_SECONDS = 1
MAX_SECONDS = 24 * 60 * 60
MAX_LABEL = 60
_ALLOWED_ARGS = {"duration_seconds", "label"}
_ACTION_ID = re.compile(r"[0-9a-f]{32}")


def timer_tool_enabled() -> bool:
    """Exactly ``1`` opts in; anything else is off (``activation_readiness`` reads this literal)."""
    return os.getenv(TIMER_TOOL_FLAG, "").strip() == "1"


class TimerArgsInvalid(ValueError):
    """The model's arguments are not a valid timer. Carries argument names only."""


_BAD_CATEGORIES = {"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"}


def label_chars_ok(label: str) -> bool:
    """No control, format (bidi/zero-width), separator, surrogate, private or unassigned code point."""
    return all(unicodedata.category(c) not in _BAD_CATEGORIES for c in label)


def validate_args(args: object) -> dict:
    """``{"duration_s": int, "label": str}`` or TimerArgsInvalid.

    A bool is not a number here (``True`` would otherwise be one second), a
    float must be whole, a numeric string is refused: the model must send the
    integer it means.
    """
    if not isinstance(args, dict):
        raise TimerArgsInvalid("argumenterne skal være et objekt")
    unknown = sorted(k for k in args if k not in _ALLOWED_ARGS)
    if unknown:
        names = [k if isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_]{1,32}", k) else "?" for k in unknown]
        raise TimerArgsInvalid("ukendte argumenter: " + ", ".join(names))
    raw = args.get("duration_seconds")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise TimerArgsInvalid("duration_seconds skal være et heltal")
    if isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")) or not raw.is_integer():
            raise TimerArgsInvalid("duration_seconds skal være et heltal")
        raw = int(raw)
    if not MIN_SECONDS <= raw <= MAX_SECONDS:
        raise TimerArgsInvalid(f"duration_seconds skal være mellem {MIN_SECONDS} og {MAX_SECONDS}")
    label = args.get("label", "")
    if label is None:
        label = ""
    if not isinstance(label, str):
        raise TimerArgsInvalid("label skal være tekst")
    label = " ".join(label.split())  # collapses newlines/tabs and Unicode spaces
    if not label_chars_ok(label):
        raise TimerArgsInvalid("label indeholder styre- eller formattegn")
    if len(label) > MAX_LABEL:
        raise TimerArgsInvalid(f"label må højst være {MAX_LABEL} tegn")
    return {"duration_s": int(raw), "label": label}


def honest_answer(actions: list[dict]) -> str:
    """The turn's answer when it carries timer actions: fixed, and never "sat"."""
    if len(actions) == 1:
        a = actions[0]
        label = f" («{a['label']}»)" if a.get("label") else ""
        return (f"Jeg har bedt din enhed sætte en timer på {human_duration(a['duration_s'])}{label}. "
                "Enheden viser selv, om den blev sat.")
    return (f"Jeg har bedt din enhed sætte {len(actions)} timere. "
            "Enheden viser selv, om de blev sat.")


def human_duration(seconds: int) -> str:
    """Danish, exact: "1 time 5 minutter 3 sekunder" -- never rounded on a card."""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    parts = []
    if h:
        parts.append(f"{h} time" if h == 1 else f"{h} timer")
    if m:
        parts.append(f"{m} minut" if m == 1 else f"{m} minutter")
    if s:
        parts.append(f"{s} sekund" if s == 1 else f"{s} sekunder")
    return " ".join(parts) or "0 sekunder"


def _run_set_timer(args: dict) -> str:
    try:
        clean = validate_args(args)
    except TimerArgsInvalid as mistake:
        _logger.info("timer_tool=refused code=invalid_arguments")
        return (f"Riggen afviste kaldet (invalid_arguments): {mistake}. Der blev ikke sat nogen timer. "
                f"Kald {TOOL_NAME} igen med duration_seconds som heltal i sekunder.")
    action = {"schema": SCHEMA, "kind": "timer", "action_id": uuid.uuid4().hex,
              "duration_s": clean["duration_s"], "label": clean["label"]}
    _logger.info("timer_tool=client_action duration_s=%d", clean["duration_s"])  # never the label
    return (json.dumps(action, ensure_ascii=False, separators=(",", ":")) + "\n"
            f"Timeren på {human_duration(clean['duration_s'])} er sendt til brugerens enhed, som selv "
            "sætter den og viser, om det lykkedes. Sig at du har bedt enheden sætte den. Påstå ikke, "
            "at den er sat, eller at den vil ringe — det kan kun enheden vide.")


@dataclasses.dataclass(frozen=True)
class TimerTool(Tool):
    """A WRITE whose card says exactly what will be asked of the device."""

    def human_summary(self, args: dict) -> str:  # type: ignore[override]
        try:
            clean = validate_args(args)
        except TimerArgsInvalid:
            return ("Kaliv foreslog en timer med ugyldige værdier. Den bliver afvist, også hvis du "
                    "godkender; intet sættes.")
        label = f" («{clean['label']}»)" if clean["label"] else ""
        return (f"Kaliv vil bede denne enhed sætte en timer på {human_duration(clean['duration_s'])}"
                f"{label}. Enheden ringer selv; riggen planlægger intet.")


def _receipt_set_timer(result: str) -> "str | None":
    """A valid timer is answered from its client action; this covers the refused one."""
    if result.startswith("Riggen afviste kaldet") and "Der blev ikke sat nogen timer." in result:
        return "Der blev ikke sat nogen timer."
    return None


SET_TIMER_CAPABILITY = TimerTool(
    name=TOOL_NAME,
    risk="write",
    receipt=_receipt_set_timer,
    impact="write",
    idempotent=False,  # two approvals are two timers; the client dedupes on action_id
    schedulable=False,
    unschedulable_because="en timer sættes på den enhed, du taler med, mens du er der",
    network="none",
    sensitivity="private",
    description=(
        "Set a countdown timer on the user's device (Danish: 'sæt en timer', 'æggeur'). "
        "Give the duration in whole seconds (5 minutes = 300). The device sets and rings the "
        "timer itself. Never say the timer is set or will ring; say you asked the device."
    ),
    params={
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "duration_seconds": {"type": "integer", "minimum": MIN_SECONDS, "maximum": MAX_SECONDS,
                                 "description": "whole seconds, 1 to 86400"},
            "label": {"type": "string", "maxLength": MAX_LABEL,
                      "description": "optional short label, e.g. 'pasta'; leave out if none was said"},
        },
        "required": ["duration_seconds"],
    },
)

SYSTEM_RULE = (
    "When the user asks for a timer or a countdown (Danish: 'sæt en timer', 'tag tid', "
    "'æggeur'), call set_timer with the duration in whole seconds. The user's device sets it; "
    "never claim it is set or ringing."
)


def system_rule_if_registered() -> str | None:
    from . import tools as _tools

    return SYSTEM_RULE if TOOL_NAME in _tools.REGISTRY else None


def register_timer_tool() -> bool:
    """Register the tool iff the gate is on. Idempotent; refuses to shadow another registration."""
    if not timer_tool_enabled():
        return False
    from . import tools as _tools

    existing = _tools.REGISTRY.get(TOOL_NAME)
    if existing is not None:
        if getattr(existing, "run", None) is _run_set_timer:
            return True
        raise RuntimeError(f"{TOOL_NAME} is already registered by another component")
    _tools.REGISTRY[TOOL_NAME] = dataclasses.replace(SET_TIMER_CAPABILITY, run=_run_set_timer)
    return True


def parse_client_action(result: Any) -> dict | None:
    """The timer action on the first (or, inside ``wrap_as_data``, second) line, or None.

    Re-validates everything: a result that is not exactly the contract lifts nothing.
    """
    if not isinstance(result, str) or not result:
        return None
    first = ""
    for candidate in result.split("\n", 2)[:2]:
        if candidate.strip().startswith("{"):
            first = candidate.strip()
            break
    if not first:
        return None
    try:
        data = json.loads(first)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("kind") != "timer":
        return None
    if set(data) != {"schema", "kind", "action_id", "duration_s", "label"}:
        return None
    action_id = data.get("action_id")
    if not isinstance(action_id, str) or not _ACTION_ID.fullmatch(action_id):
        return None
    duration = data.get("duration_s")
    if type(duration) is not int:  # the wire carries a JSON integer: no float, no bool
        return None
    try:
        clean = validate_args({"duration_seconds": duration, "label": data.get("label")})
    except TimerArgsInvalid:
        return None
    if clean["label"] != data.get("label"):
        return None
    return {"schema": SCHEMA, "kind": "timer", "action_id": action_id,
            "duration_s": clean["duration_s"], "label": clean["label"]}
