"""The worker's side of memory management: loopback only, off by default (U2-M1c-2, #2655)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from .manage import (
    MAX_CORRECTION_CHARS,
    MAX_MEMORY_PAGE,
    InvalidMemoryRequest,
    MemoryChange,
    MemoryManager,
    parse_version,
)
from .write_api import (
    MEMORY4_WRITE_PREFIX,
    PREPARED_TURN_SECONDS,
    CommitPreparedBody,
    LoopbackPolicy,
    PreparedTurns,
    _invalid_write_body,
    _loopback_allowed,
    _read_body,
    _require_loopback,
)


MEMORY_PAGE_SCHEMA = "kaliv-memory-page/v1"
MEMORY_CHANGE_TICKET_SCHEMA = "kaliv-memory-change-ticket/v1"
MEMORY_CHANGE_SCHEMA = "kaliv-memory-change/v1"
_CHANGE = "change"


class PageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: StrictInt = Field(ge=1, le=MAX_MEMORY_PAGE)
    cursor: StrictStr = Field(max_length=200)


class ChangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: StrictStr = Field(min_length=1, max_length=100)
    version: StrictStr = Field(min_length=1, max_length=40)
    # None forgets the memory; it must be said, so a lost field is not a deletion.
    value: StrictStr | None = Field(max_length=MAX_CORRECTION_CHARS)


def build_memory_manage_router(
    manager: MemoryManager,
    prepared: PreparedTurns,
    *,
    loopback_allowed: LoopbackPolicy = _loopback_allowed,
) -> APIRouter:
    """[prepared] is the chat's: the one settle route answers for both kinds of ticket."""
    router = APIRouter(prefix=MEMORY4_WRITE_PREFIX, tags=["experimental-memory4"])

    def unavailable(exc: Exception) -> HTTPException:
        return HTTPException(status_code=503, detail="memory management unavailable")

    @router.post("/list-memories")
    async def list_memories(request: Request) -> dict[str, object]:
        _require_loopback(request, loopback_allowed)
        body = await _read_body(request, PageBody)
        try:
            page = await asyncio.to_thread(manager.page, body.limit, body.cursor)
        except InvalidMemoryRequest:
            raise _invalid_write_body() from None
        except Exception as exc:
            raise unavailable(exc) from None
        return {"schema": MEMORY_PAGE_SCHEMA, **page}

    # Two steps, like a turn: the backend holds the device's grant and checks it between them,
    # so a request that is late changes nothing once the access has ended.
    @router.post("/prepare-memory-change")
    async def prepare_memory_change(request: Request) -> dict[str, object]:
        _require_loopback(request, loopback_allowed)
        body = await _read_body(request, ChangeBody)
        value = body.value if body.value is None else body.value.strip()
        try:
            change = MemoryChange(body.memory_id, parse_version(body.version), value)
        except InvalidMemoryRequest:
            raise _invalid_write_body() from None
        if value == "" or body.memory_id != body.memory_id.strip():
            raise _invalid_write_body()
        ticket = prepared.keep((change,), _CHANGE)
        asyncio.get_running_loop().call_later(PREPARED_TURN_SECONDS + 1, prepared.purge)
        return {"schema": MEMORY_CHANGE_TICKET_SCHEMA, "ticket": ticket}

    @router.post("/commit-memory-change")
    async def commit_memory_change(request: Request) -> dict[str, object]:
        _require_loopback(request, loopback_allowed)
        body = await _read_body(request, CommitPreparedBody)
        taken = prepared.take(body.ticket, _CHANGE)
        if taken is None:
            raise HTTPException(status_code=409, detail="prepared memory change is gone")

        # Before it is done, whatever comes of it: a turn stored from now on would be stored
        # after it, and one stored already is what it works on.
        prepared.changes += 1

        def apply() -> dict[str, object]:
            # Said by the thread itself: were the request given up, the change goes on here.
            try:
                return manager.apply(taken[0])
            finally:
                prepared.stored(body.ticket)

        try:
            result = await asyncio.to_thread(apply)
        except Exception as exc:
            raise unavailable(exc) from None
        return {"schema": MEMORY_CHANGE_SCHEMA, **result}

    return router
