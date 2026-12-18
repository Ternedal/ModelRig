"""#2595 (review 6390409282): the operator's explicit confirmations refuse numbers.

    PYTHONPATH=worker python3 tests/worker_strict_confirmation_routes.py

``confirm: true`` approves or revokes a HomeRig data-sharing permission, and
``confirm_revoke: true`` revokes a HomeRig, GitHub-connector or read-connector grant. Pydantic validated Literal[True] by
equality, so JSON 1 and 1.0 passed as the confirmation. Through the real routes (a fake
runtime and fake stores that record what is asked of them):

- 1, 1.0, 0, "true", null and false are 422, and nothing reaches the runtime or the store;
- true reaches it exactly once (one more call than before, not merely a last call that matches).

The GitHub-connector and read-connector revoke routes were added after review 6390662099 on
#2622 (a non-blocking note: the first version covered the HomeRig routes only).
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "worker"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import github_connector_admin, home_rig_tool, read_connector_tool  # noqa: E402
from app.home_rig_connector_contract import HomeRigAuditLog, HomeRigGrantStore  # noqa: E402

passed = failed = 0


def check(cond: bool, label: str) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


class FakeSharing:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def approve(self, permission_id: str, *, actor: str, now: int) -> None:
        self.calls.append(("approve", permission_id))

    def revoke(self, permission_id: str, *, actor: str, now: int) -> None:
        self.calls.append(("revoke", permission_id))


class RecordingGrants(HomeRigGrantStore):
    """The real (empty, in-memory) store, recording every lookup; the revoke route must not
    get this far on a malformed body."""

    def __init__(self) -> None:
        super().__init__(":memory:")
        self.lookups: list[str] = []

    def get(self, grant_id: str):
        self.lookups.append(grant_id)
        return super().get(grant_id)


sharing = FakeSharing()
grants = RecordingGrants()
runtime = SimpleNamespace(sharing=sharing, grants=grants, audit=HomeRigAuditLog(":memory:"), now=lambda: 1)
app = FastAPI()
app.include_router(home_rig_tool.build_home_rig_runtime_router(runtime))
client = TestClient(app)

WRONG = [1, 1.0, 0, "true", None, False]

print("== HomeRig sharing: approve and revoke a permission ==")
for action in ("approve", "revoke"):
    for wrong in WRONG:
        before = list(sharing.calls)
        r = client.post(f"/home-rig/sharing/permissions/perm-1/{action}", json={"confirm": wrong})
        check(r.status_code == 422, f"{action} with confirm={wrong!r}: 422 ({r.status_code})")
        check(sharing.calls == before, f"{action} with confirm={wrong!r}: the runtime was not asked")
    before = list(sharing.calls)
    r = client.post(f"/home-rig/sharing/permissions/perm-1/{action}", json={"confirm": True})
    check(r.status_code == 200 and r.json().get("status") == f"{action}d", f"{action} with confirm=true: done ({r.status_code})")
    check(sharing.calls == before + [(action, "perm-1")], f"{action} with confirm=true: the runtime was asked exactly once")

print("== HomeRig grant revoke ==")
digest = "a" * 64
GRANT = "00000000-0000-0000-0000-000000000001"
for wrong in WRONG:
    before = list(grants.lookups)
    r = client.post(f"/home-rig/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": wrong})
    check(r.status_code == 422, f"grant revoke with confirm_revoke={wrong!r}: 422 ({r.status_code})")
    check(grants.lookups == before, f"grant revoke with confirm_revoke={wrong!r}: the store was not touched")
before = list(grants.lookups)
r = client.post(f"/home-rig/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": True})
# The body passed validation when the store was asked; what the store then says (an unknown or
# malformed grant id) is its own answer, a string detail, not pydantic's list of errors.
check(grants.lookups == before + [GRANT] and isinstance(r.json().get("detail"), str),
      f"grant revoke with confirm_revoke=true: passes validation and reaches the store exactly once ({r.status_code})")


class FakeGrant:
    def __init__(self, grant_id: str) -> None:
        self.grant_id = grant_id
        self.scope = SimpleNamespace(digest=digest)
        self.active = True

    def to_dict(self) -> dict:
        return {"grant_id": self.grant_id, "active": self.active}


class RecordingConnectorStore:
    """A grant store for the GitHub and read-connector routes that records every call. Both
    route families open a store per request; the log is shared across those instances."""

    log: list[tuple[str, str]] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def get(self, grant_id: str):
        self.log.append(("get", grant_id))
        return FakeGrant(grant_id)

    get_grant = get

    def revoke(self, grant_id: str, **kwargs):
        self.log.append(("revoke", grant_id))
        grant = FakeGrant(grant_id)
        grant.active = False
        return grant

    def close(self) -> None:
        pass


print("== GitHub connector grant revoke ==")
github_app = FastAPI()
github_app.include_router(github_connector_admin.build_github_connector_admin_router(
    grant_factory=RecordingConnectorStore,
    account_provider=lambda: "test-account",
    operator_allowed=lambda request: True,
))
github_client = TestClient(github_app)
for wrong in WRONG:
    before = list(RecordingConnectorStore.log)
    r = github_client.post(f"/github-connector/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": wrong})
    check(r.status_code == 422, f"GitHub revoke with confirm_revoke={wrong!r}: 422 ({r.status_code})")
    check(RecordingConnectorStore.log == before, f"GitHub revoke with confirm_revoke={wrong!r}: the store was not touched")
before = list(RecordingConnectorStore.log)
r = github_client.post(f"/github-connector/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": True})
check(r.status_code == 200 and r.json().get("revoked_now") is True, f"GitHub revoke with confirm_revoke=true: revoked ({r.status_code})")
check(RecordingConnectorStore.log == before + [("get", GRANT), ("revoke", GRANT)],
      "GitHub revoke with confirm_revoke=true: the store revoked exactly once")

print("== Read-connector grant revoke ==")
read_connector_tool._store = RecordingConnectorStore  # the route opens its store through this
read_app = FastAPI()
read_app.include_router(read_connector_tool.build_read_connector_router())
read_client = TestClient(read_app)
for wrong in WRONG:
    before = list(RecordingConnectorStore.log)
    r = read_client.post(f"/read-connectors/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": wrong})
    check(r.status_code == 422, f"read-connector revoke with confirm_revoke={wrong!r}: 422 ({r.status_code})")
    check(RecordingConnectorStore.log == before, f"read-connector revoke with confirm_revoke={wrong!r}: the store was not touched")
before = list(RecordingConnectorStore.log)
r = read_client.post(f"/read-connectors/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": True})
check(r.status_code == 200 and r.json().get("grant", {}).get("active") is False,
      f"read-connector revoke with confirm_revoke=true: revoked ({r.status_code})")
check(RecordingConnectorStore.log == before + [("get", GRANT), ("revoke", GRANT)],
      "read-connector revoke with confirm_revoke=true: the store revoked exactly once")

print(f"\n===== STRICT CONFIRMATION ROUTES: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
