"""Continuum task continuity fields for the Agent 3 task surface (Kaliv #2).

The Continuum prototype (#2261) defined a client contract: a task has a stable
``task_id``, a monotonic ``revision`` and read-only ``presentation`` hints. On
main the durable task is the Agent 3 run, so this module projects a run snapshot
onto that contract instead of introducing a second task store with a second
approval path.

Presentation values are UI hints only. They never authorize anything: approval
authority stays with the existing Agent 3 confirmation and grant checks.
"""
from __future__ import annotations

from typing import Any

from .core import RunSnapshot, RunState

CONTRACT = "kaliv-task-continuity/v1"

# state -> (phase, awaiting_approval, terminal, is_running)
_PRESENTATION: dict[RunState, tuple[str, bool, bool, bool]] = {
    RunState.RUNNING: ("running", False, False, True),
    RunState.WAITING_CONFIRMATION: ("approval_required", True, False, False),
    RunState.BLOCKED: ("blocked", False, True, False),
    RunState.COMPLETED: ("completed", False, True, False),
    RunState.FAILED: ("failed", False, True, False),
    RunState.CANCELLED: ("cancelled", False, True, False),
}


def present(state: RunState | str) -> dict[str, Any]:
    """Raise on a state without an explicit mapping rather than guess a phase."""
    phase, awaiting, terminal, running = _PRESENTATION[RunState(state)]
    return {
        "phase": phase,
        "awaiting_approval": awaiting,
        "terminal": terminal,
        "can_request_approval": awaiting,
        "is_running": running,
    }


def continuity_fields(snapshot: RunSnapshot) -> dict[str, Any]:
    return {
        "continuity_contract": CONTRACT,
        "task_id": snapshot.run.id,
        "revision": snapshot.revision,
        "presentation": present(snapshot.run.state),
    }
