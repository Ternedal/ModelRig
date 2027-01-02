"""Whose a task is, and who may see and stop it (Unified U3, Kaliv #2).

A task belongs to the paired device that planned it. That device needs no grant for it. Another device needs the grant
``tasks``, which gives two things: to see tasks and to stop them. Nothing here lets anybody approve, resume, retry or
change a task of another device, and nothing here starts one.

The backend has authenticated the device and says who it is in two headers that it writes itself, and never copies from
a client. A request without them is from nobody: it sees no task that has an owner. What may not be seen is "not found",
the same as what is not there.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from fastapi import HTTPException, Request

from .core import AgentRun, AgentRunStore, RouteKind

DEVICE_HEADER = "X-Kaliv-Device"
TASKS_HEADER = "X-Kaliv-Tasks"
ALL_TASKS = "all"


@dataclass(frozen=True)
class Caller:
    device: str
    all_tasks: bool


def caller_of(request: Request) -> Caller:
    device = (request.headers.get(DEVICE_HEADER) or "").strip()
    return Caller(device, bool(device) and request.headers.get(TASKS_HEADER) == ALL_TASKS)


def settle(store: AgentRunStore, begun: set[str]) -> None:
    """When the worker starts: say of each run that a version before this made whether it is a task. [begun] are those that
    a plan for a task had begun. The history and the plan that would tell of a task can be gone, so what is not known to be
    something else is a task without a known owner: a run is the developer routes' own only if who made it has said so, in
    words that are known. One that was made from another is what that one is, whatever else is said of it."""
    left = {run_id: rest for run_id, *rest in store.unsettled()}

    def is_task(run_id: str) -> bool:
        been: set[str] = set()
        while run_id not in been:
            been.add(run_id)
            if run_id not in left:
                return store.owner(run_id) is not None  # also of one that is not there
            payload, bound, made = left[run_id]
            if bound or run_id in begun:
                return True
            parent = AgentRun.from_json(payload).request.retry_of_run_id
            if parent is None:
                return not _made_as_something_else(made)
            if not isinstance(parent, str):
                return True
            run_id = parent
        return True

    def or_it_cannot_be_read(run_id: str) -> bool:
        try:
            return is_task(run_id)
        except Exception:  # whatever is wrong with it, it is no proof
            return True

    store.settle({run_id: or_it_cannot_be_read(run_id) for run_id in left})


def _made_as_something_else(made: list[str]) -> bool:
    """What the two others that make runs have written of it, to the letter: the developer routes (review_orchestrator) and
    the campaigns (campaign_adapter). A task says only the route and the steps."""
    if len(made) != 1:
        return False
    said = json.loads(made[0])
    if not isinstance(said, dict) or type(said.get("steps")) is not int or said["steps"] < 0 or said.get("route") not in list(RouteKind):
        return False
    more = {name: value for name, value in said.items() if name not in ("route", "steps")}
    if more.keys() == {"review_reads"}:
        return isinstance(more["review_reads"], bool)
    return more.keys() == {"campaign_id", "dispatch_id"} and all(isinstance(value, str) and value for value in more.values())


class TaskAccess:
    def __init__(self, store: AgentRunStore) -> None:
        self._store = store

    def device(self, request: Request) -> str:
        """Who a new task is to belong to."""
        device = caller_of(request).device
        if not device:
            raise HTTPException(status_code=403, detail={"reason": "task_device_required"})
        return device

    def may(self, run_id: str, request: Request, *, task_surface: bool = False) -> bool:
        owner, who = self._store.owner(run_id), caller_of(request)
        if owner is None:  # not a task: the developer routes' own, and they are as they were
            return not task_surface
        if owner and who.device == owner:
            return True
        see_or_stop = request.method == "GET" or request.url.path.endswith("/cancel")
        return who.all_tasks and see_or_stop

    def is_task(self, run_id: str) -> bool:
        return self._store.owner(run_id) is not None

    def recent(self, request: Request, limit: int) -> list[AgentRun]:
        """For the developer routes' list: what [may] allows to be seen there, and as many of them as are asked for."""
        who = caller_of(request)
        return self._store.recent(limit, only_for=None if who.all_tasks else who.device)

    def tasks(self, request: Request, limit: int, before: str | None) -> list[tuple[str, str, int, float, float]]:
        """For the task surface's list: the device's own, and with the grant all. [before] is the last of the page before
        this; one that may not be seen is not there, here too."""
        device, all_tasks = self.device(request), caller_of(request).all_tasks
        if before is not None and not (self._store.has(before) and self.may(before, request, task_surface=True)):
            raise HTTPException(status_code=404, detail="task run not found")
        return self._store.tasks(limit, only_for=None if all_tasks else device, before=before)

    def start_from_before(self, run_id: str | None, request: Request) -> None:
        """A plan from before this does not say whose it is, and that is not guessed from who has its id. One that was not
        started is not started now. One that became a task can be had again as any task whose owner is not known: with the
        grant. Else the answer is another than "refused", which the apps take for the end of it."""
        if run_id is None or not self._store.has(run_id):
            raise HTTPException(status_code=409, detail={"reason": "task_start_refused"})
        if not caller_of(request).all_tasks:
            raise HTTPException(status_code=409, detail={"reason": "task_owner_unknown"})

    def _hidden(self, request: Request, *, task_surface: bool = False) -> bool:
        """Also of one that is not there: the route itself could say that in other words, or find fault with what it was
        sent first, and so tell which ids are somebody's task. What is in the run is not looked at: that could go wrong,
        and tell it too."""
        run_id = request.path_params.get("run_id")
        return run_id is not None and (not self._store.has(run_id) or not self.may(run_id, request, task_surface=task_surface))

    def guard(self, request: Request) -> None:
        """For every route with a run in its path, whatever router it is in: a task may not be reached by another door."""
        if self._hidden(request):
            raise HTTPException(status_code=404, detail="run not found")

    def guard_task(self, request: Request) -> None:
        if self._hidden(request, task_surface=True):
            raise HTTPException(status_code=404, detail="task run not found")
