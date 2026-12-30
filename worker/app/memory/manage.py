"""What a person can do with what is remembered: see it, correct it, forget it (U2-M1c-2, #2655).

No second store and no rights of its own: this is the store the chat writes, behind the loopback
worker. Which device may ask is decided by the backend, which holds the ``personal_memory`` grant.
Secret memories do not exist here, whatever is asked for.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..agent3.memory import MemoryConflict, MemoryNotFound, MemoryRecord
from .extraction import MAX_CANDIDATE_VALUE_CHARS


MAX_MEMORY_PAGE = 50
# As long as a memory from the chat can be. A longer one could stop later turns from being
# remembered, because it is read back when they are.
MAX_CORRECTION_CHARS = MAX_CANDIDATE_VALUE_CHARS

DONE, GONE, CHANGED, REFUSED = "done", "gone", "changed", "refused"


class InvalidMemoryRequest(ValueError):
    """The request cannot mean anything here; the text of it is never repeated."""


@dataclass(frozen=True)
class MemoryChange:
    """One correction, or one forgetting when [value] is None, of the memory as it was seen."""

    memory_id: str
    version: float
    value: str | None = None


@dataclass(frozen=True)
class MemorySubstrate:
    """The four calls this needs from a store, plain or encrypted."""

    page: Callable[[int, tuple[float, str] | None], list[MemoryRecord]]
    get: Callable[[str], MemoryRecord]
    correct: Callable[..., MemoryRecord]
    forget: Callable[..., Any]
    # Anything shown can be forgotten. The encrypted store corrects only what it encrypts: a public or
    # operational memory would be written anew as plain text, and chat makes none.
    correctable: Callable[[MemoryRecord], bool]


def version_of(record: MemoryRecord) -> str:
    return repr(float(record.updated_at))


def parse_version(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise InvalidMemoryRequest("version") from None
    if not math.isfinite(value) or repr(value) != text:
        raise InvalidMemoryRequest("version")
    return value


def parse_cursor(text: str) -> tuple[float, str] | None:
    if not text:
        return None
    version, colon, memory_id = text.partition(":")
    if not colon or not memory_id:
        raise InvalidMemoryRequest("cursor")
    return parse_version(version), memory_id


class MemoryManager:
    def __init__(self, store: MemorySubstrate, *, clock: Callable[[], float] = time.time):
        self._store = store
        self._clock = clock

    def page(self, limit: int, cursor: str) -> dict[str, object]:
        """Every memory in force, newest first, also those that have expired: they are still stored."""
        records = self._store.page(limit + 1, parse_cursor(cursor))
        shown = records[:limit]
        more = len(records) > limit
        return {
            "memories": [self._shown(record) for record in shown],
            "next_cursor": f"{version_of(shown[-1])}:{shown[-1].id}" if more else "",
        }

    def apply(self, change: MemoryChange) -> dict[str, object]:
        """Carries out [change] if the memory is still the one that was seen."""
        try:
            seen = self._store.get(change.memory_id)
            if seen.sensitivity == "secret":
                return self._outcome(GONE)
            if change.value is None:
                # The store decides, in the transaction that erases: what was read above may
                # have been replaced since, and the version alone does not say so when a coarse
                # clock gives both the same time.
                self._store.forget(
                    change.memory_id, expected_updated_at=change.version, only_active=True
                )
                return self._outcome(DONE)
            if self._expired(seen) or not self._store.correctable(seen):
                return self._outcome(REFUSED)
            corrected = self._store.correct(
                change.memory_id,
                expected_updated_at=change.version,
                value=change.value,
                source_ref="device-correction",
                expires_at=seen.expires_at,
            )
            return self._outcome(DONE, self._shown(corrected))
        except MemoryNotFound:  # nothing was changed; [correct] says this of a replaced one too
            return self._outcome(CHANGED if self._still_stored(change.memory_id) else GONE)
        except MemoryConflict:
            return self._outcome(CHANGED)

    def _still_stored(self, memory_id: str) -> bool:
        try:
            return self._store.get(memory_id).sensitivity != "secret"
        except MemoryNotFound:
            return False

    @staticmethod
    def _outcome(outcome: str, memory: dict[str, object] | None = None) -> dict[str, object]:
        return {"outcome": outcome, "memory": memory}

    def _expired(self, record: MemoryRecord) -> bool:
        return record.expires_at is not None and record.expires_at <= self._clock()

    def _shown(self, record: MemoryRecord) -> dict[str, object]:
        return {
            "id": record.id,
            "version": version_of(record),
            "subject": record.subject,
            "predicate": record.predicate,
            "value": record.value,
            "kind": record.kind,
            "review_status": record.review_status,
            "source_type": record.source_type,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "expires_at": record.expires_at,
            "can_correct": self._store.correctable(record) and not self._expired(record),
            "can_forget": True,
        }


def plain_substrate(store) -> MemorySubstrate:
    return MemorySubstrate(
        page=lambda limit, after: store.list(limit=limit, after=after, include_expired=True),
        get=store.get,
        correct=store.correct,
        forget=store.delete,
        correctable=lambda _record: True,
    )


def protected_substrate(writer) -> MemorySubstrate:
    """The encrypted store: a reader per call, and the writer the chat uses."""
    from functools import partial

    from ..agent3.memory_protected_reader import MemoryReadAccess, ProtectedMemoryReader
    from ..agent3.memory_protected_writer import MemoryWriteAccess

    read, write = MemoryReadAccess.LOCAL_MANAGEMENT, MemoryWriteAccess.LOCAL_MANAGEMENT

    def page(limit, after):
        with ProtectedMemoryReader(writer.path, writer.codec) as reader:
            return reader.list(access=read, limit=limit, after=after, include_expired=True)

    def get(memory_id):
        with ProtectedMemoryReader(writer.path, writer.codec) as reader:
            return reader.get(memory_id, access=MemoryReadAccess.METADATA_ONLY)

    return MemorySubstrate(
        page=page,
        get=get,
        correct=partial(writer.correct, access=write),
        forget=partial(writer.delete, access=write),
        correctable=lambda record: record.sensitivity == "private",
    )
