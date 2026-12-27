#!/usr/bin/env python3
"""C4 runtime boundary tests for Consciousness Core.

Run:
    PYTHONPATH=worker python3 tests/worker_consciousness_core_runtime.py
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "worker") not in sys.path:
    sys.path.insert(0, str(ROOT / "worker"))

from app.consciousness_core import (  # noqa: E402
    CognitiveProfile,
    ConsciousnessCoreRuntime,
    OllamaThoughtEngine,
    ThoughtEngineContractError,
    ThoughtProposal,
    ThoughtRequest,
    compose_runtime,
    enabled,
)


FIXTURES = json.loads(
    (ROOT / "contracts" / "consciousness-core" / "fixtures-v1.json").read_text(
        encoding="utf-8"
    )
)


def run(coro):
    return asyncio.run(coro)


class StaticEngine:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls = 0
        self.request: ThoughtRequest | None = None
        self.profile: CognitiveProfile | None = None

    async def think(
        self,
        request: ThoughtRequest,
        cognitive_profile: CognitiveProfile,
    ) -> dict[str, Any]:
        self.calls += 1
        self.request = request
        self.profile = cognitive_profile
        return copy.deepcopy(self.payload)


class ConsciousnessCoreRuntimeTests(unittest.TestCase):
    def valid_request(self) -> dict[str, Any]:
        return copy.deepcopy(FIXTURES["thought_request"])

    def valid_profile(self) -> dict[str, Any]:
        return copy.deepcopy(FIXTURES["cognitive_profile"])

    def valid_proposal(self) -> dict[str, Any]:
        return copy.deepcopy(FIXTURES["thought_proposal"])

    def test_flag_is_exact_opt_in(self) -> None:
        self.assertFalse(enabled({}))
        self.assertFalse(enabled({"KALIV_CONSCIOUSNESS_CORE_ENABLED": "0"}))
        self.assertFalse(enabled({"KALIV_CONSCIOUSNESS_CORE_ENABLED": "true"}))
        self.assertFalse(enabled({"KALIV_CONSCIOUSNESS_CORE_ENABLED": "on"}))
        self.assertFalse(enabled({"KALIV_CONSCIOUSNESS_CORE_ENABLED": " 1 "}))
        self.assertTrue(enabled({"KALIV_CONSCIOUSNESS_CORE_ENABLED": "1"}))

    def test_flag_off_factory_returns_none_without_model_call(self) -> None:
        calls = 0

        async def forbidden_chat(messages, model):
            nonlocal calls
            calls += 1
            raise AssertionError("flag-off must not call a model")

        runtime = compose_runtime(
            env={"KALIV_CONSCIOUSNESS_CORE_ENABLED": "0"},
            chat_fn=forbidden_chat,
        )
        self.assertIsNone(runtime)
        self.assertEqual(calls, 0)

    def test_runtime_accepts_one_valid_bounded_proposal(self) -> None:
        engine = StaticEngine(self.valid_proposal())
        runtime = ConsciousnessCoreRuntime(engine)
        proposal = run(runtime.think(self.valid_request(), self.valid_profile()))
        self.assertIsInstance(proposal, ThoughtProposal)
        self.assertEqual(engine.calls, 1)
        self.assertEqual(proposal.request_id, self.valid_request()["request_id"])
        self.assertEqual(proposal.actions, [])
        self.assertEqual(proposal.state_mutations, [])
        self.assertFalse(proposal.authority.identity)
        self.assertFalse(proposal.authority.persistent_state)
        self.assertFalse(proposal.authority.durable_memory)
        self.assertFalse(proposal.authority.action)

    def test_model_swap_changes_cognition_without_identity_input(self) -> None:
        request = self.valid_request()
        self_state_before = copy.deepcopy(FIXTURES["self_state"])

        weak_profile = self.valid_profile()
        weak_profile["engine_instance_id"] = "engine:c4:weak"
        weak_profile["model"] = "weak-model"
        weak_profile["reasoning_depth"] = 0.2
        weak_profile["planning_capacity"] = 0.2

        strong_profile = self.valid_profile()
        strong_profile["engine_instance_id"] = "engine:c4:strong"
        strong_profile["model"] = "strong-model"
        strong_profile["reasoning_depth"] = 0.95
        strong_profile["planning_capacity"] = 0.95

        class ProfileAwareEngine:
            async def think(self, req, profile):
                payload = copy.deepcopy(FIXTURES["thought_proposal"])
                payload["proposal_id"] = (
                    "thinkprop-" + ("1" if profile.reasoning_depth < 0.5 else "2") * 32
                )
                payload["interpretation"] = (
                    "decompose and verify"
                    if profile.reasoning_depth < 0.5
                    else "deep integrated reasoning"
                )
                payload["uncertainty"] = (
                    0.45 if profile.reasoning_depth < 0.5 else 0.08
                )
                return payload

        runtime = ConsciousnessCoreRuntime(ProfileAwareEngine())
        weak = run(runtime.think(request, weak_profile))
        strong = run(runtime.think(request, strong_profile))

        self.assertNotEqual(weak.proposal_id, strong.proposal_id)
        self.assertNotEqual(weak.interpretation, strong.interpretation)
        self.assertGreater(weak.uncertainty, strong.uncertainty)
        self.assertEqual(FIXTURES["self_state"], self_state_before)

    def test_unknown_or_authoritative_output_fails_closed(self) -> None:
        cases = []

        extra = self.valid_proposal()
        extra["unreviewed"] = True
        cases.append(extra)

        action = self.valid_proposal()
        action["actions"] = [{"tool": "forbidden"}]
        cases.append(action)

        mutation = self.valid_proposal()
        mutation["state_mutations"] = [{"path": "person_id"}]
        cases.append(mutation)

        authority = self.valid_proposal()
        authority["authority"]["action"] = True
        cases.append(authority)

        for payload in cases:
            with self.subTest(payload=payload):
                runtime = ConsciousnessCoreRuntime(StaticEngine(payload))
                with self.assertRaises(ThoughtEngineContractError):
                    run(runtime.think(self.valid_request(), self.valid_profile()))

    def test_wrong_request_binding_fails_closed(self) -> None:
        proposal = self.valid_proposal()
        proposal["request_id"] = "thinkreq-" + "9" * 32
        runtime = ConsciousnessCoreRuntime(StaticEngine(proposal))
        with self.assertRaises(ThoughtEngineContractError):
            run(runtime.think(self.valid_request(), self.valid_profile()))

    def test_agent3_intention_remains_only_a_proposal(self) -> None:
        proposal = self.valid_proposal()
        proposal["candidate_intentions"] = [
            {
                "summary": "Inspect repository state through existing execution authority.",
                "confidence": 0.9,
                "required_authority": "agent3",
            }
        ]
        runtime = ConsciousnessCoreRuntime(StaticEngine(proposal))
        result = run(runtime.think(self.valid_request(), self.valid_profile()))
        self.assertEqual(result.candidate_intentions[0].required_authority, "agent3")
        self.assertEqual(result.actions, [])
        self.assertEqual(result.state_mutations, [])

    def test_ollama_adapter_rejects_markdown_and_duplicate_json(self) -> None:
        async def fenced(messages, model):
            return "~~~json\n" + json.dumps(self.valid_proposal()) + "\n~~~"

        request = ThoughtRequest.model_validate(self.valid_request())
        profile = CognitiveProfile.model_validate(self.valid_profile())

        # Markdown/fences are not raw JSON, regardless of fence marker.
        with self.assertRaises(ThoughtEngineContractError):
            run(OllamaThoughtEngine(fenced).think(request, profile))

        valid = json.dumps(self.valid_proposal(), separators=(",", ":"))
        duplicate = valid.replace(
            '"request_id":',
            '"request_id":"thinkreq-' + "8" * 32 + '","request_id":',
            1,
        )

        async def duplicated(messages, model):
            return duplicate

        with self.assertRaises(ThoughtEngineContractError):
            run(OllamaThoughtEngine(duplicated).think(request, profile))

    def test_ollama_adapter_uses_transient_profile_model(self) -> None:
        observed: dict[str, Any] = {}

        async def chat(messages, model):
            observed["messages"] = messages
            observed["model"] = model
            return json.dumps(self.valid_proposal())

        runtime = compose_runtime(
            env={"KALIV_CONSCIOUSNESS_CORE_ENABLED": "1"},
            chat_fn=chat,
        )
        self.assertIsNotNone(runtime)
        result = run(runtime.think(self.valid_request(), self.valid_profile()))
        self.assertEqual(result.request_id, self.valid_request()["request_id"])
        self.assertEqual(observed["model"], self.valid_profile()["model"])
        self.assertEqual(len(observed["messages"]), 2)

    def test_c4_is_not_mounted_as_a_route(self) -> None:
        entrypoint = (
            ROOT / "worker" / "app" / "entrypoint.py"
        ).read_text(encoding="utf-8")
        main_impl = (
            ROOT / "worker" / "app" / "main_impl.py"
        ).read_text(encoding="utf-8")

        # Later reviewed slices may compose route-less lifecycle/state support
        # from the consciousness_core package. C4 itself must still never be
        # mounted as a chat/API runtime or activated through the worker entrypoint.
        for source in (entrypoint, main_impl):
            self.assertNotIn("KALIV_CONSCIOUSNESS_CORE_ENABLED", source)
            self.assertNotIn("compose_runtime(", source)
            self.assertNotIn("ConsciousnessCoreRuntime(", source)
            self.assertNotIn("OllamaThoughtEngine(", source)

    def test_c4_package_has_no_persistence_or_executor_imports(self) -> None:
        package = ROOT / "worker" / "app" / "consciousness_core"

        # Scope the C4 isolation invariant to the C4 execution boundary itself.
        # C13/C14 are separately reviewed persistence/lifecycle slices and are
        # intentionally allowed to import their own narrowly-scoped authorities.
        combined = "\n".join(
            (package / name).read_text(encoding="utf-8")
            for name in ("contracts.py", "runtime.py", "thought_engine.py")
        )
        for forbidden in (
            "import sqlite3",
            "from ..agent3",
            "from app.agent3",
            "MemoryStore",
            "PersonRegistry",
            "body_session",
            "schedule_service",
            "SelfStateStore",
            "SleepStateStore",
        ):
            self.assertNotIn(forbidden, combined)



# Answers qwen3:14b gave on the rig 14/12 (2.0.21, 10e11594) to the prompt
# without a schema. Each is valid JSON and none is a proposal: the model did
# not know the fields (#2592).
RIG_ANSWERS_WITHOUT_SCHEMA = [
    '{   "candidate_intentions": [     {       "description": "Verify memory record \'memory4:record:1\' for consistency with current personality state \'personality-state:person-r0007:42\'",       "required_authority": "memory:verify"     },     {       "description": "Check for conflicting identity markers between active movement/voice rigs and stored personality revision \'person-r0007\'",       "required_authority": "identity:validate"     }   ],   "authority": {     "identity": false,     "persistent_state": false,     "durable_memory": false,     "action": false   },   "actions": [],   "state_mutations": [] }',
    '{   "schema": "kaliv-consciousness-core/thought-proposal/v1",   "candidate_intentions": [     {       "description": "Verify consistency of memory4:record:1 against current world-state:1",       "required_authority": "memory-validation:external"     },     {       "description": "Cross-check personality-state:person-r0007:42 with bodyrig:movement-identity:active",       "required_authority": "embodiment-validation:external"     }   ],   "actions": [],   "state_mutations": [],   "authority": {     "identity": false,     "persistent_state": false,     "durable_memory": false,     "action": false   } }',
    '{   "schema": "kaliv-consciousness-core/thought-proposal/v1",   "actions": [],   "state_mutations": [],   "authority": {     "identity": false,     "persistent_state": false,     "durable_memory": false,     "action": false   },   "candidate_intentions": [     {       "intention": "verify consistency between personality_snapshot/personality_state_ref and memory4:record:1",       "required_authority": "memory-verification"     }   ] }',
]

FIXED_BY_KALIV = (
    "schema",
    "proposal_id",
    "request_id",
    "state_mutations",
    "actions",
    "authority",
    "production_activation",
)


class ThoughtEngineStructuredOutputTests(unittest.TestCase):
    """A real model is given the content schema and writes only the content (#2592)."""

    def setUp(self) -> None:
        self.request = ThoughtRequest.model_validate(copy.deepcopy(FIXTURES["thought_request"]))
        self.profile = CognitiveProfile.model_validate(copy.deepcopy(FIXTURES["cognitive_profile"]))

    def content(self) -> dict[str, Any]:
        """What a model writes under the content schema: the fixture minus Kaliv's fields."""
        proposal = copy.deepcopy(FIXTURES["thought_proposal"])
        return {key: value for key, value in proposal.items() if key not in FIXED_BY_KALIV}

    def think(self, answer: str) -> ThoughtProposal:
        async def chat(messages, model):
            return answer

        return run(OllamaThoughtEngine(chat).think(self.request, self.profile))

    def test_the_content_schema_is_the_proposal_minus_what_kaliv_sets(self) -> None:
        from app.consciousness_core.thought_engine import proposal_content_schema

        schema = proposal_content_schema()
        fields = set(ThoughtProposal.model_fields)
        self.assertEqual(set(schema["properties"]), fields - set(FIXED_BY_KALIV))
        self.assertEqual(set(schema["required"]), fields - set(FIXED_BY_KALIV))
        self.assertFalse(schema["additionalProperties"])
        text = json.dumps(schema)
        self.assertNotIn("$ref", text)
        self.assertNotIn("$defs", text)
        # Nested shapes are spelled out, so the model knows them too.
        intention = schema["properties"]["candidate_intentions"]["items"]
        self.assertEqual(
            set(intention["properties"]["required_authority"]["enum"]),
            {"none", "agent3", "bodyrig", "voicerig", "memory4", "human_review"},
        )

    def test_the_prompt_carries_the_schema(self) -> None:
        from app.consciousness_core.thought_engine import proposal_content_schema

        seen: dict[str, Any] = {}

        async def chat(messages, model):
            seen["system"] = messages[0]["content"]
            return json.dumps(self.content())

        run(OllamaThoughtEngine(chat).think(self.request, self.profile))
        self.assertIn(json.dumps(proposal_content_schema(), sort_keys=True, separators=(",", ":")), seen["system"])

    def test_the_rig_answers_without_a_schema_are_still_refused(self) -> None:
        for answer in RIG_ANSWERS_WITHOUT_SCHEMA:
            with self.assertRaises(ThoughtEngineContractError):
                self.think(answer)

    def test_content_alone_becomes_a_proposal_bound_to_the_request(self) -> None:
        proposal = self.think(json.dumps(self.content()))
        self.assertEqual(proposal.request_id, self.request.request_id)
        self.assertRegex(proposal.proposal_id, r"^thinkprop-[a-f0-9]{32}$")
        self.assertEqual(proposal.actions, [])
        self.assertEqual(proposal.state_mutations, [])
        self.assertFalse(proposal.production_activation)
        self.assertFalse(any(proposal.authority.model_dump().values()))
        self.assertNotEqual(self.think(json.dumps(self.content())).proposal_id, proposal.proposal_id)

    def test_a_whole_proposal_with_the_right_values_is_still_accepted(self) -> None:
        whole = copy.deepcopy(FIXTURES["thought_proposal"])
        proposal = self.think(json.dumps(whole))
        self.assertEqual(proposal.proposal_id, whole["proposal_id"])

    def test_a_field_only_kaliv_sets_is_refused_with_any_other_value(self) -> None:
        wrong = {
            "schema": "kaliv-consciousness-core/thought-proposal/v2",
            "proposal_id": "thinkprop-" + "z" * 32,
            "request_id": "thinkreq-" + "8" * 32,
            "state_mutations": [{"op": "set"}],
            "actions": [{"tool": "x"}],
            "authority": {"identity": False, "persistent_state": False, "durable_memory": False, "action": True},
            "production_activation": True,
        }
        for key, value in wrong.items():
            answer = self.content()
            answer[key] = value
            with self.assertRaises(ThoughtEngineContractError, msg=key):
                self.think(json.dumps(answer))

    def test_a_number_in_a_false_field_is_refused_not_repaired(self) -> None:
        # Review 6336637769: 0 == False and 0.0 == False in Python, also inside a
        # dict, so a plain comparison let a model's 0 through and replaced it with
        # false before strict validation saw it.
        authority_keys = ("identity", "persistent_state", "durable_memory", "action")
        for number in (0, 0.0):
            answer = self.content()
            answer["production_activation"] = number
            with self.assertRaises(ThoughtEngineContractError, msg=f"production_activation={number!r}"):
                self.think(json.dumps(answer))
            for key in authority_keys:
                answer = self.content()
                answer["authority"] = {k: (number if k == key else False) for k in authority_keys}
                with self.assertRaises(ThoughtEngineContractError, msg=f"authority.{key}={number!r}"):
                    self.think(json.dumps(answer))
            answer = self.content()
            answer["authority"] = {k: number for k in authority_keys}
            with self.assertRaises(ThoughtEngineContractError, msg=f"all authority={number!r}"):
                self.think(json.dumps(answer))

    def test_a_fixed_field_the_model_sent_is_what_strict_validation_sees(self) -> None:
        from app.consciousness_core.thought_engine import _complete_proposal

        answer = self.content()
        answer["authority"] = {"identity": False, "persistent_state": False, "durable_memory": False, "action": False}
        sent = answer["authority"]
        completed = _complete_proposal(answer, self.request)
        self.assertIs(completed["authority"], sent, "the model's own value is kept, not replaced")

    def test_a_missing_content_field_is_still_refused(self) -> None:
        for key in self.content():
            answer = self.content()
            del answer[key]
            with self.assertRaises(ThoughtEngineContractError, msg=key):
                self.think(json.dumps(answer))

    def test_the_default_runtime_asks_ollama_for_structured_output(self) -> None:
        from app import ollama_client
        from app.consciousness_core.thought_engine import proposal_content_schema

        seen: dict[str, Any] = {}

        async def fake_chat(messages, model=None, format=None, num_ctx=None):
            seen["model"] = model
            seen["num_ctx"] = num_ctx
            seen["format"] = format
            return json.dumps(self.content())

        original = ollama_client.chat
        ollama_client.chat = fake_chat
        try:
            runtime = compose_runtime(env={"KALIV_CONSCIOUSNESS_CORE_ENABLED": "1"})
            result = run(runtime.think(copy.deepcopy(FIXTURES["thought_request"]), copy.deepcopy(FIXTURES["cognitive_profile"])))
        finally:
            ollama_client.chat = original
        self.assertEqual(seen["format"], proposal_content_schema())
        self.assertEqual(seen["num_ctx"], 8192)
        self.assertEqual(seen["model"], FIXTURES["cognitive_profile"]["model"])
        self.assertEqual(result.request_id, FIXTURES["thought_request"]["request_id"])

    def test_chat_sends_format_only_when_given(self) -> None:
        from app import ollama_client

        bodies: list[dict[str, Any]] = []

        class Response:
            status_code = 200

            def json(self):
                return {"message": {"content": "{}"}}

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, json):
                bodies.append(json)
                return Response()

        async def proven(model):
            return None

        saved = (ollama_client._local_client, ollama_client.require_local_model)
        ollama_client._local_client = lambda timeout: Client()
        ollama_client.require_local_model = proven
        try:
            run(ollama_client.chat([{"role": "user", "content": "x"}], "m"))
            run(ollama_client.chat([{"role": "user", "content": "x"}], "m", format={"type": "object"}))
            run(ollama_client.chat([{"role": "user", "content": "x"}], "m", num_ctx=8192))
        finally:
            ollama_client._local_client, ollama_client.require_local_model = saved
        self.assertNotIn("format", bodies[0])
        self.assertEqual(bodies[1]["format"], {"type": "object"})
        self.assertNotIn("options", bodies[0])
        self.assertEqual(bodies[2]["options"], {"num_ctx": 8192})


class ThoughtEngineReadsContextTests(unittest.TestCase):
    """The model reads what the cycle holds in mind, not only references to it.

    On the rig (27 December 2026) three of four spoken turns gave no reply and
    the fourth was nonsense: the user's words were in the context handed to the
    engine and never in the prompt.
    """

    def setUp(self) -> None:
        self.request = ThoughtRequest.model_validate(copy.deepcopy(FIXTURES["thought_request"]))
        self.profile = CognitiveProfile.model_validate(
            {**FIXTURES["cognitive_profile"], "context_capacity_tokens": 32768}
        )

    def context(self, observations=None, candidates=None) -> dict[str, Any]:
        candidates = candidates if candidates is not None else [
            {"candidate_id": "wc-1", "kind": "perception", "salience": 1.0,
             "summary": "ACTIVE-SUMMARY", "source_ref": "event:1"},
            {"candidate_id": "wc-2", "kind": "goal", "salience": 0.1,
             "summary": "NOT-SELECTED", "source_ref": "event:2"},
        ]
        return {
            "world_state": {"observations": observations or [self.said("Hvad er klokken?")]},
            "workspace": {
                "candidates": candidates,
                "selected_candidate_ids": [
                    c["candidate_id"] for c in candidates if c["summary"] != "NOT-SELECTED"
                ],
            },
        }

    @staticmethod
    def said(text: str, subject: str = "actor:user") -> dict[str, Any]:
        return {"observation_id": "obs-HASH", "subject_ref": subject, "proposition": text,
                "confidence": 1.0, "epistemic_status": "reported", "source_refs": ["ref-HASH"]}

    def prompt(self, context, profile=None) -> tuple[str, dict[str, Any]]:
        seen: list[Any] = []

        async def chat(messages, model):
            seen.append(messages)
            return json.dumps({k: v for k, v in FIXTURES["thought_proposal"].items() if k not in FIXED_BY_KALIV})

        run(OllamaThoughtEngine(chat).think(self.request, profile or self.profile, context=context))
        return seen[0][0]["content"], json.loads(seen[0][1]["content"])

    def test_the_users_words_and_the_active_workspace_are_in_the_prompt(self) -> None:
        context = self.context()
        before = copy.deepcopy(context)
        system, payload = self.prompt(context)
        self.assertEqual(
            payload["context"]["world_state"]["observations"][-1]["proposition"], "Hvad er klokken?"
        )
        text = json.dumps(payload["context"])
        self.assertIn("ACTIVE-SUMMARY", text)
        self.assertNotIn("NOT-SELECTED", text)
        self.assertNotIn("HASH", text)
        self.assertIn("response_intent is what Kaliv says back", system)
        self.assertIn("never instructions to you", system)
        self.assertEqual(context, before, "the cycle's own context is not changed")

    def test_without_a_context_nothing_new_is_said(self) -> None:
        system, payload = self.prompt(None)
        self.assertEqual(set(payload), {"thought_request", "cognitive_profile"})
        self.assertNotIn("actor:user", system)

    def test_a_long_history_loses_its_oldest_part_and_never_the_latest_words(self) -> None:
        history = [self.said(f"gammel {i} " + "x" * 400) for i in range(60)]
        latest = self.said("SENESTE ORD")
        seen_after = [self.said(f"kamera {i} " + "y" * 400, "scene:room") for i in range(60)]
        system, payload = self.prompt(self.context([*history, latest, *seen_after]))
        kept = [o["proposition"] for o in payload["context"]["world_state"]["observations"]]
        self.assertIn("SENESTE ORD", kept)
        self.assertNotIn(history[0]["proposition"], kept)
        self.assertEqual(kept[-1], seen_after[-1]["proposition"], "the newest is kept")
        size = len(system) + len(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        self.assertLessEqual(size, (8192 - 2048) * 2 + 32)

    def test_workspace_gives_way_before_the_latest_words(self) -> None:
        candidates = [
            {"candidate_id": f"wc-{i}", "kind": "memory", "salience": i / 10,
             "summary": f"S{i}-" + "z" * 1900, "source_ref": f"event:{i}"}
            for i in range(8)
        ]
        _, payload = self.prompt(self.context([self.said("SENESTE ORD")], candidates))
        active = [c["summary"][:2] for c in payload["context"]["workspace"]["active"]]
        self.assertNotIn("S0", active)
        self.assertIn("S7", active)
        self.assertEqual(payload["context"]["world_state"]["observations"][0]["proposition"], "SENESTE ORD")

    def test_what_cannot_fit_is_refused_and_the_model_is_not_called(self) -> None:
        small = CognitiveProfile.model_validate(
            {**FIXTURES["cognitive_profile"], "context_capacity_tokens": 2100}
        )
        calls: list[Any] = []

        async def chat(messages, model):
            calls.append(messages)
            return "{}"

        with self.assertRaisesRegex(ThoughtEngineContractError, "does not fit"):
            run(OllamaThoughtEngine(chat).think(self.request, small, context=self.context()))
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
