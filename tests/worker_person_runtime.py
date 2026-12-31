#!/usr/bin/env python3
"""Runtime binding of the Person Profile registry (#752).

With no person selected the client's system prompt is used unchanged --
nothing about today's chat moves until an operator selects a person.
With a selected person that has an active revision, the registry's
personality wins, the descriptor names who answered, and a corrupt store
degrades to the client prompt rather than taking the chat down.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from app import person_runtime  # noqa: E402
from app.person_api import PERSONS_STORE_ENV  # noqa: E402
from app.person_registry import PersonRegistry  # noqa: E402

FULL_REVIEW = {"body_voice": True, "voice_personality": True, "body_personality": True, "overall": True}


class PersonRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.store = Path(self.dir.name) / "persons.json"
        os.environ[PERSONS_STORE_ENV] = str(self.store)
        person_runtime._cache.update(path=None, mtime=None, registry=None)

    def tearDown(self) -> None:
        os.environ.pop(PERSONS_STORE_ENV, None)
        self.dir.cleanup()

    def _activate_kaliv(self) -> str:
        reg = PersonRegistry(self.store)
        p = reg.create_person("Kaliv")
        b = reg.add_body_revision(p.person_id, "bodyid-1").id
        v = reg.add_voice_revision(p.person_id, "voice-1").id
        pe = reg.add_personality_revision(
            p.person_id, system_instructions="Du er Kaliv, en rolig assistent.",
            default_language="dansk", style_notes="korte svar").id
        rev = reg.propose_person_revision(
            p.person_id, body=b, voice=v, personality=pe, review=FULL_REVIEW, reviewer="Anders")
        reg.activate(p.person_id, rev.id)
        reg.select(p.person_id)
        return p.person_id

    def test_no_store_means_client_prompt_unchanged(self) -> None:
        prompt, person = person_runtime.resolve_system_prompt("client persona")
        self.assertEqual(prompt, "client persona")
        self.assertIsNone(person)
        self.assertEqual(person_runtime.resolve_system_prompt(None), (None, None))

    def test_selected_person_without_active_revision_does_not_bind(self) -> None:
        reg = PersonRegistry(self.store)
        p = reg.create_person("Kaliv")
        reg.select(p.person_id)
        prompt, person = person_runtime.resolve_system_prompt("client persona")
        self.assertEqual(prompt, "client persona")
        self.assertIsNone(person)

    def test_active_person_wins_over_client_prompt(self) -> None:
        pid = self._activate_kaliv()
        prompt, person = person_runtime.resolve_system_prompt("client persona")
        self.assertIn("Du er Kaliv, en rolig assistent.", prompt)
        self.assertIn("dansk", prompt)
        self.assertIn("Stil: korte svar", prompt)
        self.assertNotIn("client persona", prompt)
        self.assertEqual(person["person_id"], pid)
        self.assertEqual(person["person_revision"], "person-r0001")
        self.assertEqual(person["personality_revision"], "personality-r0001")

    def test_registry_changes_are_picked_up_without_restart(self) -> None:
        pid = self._activate_kaliv()
        person_runtime.resolve_system_prompt(None)
        reg = PersonRegistry(self.store)
        pe2 = reg.add_personality_revision(
            pid, system_instructions="Du er Kaliv v2.", default_language="dansk").id
        rev2 = reg.propose_person_revision(
            pid, body="body-r0001", voice="voice-r0001", personality=pe2,
            review=FULL_REVIEW, reviewer="Anders")
        reg.activate(pid, rev2.id)
        # Ensure the mtime moves even on coarse filesystems.
        os.utime(self.store, None)
        prompt, person = person_runtime.resolve_system_prompt(None)
        self.assertIn("Du er Kaliv v2.", prompt)
        self.assertEqual(person["person_revision"], rev2.id)

    def test_corrupt_store_degrades_to_client_prompt(self) -> None:
        self.store.write_text("{not json", encoding="utf-8")
        prompt, person = person_runtime.resolve_system_prompt("client persona")
        self.assertEqual(prompt, "client persona")
        self.assertIsNone(person)

    def _asked_by_the_backend(self, status: int = 200) -> dict:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.person_api import build_person_router

        app = FastAPI()
        app.include_router(build_person_router())
        answer = TestClient(app).get("/persons/active/prompt")
        self.assertEqual(answer.status_code, status, answer.text)
        return answer.json()

    def test_plain_chat_is_told_the_same_text_as_the_workers_own_turns(self) -> None:
        # U4-P2b: backend/internal/httpapi/chat_person.go reads exactly these names.
        self.assertEqual(self._asked_by_the_backend(), {"system": None, "person": None})
        person_id = self._activate_kaliv()
        answer = self._asked_by_the_backend()
        prompt, person = person_runtime.resolve_system_prompt("client persona")
        self.assertEqual(answer, {"system": prompt, "person": person})
        self.assertIn("rolig assistent", answer["system"])
        self.assertEqual(answer["person"]["person_id"], person_id)
        self.assertRegex(answer["person"]["person_id"], r"^person-[0-9a-f]{32}$")
        self.assertRegex(answer["person"]["person_revision"], r"^[A-Za-z0-9._-]{1,128}$")

    def test_plain_chat_is_told_nobody_only_when_that_was_read(self) -> None:
        # Review 6577353694 of #2801: a registry that could not be read looked like nobody chosen.
        nobody = {"system": None, "person": None}
        reg = PersonRegistry(self.store)
        person = reg.create_person("Kaliv")
        self.assertEqual(self._asked_by_the_backend(), nobody)  # persons, none chosen
        reg.select(person.person_id)
        self.assertEqual(self._asked_by_the_backend(), nobody)  # chosen, nothing activated

    def test_plain_chat_is_told_when_the_registry_cannot_be_read(self) -> None:
        self._activate_kaliv()
        self.assertIsNotNone(self._asked_by_the_backend()["person"])  # and is now in the cache
        whole = json.loads(self.store.read_text(encoding="utf-8"))

        def changed(change) -> str:
            doc = json.loads(json.dumps(whole))
            change(doc)
            return json.dumps(doc)

        broken = {
            "cut": json.dumps(whole)[:-20],
            "empty": "",
            "not json": "{not json",
            "another schema": changed(lambda d: d.update(schema="x")),
            "no word on who is chosen": changed(lambda d: d.pop("selected_person_id")),
            "chosen person gone": changed(lambda d: d.update(persons=[])),
            "active revision gone": changed(lambda d: d["persons"][0].update(person_revisions=[])),
            "chosen by a number": changed(lambda d: d.update(selected_person_id=1)),
            "the same person twice": changed(lambda d: d.update(persons=d["persons"] * 2)),
            "active revision a number": changed(lambda d: d["persons"][0].update(active_person_revision=1)),
            "active revision blank": changed(lambda d: d["persons"][0].update(active_person_revision="")),
            "active revision not approved": changed(
                lambda d: d["persons"][0]["person_revisions"][0].update(approved=False)),
            "instructions null": changed(
                lambda d: d["persons"][0]["personality_revisions"][0].update(system_instructions=None)),
            "personality gone": changed(lambda d: d["persons"][0].update(personality_revisions=[])),
        }
        # Every name the registry writes, taken away one at a time, wherever it stands.
        def without_one(value, path=()):
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            for key, inner in items:
                if isinstance(value, dict):
                    yield (*path, key)
                yield from without_one(inner, (*path, key))

        def take(doc, path) -> None:
            for key in path[:-1]:
                doc = doc[key]
            del doc[path[-1]]

        paths = list(without_one(whole))
        self.assertIn(("persons", 0, "active_person_revision"), paths)
        self.assertIn(("persons",), paths)
        # A part of the review that is missing cannot be told from one never asked for.
        for path in paths:
            if "review" not in path[:-1]:
                broken["without " + ".".join(map(str, path))] = changed(lambda d, p=path: take(d, p))
        stamp = os.stat(self.store)
        for name, text in broken.items():
            with self.subTest(name):
                self.store.write_text(text, encoding="utf-8")
                os.utime(self.store, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                answer = self._asked_by_the_backend(503)
                self.assertEqual(answer, {"detail": "the person registry could not be read"})
                # The worker's own turns go on as before, with the client's text.
                if name in ("cut", "chosen person gone", "active revision gone",
                            "without persons.0.active_person_revision"):
                    person_runtime._cache.update(path=None, mtime=None, registry=None)
                    self.assertEqual(person_runtime.resolve_system_prompt("client"), ("client", None))
        self.store.unlink()
        self.store.mkdir()
        self._asked_by_the_backend(503)
        self.store.rmdir()
        self.assertEqual(self._asked_by_the_backend(), {"system": None, "person": None})

    def test_nothing_activated_is_told_from_not_known(self) -> None:
        # Review 6578497715 of #2801: the field gone looked like the field saying null.
        reg = PersonRegistry(self.store)
        reg.select(reg.create_person("Kaliv").person_id)
        doc = json.loads(self.store.read_text(encoding="utf-8"))
        self.assertIsNone(doc["persons"][0]["active_person_revision"])
        self.assertEqual(self._asked_by_the_backend(), {"system": None, "person": None})
        # A name from a later version beside the known ones is no damage.
        doc["persons"][0]["later"] = 1
        self.store.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(self._asked_by_the_backend(), {"system": None, "person": None})
        del doc["persons"][0]["active_person_revision"]
        self.store.write_text(json.dumps(doc), encoding="utf-8")
        self._asked_by_the_backend(503)

    def test_a_registry_that_may_not_be_looked_at_is_not_a_missing_one(self) -> None:
        self._activate_kaliv()
        real = os.stat

        def refused(path, *args, **kwargs):
            if str(path) == str(self.store):
                raise PermissionError(13, "refused")
            return real(path, *args, **kwargs)

        with mock.patch("os.stat", refused):
            self._asked_by_the_backend(503)

    def test_compose_prompt_orders_instructions_language_style(self) -> None:
        text = person_runtime.compose_personality_prompt({
            "system_instructions": "A", "default_language": "engelsk", "style_notes": "B"})
        self.assertLess(text.index("A"), text.index("engelsk"))
        self.assertLess(text.index("engelsk"), text.index("Stil: B"))
        self.assertEqual(person_runtime.compose_personality_prompt({"system_instructions": "X"}), "X")


if __name__ == "__main__":
    unittest.main(verbosity=2)
