"""Kaliv #2 task continuity: monotonic run revision and one-transaction snapshot.

The Continuum client contract (#2261) asks that a task keep the same id and
revision across disconnect and restart, on Android and Windows alike. On main
the durable task is the Agent 3 run; these checks pin the revision semantics
the clients will compare and the read-only task surface fields they receive.
"""
from __future__ import annotations

import sqlite3
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent3 import capability_probe
from app.agent3.core import (
    Agent3Orchestrator,
    AgentRun,
    AgentRunStore,
    RouteKind,
    RoutePlan,
    RunState,
    TurnRequest,
)
from app.agent3.integration import V2ToolAdapter
from app.agent3.plan_store import PlanStore
from app.agent3.planner import TypedPlanner
from app.agent3.task_continuity import CONTRACT, present
from app.agent3.task_surface import (
    _TERMINAL_TASK_STATES,
    TaskExecutionPool,
    build_task_surface_router,
)

passed = failed = 0


def check(condition: bool, label: str) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {label}")
    else:
        failed += 1
        print(f"  FAIL: {label}")


def new_run(message: str = "status") -> AgentRun:
    return AgentRun(
        request=TurnRequest(message=message),
        route=RoutePlan(RouteKind.DIRECT_RIG, "test", False, True, False, False),
        steps=[],
    )


root = Path(tempfile.mkdtemp(prefix="kaliv-task-continuity-"))

# --- Every committed write advances the revision; nothing else does. ---------
store = AgentRunStore(str(root / "runs.db"))
run = new_run()
check(store.revision(run.id) == 0, "an unknown run reads as revision 0")
store.save(run)
check(store.revision(run.id) == 1, "creating a run is revision 1")
store.save(run)
check(store.revision(run.id) == 2, "a plain save advances the revision")
store.save_with_event(run, "noted", {"n": 1})
check(store.revision(run.id) == 4, "a state+event write advances the revision for both parts")
store.event(run.id, "side_note", {})
check(store.revision(run.id) == 5, "an event-only commit advances the revision (events are task content)")

expected_payload = run.to_json()
run.state = RunState.BLOCKED
lost = store.save_if_unchanged(
    run, expected_state=RunState.RUNNING, expected_payload="not-the-payload"
)
check(lost is False and store.revision(run.id) == 5, "a lost compare-and-swap changes no revision")
won = store.save_if_unchanged(
    run, expected_state=RunState.RUNNING, expected_payload=expected_payload
)
check(won is True and store.revision(run.id) == 6, "a won compare-and-swap advances the revision")

before = store.load(run.id).to_json()
run.state = RunState.FAILED
try:
    store.save_with_event(run, None, {})  # NOT NULL kind -> event insert fails
    raised = False
except sqlite3.IntegrityError:
    raised = True
check(
    raised and store.revision(run.id) == 6 and store.load(run.id).to_json() == before,
    "a rolled-back state+event write leaves state and revision untouched",
)

other = new_run("other")
store.save(other)
check(
    store.revision(other.id) == 1 and store.revision(run.id) == 6,
    "revisions are per task",
)

# --- Restart: the revision is durable and keeps counting. --------------------
store._conn.close()
store = AgentRunStore(str(root / "runs.db"))
check(store.revision(run.id) == 6, "the revision survives a worker restart")
store.save(store.load(run.id))
check(store.revision(run.id) == 7, "the revision keeps counting after restart")

# --- A different connection (the campaign adapter's positional insert). ------
foreign = new_run("campaign")
with sqlite3.connect(str(root / "runs.db")) as connection:
    connection.execute(
        "INSERT INTO agent_runs VALUES (?,?,?,?)",
        (foreign.id, foreign.state.value, foreign.to_json(), 0.0),
    )
check(
    store.revision(foreign.id) == 1,
    "a write from another connection advances the revision (schema trigger)",
)
with sqlite3.connect(str(root / "runs.db")) as connection:
    connection.execute(
        "INSERT INTO agent_events(run_id,ts,kind,payload) VALUES(?,?,?,?)",
        (foreign.id, 0.0, "foreign_note", "{}"),
    )
check(
    store.revision(foreign.id) == 2,
    "an event committed from another connection advances the revision",
)
rollback_connection = sqlite3.connect(str(root / "runs.db"))
rollback_connection.execute(
    "INSERT INTO agent_events(run_id,ts,kind,payload) VALUES(?,?,?,?)",
    (foreign.id, 0.0, "never_committed", "{}"),
)
rollback_connection.rollback()
rollback_connection.close()
check(
    store.revision(foreign.id) == 2
    and [e["kind"] for e in store.events(foreign.id)] == ["foreign_note"],
    "an event rolled back on another connection changes neither history nor revision",
)
with sqlite3.connect(str(root / "runs.db")) as connection:
    connection.execute(
        "UPDATE agent_events SET payload=? WHERE run_id=?", ('{"edited": true}', foreign.id)
    )
check(store.revision(foreign.id) == 3, "editing a journal entry advances the revision")
moved_to = new_run("moved-to")
store.save(moved_to)
move_error = ""
try:
    with sqlite3.connect(str(root / "runs.db")) as connection:
        connection.execute(
            "UPDATE agent_events SET run_id=? WHERE run_id=?", (moved_to.id, foreign.id)
        )
    moved = True
except sqlite3.IntegrityError as exc:
    moved = False
    move_error = str(exc)
check(
    not moved
    and store.revision(foreign.id) == 3
    and store.revision(moved_to.id) == 1
    and len(store.events(foreign.id)) == 1
    and store.events(moved_to.id) == [],
    "a journal entry can not be moved to another task",
)
check(move_error == "agent_events.run_id is immutable", "the refusal names the rule it enforces")
with sqlite3.connect(str(root / "runs.db")) as connection:
    connection.execute(
        "UPDATE agent_events SET run_id=run_id WHERE run_id=?", (foreign.id,)
    )
check(
    store.events(foreign.id) != [] and store.revision(foreign.id) == 4,
    "rewriting run_id to the same value is still allowed (and, as any journal write, advances)",
)
with sqlite3.connect(str(root / "runs.db")) as connection:
    connection.execute("DELETE FROM agent_events WHERE run_id=?", (foreign.id,))
check(store.revision(foreign.id) == 5, "removing a journal entry advances the revision")
store._conn.close()

# --- A database created before revisions existed. ----------------------------
legacy_path = root / "legacy.db"
legacy = new_run("legacy")
with sqlite3.connect(str(legacy_path)) as connection:
    connection.execute(
        "CREATE TABLE agent_runs (id TEXT PRIMARY KEY, state TEXT NOT NULL, "
        "payload TEXT NOT NULL, updated_at REAL NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE agent_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, "
        "ts REAL NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO agent_runs VALUES (?,?,?,?)",
        (legacy.id, legacy.state.value, legacy.to_json(), 0.0),
    )
legacy_store = AgentRunStore(str(legacy_path))
legacy_snapshot = legacy_store.snapshot(legacy.id)
check(
    legacy_snapshot is not None and legacy_snapshot.revision == 0,
    "a run written before the migration reads as revision 0",
)
legacy_store.save(legacy_store.load(legacy.id))
check(legacy_store.revision(legacy.id) == 1, "its next write makes it revision 1")
with sqlite3.connect(str(legacy_path)) as connection:
    connection.execute(
        "INSERT INTO agent_events(run_id,ts,kind,payload) VALUES(?,?,?,?)",
        (legacy.id, 0.0, "legacy_note", "{}"),
    )
other_legacy = new_run("legacy-other")
legacy_store.save(other_legacy)
try:
    with sqlite3.connect(str(legacy_path)) as connection:
        connection.execute(
            "UPDATE agent_events SET run_id=? WHERE run_id=?", (other_legacy.id, legacy.id)
        )
    legacy_moved = True
except sqlite3.IntegrityError:
    legacy_moved = False
check(
    not legacy_moved and legacy_store.events(other_legacy.id) == [],
    "an upgraded pre-existing database also refuses moving a journal entry",
)
legacy_store._conn.close()

# --- Snapshot: one committed state for run, revision and events. -------------
snap_store = AgentRunStore(str(root / "snap.db"))
snap_run = new_run("snap")
snap_store.save_with_event(snap_run, "run_created", {})
snapshot = snap_store.snapshot(snap_run.id)
check(
    snapshot is not None
    and snapshot.run.id == snap_run.id
    and snapshot.revision == 2
    and [event["kind"] for event in snapshot.events] == ["run_created"],
    "snapshot returns the run, its revision and its events",
)
check(snap_store.snapshot("missing") is None, "snapshot of an unknown run is None")

# A writer on another connection tries to land between the run read and the
# event read. Inside the snapshot's read transaction it cannot; without one it
# would, and the client would get a revision its history does not explain.
interleaved: list[str] = []
original_rows = snap_store._event_rows


def racing_rows(run_id, limit):
    writer = sqlite3.connect(str(root / "snap.db"), timeout=0)
    try:
        writer.execute(
            "UPDATE agent_runs SET updated_at=updated_at+1 WHERE id=?", (run_id,)
        )
        writer.execute(
            "INSERT INTO agent_events(run_id,ts,kind,payload) VALUES(?,?,?,?)",
            (run_id, 0.0, "raced", "{}"),
        )
        writer.commit()
        interleaved.append("wrote")
    except sqlite3.OperationalError:
        interleaved.append("excluded")
    finally:
        writer.close()
    return original_rows(run_id, limit)


snap_store._event_rows = racing_rows
raced = snap_store.snapshot(snap_run.id)
snap_store._event_rows = original_rows
check(
    raced is not None and raced.revision == 2 * len(raced.events),
    "snapshot revision always matches the history it returns",
)
check(interleaved == ["excluded"], "no write lands inside a snapshot")

# Concurrent writers: every consistent snapshot has revision == event count.
writer_store = AgentRunStore(str(root / "snap.db"))
stop = threading.Event()
errors: list[BaseException] = []


def keep_writing() -> None:
    try:
        # Stay under the 200-event snapshot page so the count is exact.
        for _ in range(150):
            if stop.is_set():
                break
            current = writer_store.load(snap_run.id)
            writer_store.save_with_event(current, "tick", {})
    except BaseException as exc:  # noqa: BLE001 - surfaced as a check below
        errors.append(exc)


thread = threading.Thread(target=keep_writing)
thread.start()
mismatches = observed = 0
while thread.is_alive() or observed == 0:
    current = snap_store.snapshot(snap_run.id)
    observed += 1
    if current is None or current.revision != 2 * len(current.events):
        mismatches += 1
stop.set()
thread.join(timeout=10)
check(not errors and mismatches == 0, "snapshots under concurrent writes stay self-consistent")
writer_store._conn.close()
snap_store._conn.close()

# --- Presentation hints. -----------------------------------------------------
check(
    all(present(state)["terminal"] == (state in _TERMINAL_TASK_STATES) for state in RunState),
    "presentation 'terminal' agrees with the task surface for every run state",
)
check(
    present(RunState.RUNNING)["is_running"] is True
    and present(RunState.RUNNING)["phase"] == "running",
    "a running task presents as running",
)
check(
    present(RunState.WAITING_CONFIRMATION)["awaiting_approval"] is True
    and present(RunState.WAITING_CONFIRMATION)["can_request_approval"] is True
    and all(
        present(state)["awaiting_approval"] is False
        and present(state)["can_request_approval"] is False
        for state in RunState
        if state != RunState.WAITING_CONFIRMATION
    ),
    "only a run waiting for confirmation presents as awaiting approval",
)
check(
    len({present(state)["phase"] for state in RunState}) == len(RunState),
    "every run state has its own phase",
)
try:
    present("made_up")
    unknown_raises = False
except ValueError:
    unknown_raises = True
check(unknown_raises, "an unknown state is refused, not guessed")

# --- Task surface: the client response carries the continuity fields. --------
capability_probe.measure = lambda **_kw: {  # type: ignore[assignment]
    "worker_ready": True,
    "rig_reachable": True,
    "rag_ready": True,
    "measured_at": 0.0,
}


class Tool:
    def __init__(self, name: str) -> None:
        self.name = name
        self.risk = "read"
        self.impact = "read"
        self.sensitivity = "operational"
        self.idempotent = True
        self.description = name
        self.params = {"type": "object", "properties": {}}
        self.isolate = False
        self.schedulable = True
        self.unschedulable_because = ""
        self.env_allow = ()
        self.network = "none"
        self.network_destinations = ()
        self.cancellation = "none"

    def human_summary(self, _args):
        return self.name


class Gate:
    enabled = True
    state_error = None

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()

    def is_enabled(self, name: str) -> bool:
        return name in tools.REGISTRY

    def propose(self, name, _args, _conversation_id, **_kwargs):
        self.started.set()
        if not self.release.wait(timeout=10):
            raise RuntimeError("test read was not released")
        return {"status": "executed", "result": {"ok": True}}

    def confirm(self, *_args, **_kwargs):
        raise AssertionError("read-only task surface must never confirm")


gate = Gate()
tools = SimpleNamespace(REGISTRY={"rig_status": Tool("rig_status")}, GATE=gate)
adapter = V2ToolAdapter(tools)


class Chat:
    async def __call__(self, _messages, _model):
        return '{"steps":[{"tool":"rig_status","args":{}}],"rationale":"read status"}'


def readiness():
    return {
        "schema": "kaliv-agent3-task-readiness/v1",
        "selected_surface": "agent3_readonly",
        "candidate_surface": "agent3_readonly",
        "fallback_surface": "agent2",
        "eligible_for_task_ui": True,
        "operator_enabled": True,
        "normal_chat_route_unchanged": True,
        "production_activation": False,
        "reason": "agent3_readonly_selected",
        "reasons": [],
        "pilot": {"report_sha256": "a" * 64, "candidate_git_sha": "b" * 40},
        "rig_validation": {"report_sha256": "c" * 64},
    }


surface_store = AgentRunStore(str(root / "surface.db"))
orchestrator = Agent3Orchestrator(surface_store, adapter.execute)
plans = PlanStore(str(root / "plans.db"))
pool = TaskExecutionPool(1)
app = FastAPI()
app.include_router(
    build_task_surface_router(
        adapter, orchestrator, plans, readiness, pool,
        planner=TypedPlanner(adapter, chat_fn=Chat()),
    )
)
client = TestClient(app)
preview = client.post("/experimental/agent3/task/plan", json={"message": "status"})
started = client.post(f"/experimental/agent3/task/plans/{preview.json()['plan_id']}/start")
run_id = started.json()["run"]["id"]
gate.started.wait(timeout=5)
running = client.get(f"/experimental/agent3/task/runs/{run_id}").json()
check(
    running.get("continuity_contract") == CONTRACT
    and running.get("task_id") == run_id
    and running.get("revision") == surface_store.revision(run_id)
    and running.get("revision", 0) >= 1,
    "the task response carries task id and the stored revision",
)
check(
    running.get("presentation") == present(RunState(running["run"]["state"])),
    "the task response presents the state it returns",
)
again = client.get(f"/experimental/agent3/task/runs/{run_id}").json()
check(
    again["revision"] == running["revision"] and again["task_id"] == running["task_id"],
    "re-reading an unchanged task gives the same id and revision (reconnect)",
)
cancelled = client.post(f"/experimental/agent3/task/runs/{run_id}/cancel").json()
gate.release.set()

# --- A run that unexpectedly waits for confirmation never leaks a stale view. -
source = surface_store.snapshot(run_id)
waiting = AgentRun.from_json(source.run.to_json())
waiting.id = "waiting-" + run_id
waiting.state = RunState.WAITING_CONFIRMATION
bound_payload = next(e["payload"] for e in source.events if e["kind"] == "task_surface_bound")
surface_store.save_with_event(waiting, "task_surface_bound", bound_payload)
waiting_before = surface_store.revision(waiting.id)
refused = client.get(f"/experimental/agent3/task/runs/{waiting.id}")
check(
    refused.status_code == 500
    and "revision" not in refused.json()
    and "presentation" not in refused.json(),
    "the waiting-for-confirmation branch returns no continuity fields at all",
)
after_cancel = client.get(f"/experimental/agent3/task/runs/{waiting.id}").json()
check(
    after_cancel["revision"] > waiting_before
    and after_cancel["revision"] == surface_store.revision(waiting.id)
    and after_cancel["run"]["state"] == "cancelled"
    and after_cancel["presentation"] == present(RunState.CANCELLED),
    "the next read is one fresh snapshot of the cancelled run",
)
check(
    cancelled["revision"] > running["revision"]
    and cancelled["presentation"]["phase"] == "cancelled"
    and cancelled["presentation"]["terminal"] is True,
    "a cancel shows a newer revision and a terminal cancelled phase",
)
pool.shutdown()
client.close()
plans.close()
surface_store._conn.close()

# Restart the surface on the same database: same task, same revision.
restarted_store = AgentRunStore(str(root / "surface.db"))
restarted_plans = PlanStore(str(root / "plans.db"))
restarted_pool = TaskExecutionPool(1)
restarted_app = FastAPI()
restarted_app.include_router(
    build_task_surface_router(
        adapter, Agent3Orchestrator(restarted_store, adapter.execute),
        restarted_plans, readiness, restarted_pool,
        planner=TypedPlanner(adapter, chat_fn=Chat()),
    )
)
restarted_client = TestClient(restarted_app)
after = restarted_client.get(f"/experimental/agent3/task/runs/{run_id}").json()
check(
    after.get("task_id") == run_id and after.get("revision") == restarted_store.revision(run_id)
    and after.get("revision", 0) >= cancelled["revision"],
    "after a worker restart the task keeps its id and a revision no older than before",
)
restarted_pool.shutdown()
restarted_client.close()
restarted_plans.close()
restarted_store._conn.close()

print(f"\n{passed} passed, {failed} failed")
raise SystemExit(1 if failed else 0)
