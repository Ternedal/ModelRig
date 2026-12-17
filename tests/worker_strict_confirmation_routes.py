"""#2595 (review 6390409282): the operator's explicit confirmations refuse numbers.

    PYTHONPATH=worker python3 tests/worker_strict_confirmation_routes.py

``confirm: true`` approves or revokes a HomeRig data-sharing permission, and
``confirm_revoke: true`` revokes a HomeRig grant. Pydantic validated Literal[True] by
equality, so JSON 1 and 1.0 passed as the confirmation. Through the real routes (a fake
runtime and fake stores that record what is asked of them):

- 1, 1.0, 0, "true", null and false are 422, and nothing reaches the runtime or the store;
- true reaches it, once.
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "worker"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import home_rig_tool  # noqa: E402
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
    r = client.post(f"/home-rig/sharing/permissions/perm-1/{action}", json={"confirm": True})
    check(r.status_code == 200 and r.json().get("status") == f"{action}d", f"{action} with confirm=true: done ({r.status_code})")
    check(sharing.calls[-1] == (action, "perm-1"), f"{action} with confirm=true: the runtime was asked once")

print("== HomeRig grant revoke ==")
digest = "a" * 64
GRANT = "00000000-0000-0000-0000-000000000001"
for wrong in WRONG:
    before = list(grants.lookups)
    r = client.post(f"/home-rig/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": wrong})
    check(r.status_code == 422, f"grant revoke with confirm_revoke={wrong!r}: 422 ({r.status_code})")
    check(grants.lookups == before, f"grant revoke with confirm_revoke={wrong!r}: the store was not touched")
r = client.post(f"/home-rig/grants/{GRANT}/revoke", json={"expected_scope_sha256": digest, "confirm_revoke": True})
# The body passed validation when the store was asked; what the store then says (an unknown or
# malformed grant id) is its own answer, a string detail, not pydantic's list of errors.
check(grants.lookups[-1:] == [GRANT] and isinstance(r.json().get("detail"), str),
      f"grant revoke with confirm_revoke=true: passes validation and reaches the store ({r.status_code})")

print(f"\n===== STRICT CONFIRMATION ROUTES: {passed} passed, {failed} failed =====")
sys.exit(1 if failed else 0)
