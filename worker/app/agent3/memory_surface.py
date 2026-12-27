from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..memory import SharedMemoryReader
from ..memory.ownership import AGENT3, PERSONAL, UNKNOWN, claim, must_be, personal_memory_is_on, the_store
from .memory import MemoryStore
from .memory_api import build_memory_router
from .memory_protected_api import build_protected_memory_router
from .memory_protected_gateway import (
    GatewayProtectedMemoryAuthorizer,
    MEMORY_REQUEST_BODY_MAX_BYTES,
    MEMORY_STORE_ATTESTATION_HEADER,
    MEMORY_STORE_ATTESTATION_VALUE,
    ProtectedMemoryGrantReplayLedger,
    memory_store_mode,
    protected_memory_grant_db,
    protected_memory_secret,
)
from .memory_protected_planner import ProtectedPlannerMemoryContextProvider
from .memory_protected_reader import MemoryReadAccess, ProtectedMemoryReader
from .memory_protected_writer import ProtectedMemoryWriter
from .memory_protection import (
    MemoryProtectionCodec,
    MemoryProtectionProvider,
    WindowsDpapiMemoryProtectionProvider,
)


log = logging.getLogger(__name__)

PROTECTED_MEMORY_MOUNT_CONTRACT = "kaliv-agent3-protected-memory-mount/v1"
PROTECTED_PLANNER_MOUNT_CONTRACT = "kaliv-agent3-protected-planner-mount/v1"
AUTOMATIC_MIGRATION = False
PROTECTED_TO_LEGACY_FALLBACK = False
PROTECTED_PLANNER_CLOUD_ALLOWED = False
_PROTECTED_MEMORY_PREFIX = "/experimental/agent3/memory"
ProviderFactory = Callable[[], MemoryProtectionProvider]


class _ProtectedMemoryBodyTooLarge(Exception):
    """The protected request exceeded the worker boundary's hard body cap."""


@dataclass(frozen=True)
class Agent3MemorySurface:
    mode: str
    legacy_store: MemoryStore | None
    protected_reader: ProtectedMemoryReader | None
    protected_writer: ProtectedMemoryWriter | None
    shared_reader: SharedMemoryReader | None
    planner_memory_store: MemoryStore | None
    planner_context_provider: ProtectedPlannerMemoryContextProvider | None
    grant_db_path: Path | None


def _legacy_shared_reader(store: MemoryStore) -> SharedMemoryReader:
    def read_context(*, subjects, include_private, limit, max_chars):
        return store.context_records(
            subjects=subjects,
            include_private=include_private,
            include_secret=False,
            limit=limit,
            max_chars=max_chars,
        )

    return SharedMemoryReader(mode="legacy", read_context=read_context)


def _protected_shared_reader(reader: ProtectedMemoryReader) -> SharedMemoryReader:
    def read_context(*, subjects, include_private, limit, max_chars):
        return reader.context_records(
            access=MemoryReadAccess.LOCAL_CONTEXT,
            subjects=subjects,
            include_private=include_private,
            limit=limit,
            max_chars=max_chars,
        )

    return SharedMemoryReader(mode="protected", read_context=read_context)


def _is_protected_memory_path(path: str) -> bool:
    return path == _PROTECTED_MEMORY_PREFIX or path.startswith(
        _PROTECTED_MEMORY_PREFIX + "/"
    )


async def _cache_bounded_protected_body(request: Request) -> str:
    declared = request.headers.get("content-length")
    if declared and declared.isascii() and declared.isdecimal():
        if int(declared, 10) > MEMORY_REQUEST_BODY_MAX_BYTES:
            raise _ProtectedMemoryBodyTooLarge

    buffered = bytearray()
    digest = hashlib.sha256()
    async for chunk in request.stream():
        if len(buffered) + len(chunk) > MEMORY_REQUEST_BODY_MAX_BYTES:
            raise _ProtectedMemoryBodyTooLarge
        buffered.extend(chunk)
        digest.update(chunk)

    body = bytes(buffered)
    # FastAPI's function middleware wraps this request in Starlette's cached
    # request type. Populate the same body cache used by Request.body() so the
    # bounded payload can be replayed downstream without touching receive again.
    request._body = body
    return digest.hexdigest()


def _protected_boundary_response(status_code: int, detail: str) -> JSONResponse:
    response = JSONResponse(status_code=status_code, content={"detail": detail})
    response.headers[MEMORY_STORE_ATTESTATION_HEADER] = MEMORY_STORE_ATTESTATION_VALUE
    return response


def _install_protected_request_boundary(app: FastAPI) -> None:
    if getattr(app.state, "agent3_protected_memory_boundary_installed", False):
        return

    @app.middleware("http")
    async def protected_memory_request_boundary(request: Request, call_next):
        if not _is_protected_memory_path(request.url.path):
            return await call_next(request)
        try:
            body_sha256 = await _cache_bounded_protected_body(request)
        except _ProtectedMemoryBodyTooLarge:
            return _protected_boundary_response(
                413,
                "protected memory request body is too large",
            )
        except Exception:
            return _protected_boundary_response(
                400,
                "protected memory request body could not be read",
            )
        request.state.agent3_memory_body_sha256 = body_sha256
        response = await call_next(request)
        response.headers[MEMORY_STORE_ATTESTATION_HEADER] = (
            MEMORY_STORE_ATTESTATION_VALUE
        )
        return response

    app.state.agent3_protected_memory_boundary_installed = True


def mount_memory_surface(
    app: FastAPI,
    *,
    memory_path: str | Path,
    grant_db_path: str | Path,
    protected_provider_factory: ProviderFactory = WindowsDpapiMemoryProtectionProvider,
) -> Agent3MemorySurface:
    """Mount exactly one memory surface with no migration or fallback.

    Empty/``legacy`` preserves the historical plaintext routes and planner
    source. Exact ``protected`` validates the shared grant material, completed
    migration, provider/key scope and separate durable replay ledger before the
    protected router becomes visible. It also creates the exact local-only
    planner adapter and the read-only Memory 4 shared adapter over the same
    validated substrate. A protected failure is propagated; this function never
    catches it to instantiate ``MemoryStore``.
    """

    mode = memory_store_mode()
    memory = Path(memory_path)

    # Personal memory is given to one device at a time, and nothing here asks for that. So unless the
    # store is Agent 3's own, there is no route and nothing for the planner, which then refuses a plan
    # with memory. The rest of Agent 3 is as it was. Another program's file raises, unchanged.
    if personal_memory_is_on():
        owner = PERSONAL
    else:
        memory = the_store(memory)
        # An encrypted store that is not there is refused below, as always.
        owner = claim(memory, AGENT3) if mode == "legacy" or memory.exists() else AGENT3
    if owner != AGENT3:
        log.warning(
            "Agent 3 has no memory: %s",
            "nobody has said whose the store is (see app/memory/ownership.py)"
            if owner == UNKNOWN
            else "the store is for personal memory",
        )
        return Agent3MemorySurface(
            mode="withheld",
            legacy_store=None,
            protected_reader=None,
            protected_writer=None,
            shared_reader=None,
            planner_memory_store=None,
            planner_context_provider=None,
            grant_db_path=None,
        )

    if mode == "legacy":
        store = MemoryStore(str(memory))
        try:
            must_be(AGENT3, store)
        except BaseException:
            store.close()
            raise
        app.include_router(build_memory_router(store))
        return Agent3MemorySurface(
            mode="legacy",
            legacy_store=store,
            protected_reader=None,
            protected_writer=None,
            shared_reader=_legacy_shared_reader(store),
            planner_memory_store=store,
            planner_context_provider=None,
            grant_db_path=None,
        )

    # Validate configuration before touching the protection provider. The
    # signing material is shared with the authenticated Go gateway, while the
    # replay ledger must be a separate path from the protected memory store.
    signing_material = protected_memory_secret()
    replay_path = protected_memory_grant_db(grant_db_path)
    if replay_path.resolve(strict=False) == memory.resolve(strict=False):
        raise RuntimeError(
            "protected memory grant ledger must be separate from the memory database"
        )
    if not callable(protected_provider_factory):
        raise RuntimeError("protected memory provider factory must be callable")

    provider = protected_provider_factory()
    codec = MemoryProtectionCodec(provider)
    reader: ProtectedMemoryReader | None = None
    writer: ProtectedMemoryWriter | None = None
    planner_context_provider: ProtectedPlannerMemoryContextProvider | None = None
    shared_reader: SharedMemoryReader | None = None
    try:
        # Reader and writer independently require a completed migration and a
        # matching provider/key scope. No migrator is imported or invoked here.
        reader = ProtectedMemoryReader(memory, codec)
        writer = ProtectedMemoryWriter(memory, codec)
        must_be(AGENT3, reader, writer)
        planner_context_provider = ProtectedPlannerMemoryContextProvider(reader)
        shared_reader = _protected_shared_reader(reader)
        authorizer = GatewayProtectedMemoryAuthorizer(
            signing_material,
            replay_ledger=ProtectedMemoryGrantReplayLedger(replay_path),
        )
        _install_protected_request_boundary(app)
        app.include_router(
            build_protected_memory_router(
                reader,
                writer,
                authorizer=authorizer,
            )
        )
    except Exception:
        if writer is not None:
            writer.close()
        if reader is not None:
            reader.close()
        raise

    if shared_reader is None:
        raise RuntimeError("protected shared memory reader was not constructed")

    return Agent3MemorySurface(
        mode="protected",
        legacy_store=None,
        protected_reader=reader,
        protected_writer=writer,
        shared_reader=shared_reader,
        # Protected planning never reopens or emulates the legacy plaintext
        # store. It receives only the exact local-only context provider.
        planner_memory_store=None,
        planner_context_provider=planner_context_provider,
        grant_db_path=replay_path,
    )
