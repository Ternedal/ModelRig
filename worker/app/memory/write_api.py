from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError

from ..netguard import is_loopback
from .extraction import (
    MAX_COMPLETED_TURN_CHARS,
    MAX_SOURCE_REF_CHARS,
    CompletedMemoryTurn,
)
from .write_service import MemoryCompletedTurnWriteService, MemoryTurnWriteError


MEMORY4_WRITE_PREFIX = "/experimental/memory4"
MAX_MEMORY4_WRITE_BODY_BYTES = 512 * 1024
_INVALID_WRITE_BODY_DETAIL = "invalid memory completed-turn request"
LoopbackPolicy = Callable[[Request], bool]

SETTLED_TURN_SCHEMA = "kaliv-memory-settled-turn/v1"
PREPARED_TURN_SCHEMA = "kaliv-memory-prepared-turn/v1"
MAX_PREPARED_TURNS = 32
PREPARED_TURN_SECONDS = 60.0
# How many turns may be read for memories at once. Each is a whole model call, and a caller
# that has stopped waiting does not end it.
MAX_TURNS_BEING_READ = 4


class CompletedTurnWriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_text: StrictStr = Field(min_length=1, max_length=MAX_COMPLETED_TURN_CHARS)
    assistant_text: StrictStr = Field(
        min_length=1,
        max_length=MAX_COMPLETED_TURN_CHARS,
    )
    source_ref: StrictStr = Field(min_length=1, max_length=MAX_SOURCE_REF_CHARS)


class CommitPreparedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: StrictStr = Field(pattern=r"^[0-9a-f]{32}$")


class TooManyTurns(Exception):
    pass


class PreparedTurns:
    """Proposals waiting to be committed: in memory only, once each, and not for long."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._waiting: dict[str, tuple[float, str, tuple, int]] = {}
        self._storing: set[str] = set()
        self._reading = 0
        # Corrections and forgettings asked for. What a turn proposes was said before those
        # that have come since, and must not bring back what they took away. Changed and
        # compared on the event loop only.
        self.changes = 0

    @contextlib.contextmanager
    def reading(self):
        """One turn is being read for memories; [TooManyTurns] if there are enough of them."""
        if self._reading >= MAX_TURNS_BEING_READ:
            raise TooManyTurns
        self._reading += 1
        try:
            yield
        finally:
            self._reading -= 1

    def purge(self) -> None:
        now = self._clock()
        self._waiting = {k: v for k, v in self._waiting.items() if v[0] > now}

    def keep(self, candidates: tuple, kind: str = "turn", changes: int | None = None) -> str:
        """[changes] is [self.changes] when the proposal was begun; left out, it does not matter."""
        now = self._clock()
        self.purge()
        while len(self._waiting) >= MAX_PREPARED_TURNS:
            self._waiting.pop(next(iter(self._waiting)))
        ticket = secrets.token_hex(16)
        self._waiting[ticket] = (now + PREPARED_TURN_SECONDS, kind, candidates, changes)
        return ticket

    def take(self, ticket: str, kind: str = "turn") -> tuple | None:
        """The proposal, to be stored now; the caller says [stored] when that is over.

        A ticket for something else than [kind] is no proposal here, and is spent. So is one
        from before the latest correction or forgetting.
        """
        expires, kept, candidates, changes = self._waiting.pop(ticket, (0.0, "", None, None))
        if candidates is None or kept != kind or expires <= self._clock():
            return None
        if changes is not None and changes != self.changes:
            return None
        self._storing.add(ticket)
        return candidates

    def stored(self, ticket: str) -> None:
        self._storing.discard(ticket)

    async def settle(self, ticket: str) -> None:
        """Returns when nothing more of [ticket] can be stored by this process.

        A proposal not yet taken is dropped, so a commit that arrives later finds nothing;
        one being stored is waited for, however long it takes and whatever comes of it.
        """
        self._waiting.pop(ticket, None)
        while ticket in self._storing:
            await asyncio.sleep(0.02)


def _loopback_allowed(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host == "testclient" or is_loopback(host)


def _require_loopback(request: Request, allowed: LoopbackPolicy) -> None:
    try:
        admitted = bool(allowed(request))
    except Exception:
        admitted = False
    if not admitted:
        raise HTTPException(
            status_code=403,
            detail="Memory 4 completed-turn write is loopback-only",
        )


def _invalid_write_body() -> HTTPException:
    return HTTPException(status_code=422, detail=_INVALID_WRITE_BODY_DETAIL)


async def _read_body(request: Request, model: type[BaseModel]):
    """Read one bounded JSON body without reflecting private validation input."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except (TypeError, ValueError):
            raise _invalid_write_body() from None
        if declared_length < 0 or declared_length > MAX_MEMORY4_WRITE_BODY_BYTES:
            raise _invalid_write_body() from None

    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_MEMORY4_WRITE_BODY_BYTES:
                raise _invalid_write_body()
            raw.extend(chunk)
    except HTTPException:
        raise
    except Exception:
        raise _invalid_write_body() from None

    if not raw:
        raise _invalid_write_body() from None

    try:
        return model.model_validate_json(bytes(raw))
    except ValidationError:
        # Pydantic validation errors can include the rejected ``input``. Never
        # expose that structure at this private completed-turn boundary.
        raise _invalid_write_body() from None


def build_memory4_write_router(
    service: MemoryCompletedTurnWriteService,
    *,
    loopback_allowed: LoopbackPolicy = _loopback_allowed,
    prepared: PreparedTurns | None = None,
) -> APIRouter:
    if not isinstance(service, MemoryCompletedTurnWriteService):
        raise TypeError("MemoryCompletedTurnWriteService is required")
    if not callable(loopback_allowed):
        raise TypeError("loopback policy must be callable")

    router = APIRouter(prefix=MEMORY4_WRITE_PREFIX, tags=["experimental-memory4"])

    waiting = prepared if prepared is not None else PreparedTurns()

    @router.post("/commit-completed-turn")
    async def commit_completed_turn(request: Request) -> dict[str, object]:
        # Admission deliberately precedes request-body consumption. A remote
        # caller cannot make this route parse private completed-turn payloads.
        _require_loopback(request, loopback_allowed)
        changes = waiting.changes
        body = await _read_body(request, CompletedTurnWriteBody)
        try:
            with waiting.reading():
                candidates = await service.prepare(
                    CompletedMemoryTurn(
                        user_text=body.user_text,
                        assistant_text=body.assistant_text,
                        source_ref=body.source_ref,
                    )
                )
            if changes != waiting.changes:
                raise MemoryTurnWriteError("a memory was corrected or forgotten meanwhile")
            receipt = await service.commit_prepared(candidates)
        except MemoryTurnWriteError as exc:
            raise HTTPException(
                status_code=503,
                detail="memory completed-turn write unavailable",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="memory completed-turn write unavailable",
            ) from exc
        return receipt.to_dict()

    # The two steps the chat backend uses (U2-M1, #2693): it holds the device's grant
    # and checks it between them, so nothing is stored after a revocation.
    def unavailable(exc: Exception) -> HTTPException:
        return HTTPException(status_code=503, detail="memory completed-turn write unavailable")

    @router.post("/prepare-completed-turn")
    async def prepare_completed_turn(request: Request) -> dict[str, object]:
        _require_loopback(request, loopback_allowed)
        changes = waiting.changes  # before the body is waited for: later is too late to say
        body = await _read_body(request, CompletedTurnWriteBody)
        try:
            with waiting.reading():
                candidates = await service.prepare(
                    CompletedMemoryTurn(
                        user_text=body.user_text,
                        assistant_text=body.assistant_text,
                        source_ref=body.source_ref,
                    )
                )
        except Exception as exc:
            raise unavailable(exc) from exc
        ticket = waiting.keep(candidates, changes=changes) if candidates else ""
        if ticket:  # a proposal nobody asks for again is private text; do not keep it either
            asyncio.get_running_loop().call_later(PREPARED_TURN_SECONDS + 1, waiting.purge)
        return {"schema": PREPARED_TURN_SCHEMA, "candidate_count": len(candidates), "ticket": ticket}

    @router.post("/commit-prepared-turn")
    async def commit_prepared_turn(request: Request) -> dict[str, object]:
        _require_loopback(request, loopback_allowed)
        body = await _read_body(request, CommitPreparedBody)
        candidates = waiting.take(body.ticket)
        if candidates is None:
            raise HTTPException(status_code=409, detail="prepared memory turn is gone")
        try:
            # Straight on from [take]: the stores' commits do not wait for the event loop, so
            # no correction or forgetting can come in between.
            receipt = await service.commit_prepared(candidates)
        except Exception as exc:
            raise unavailable(exc) from exc
        finally:
            waiting.stored(body.ticket)
        return receipt.to_dict()

    @router.post("/settle-prepared-turn")
    async def settle_prepared_turn(request: Request) -> dict[str, object]:
        """For a caller that did not get the commit's answer: this one comes when it is over."""
        _require_loopback(request, loopback_allowed)
        body = await _read_body(request, CommitPreparedBody)
        await waiting.settle(body.ticket)
        return {"schema": SETTLED_TURN_SCHEMA, "ticket": body.ticket}

    return router
