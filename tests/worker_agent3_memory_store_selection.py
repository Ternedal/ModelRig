#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from app.agent3.memory import MemoryStore  # noqa: E402
from app.agent3.memory_protected_gateway import (  # noqa: E402
    MEMORY_GRANT_DB_ENV,
    MEMORY_GRANT_HEADER,
    MEMORY_GRANT_SCHEMA,
    MEMORY_STORE_ATTESTATION_HEADER,
    MEMORY_STORE_ATTESTATION_VALUE,
)
from app.agent3.memory_protection import (  # noqa: E402
    KEY_SCOPE_CURRENT_USER,
    MemoryProtectionCodec,
    MemoryProtectionError,
)
from app.agent3.memory_protection_migration import MemoryProtectionMigrator  # noqa: E402
from app.agent3.production_mount import close_agent3, mount_agent3  # noqa: E402
from app.memory.ownership import AGENT3, claim  # noqa: E402
from app.memory import MemoryReadRequest, SharedMemoryReadError  # noqa: E402

SIGNING_MATERIAL = b"t033-protected-memory-gateway-test-signing-material-0123456789"
DOMAIN = MEMORY_GRANT_SCHEMA.encode("ascii") + b"\x00"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
passed = failed = 0


def check(condition: object, label: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


def expect_shared_error(label: str, fn, contains: str | None = None) -> None:
    try:
        fn()
    except SharedMemoryReadError as exc:
        check(contains is None or contains in str(exc), label)
    except Exception:
        check(False, label)
    else:
        check(False, label)


class TestAeadProvider:
    provider_id = "test-protected-selection-aead-v1"
    key_scope = KEY_SCOPE_CURRENT_USER

    def __init__(self, key: bytes = b"t033-selection-provider-key-not-production"):
        self.key = key
        self.calls = 0

    def _stream(self, entropy: bytes, nonce: bytes, length: int) -> bytes:
        result = bytearray()
        block = 0
        while len(result) < length:
            result.extend(
                hmac.new(
                    self.key,
                    b"stream\x00" + entropy + nonce + block.to_bytes(4, "big"),
                    hashlib.sha256,
                ).digest()
            )
            block += 1
        return bytes(result[:length])

    def protect(self, plaintext: bytes, *, entropy: bytes) -> bytes:
        self.calls += 1
        nonce = hashlib.sha256(
            self.key + entropy + self.calls.to_bytes(8, "big")
        ).digest()[:16]
        stream = self._stream(entropy, nonce, len(plaintext))
        encrypted = bytes(left ^ right for left, right in zip(plaintext, stream))
        tag = hmac.new(
            self.key,
            b"tag\x00" + entropy + nonce + encrypted,
            hashlib.sha256,
        ).digest()
        return nonce + tag + encrypted

    def unprotect(self, ciphertext: bytes, *, entropy: bytes) -> bytes:
        if len(ciphertext) < 48:
            raise MemoryProtectionError("selection fixture ciphertext is truncated")
        nonce, tag, encrypted = ciphertext[:16], ciphertext[16:48], ciphertext[48:]
        expected = hmac.new(
            self.key,
            b"tag\x00" + entropy + nonce + encrypted,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(tag, expected):
            raise MemoryProtectionError("selection fixture authentication failed")
        stream = self._stream(entropy, nonce, len(encrypted))
        return bytes(left ^ right for left, right in zip(encrypted, stream))


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def grant_token(
    *,
    action: str,
    request_id: str,
    method: str,
    path: str,
    nonce: bytes,
    now: int,
    query: str = "",
    body_sha256: str = EMPTY_SHA256,
) -> str:
    claims = {
        "schema": MEMORY_GRANT_SCHEMA,
        "nonce": b64(nonce),
        "device_id": "paired-device-selection",
        "action": action,
        "request_id": request_id,
        "method": method,
        "path": path,
        "query": query,
        "body_sha256": body_sha256,
        "issued_at": now - 1,
        "expires_at": now + 30,
    }
    payload = json.dumps(claims, separators=(",", ":")).encode("utf-8")
    payload_part = b64(payload)
    signature = hmac.new(
        SIGNING_MATERIAL,
        DOMAIN + payload_part.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return payload_part + "." + b64(signature)


@contextmanager
def configured(
    tmp: Path,
    *,
    mode: str | None,
    signing_material: bytes | None = SIGNING_MATERIAL,
):
    names = {
        "KALIV_AGENT3_ENABLED": "1",
        "KALIV_AGENT3_DB": str(tmp / "runs.db"),
        "KALIV_AGENT3_REVIEW_DB": str(tmp / "reviews.db"),
        "KALIV_AGENT3_REPLAN_DB": str(tmp / "replans.db"),
        "KALIV_AGENT3_MEMORY_DB": str(tmp / "memory.db"),
        MEMORY_GRANT_DB_ENV: str(tmp / "memory-grants.db"),
        "KALIV_AGENT3_PLAN_DB": str(tmp / "plans.db"),
        "KALIV_AGENT3_TASK_PLAN_DB": str(tmp / "task-plans.db"),
        "KALIV_AGENT3_APPROVAL_DB": str(tmp / "approvals.db"),
    }
    if mode is not None:
        names["KALIV_AGENT3_MEMORY_STORE"] = mode
    if signing_material is not None:
        names["KALIV_AGENT3_MEMORY_API_SECRET"] = signing_material.decode("ascii")
    touched = set(names) | {
        "KALIV_AGENT3_MEMORY_STORE",
        "KALIV_AGENT3_MEMORY_API_SECRET",
        MEMORY_GRANT_DB_ENV,
    }
    old = {name: os.environ.get(name) for name in touched}
    try:
        for name in touched:
            os.environ.pop(name, None)
        os.environ.update(names)
        yield
    finally:
        for name, value in old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


with tempfile.TemporaryDirectory(prefix="kaliv-t033-selection-protected-") as raw:
    tmp = Path(raw)
    memory_path = tmp / "memory.db"
    grant_path = tmp / "memory-grants.db"
    legacy = MemoryStore(str(memory_path))
    try:
        legacy.create(
            subject="Anders",
            predicate="selection_private",
            value="T033-SELECTION-PRIVATE-PLAINTEXT",
            sensitivity="private",
        )
    finally:
        legacy.close()
    summary = MemoryProtectionMigrator(
        memory_path,
        MemoryProtectionCodec(TestAeadProvider()),
    ).migrate()
    check(summary.complete, "protected selection fixture migration completes")
    # An older store with something in it is Agent 3's only when the operator has said so.
    check(
        claim(memory_path, AGENT3, said_by_operator=True) == AGENT3,
        "protected selection fixture is said to be Agent 3's",
    )

    with configured(tmp, mode="protected"):
        app = FastAPI()
        check(
            mount_agent3(app, protected_provider_factory=TestAeadProvider),
            "explicit protected mode mounts successfully after completed migration",
        )
        check(
            app.state.agent3_memory_store_mode == "protected"
            and app.state.agent3_memory_store is None
            and app.state.agent3_protected_memory_reader is not None
            and app.state.agent3_protected_memory_writer is not None,
            "protected mode installs reader/writer and no legacy MemoryStore",
        )
        check(
            app.state.agent3_planner_memory_enabled is True
            and app.state.agent3_planner_memory_mode == "protected-local"
            and app.state.agent3_planner_memory_context_provider is not None,
            "protected mode mounts only the bounded local planner context provider",
        )
        check(
            Path(app.state.agent3_protected_memory_grant_db) == grant_path,
            "protected mode selects the exact separate grant ledger path",
        )

        shared = app.state.agent3_shared_memory_reader
        check(
            shared.mode == "protected"
            and not hasattr(shared, "create")
            and not hasattr(shared, "correct")
            and not hasattr(shared, "delete"),
            "protected mode publishes a read-only shared Memory 4 adapter",
        )
        local_candidates = shared.read_candidates(
            MemoryReadRequest(target="local", subjects=("Anders",))
        )
        check(
            len(local_candidates) == 1
            and local_candidates[0].value == "T033-SELECTION-PRIVATE-PLAINTEXT"
            and local_candidates[0].sensitivity == "private",
            "shared protected reader opens eligible private data only through local context",
        )
        check(
            not hasattr(local_candidates[0], "source_ref"),
            "shared protected projection strips storage provenance fields",
        )
        cloud_candidates = shared.read_candidates(
            MemoryReadRequest(target="cloud", subjects=("Anders",))
        )
        check(
            cloud_candidates == (),
            "shared protected reader excludes private rows before cloud decryption by default",
        )
        cloud_private_candidates = shared.read_candidates(
            MemoryReadRequest(
                target="cloud",
                subjects=("Anders",),
                allow_private_cloud=True,
            )
        )
        check(
            len(cloud_private_candidates) == 1
            and cloud_private_candidates[0].value
            == "T033-SELECTION-PRIVATE-PLAINTEXT",
            "shared protected reader requires explicit private-cloud authority",
        )
        expect_shared_error(
            "shared reader rejects non-boolean private cloud authority",
            lambda: shared.read_candidates(
                MemoryReadRequest(
                    target="cloud",
                    subjects=("Anders",),
                    allow_private_cloud="yes",  # type: ignore[arg-type]
                )
            ),
            "boolean",
        )

        paths = set(app.openapi()["paths"])
        check(
            "/experimental/agent3/memory/status" in paths
            and "/experimental/agent3/memory/search" in paths
            and "/experimental/agent3/memory/{memory_id}/correct" in paths,
            "protected metadata/write routes are mounted",
        )
        check(
            "/experimental/agent3/memory/context-preview" not in paths,
            "legacy context-preview route is absent in protected mode",
        )

        client = TestClient(app)
        no_grant = client.get(
            "/experimental/agent3/memory/status",
            headers={"X-Request-ID": "req-no-grant"},
        )
        check(
            no_grant.status_code == 403
            and no_grant.headers.get(MEMORY_STORE_ATTESTATION_HEADER)
            == MEMORY_STORE_ATTESTATION_VALUE,
            "direct worker request without gateway grant is refused and attested protected",
        )

        import time as _time

        request_id = "req-selection-status"
        path = "/experimental/agent3/memory/status"
        token = grant_token(
            action="status",
            request_id=request_id,
            method="GET",
            path=path,
            nonce=b"t" * 32,
            now=int(_time.time()),
        )
        response = client.get(
            path,
            headers={
                "X-Request-ID": request_id,
                MEMORY_GRANT_HEADER: token,
            },
        )
        check(
            response.status_code == 200
            and response.json()["protected_memory"]["production_activation"] is False
            and response.headers.get(MEMORY_STORE_ATTESTATION_HEADER)
            == MEMORY_STORE_ATTESTATION_VALUE,
            "gateway-signed status request reaches only the attested protected router",
        )
        check(
            grant_path.is_file() and grant_path.stat().st_size > 0,
            "protected grant ledger is created independently of the memory database",
        )
        client.close()
        close_agent3(app)
        check(
            app.state.agent3_resources_closed is True
            and app.state.agent3_mounted is False
            and app.state.agent3_shared_memory_reader is None,
            "protected shutdown releases resources and clears shared reader state",
        )


with tempfile.TemporaryDirectory(prefix="kaliv-t033-selection-incomplete-") as raw:
    tmp = Path(raw)
    legacy = MemoryStore(str(tmp / "memory.db"))
    try:
        legacy.create(
            subject="Anders",
            predicate="unmigrated_private",
            value="MUST-BLOCK-PROTECTED-STARTUP",
            sensitivity="private",
        )
    finally:
        legacy.close()
    claim(tmp / "memory.db", AGENT3, said_by_operator=True)  # so that it is the migration that is missing
    with configured(tmp, mode="protected"):
        app = FastAPI()
        before_routes = tuple(app.routes)
        before_middleware = tuple(app.user_middleware)
        try:
            mount_agent3(app, protected_provider_factory=TestAeadProvider)
        except Exception:
            check(True, "incomplete migration aborts protected startup")
        else:
            check(False, "incomplete migration aborts protected startup")
        check(
            getattr(app.state, "agent3_memory_store", None) is None
            and not getattr(app.state, "agent3_mounted", False)
            and not getattr(app.state, "agent3_core_mounted", False)
            and getattr(app.state, "agent3_shared_memory_reader", None) is None
            and tuple(app.routes) == before_routes
            and tuple(app.user_middleware) == before_middleware,
            "failed protected startup rolls back routes middleware resources and shared state",
        )


with tempfile.TemporaryDirectory(prefix="kaliv-t033-selection-signing-") as raw:
    tmp = Path(raw)
    provider_calls = 0

    def counted_provider():
        global provider_calls
        provider_calls += 1
        return TestAeadProvider()

    with configured(tmp, mode="protected", signing_material=None):
        app = FastAPI()
        before_routes = tuple(app.routes)
        before_middleware = tuple(app.user_middleware)
        try:
            mount_agent3(app, protected_provider_factory=counted_provider)
        except Exception:
            check(True, "missing gateway signing material aborts protected startup")
        else:
            check(False, "missing gateway signing material aborts protected startup")
        check(
            provider_calls == 0,
            "signing-material failure occurs before provider or database selection",
        )
        check(
            tuple(app.routes) == before_routes
            and tuple(app.user_middleware) == before_middleware
            and getattr(app.state, "agent3_shared_memory_reader", None) is None
            and not getattr(app.state, "agent3_core_mounted", False),
            "signing-material failure leaves no partial route middleware or shared state",
        )


with tempfile.TemporaryDirectory(prefix="kaliv-t033-selection-legacy-") as raw:
    tmp = Path(raw)
    with configured(tmp, mode=None, signing_material=None):
        app = FastAPI()
        check(mount_agent3(app), "unset mode preserves explicit legacy compatibility")
        paths = set(app.openapi()["paths"])
        check(
            app.state.agent3_memory_store_mode == "legacy"
            and type(app.state.agent3_memory_store).__name__ == "MemoryStore"
            and app.state.agent3_planner_memory_enabled is True
            and app.state.agent3_planner_memory_mode == "legacy"
            and app.state.agent3_planner_memory_context_provider is None
            and app.state.agent3_protected_memory_grant_db is None,
            "legacy mode retains existing store/planner and creates no grant ledger",
        )

        legacy_store = app.state.agent3_memory_store
        legacy_store.create(
            subject="Anders",
            predicate="shared_public",
            value="R02-LEGACY-PUBLIC",
            sensitivity="public",
        )
        legacy_store.create(
            subject="Anders",
            predicate="shared_private",
            value="R02-LEGACY-PRIVATE",
            sensitivity="private",
            source_ref="conversation:r02",
        )
        legacy_shared = app.state.agent3_shared_memory_reader
        check(
            legacy_shared.mode == "legacy",
            "legacy mode publishes the same shared Memory 4 reader contract",
        )
        legacy_local = legacy_shared.read_candidates(
            MemoryReadRequest(subjects=("Anders",))
        )
        check(
            {item.value for item in legacy_local}
            == {"R02-LEGACY-PUBLIC", "R02-LEGACY-PRIVATE"},
            "shared legacy reader returns eligible public and private local data",
        )
        check(
            all(not hasattr(item, "source_ref") for item in legacy_local),
            "shared legacy projection strips source references",
        )
        legacy_cloud = legacy_shared.read_candidates(
            MemoryReadRequest(target="cloud", subjects=("Anders",))
        )
        check(
            {item.value for item in legacy_cloud} == {"R02-LEGACY-PUBLIC"},
            "shared legacy reader excludes private cloud data by default",
        )
        legacy_cloud_private = legacy_shared.read_candidates(
            MemoryReadRequest(
                target="cloud",
                subjects=("Anders",),
                allow_private_cloud=True,
            )
        )
        check(
            {item.value for item in legacy_cloud_private}
            == {"R02-LEGACY-PUBLIC", "R02-LEGACY-PRIVATE"},
            "shared legacy reader admits private cloud data only with explicit authority",
        )
        expect_shared_error(
            "shared reader rejects oversized candidate bounds",
            lambda: legacy_shared.read_candidates(
                MemoryReadRequest(max_candidates=201)
            ),
            "between 0 and 200",
        )

        check(
            "/experimental/agent3/memory/context-preview" in paths
            and "/experimental/agent3/memory/status" not in paths,
            "legacy and protected route surfaces cannot be mounted together",
        )
        check(
            not (tmp / "memory-grants.db").exists(),
            "legacy mode does not create protected replay state",
        )
        close_agent3(app)
        check(
            app.state.agent3_resources_closed is True
            and app.state.agent3_shared_memory_reader is None,
            "legacy shutdown releases resources and clears shared reader state",
        )


with tempfile.TemporaryDirectory(prefix="kaliv-t033-selection-invalid-") as raw:
    tmp = Path(raw)
    with configured(tmp, mode="auto"):
        app = FastAPI()
        before_routes = tuple(app.routes)
        before_middleware = tuple(app.user_middleware)
        try:
            mount_agent3(app, protected_provider_factory=TestAeadProvider)
        except Exception:
            check(True, "unknown store mode aborts startup")
        else:
            check(False, "unknown store mode aborts startup")
        check(
            getattr(app.state, "agent3_memory_store", None) is None
            and getattr(app.state, "agent3_shared_memory_reader", None) is None
            and tuple(app.routes) == before_routes
            and tuple(app.user_middleware) == before_middleware
            and not getattr(app.state, "agent3_core_mounted", False),
            "unknown mode cannot choose storage or leave shared state/routes/middleware",
        )

print(f"\n===== AGENT3 MEMORY STORE SELECTION: {passed} passed, {failed} failed =====")
raise SystemExit(1 if failed else 0)
