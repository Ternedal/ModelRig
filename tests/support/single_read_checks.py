"""What every type that reads its nested document once has to keep (#1682).

The answers come from ``single_read_baseline.json``, which the code before the change
wrote. Here the code as it is now is asked the same, and then what is new about it.
"""
from __future__ import annotations

import copy
from unittest import mock

from single_read_baseline import COMMIT, Subject, load, places, verdict


class SingleReadChecks:
    """Mixin. Set: name (one of the ten types)."""

    name = ""

    @classmethod
    def setUpClass(cls):
        baseline = load()
        assert baseline["commit"] == COMMIT
        cls.expected = baseline["answers"][cls.name]
        cls.subject = Subject(cls.name, baseline["document"])
        cls.answers = cls.subject.answers()

    def test_every_verdict_is_the_one_the_old_code_gave(self):
        self.assertEqual(set(self.answers), set(self.expected))
        for group, (digest, _) in self.expected.items():
            with self.subTest(group):
                if self.answers[group][0] != digest:
                    now = [str(verdict(call))[:300] for name, _, call in self.subject.questions() if name == group]
                    self.fail(f"{group}: the old code said something else than {now}")

    def test_only_a_plain_document_is_read_fewer_times_than_before(self):
        """Every other way in reads the nested document as often as the old code did."""
        saved = set()
        for group, (_, before) in self.expected.items():
            now = self.answers[group][1]
            for old, new in zip(before, now, strict=True):
                if new != old:
                    self.assertEqual(new, 1, group)
                    self.assertGreater(old, 1, group)
                    saved.add(group)
        self.assertIn("the real document", saved)
        for group in saved:
            self.assertTrue(group == "the real document" or group.startswith(("wrong ", "notes: ")), group)
        self.assertFalse(saved & {"notes: list subclass", "notes: text subclass in it", "notes: a tuple"})

    def test_the_baseline_asks_what_it_should(self):
        for group in ("root is OrderedDict", "nested is UserDict", "text subclass inside", "child passive: read"):
            self.assertGreater(self.expected[group][1][0], 1, group)
        self.assertGreater(self.expected["builder"][1][0], 1)
        for way in ("builder", "replace"):
            self.assertGreaterEqual(self.expected[f"{way}, read for real"][1][0], 1)
        self.assertEqual("notes" in self.subject.document, "notes: one" in self.expected)
        # A subclass's own _check changes nothing: it is answered as a passive one.
        for way in ("read", "built", "wrong"):
            passive = self.expected[f"child passive: {way}"]
            for child in ("has its own _check", "has a _check that lets all through"):
                self.assertEqual(self.expected[f"child {child}: {way}"], passive)

    def test_nested_is_read_from_a_private_copy_and_its_type_is_asked(self):
        subject, seen = self.subject, []
        document = copy.deepcopy(subject.document)

        def read(value):
            seen.append(value)
            return object()

        with mock.patch.object(subject.nested, "from_mapping", side_effect=read):
            with self.assertRaisesRegex(ValueError, "exact .* is required"):
                subject.kind.from_mapping(document)
        self.assertEqual(seen, [document[subject.field]])
        self.assertIsNot(seen[0], document[subject.field])

    def test_objects_are_new_and_do_not_follow_their_source(self):
        subject = self.subject
        document = copy.deepcopy(subject.document)
        one, two = subject.kind.from_mapping(document), subject.kind.from_mapping(document)
        self.assertIsNot(one, two)
        self.assertIsNot(getattr(one, subject.field), getattr(two, subject.field))
        before = one.sha256
        for _, value in reversed(list(places(document))):
            if isinstance(value, (dict, list)):
                value.clear()
        self.assertEqual(one.sha256, before)

    def test_every_flag_on_the_nested_object_is_asked_as_before(self):
        """A nested reader that let a wrong flag through is stopped here, either way."""
        subject = self.subject
        real = getattr(subject.value, subject.field)
        flags = [name for name in type(real).__dataclass_fields__ if type(getattr(real, name)) is bool]
        ordinary = mock.patch.object(subject.module, "plain_json_copy", return_value=None)
        for name in flags:
            loose = copy.copy(real)
            object.__setattr__(loose, name, not getattr(real, name))
            document = {**subject.document, subject.hash_field: loose.sha256}
            with mock.patch.object(subject.nested, "from_mapping", return_value=loose):
                now = verdict(lambda: subject.kind.from_mapping(document))
                with ordinary:
                    before = verdict(lambda: subject.kind.from_mapping(document))
            self.assertEqual(now, before, name)
