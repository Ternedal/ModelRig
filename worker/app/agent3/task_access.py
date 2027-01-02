"""Whose a task is, and who may see and stop it (Unified U3, Kaliv #2).

A task belongs to the paired device that planned it. That device needs no grant for it. Another device needs the grant
``tasks``, which gives two things: to see tasks and to stop them. Nothing here lets anybody approve, resume, retry or
change a task of another device, and nothing here starts one.

The backend has authenticated the device and says who it is in two headers that it writes itself, and never copies from
a client. A request without them is from nobody: it sees no task that has an owner. What may not be seen is "not found",
the same as what is not there.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request

from .core import AgentRun, AgentRunStore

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
        if owner is None:
            # A run from before this, or one of the developer routes' own. The task surface does not know whose it is, and
            # shows it only to who may see all. The developer routes are as they were.
            return who.all_tasks if task_surface else True
        if who.device == owner:
            return True
        see_or_stop = request.method == "GET" or request.url.path.endswith("/cancel")
        return who.all_tasks and see_or_stop

    def recent(self, request: Request, limit: int) -> list[AgentRun]:
        """For the developer routes' list: what [may] allows to be seen there, and as many of them as are asked for."""
        who = caller_of(request)
        return self._store.recent(limit, only_for=None if who.all_tasks else who.device)

    def start_from_before(self, run_id: str | None, request: Request) -> None:
        """A plan from before this does not say whose it is, and that is not guessed from who has its id. One that was not
        started is not started now. One that became a task can be had again as any task whose owner is not known: with the
        grant. Else the answer is another than "refused", which the apps take for the end of it."""
        if run_id is None or self._store.load(run_id) is None:
            raise HTTPException(status_code=409, detail={"reason": "task_start_refused"})
        if not self.may(run_id, request, task_surface=True):
            raise HTTPException(status_code=409, detail={"reason": "task_owner_unknown"})

    def _hidden(self, request: Request, *, task_surface: bool = False) -> bool:
        """Also of one that is not there: the route itself could say that in other words, or find fault with what it was
        sent first, and so tell which ids are somebody's task."""
        run_id = request.path_params.get("run_id")
        return run_id is not None and (self._store.load(run_id) is None or not self.may(run_id, request, task_surface=task_surface))

    def guard(self, request: Request) -> None:
        """For every route with a run in its path, whatever router it is in: a task may not be reached by another door."""
        if self._hidden(request):
            raise HTTPException(status_code=404, detail="run not found")

    def guard_task(self, request: Request) -> None:
        if self._hidden(request, task_surface=True):
            raise HTTPException(status_code=404, detail="task run not found")
