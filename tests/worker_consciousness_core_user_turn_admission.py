#!/usr/bin/env python3
"""C21-A loopback reported user-turn admission regression tests.

Run:
    PYTHONPATH=worker python3 tests/worker_consciousness_core_user_turn_admission.py
"""
from __future__ import annotations

import asyncio
import copy
import itertools
import json
import os
import sys
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "worker") not in sys.path:
    sys.path.insert(0, str(ROOT / "worker"))

from app.consciousness_core import (  # noqa: E402
    ActivePersonBindingSnapshot,
    CognitiveProfile,
    ConsciousnessCoreRuntime,
    LiveCognitiveSessionState,
    PersistentSelfState,
    ProductionCognitiveSession,
    SelfAffect,
    advance_self_state,
    bootstrap_runtime_session,
    world_state_ref,
)
from app.consciousness_core.production_lifecycle import TrustedRuntimeClock  # noqa: E402
from app.consciousness_core.session_lifecycle import CognitiveSessionLifecycleError  # noqa: E402
from app.consciousness_core.supervisor import CognitionEvent  # noqa: E402
from app.consciousness_core.supervisor_lifecycle import ProductionSupervisorBridge  # noqa: E402
from app.consciousness_core.user_turn_admission import (  # noqa: E402
    CONSCIOUSNESS_CHAT_FLAG,
    CONSCIOUSNESS_TURN_PREFIX,
    build_consciousness_user_turn_router,
    consciousness_chat_enabled,
    mount_consciousness_user_turn,
)


FIXTURES = json.loads(
    (ROOT / "contracts" / "consciousness-core" / "fixtures-v1.json").read_text(
        encoding="utf-8"
    )
)


def run(coro):
    return asyncio.run(coro)


class Engine:
    def __init__(self):
        self.calls = 0

    async def think(self, request, cognitive_profile, *, context=None):
        self.calls += 1
        payload = copy.deepcopy(FIXTURES["thought_proposal"])
        payload["request_id"] = request.request_id
        payload["proposal_id"] = "thinkprop-" + "7" * 32
        payload["interpretation"] = "Process one admitted user turn."
        payload["attention_suggestions"] = []
        payload["uncertainty"] = 0.1
        return payload


class BlockingEngine(Engine):
    def __init__(self):
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def think(self, request, cognitive_profile, *, context=None):
        self.calls += 1
        self.entered.set()
        await self.release.wait()
        payload = copy.deepcopy(FIXTURES["thought_proposal"])
        payload["request_id"] = request.request_id
        payload["proposal_id"] = "thinkprop-" + "6" * 32
        payload["interpretation"] = "Finish in-flight cognition."
        payload["attention_suggestions"] = []
        payload["uncertainty"] = 0.1
        return payload


def deterministic_clock():
    wall = itertools.count(1_700_000_000_000_000_000, 1_000_000_000)
    mono = itertools.count(10_000_000_000, 1_000_000_000)
    return TrustedRuntimeClock(
        wall_time_ns=lambda: next(wall),
        monotonic_ns=lambda: next(mono),
    )


class UserTurnAdmissionTests(unittest.TestCase):
    def profile(self) -> CognitiveProfile:
        return CognitiveProfile(
            schema="kaliv-consciousness-core/cognitive-profile/v1",
            profile_id="cog-" + "f" * 32,
            engine_instance_id="engine:test:c21a",
            provider="mock",
            model="replaceable-c21a",
            reasoning_depth=0.8,
            planning_capacity=0.8,
            context_capacity_tokens=8192,
            multimodal_capacity=0.0,
            tool_reasoning=0.0,
            uncertainty_calibration=0.9,
            ephemeral=True,
            identity_authority=False,
            persistent_state_authority=False,
            action_authority=False,
            production_activation=False,
        )

    def session(self, engine=None):
        state = PersistentSelfState(
            schema="kaliv-consciousness-core/self-state/v1",
            self_id="self-" + "a" * 32,
            revision=80,
            person_id="person-" + "b" * 32,
            person_revision="person-r0007",
            personality_state_ref="personality-state:test",
            world_state_ref="world-state:prior",
            workspace_ref="workspace:prior",
            active_goal_refs=["goal:consciousness-core"],
            active_intention_refs=["intent:continue"],
            affect=SelfAffect(
                labels=["focused"],
                valence=0.2,
                arousal=0.3,
                confidence=0.9,
                source_refs=["affect:test"],
            ),
            known_uncertainties=[],
            last_experience_ref="memory4:experience:last",
            production_activation=False,
        )
        person = ActivePersonBindingSnapshot(
            schema="kaliv-consciousness-core/active-person-binding/v1",
            person_id=state.person_id,
            person_revision=state.person_revision,
            body_revision="body-r0001",
            voice_revision="voice-r0001",
            personality_revision="personality-r0001",
            body_source_ref="bodyrig:test",
            voice_source_ref="voicerig:test",
            registry_source_ref="person-registry:test",
            production_activation=False,
        )
        context = bootstrap_runtime_session(
            persistent_state=state,
            active_person=person,
            bootstrap_source_ref="runtime:test:c21a",
        )
        actual_engine = engine or Engine()
        bridge = ProductionSupervisorBridge(
            runtime=ConsciousnessCoreRuntime(actual_engine),
            clock=deterministic_clock(),
        )
        return (
            ProductionCognitiveSession(
                supervisor_bridge=bridge,
                bootstrap_context=context,
            ),
            actual_engine,
        )

    def test_exact_chat_flag_contract(self):
        old = os.environ.get(CONSCIOUSNESS_CHAT_FLAG)
        try:
            os.environ.pop(CONSCIOUSNESS_CHAT_FLAG, None)
            self.assertFalse(consciousness_chat_enabled())
            for value in ("true", "on", "yes", "01", " 1 "):
                os.environ[CONSCIOUSNESS_CHAT_FLAG] = value
                self.assertFalse(consciousness_chat_enabled(), value)
            os.environ[CONSCIOUSNESS_CHAT_FLAG] = "1"
            self.assertTrue(consciousness_chat_enabled())
        finally:
            if old is None:
                os.environ.pop(CONSCIOUSNESS_CHAT_FLAG, None)
            else:
                os.environ[CONSCIOUSNESS_CHAT_FLAG] = old

    def test_flag_off_mounts_no_route(self):
        old = os.environ.get(CONSCIOUSNESS_CHAT_FLAG)
        try:
            os.environ.pop(CONSCIOUSNESS_CHAT_FLAG, None)
            app = FastAPI()
            before = [route.path for route in app.router.routes]
            self.assertFalse(mount_consciousness_user_turn(app))
            self.assertEqual([route.path for route in app.router.routes], before)
        finally:
            if old is None:
                os.environ.pop(CONSCIOUSNESS_CHAT_FLAG, None)
            else:
                os.environ[CONSCIOUSNESS_CHAT_FLAG] = old

    def test_reported_user_turn_updates_world_and_queues_user_turn(self):
        session, engine = self.session()
        before = session.live_state
        result = session.submit_reported_user_turn(
            turn_id="req-001",
            user_text="Jeg arbejder hjemme i dag.",
            source_ref="backend-chat:req-001",
        )

        self.assertEqual(engine.calls, 0)
        self.assertTrue(result.world_transition.world_changed)
        self.assertTrue(result.cognition_event_queued)
        self.assertEqual(result.observed_sequence, 1)
        self.assertIsNotNone(result.cognition_event)
        self.assertEqual(result.cognition_event.kind, "user_turn")
        self.assertEqual(result.cognition_event.salience, 1.0)
        self.assertEqual(result.cognition_event.observed_sequence, 1)
        self.assertEqual(
            session.live_state.state.revision,
            before.state.revision + 1,
        )

        observation = session.live_state.world.observations[-1]
        self.assertEqual(observation.proposition, "Jeg arbejder hjemme i dag.")
        self.assertEqual(observation.epistemic_status, "reported")
        self.assertEqual(observation.confidence, 1.0)
        self.assertIn("backend-chat:req-001", observation.source_refs)

    def answering_session(self, prompts):
        """A session where only the model call is faked: it answers what it is told to answer."""
        from app.consciousness_core import OllamaThoughtEngine, ThoughtProposal

        async def chat(messages, model, limits):
            prompts.append(json.loads(messages[1]["content"])["context"])
            target = prompts[-1].get("reply_to")
            answer = {
                key: value
                for key, value in FIXTURES["thought_proposal"].items()
                if key in ThoughtProposal.model_fields and key not in {"proposal_id", "request_id"}
            }
            return json.dumps({
                **answer,
                "attention_suggestions": [],
                "response_intent": "Svar på: " + target["text"] if target else "UOPFORDRET",
            })

        return self.session(OllamaThoughtEngine(chat))[0]

    def say(self, session, number, words):
        return session.submit_reported_user_turn(
            turn_id=f"req-{number}", user_text=words, source_ref=f"voice-asr:req-{number}"
        ).cognition_event.event_id

    def wide_profile(self):
        return self.profile().model_copy(update={"context_capacity_tokens": 32768})

    def test_the_model_reads_each_spoken_turn_and_its_answer_becomes_the_reply(self):
        """From the admitted words to the reply, with only the model call faked."""
        prompts = []
        session = self.answering_session(prompts)
        for number, words in enumerate(("Hvad hedder hovedstaden i Frankrig?", "Og hvor mange bor der?")):
            event_id = self.say(session, number, words)
            run(session.step(profile=self.wide_profile(), required_event_id=event_id))
            guidance = session.consume_response_guidance(user_turn_event_id=event_id)
            self.assertEqual(guidance.text, "Svar på: " + words)
        self.assertEqual(len(prompts), 2)
        heard = [o["proposition"] for o in prompts[1]["world_state"]["observations"]]
        self.assertIn("Hvad hedder hovedstaden i Frankrig?", heard, "the first turn is background for the second")

    def test_the_answer_belongs_to_the_turn_the_plan_chose_not_to_the_newest(self):
        """#2746 review P2.1: four events a cycle; a second turn is in the world but waits."""
        from app.consciousness_core import WorldEvidenceEvent

        prompts = []
        session = self.answering_session(prompts)
        first = self.say(session, 1, "Første spørgsmål")
        for number in range(3):
            session.submit_world_evidence(
                WorldEvidenceEvent(
                    schema="kaliv-consciousness-core/world-evidence-event/v1",
                    event_id="wevt-" + str(number) * 32,
                    subject_ref="scene:room",
                    proposition=f"Kamera {number}",
                    confidence=1.0,
                    epistemic_status="observed",
                    source_refs=[f"camera:{number}"],
                    observed_sequence=1,
                    production_activation=False,
                ),
                attention_salience=1.0,
            )
        second = self.say(session, 5, "Andet spørgsmål")
        step = run(session.step(profile=self.wide_profile(), required_event_id=first))
        chosen = step.supervisor_step.plan.selected_event_ids
        self.assertIn(first, chosen)
        self.assertNotIn(second, chosen, "the setup must leave the second turn waiting")
        self.assertIn("Andet spørgsmål", json.dumps(prompts[0], ensure_ascii=False))
        self.assertEqual(prompts[0]["reply_to"]["text"], "Første spørgsmål")
        self.assertEqual(
            session.consume_response_guidance(user_turn_event_id=first).text, "Svar på: Første spørgsmål"
        )

    def test_the_same_words_twice_are_two_turns(self):
        prompts = []
        session = self.answering_session(prompts)
        for number in (1, 2):
            event_id = self.say(session, number, "Hvad nu?")
            run(session.step(profile=self.wide_profile(), required_event_id=event_id))
            self.assertIsNotNone(session.consume_response_guidance(user_turn_event_id=event_id))
        self.assertNotEqual(prompts[0]["reply_to"]["source_ref"], prompts[1]["reply_to"]["source_ref"])

    def test_two_turns_in_one_cycle_give_no_target_and_no_reply(self):
        prompts = []
        session = self.answering_session(prompts)
        events = [self.say(session, n, f"Spørgsmål {n}") for n in (1, 2)]
        step = run(session.step(profile=self.wide_profile()))
        self.assertEqual(set(step.supervisor_step.plan.selected_event_ids), set(events))
        self.assertNotIn("reply_to", prompts[0])
        for event_id in events:
            self.assertIsNone(session.consume_response_guidance(user_turn_event_id=event_id))

    def test_two_new_user_turns_get_monotonic_source_sequence(self):
        session, _ = self.session()
        first = session.submit_reported_user_turn(
            turn_id="req-001",
            user_text="Første besked",
            source_ref="backend-chat:req-001",
        )
        second = session.submit_reported_user_turn(
            turn_id="req-002",
            user_text="Anden besked",
            source_ref="backend-chat:req-002",
        )
        self.assertEqual(first.observed_sequence, 1)
        self.assertEqual(second.observed_sequence, 2)
        self.assertEqual(
            [event.observed_sequence for event in session.supervisor_state.pending_events],
            [1, 2],
        )

    def test_exact_replay_is_idempotent_and_reuses_sequence(self):
        session, _ = self.session()
        first = session.submit_reported_user_turn(
            turn_id="req-replay",
            user_text="Samme besked",
            source_ref="backend-chat:req-replay",
        )
        pending = list(session.supervisor_state.pending_events)
        live = session.live_state
        replay = session.submit_reported_user_turn(
            turn_id="req-replay",
            user_text="Samme besked",
            source_ref="backend-chat:req-replay",
        )
        self.assertEqual(first.observed_sequence, replay.observed_sequence)
        self.assertTrue(replay.world_transition.idempotent_replay)
        self.assertFalse(replay.cognition_event_queued)
        self.assertIsNone(replay.cognition_event)
        self.assertEqual(session.live_state, live)
        self.assertEqual(session.supervisor_state.pending_events, pending)

    def test_replay_guard_survives_world_observation_eviction(self):
        session, _ = self.session()
        first = session.submit_reported_user_turn(
            turn_id="req-evicted",
            user_text="Denne tur bliver senere evicted fra WorldState.",
            source_ref="backend-chat:req-evicted",
        )
        live = session.live_state
        stripped_world = live.world.model_copy(
            update={
                "revision": live.world.revision + 1,
                "observations": [
                    item
                    for item in live.world.observations
                    if first.evidence_ref not in item.source_refs
                ],
            }
        )
        stripped_state = advance_self_state(
            live.state,
            world_state_ref=world_state_ref(stripped_world),
        )
        session._live = LiveCognitiveSessionState(
            schema="kaliv-consciousness-core/live-session-state/v1",
            state=stripped_state,
            world=stripped_world,
            workspace=live.workspace,
            personality_snapshot=live.personality_snapshot,
            bootstrap_receipt_ref=live.bootstrap_receipt_ref,
            completed_cycles=live.completed_cycles,
            last_transition_receipt_ref=live.last_transition_receipt_ref,
            production_activation=False,
        )
        before_replay = session.live_state
        pending_before = list(session.supervisor_state.pending_events)

        replay = session.submit_reported_user_turn(
            turn_id="req-evicted",
            user_text="Denne tur bliver senere evicted fra WorldState.",
            source_ref="backend-chat:req-evicted",
        )
        self.assertTrue(replay.world_transition.idempotent_replay)
        self.assertFalse(replay.cognition_event_queued)
        self.assertEqual(replay.observed_sequence, first.observed_sequence)
        self.assertEqual(session.live_state, before_replay)
        self.assertEqual(session.supervisor_state.pending_events, pending_before)

    def test_same_turn_id_changed_text_fails_closed(self):
        session, _ = self.session()
        session.submit_reported_user_turn(
            turn_id="req-conflict",
            user_text="Original besked",
            source_ref="backend-chat:req-conflict",
        )
        live = session.live_state
        pending = list(session.supervisor_state.pending_events)
        with self.assertRaises(CognitiveSessionLifecycleError):
            session.submit_reported_user_turn(
                turn_id="req-conflict",
                user_text="Ændret besked",
                source_ref="backend-chat:req-conflict",
            )
        self.assertEqual(session.live_state, live)
        self.assertEqual(session.supervisor_state.pending_events, pending)

    def test_same_turn_id_changed_source_fails_closed(self):
        session, _ = self.session()
        session.submit_reported_user_turn(
            turn_id="req-source",
            user_text="Samme tekst",
            source_ref="backend-chat:source-a",
        )
        with self.assertRaises(CognitiveSessionLifecycleError):
            session.submit_reported_user_turn(
                turn_id="req-source",
                user_text="Samme tekst",
                source_ref="backend-chat:source-b",
            )

    def test_failed_inflight_admission_does_not_consume_sequence(self):
        async def scenario():
            engine = BlockingEngine()
            session, _ = self.session(engine)
            session.submit(
                CognitionEvent(
                    schema="kaliv-consciousness-core/cognition-event/v1",
                    event_id="cevt-" + "9" * 32,
                    kind="operator_signal",
                    source_ref="test:blocking",
                    summary="Hold one cycle open.",
                    salience=0.5,
                    observed_sequence=0,
                    production_activation=False,
                )
            )
            task = asyncio.create_task(session.step(profile=self.profile()))
            await engine.entered.wait()

            rejected = False
            try:
                session.submit_reported_user_turn(
                    turn_id="req-late",
                    user_text="Ventende besked",
                    source_ref="backend-chat:req-late",
                )
            except Exception:
                rejected = True

            engine.release.set()
            await task
            admitted = session.submit_reported_user_turn(
                turn_id="req-late",
                user_text="Ventende besked",
                source_ref="backend-chat:req-late",
            )
            return rejected, admitted

        rejected, admitted = run(scenario())
        self.assertTrue(rejected)
        self.assertEqual(admitted.observed_sequence, 1)

    def test_loopback_policy_runs_before_private_body_parse(self):
        app = FastAPI()
        app.include_router(
            build_consciousness_user_turn_router(
                loopback_allowed=lambda _request: False,
            )
        )
        client = TestClient(app)
        response = client.post(
            CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
            content=b"{this is invalid json and private text",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["detail"],
            "Consciousness user-turn admission is loopback-only",
        )

    def test_route_requires_live_session(self):
        app = FastAPI()
        app.include_router(
            build_consciousness_user_turn_router(
                loopback_allowed=lambda _request: True,
            )
        )
        client = TestClient(app)
        response = client.post(
            CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
            json={
                "turn_id": "req-no-session",
                "user_text": "Hej",
                "source_ref": "backend-chat:req-no-session",
            },
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"],
            "consciousness session unavailable",
        )

    def test_route_receipt_never_echoes_user_text(self):
        session, engine = self.session()
        app = FastAPI()
        app.state.consciousness_session = session
        app.include_router(
            build_consciousness_user_turn_router(
                loopback_allowed=lambda _request: True,
            )
        )
        client = TestClient(app)
        private_text = "Privat user-turn sentinel c21a"
        response = client.post(
            CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
            json={
                "turn_id": "req-private",
                "user_text": private_text,
                "source_ref": "backend-chat:req-private",
            },
        )
        self.assertEqual(response.status_code, 200)
        raw = response.text
        self.assertNotIn(private_text, raw)
        body = response.json()
        self.assertEqual(body["epistemic_status"], "reported")
        self.assertEqual(body["confidence"], 1.0)
        self.assertEqual(body["observed_sequence"], 1)
        self.assertTrue(body["world_changed"])
        self.assertTrue(body["cognition_event_queued"])
        self.assertEqual(engine.calls, 0)

        replay = client.post(
            CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
            json={
                "turn_id": "req-private",
                "user_text": private_text,
                "source_ref": "backend-chat:req-private",
            },
        )
        self.assertEqual(replay.status_code, 200)
        replay_body = replay.json()
        self.assertTrue(replay_body["replayed"])
        self.assertFalse(replay_body["world_changed"])
        self.assertFalse(replay_body["cognition_event_queued"])
        self.assertEqual(replay_body["observed_sequence"], 1)

    def test_route_conflict_is_generic_and_does_not_echo_text(self):
        session, _ = self.session()
        app = FastAPI()
        app.state.consciousness_session = session
        app.include_router(
            build_consciousness_user_turn_router(
                loopback_allowed=lambda _request: True,
            )
        )
        client = TestClient(app)
        first = {
            "turn_id": "req-conflict-http",
            "user_text": "Original hemmelig tekst",
            "source_ref": "backend-chat:req-conflict-http",
        }
        self.assertEqual(
            client.post(
                CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
                json=first,
            ).status_code,
            200,
        )
        changed = dict(first)
        changed["user_text"] = "Ændret hemmelig tekst"
        response = client.post(
            CONSCIOUSNESS_TURN_PREFIX + "/user-turn",
            json=changed,
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"],
            "consciousness user-turn admission conflict",
        )
        self.assertNotIn(changed["user_text"], response.text)


if __name__ == "__main__":
    unittest.main()
