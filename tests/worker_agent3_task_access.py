"""Whose a task is, and who may see and stop it (Unified U3, docs/system/UNIFIED_U3_TASK_CONTINUITY.md)."""
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agent3 import capability_probe  # noqa: E402
from app.agent3.core import Agent3Orchestrator, AgentRun, AgentRunStore, AgentStep, RiskClass, RoutePlan, RouteKind, RunState, TurnRequest  # noqa: E402
from app.agent3.integration import V2ToolAdapter  # noqa: E402
from app.agent3.plan_store import PlanStore  # noqa: E402
from app.agent3.planner import TypedPlanner  # noqa: E402
from app.agent3.production_mount import close_agent3, mount_agent3  # noqa: E402
from app.agent3.replan_preview import StoredReplanPreview  # noqa: E402
from app.agent3.task_access import ALL_TASKS, DEVICE_HEADER, TASKS_HEADER, TaskAccess  # noqa: E402
from app.agent3.task_surface import TaskExecutionPool, build_task_surface_router  # noqa: E402

TASK = "/experimental/agent3/task"
RUNS = "/experimental/agent3/runs"
NOBODY = {}
PHONE = {DEVICE_HEADER: "phone", TASKS_HEADER: "own"}
PC = {DEVICE_HEADER: "pc", TASKS_HEADER: "own"}
PC_ALL = {DEVICE_HEADER: "pc", TASKS_HEADER: ALL_TASKS}
DEVELOPERS = {"route": "rig_tools_local", "steps": 0, "review_reads": False}  # how the developer routes say that a run is made


class Gate:
    enabled, state_error = True, None

    def __init__(self):
        self.go = threading.Event()
        self.go.set()

    def is_enabled(self, _name):
        return True

    def propose(self, _name, _args, _conversation_id, **_more):
        self.go.wait(10)
        return {"status": "executed", "result": {"ok": True}}


def readiness():
    return dict(READY)


READY = {
        "selected_surface": "agent3_readonly", "candidate_surface": "agent3_readonly", "fallback_surface": "agent2", "eligible_for_task_ui": True,
        "operator_enabled": True, "normal_chat_route_unchanged": True, "production_activation": False, "reason": "agent3_readonly_selected", "reasons": [],
        "pilot": {"report_sha256": "a" * 64, "candidate_git_sha": "b" * 40}, "rig_validation": {"report_sha256": "c" * 64},
}


class Rig:
    """The task surface as the worker mounts it, over files that outlive it."""

    def __init__(self, root, gate, *, older=False):
        """[older]: as the version before this wrote, with nobody's name on anything."""
        tool = SimpleNamespace(
            name="rig_status", risk="read", impact="read", sensitivity="operational", idempotent=True, description="status", params={"type": "object", "properties": {}},
            isolate=False, schedulable=True, unschedulable_because="", env_allow=(), network="none", network_destinations=(), cancellation="none", human_summary=lambda _args: "status")
        adapter = V2ToolAdapter(SimpleNamespace(REGISTRY={"rig_status": tool}, GATE=gate))

        async def plans(_messages, _model):
            return '{"steps":[{"tool":"rig_status","args":{}}],"rationale":"status"}'
        self.store = AgentRunStore(str(root / "runs.db"))
        self.plans, self.pool = PlanStore(str(root / "plans.db")), TaskExecutionPool(2)
        app = FastAPI()
        app.include_router(build_task_surface_router(
            adapter, Agent3Orchestrator(self.store, adapter.execute), self.plans, readiness, self.pool, planner=TypedPlanner(adapter, chat_fn=plans), access=None if older else TaskAccess(self.store)))
        self.older, self.client = older, TestClient(app)

    def close(self):
        if self.older:
            self.store._conn.execute("DROP TABLE agent_run_owners")
        self.client.close()
        self.pool.shutdown()
        self.plans.close()
        self.store._conn.close()


class Access(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.gate = Path(folder.name), Gate()
        probe = mock.patch.object(capability_probe, "measure", lambda **_more: {"worker_ready": True, "rig_reachable": True, "rag_ready": True, "measured_at": 0.0})
        probe.start()
        self.addCleanup(probe.stop)
        self.rig = Rig(self.root, self.gate)
        self.addCleanup(lambda: self.rig.close())

    def ask(self, method, path, who, **more):
        return self.rig.client.request(method, TASK + path, headers=who, **more)

    def plan(self, who):
        return self.ask("POST", "/plan", who, json={"message": "status"}).json()["plan_id"]

    def started(self, who):
        answer = self.ask("POST", f"/plans/{self.plan(who)}/start", who)
        self.assertEqual(answer.status_code, 202, answer.text)
        return answer.json()["task_id"]

    def done(self, run, who):
        for _ in range(200):
            answer = self.ask("GET", f"/runs/{run}", who).json()
            if answer["terminal"]:
                return answer
            time.sleep(0.02)
        self.fail("it did not end")

    def test_a_task_is_its_devices_and_others_need_the_grant(self):
        run = self.started(PHONE)
        mine = self.done(run, PHONE)
        for who in (PC, NOBODY, {TASKS_HEADER: ALL_TASKS}, {DEVICE_HEADER: " ", TASKS_HEADER: ALL_TASKS}, {DEVICE_HEADER: "pc", TASKS_HEADER: "ALL"}):
            for method, path in (("GET", f"/runs/{run}"), ("POST", f"/runs/{run}/cancel")):
                refused, missing = self.ask(method, path, who), self.ask(method, path.replace(run, "nothing"), who)
                self.assertEqual((refused.status_code, refused.json()), (404, missing.json()))  # it does not tell that there is one
        theirs = self.ask("GET", f"/runs/{run}", PC_ALL).json()
        self.assertEqual(theirs, mine)  # the same task, revision, state and history
        self.assertNotIn("phone", str(theirs))  # and not whose it is

    def test_the_same_task_after_a_restart(self):
        run = self.started(PHONE)
        before = self.done(run, PHONE)
        self.rig.close()
        self.rig = Rig(self.root, self.gate)
        for who in (PHONE, PC_ALL):
            after = self.ask("GET", f"/runs/{run}", who).json()
            self.assertEqual((after["task_id"], after["revision"], after["events"]), (run, before["revision"], before["events"]))
        self.assertEqual(self.ask("GET", f"/runs/{run}", PC).status_code, 404)

    def test_another_device_can_stop_it_only_with_the_grant(self):
        self.gate.go.clear()
        self.addCleanup(self.gate.go.set)
        run = self.started(PHONE)
        revision = self.ask("GET", f"/runs/{run}", PHONE).json()["revision"]
        self.assertEqual(self.ask("POST", f"/runs/{run}/cancel", PC).status_code, 404)
        self.assertEqual(self.ask("GET", f"/runs/{run}", PHONE).json()["run"]["state"], RunState.RUNNING.value)
        self.assertEqual(self.ask("POST", f"/runs/{run}/cancel", PC_ALL).json()["run"]["state"], RunState.CANCELLED.value)
        seen = self.ask("GET", f"/runs/{run}", PHONE).json()
        self.assertEqual(seen["run"]["state"], RunState.CANCELLED.value)
        self.assertGreater(seen["revision"], revision)

    def test_a_plan_is_started_by_who_made_it_and_is_not_used_up_by_others(self):
        self.assertEqual(self.ask("POST", "/plan", NOBODY, json={"message": "status"}).status_code, 403)
        plan = self.plan(PHONE)
        for who, code in ((PC, 409), (PC_ALL, 409), (NOBODY, 403)):
            self.assertEqual(self.ask("POST", f"/plans/{plan}/start", who).status_code, code)
        run = self.ask("POST", f"/plans/{plan}/start", PHONE).json()["task_id"]
        self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PHONE).json()["task_id"], run)  # asked again: the same
        refused = self.ask("POST", f"/plans/{plan}/start", PC_ALL)
        self.assertEqual((refused.status_code, run in refused.text), (409, False))

    def test_another_devices_plan_is_refused_as_one_that_is_not_there_however_the_rig_is(self):
        plan = self.plan(PHONE)
        def answers(who):
            return [(answer.status_code, answer.json()) for answer in (self.ask("POST", f"/plans/{which}/start", who) for which in (plan, "nothing"))]
        refused = (409, {"detail": {"reason": "task_start_refused"}})
        for how, rig in (("as it is", mock.patch.object(self.rig.pool, "reserve", self.rig.pool.reserve)), ("full", mock.patch.object(self.rig.pool, "reserve", lambda: False)),
                         ("not ready", mock.patch.dict(READY, {"selected_surface": "agent2", "eligible_for_task_ui": False}))):
            with self.subTest(how), rig:
                for who in (PC, PC_ALL):
                    self.assertEqual(answers(who), [refused, refused])
                if how != "as it is":  # its own device is told how the rig is, and the plan is not used up by it
                    self.assertNotEqual(self.ask("POST", f"/plans/{plan}/start", PHONE).status_code, 202)
        self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PHONE).status_code, 202)

    def test_it_is_never_there_without_its_owner(self):
        """Also if the start is cut off right after the owner, or right after the task, is written."""
        for where in ("save_with_event", "event"):
            with self.subTest(where):
                plan = self.plan(PHONE)
                with mock.patch.object(self.rig.store, where, side_effect=OSError("cut off")):
                    self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PHONE).status_code, 503)
                owners = [self.rig.store.owner(run.id) for run in self.rig.store.recent(200)]
                self.assertEqual(set(owners) - {"phone"}, set())
                self.rig.close()
                self.rig = Rig(self.root, self.gate)
                self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PC_ALL).status_code, 409)
                run = self.ask("POST", f"/plans/{plan}/start", PHONE).json()["task_id"]
                self.assertEqual(self.rig.store.owner(run), "phone")
                self.assertEqual(self.ask("GET", f"/runs/{run}", PC).status_code, 404)

    def test_one_whose_owner_is_not_known_needs_the_grant(self):
        """A task from before this. Nobody can say who started it."""
        run = self.started(PHONE)
        self.done(run, PHONE)
        self.rig.store._conn.execute("DELETE FROM agent_run_owners")
        self.rig.store._conn.commit()
        self.upgraded()
        self.assertEqual([self.ask("GET", f"/runs/{run}", who).status_code for who in (PHONE, PC, NOBODY, PC_ALL)], [404, 404, 404, 200])

    def upgraded(self):
        self.rig.close()
        self.rig = Rig(self.root, self.gate)

    def older(self):
        self.rig.close()
        for path in self.root.iterdir():
            path.unlink()
        self.rig = Rig(self.root, self.gate, older=True)

    def test_what_an_older_version_left_when_the_rig_is_upgraded(self):
        # A task that is accepted, and ended: as it was, for who may see it, by its plan too.
        self.older()
        plan = self.plan(NOBODY)
        run = self.ask("POST", f"/plans/{plan}/start", NOBODY).json()["task_id"]
        before = self.done(run, NOBODY)
        unstarted = self.plan(NOBODY)
        self.upgraded()
        for who in (PHONE, PC):
            refused = self.ask("POST", f"/plans/{plan}/start", who)
            self.assertEqual((refused.status_code, refused.json()["detail"]), (409, {"reason": "task_owner_unknown"}))
            self.assertEqual(self.ask("GET", f"/runs/{run}", who).status_code, 404)
        self.assertEqual(self.ask("POST", f"/plans/{plan}/start", NOBODY).status_code, 403)
        for again in (self.ask("POST", f"/plans/{plan}/start", PC_ALL), self.ask("GET", f"/runs/{run}", PC_ALL)):
            self.assertEqual({name: again.json()[name] for name in ("task_id", "revision", "events", "run")}, {name: before[name] for name in ("task_id", "revision", "events", "run")})
        self.assertEqual(self.rig.store.owner(run), "")  # and it is still nobody's
        # A plan that was not started is not started now, by anybody.
        for who in (PHONE, PC_ALL):
            self.assertEqual(self.ask("POST", f"/plans/{unstarted}/start", who).json()["detail"], {"reason": "task_start_refused"})
        self.assertEqual(len(self.rig.store.recent(200)), 1)

    def test_a_start_that_an_older_version_did_not_get_to_the_end(self):
        for where, became in (("save_with_event", False), ("event", True)):
            with self.subTest(where):
                self.older()
                plan = self.plan(NOBODY)
                with mock.patch.object(self.rig.store, where, side_effect=OSError("cut off")):
                    self.assertEqual(self.ask("POST", f"/plans/{plan}/start", NOBODY).status_code, 503)
                self.upgraded()
                left = [run.id for run in self.rig.store.recent(200)]
                self.assertEqual(len(left), int(became))
                for who in (PHONE, PC):
                    self.assertEqual(self.ask("POST", f"/plans/{plan}/start", who).json()["detail"], {"reason": "task_owner_unknown" if became else "task_start_refused"})
                self.assertEqual([run.id for run in self.rig.store.recent(200)], left)
                answer = self.ask("POST", f"/plans/{plan}/start", PC_ALL)
                if not became:
                    self.assertEqual((answer.status_code, answer.json()["detail"], self.rig.store.recent(200)), (409, {"reason": "task_start_refused"}, []))
                    self.assertEqual(self.rig.plans.start_recovery(plan)[0], "refused")  # settled, and not pending for ever
                else:
                    self.assertEqual((answer.status_code, answer.json()["task_id"]), (202, left[0]))
                    self.assertEqual(self.done(left[0], PC_ALL)["run"]["state"], RunState.COMPLETED.value)
                    self.assertEqual(self.rig.store.owner(left[0]), "")

    def test_a_read_that_was_cut_off_by_the_upgrade_goes_on_in_the_same_task(self):
        self.older()
        plan = self.plan(NOBODY)
        with mock.patch.object(self.rig.pool, "submit_reserved", lambda *_args: self.rig.pool.release_reserved()):  # it ended before the read began
            run = self.ask("POST", f"/plans/{plan}/start", NOBODY).json()["task_id"]
        self.upgraded()
        self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PHONE).json()["detail"], {"reason": "task_owner_unknown"})
        self.assertEqual(self.rig.store.load(run).state, RunState.RUNNING)
        self.assertEqual(self.ask("POST", f"/plans/{plan}/start", PC_ALL).json()["task_id"], run)
        self.assertEqual(self.done(run, PC_ALL)["run"]["state"], RunState.COMPLETED.value)
        self.assertEqual([one.id for one in self.rig.store.recent(200)], [run])

    def listed(self, who, **query):
        answer = self.ask("GET", "/runs", who, params=query)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def test_a_device_has_a_list_of_the_tasks_it_may_see(self):
        mine = [self.started(PHONE) for _ in range(3)]
        theirs = self.started({DEVICE_HEADER: "tablet", TASKS_HEADER: "own"})
        for run in mine:
            self.done(run, PHONE)
        self.done(theirs, PC_ALL)
        self.assertEqual([task["task_id"] for task in self.listed(PHONE)["tasks"]], mine[::-1])
        self.assertEqual([task["task_id"] for task in self.listed(PC_ALL)["tasks"]], [theirs, *mine[::-1]])
        self.assertEqual(self.listed(PC), {"continuity_contract": "kaliv-task-continuity/v1", "tasks": [], "next_before": None})
        for who in (NOBODY, {TASKS_HEADER: ALL_TASKS}):
            self.assertEqual(self.ask("GET", "/runs", who).status_code, 403)
        one, opened = self.listed(PC_ALL)["tasks"][1], self.ask("GET", f"/runs/{mine[2]}", PC_ALL).json()
        self.assertEqual(set(one), {"task_id", "revision", "state", "presentation", "created_at", "updated_at"})  # not what was asked, and not whose
        self.assertEqual({name: one[name] for name in ("task_id", "revision", "presentation")}, {name: opened[name] for name in ("task_id", "revision", "presentation")})
        self.assertEqual((one["state"], one["updated_at"]), (opened["run"]["state"], opened["run"]["updated_at"]))
        self.assertLessEqual(one["created_at"], one["updated_at"])
        self.assertLess(abs(one["created_at"] - time.time()), 60)

    def test_the_list_comes_in_pages_that_neither_repeat_nor_skip(self):
        runs = [self.started(PHONE if number % 2 else PC) for number in range(7)]
        for run in runs:
            self.done(run, PC_ALL)
        for who, may in ((PC_ALL, runs), (PHONE, runs[1::2]), (PC, runs[::2])):
            for limit in (1, 2, 3, 4, 50):
                seen, before = [], None
                while True:
                    page = self.listed(who, limit=limit, **({"before": before} if before else {}))
                    self.assertLessEqual(len(page["tasks"]), limit)
                    seen, before = seen + [task["task_id"] for task in page["tasks"]], page["next_before"]
                    self.assertEqual(before is None, len(seen) == len(may), (who, limit))  # and no page too many
                    if len(seen) <= limit:  # meanwhile: an old one changes, and the order stays
                        self.rig.store.event(runs[0], "later", {})
                        self.rig.store.save(self.rig.store.load(runs[0]))
                    if before is None:
                        break
                self.assertEqual(seen, may[::-1], (who, limit))
        hidden, missing = (self.ask("GET", "/runs", PHONE, params={"before": which}) for which in (runs[0], "nothing"))
        self.assertEqual((hidden.status_code, hidden.json()), (404, {"detail": "task run not found"}))
        self.assertEqual(hidden.json(), missing.json())
        for query in ({"limit": 0}, {"limit": 51}, {"limit": "x"}, {"before": "x" * 201}):
            self.assertEqual(self.ask("GET", "/runs", PHONE, params=query).status_code, 422, query)

    def test_the_list_has_what_the_surface_can_open_and_no_more(self):
        known = self.started(PHONE)
        self.done(known, PHONE)
        plan = self.plan(PHONE)
        with mock.patch.object(self.rig.store, "event", side_effect=OSError("cut off")):  # there, and its history does not say so yet
            self.ask("POST", f"/plans/{plan}/start", PHONE)
        own = AgentRun(request=TurnRequest(message="status"), route=RoutePlan(RouteKind.DIRECT_RIG, "test", False, True, False, False), steps=[])
        self.rig.store.save_with_event(own, "run_created", DEVELOPERS)
        self.rig.store.event(own.id, "task_surface_bound", {})  # whose it is not decides, whatever its history says
        self.assertEqual(len(self.rig.store.recent(200)), 3)
        for who in (PHONE, PC_ALL):
            self.assertEqual([task["task_id"] for task in self.listed(who)["tasks"]], [known])
        self.rig.store._conn.execute("UPDATE agent_runs SET payload = 'no json' WHERE id = ?", (known,))  # the list does not read it
        self.assertEqual(len(self.listed(PHONE)["tasks"]), 1)

    def test_an_older_versions_task_is_in_the_list_only_with_the_grant(self):
        self.older()
        run = self.ask("POST", f"/plans/{self.plan(NOBODY)}/start", NOBODY).json()["task_id"]
        self.done(run, NOBODY)
        self.upgraded()
        self.assertEqual([[task["task_id"] for task in self.listed(who)["tasks"]] for who in (PHONE, PC, PC_ALL)], [[], [], [run]])

    def test_a_task_does_not_change_hands(self):
        run = self.started(PHONE)
        for other in ("pc", ""):
            self.assertRaises(ValueError, self.rig.store.set_owner, run, other)
        self.assertEqual(self.rig.store.owner(run), "phone")


class EveryDoor(unittest.TestCase):
    """The whole surface as the worker mounts it: every route with a run in its path, and the list."""

    def mounted(self):
        app = FastAPI()
        self.assertTrue(mount_agent3(app))
        self.addCleanup(close_agent3, app)
        self.app, self.store, self.client = app, app.state.agent3_orchestrator.store, TestClient(app)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = {name: value for name, value in os.environ.items() if not name.startswith(("KALIV_", "MODELRIG_"))}
        patch = mock.patch.dict(os.environ, {**env, "KALIV_DATA_DIR": folder.name, "KALIV_AGENT3_ENABLED": "1"}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.mounted()
        self.task, self.other = self.run_of("phone"), self.run_of(None)

    def run_of(self, owner, *, made=None, retry_of=None, risk=None, route=RouteKind.RIG_TOOLS_LOCAL, **asked):
        request = TurnRequest(**{"message": "status", "mode": "rig", "tools": True, **asked}, retry_of_run_id=retry_of, original_route=RouteKind.RIG_TOOLS_LOCAL if retry_of else None)
        steps = [AgentStep(tool="note_append", args={}, risk=risk)] if risk else []
        run = AgentRun(request=request, route=RoutePlan(route, "test", False, True, True, False), steps=steps)
        run.state = RunState.COMPLETED
        if owner:
            self.store.set_owner(run.id, owner)
        self.store.save_with_event(run, "run_created", made or {"route": "rig_tools_local", "steps": 0})
        return run.id

    def doors(self):
        for path, operations in self.app.openapi()["paths"].items():
            if "{run_id}" in path:
                yield from ((method.upper(), path) for method in operations)

    def test_none_of_them_shows_or_changes_another_devices_task(self):
        doors = list(self.doors())
        self.assertGreaterEqual(len(doors), 11, doors)
        for method, path in doors:
            for who in (NOBODY, PC) + (() if method == "GET" or path.endswith("/cancel") else (PC_ALL,)):
                before = self.store.revision(self.task)
                with self.subTest(f"{method} {path} {who}"):
                    answer = self.client.request(method, path.replace("{run_id}", self.task), headers=who, json={})
                    self.assertEqual(answer.status_code, 404, answer.text)
                    self.assertEqual(answer.json(), {"detail": "task run not found" if "/task/" in path else "run not found"})
                    self.assertEqual(self.store.revision(self.task), before)

    def test_every_door_says_the_same_of_one_that_is_not_there(self):
        for method, path in self.doors():
            for body in ({}, {"not": "asked for"}, []):  # also one that the route would refuse
                for who in (NOBODY, PC):
                    with self.subTest(f"{method} {path} {body} {who}"):
                        hidden, missing = (self.client.request(method, path.replace("{run_id}", run), headers=who, json=body) for run in (self.task, "nothing"))
                        self.assertEqual((hidden.status_code, hidden.json()), (missing.status_code, missing.json()))

    def test_every_route_without_a_run_in_its_path_is_one_that_was_thought_of(self):
        """The guard cannot see them. A new one is put in here when it is known that it does not reach another's task."""
        prefix = "/experimental/agent3"
        known = {  # what keeps each from it
            "/runs": "the list has only what may be seen", "/replan-previews/{preview_id}/apply": "asks who may change its run", "/task/plan": "makes one's own", "/task/runs": "the list has only what may be seen",
            "/task/plans/{plan_id}/start": "a plan is its device's", "/plan": "the developer's own", "/plans/{plan_id}/start": "the developer's own, in a store of their own",
            "/status": "no run", "/capabilities": "no run", "/task-readiness": "no run"}
        routes = {(method.upper(), path.removeprefix(prefix)) for path, methods in self.app.openapi()["paths"].items() for method in methods
                  if path.startswith(prefix) and "{run_id}" not in path and not path.startswith(prefix + "/memory")}
        self.assertEqual(routes, {("GET" if path in ("/runs", "/task/runs", "/status", "/capabilities", "/task-readiness") else "POST", path) for path in known})

    def left_by_an_older_version(self):
        """Three ended runs without an owner: a task, a task cut off before its history said so, and the developer's own.
        Then the rig is upgraded, and again."""
        bound, cut_off, own = self.run_of(None), self.run_of(None), self.run_of(None, made=DEVELOPERS)
        self.store.event(bound, "task_surface_bound", {"surface": "agent3_readonly"})
        plans = self.app.state.agent3_task_plan_store
        plan = plans.save('{"no": "device"}')[0]
        plans.claim_task_start(plan, cut_off, "{}")
        self.upgrade(bound, cut_off, own)
        return bound, cut_off, own

    def upgrade(self, *older):
        """[older] were made by a version that wrote nothing of whose they were. The worker is started twice."""
        self.store._conn.executemany("DELETE FROM agent_run_owners WHERE run_id = ?", [(run,) for run in older])
        self.store._conn.commit()
        for _ in range(2):
            close_agent3(self.app)
            self.mounted()

    def test_an_older_versions_task_is_not_one_of_the_developers_runs(self):
        bound, cut_off, own = self.left_by_an_older_version()
        self.assertEqual([self.store.owner(run) for run in (bound, cut_off, own, self.task)], ["", "", None, "phone"])
        for method, path in self.doors():
            see_or_stop = method == "GET" or path.endswith("/cancel")
            for run in (bound, cut_off):
                for who in (NOBODY, {DEVICE_HEADER: "", TASKS_HEADER: ALL_TASKS}, PHONE, PC) + (() if see_or_stop else (PC_ALL,)):
                    with self.subTest(f"{method} {path} {who}"):
                        hidden, missing = (self.client.request(method, path.replace("{run_id}", which), headers=who, json={}) for which in (run, "nothing"))
                        self.assertEqual((hidden.status_code, hidden.json()), (404, missing.json()))
        for who, sees in ((NOBODY, {own, self.other}), (PC, {own, self.other}), (PHONE, {own, self.other, self.task}), (PC_ALL, {own, self.other, self.task, bound, cut_off})):
            self.assertEqual({run["id"] for run in self.client.get(RUNS, headers=who).json()["runs"]}, sees, who)
        for _ in range(3):
            self.store.save(self.store.load(bound))  # the latest, and takes no room
        self.assertEqual(len(self.client.get(RUNS, headers=PC, params={"limit": 2}).json()["runs"]), 2)
        self.assertEqual(self.client.get(f"{RUNS}/{bound}", headers=PC_ALL).status_code, 200)
        self.assertEqual([self.client.get(f"{RUNS}/{own}", headers=who).status_code for who in (NOBODY, PC)], [200, 200])

    def test_an_older_run_is_open_only_if_who_made_it_has_said_so(self):
        """Its plan is cleared away and its history never said that it was a task."""
        campaign = {"route": "rig_tools_local", "steps": 1, "campaign_id": "c", "dispatch_id": "d"}
        proof = [self.run_of(None, made=made) for made in (DEVELOPERS, {**DEVELOPERS, "review_reads": True, "steps": 3, "route": "local_rag"}, campaign)]
        said = [{"route": "rig_tools_local", "steps": 0}, {"steps": 1}, {"review_reads": False}, {**DEVELOPERS, "review_reads": "no"}, {**DEVELOPERS, "review_reads": 0}, {**DEVELOPERS, "review_reads": None},
                {**DEVELOPERS, "steps": "0"}, {**DEVELOPERS, "steps": True}, {**DEVELOPERS, "steps": -1}, {**DEVELOPERS, "route": "another"}, {**DEVELOPERS, "route": None}, {**DEVELOPERS, "route": ["rig_tools_local"]},
                {**DEVELOPERS, "more": 1}, {"route": "rig_tools_local", "steps": 0, "another": "word"}, {**campaign, "dispatch_id": ""}, {**campaign, "campaign_id": 1}, {**campaign, "review_reads": False},
                {name: value for name, value in campaign.items() if name != "dispatch_id"}, [DEVELOPERS], "review_reads", "[" * 7000, '{"route": "rig_tools_loc', "null", "7"]
        doubt = [self.run_of(None, made=made) for made in said]
        doubt += [self.run_of(None, risk=RiskClass.WRITE), self.run_of(None, rag="no"), self.run_of(None, mode="cloud"), self.run_of(None, tools=False)]  # what is in the run is no proof
        twice, never = self.run_of(None, made=DEVELOPERS), self.run_of(None, made=DEVELOPERS)
        self.store.event(twice, "run_created", DEVELOPERS)
        self.store._conn.execute("UPDATE agent_events SET kind = 'run_blocked' WHERE run_id = ?", (never,))
        doubt += [twice, never]
        self.upgrade(*proof, *doubt)
        self.assertEqual([self.store.owner(run) for run in proof], [None] * 3)
        self.assertEqual([(made, self.store.owner(run)) for made, run in zip(said + [None] * 6, doubt)], [(made, "") for made in said + [None] * 6])
        for who, sees in ((NOBODY, {*proof, self.other}), (PC, {*proof, self.other})):
            self.assertEqual({run["id"] for run in self.client.get(RUNS, headers=who, params={"limit": 200}).json()["runs"]}, sees)
        for run in doubt:
            self.assertEqual([self.client.get(f"{RUNS}/{run}", headers=who).status_code for who in (NOBODY, PC)], [404, 404])

    def test_one_that_cannot_be_read_is_not_there_for_others(self):
        """Older, and somebody's: at every door the answer of one that is not there, and the rest of the rig goes on."""
        spoilt = ("no json", "[]", "{}", "null", "json_set(payload, '$.route.kind', 'another')", "json_set(payload, '$.request.retry_of_run_id', json('[1]'))", "json_remove(payload, '$.request')")
        older = [self.run_of(None, made=DEVELOPERS) for _ in spoilt]
        begun = self.run_of(None)
        plans = self.app.state.agent3_task_plan_store
        plan = plans.save('{"no": "device"}')[0]
        plans.claim_task_start(plan, begun, "{}")
        for run, how in zip((*older, self.task, begun), (*spoilt, "no json", "no json")):
            self.store._conn.execute(f"UPDATE agent_runs SET payload = {how if how.startswith('json_') else repr(how)} WHERE id = ?", (run,))
        self.upgrade(*older, begun)
        self.assertEqual([self.store.owner(run) for run in (*older, begun, self.task)], [""] * (len(older) + 1) + ["phone"])
        client = TestClient(self.app, raise_server_exceptions=False)
        for method, path in self.doors():
            for run in (*older, self.task):
                for who in (NOBODY, PC):
                    hidden, missing = (client.request(method, path.replace("{run_id}", which), headers=who, json={}) for which in (run, "nothing"))
                    self.assertEqual((hidden.status_code, hidden.json()), (404, missing.json()), (method, path, run))
        self.assertEqual({run["id"] for run in client.get(RUNS, headers=PC).json()["runs"]}, {self.other})
        refused = client.post(f"{TASK}/plans/{plan}/start", headers=PC)
        self.assertEqual((refused.status_code, refused.json()["detail"]), (409, {"reason": "task_owner_unknown"}))

    def test_a_copy_that_an_older_version_made_is_what_it_was_made_from(self):
        task, own = self.run_of(None), self.run_of(None, made=DEVELOPERS)
        self.store.event(task, "task_surface_bound", {"surface": "agent3_readonly"})
        copies = {}
        for name, first in (("task", task), ("own", own), ("owned", self.task), ("gone", "nothing")):  # an owned one too: the rig went back to the older version for a while
            copies[name] = [first]
            for _ in range(3):
                copies[name].append(self.run_of(None, made=DEVELOPERS, retry_of=copies[name][-1]))
        ring = [self.run_of(None, made=DEVELOPERS, retry_of="later")]
        ring.append(self.run_of(None, made=DEVELOPERS, retry_of=ring[0]))
        self.store._conn.execute("UPDATE agent_runs SET payload = json_set(payload, '$.request.retry_of_run_id', ?) WHERE id = ?", (ring[1], ring[0]))
        self.upgrade(task, own, *ring, *(run for made in copies.values() for run in made[1:]))
        owners = {name: [self.store.owner(run) for run in made[1:]] for name, made in copies.items()}
        self.assertEqual(owners, {"task": [""] * 3, "own": [None] * 3, "owned": [""] * 3, "gone": [""] * 3})
        self.assertEqual([self.store.owner(run) for run in ring], ["", ""])
        seen = {run["id"] for run in self.client.get(RUNS, headers=PC, params={"limit": 200}).json()["runs"]}
        self.assertEqual(seen, {self.other, *copies["own"]})
        self.assertEqual(self.client.post(f"{RUNS}/{copies['own'][-1]}/retry", headers=PC, json={}).status_code, 200)

    def test_every_run_that_is_made_now_says_what_it_is(self):
        again = self.client.post(f"{RUNS}/{self.other}/retry", headers=PC, json={}).json()["run"]["id"]
        self.assertEqual([self.store.owner(run) for run in (self.task, self.other, again)], ["phone", None, None])
        self.assertEqual(self.store.unsettled(), [])
        older = self.run_of(None)
        self.store._conn.execute("DELETE FROM agent_run_owners WHERE run_id = ?", (older,))
        self.store._conn.commit()
        self.store.save(self.store.load(older))  # to write it again says nothing of where it is from
        self.store.save_with_event(self.store.load(older), "more", {})
        self.assertEqual([run for run, *_ in self.store.unsettled()], [older])
        self.assertEqual([self.client.get(f"{RUNS}/{older}", headers=who).status_code for who in (NOBODY, PC)], [404, 404])
        self.assertNotIn(older, [run["id"] for run in self.client.get(RUNS, headers=PC).json()["runs"]])

    def test_a_replan_is_applied_only_by_who_may_change_the_task(self):
        """And nobody else uses the preview up."""
        previews = self.app.state.agent3_replan_preview_service
        def preview(run):
            stored = StoredReplanPreview(run_id=run, before_digest="a" * 64, revision=0, replan_count=0, rationale="why", prompt_sha256="b" * 64, model=None, window_start=0, window_end=0,
                                         removable_step_ids=(), immutable_prefix_ids=(), immutable_tail_ids=(), steps=()).to_json()
            return f"{previews.preview_store.save(stored)[0]}.{hashlib.sha256(stored.encode()).hexdigest()}"
        def apply(which, who):
            answer = self.client.post(f"/experimental/agent3/replan-previews/{which}/apply", headers=who)
            return answer.status_code, answer.json()
        bound, _cut_off, own = self.left_by_an_older_version()
        previews = self.app.state.agent3_replan_preview_service
        missing = "nothing." + "a" * 64
        for run, may, may_not in ((self.task, PHONE, (NOBODY, PC, PC_ALL)), (bound, None, (NOBODY, PHONE, PC, PC_ALL)), (own, PC, ())):
            which = preview(run)
            used = mock.patch.object(previews.preview_store, "consume", wraps=previews.preview_store.consume)
            with self.subTest(run), used as consumed:
                for who in may_not:
                    self.assertEqual(apply(which, who), (409, {"detail": "plan not found"}))
                consumed.assert_not_called()
                if may:
                    self.assertIn("stale", apply(which, may)[1]["detail"])  # it got as far as the run
                    self.assertIn("used", apply(which, may)[1]["detail"])
                    for who in may_not:  # also now
                        self.assertEqual(apply(which, who), apply(missing, who))

    def test_a_task_is_not_copied_into_a_run_that_everybody_may_see(self):
        before = len(self.store.recent(200))
        answer = self.client.post(f"{RUNS}/{self.task}/retry", headers=PHONE, json={})
        self.assertEqual((answer.status_code, answer.json()), (409, {"detail": "a task is not retried here; plan it again"}))
        self.assertEqual(len(self.store.recent(200)), before)
        self.assertEqual(self.client.post(f"{RUNS}/{self.other}/retry", headers=PC, json={}).status_code, 200)  # a run of their own is
        self.assertEqual(len(self.store.recent(200)), before + 1)

    def test_the_surface_is_mounted_with_it(self):
        answer = self.client.post(f"{TASK}/plan", headers=NOBODY, json={"message": "status"})
        self.assertEqual((answer.status_code, answer.json()["detail"]), (403, {"reason": "task_device_required"}))

    def test_the_list_has_only_what_may_be_seen(self):
        def seen(who):
            return {run["id"] for run in self.client.get(RUNS, headers=who).json()["runs"]}
        self.assertEqual([seen(who) for who in (NOBODY, PC, PHONE, PC_ALL)], [{self.other}, {self.other}, {self.task, self.other}, {self.task, self.other}])

    def test_tasks_that_may_not_be_seen_take_no_room_in_the_list(self):
        for number in range(12):
            self.run_of((None, "phone", "pc", "phone")[number % 4])
        runs = [(run.id, self.store.owner(run.id)) for run in self.store.recent(200)]  # the latest first
        for who, may in ((NOBODY, lambda owner: owner is None), (PHONE, lambda owner: owner in (None, "phone")), (PC, lambda owner: owner in (None, "pc")), (PC_ALL, lambda _owner: True)):
            for limit in (-1, 0, 1, 2, 3, 5, 50, 500):
                seen = [run["id"] for run in self.client.get(RUNS, headers=who, params={"limit": limit}).json()["runs"]]
                self.assertEqual(seen, [run for run, owner in runs if may(owner)][:max(1, limit)], (who, limit))

    def test_the_developers_own_runs_are_as_they_were(self):
        for who in (NOBODY, PC):
            self.assertEqual(self.client.get(f"{RUNS}/{self.other}", headers=who).status_code, 200)
            self.assertEqual(self.client.get(f"{TASK}/runs/{self.other}", headers=who).status_code, 404)


if __name__ == "__main__":
    unittest.main()
