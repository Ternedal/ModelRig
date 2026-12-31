"""An attestation that is read from JSON reads its packet once, and judges as before.

``from_mapping`` used to read the packet and then let ``__post_init__`` read it again.
The reference here is that older way: read the packet, then build the attestation the
ordinary way. Both have to give the same object, or the same first error, for every
document tried. A packet that comes from a caller still has to be read again.
"""
from __future__ import annotations

import copy
import sys
import unittest
from collections import OrderedDict
from dataclasses import fields, replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from kaliv_dev_control import (  # noqa: E402
    _single_read,
    _improvement_pilot_integration_human_selection_impl as selection,
    _improvement_pilot_runtime_preflight_attestation_impl as impl,
    improvement_pilot_integration_selection_candidate as candidate,
    improvement_pilot_preflight_requirements as requirements,
)
from rsi_pilot_runtime_preflight_attestation_proof_contract import (  # noqa: E402
    _authority,
    _claim,
)

Attestation = impl.PilotRuntimePreflightAttestation
Packet = impl.PilotRuntimePreflightObservationPacket


def reference(value):
    data = dict(impl._strict(value, fields=impl._ATTESTATION_FIELDS, name="runtime preflight attestation"))
    if not isinstance(data.get("packet"), impl.Mapping):
        raise impl.PilotRuntimePreflightAttestationError("runtime preflight attestation packet is invalid")
    data["packet"] = Packet.from_mapping(data["packet"])
    return Attestation(**data)


def verdict(read, value):
    try:
        out = read(value)
    except Exception as exc:  # noqa: BLE001 - the whole chain is compared
        chain = []
        while exc is not None:
            chain.append((type(exc), str(exc)))
            exc = exc.__cause__
        return chain
    return type(out), out.to_dict(), out.sha256


def places(value, path=()):
    """Every place in a document, with its value."""
    yield path, value
    if isinstance(value, dict):
        for key in value:
            yield from places(value[key], path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from places(item, path + (index,))


def changed(document, path, change):
    out = copy.deepcopy(document)
    where = out
    for step in path[:-1]:
        where = where[step]
    change(where, path[-1])
    return out


class Text(str):
    """Equal to everything, as a hostile subclass could be."""

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


class SingleRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.claim = _claim()
        cls.document = cls.claim.to_dict()

    def same(self, value, label):
        want, got = verdict(reference, value), verdict(Attestation.from_mapping, value)
        self.assertEqual(want, got, label)
        return want

    def test_the_packet_is_read_once_from_json_and_again_from_a_caller(self):
        with mock.patch.object(Packet, "from_mapping", wraps=Packet.from_mapping) as read:
            out = Attestation.from_mapping(self.document)
            self.assertEqual(read.call_count, 1)
            replace(out)
            self.assertEqual(read.call_count, 2)
            Attestation(**{f.name: getattr(out, f.name) for f in fields(Attestation)})
            self.assertEqual(read.call_count, 3)

    def test_every_field_is_set(self):
        self.assertEqual({f.name for f in fields(Attestation)}, impl._ATTESTATION_FIELDS)
        self.assertEqual(Attestation.from_mapping(self.document), self.claim)

    def test_a_false_result_is_a_valid_claim_and_no_proof(self):
        document = _claim(all_green=False).to_dict()
        self.same(document, "one check is false")
        self.assertFalse(Attestation.from_mapping(document).all_checks_satisfied)

    def test_every_place_in_the_document_changed_in_every_way(self):
        wrong = [None, True, False, 0, 1, 1.0, "", "x", "0" * 64, "2026-09-14T00:00:00Z",
                 "2027-09-14T00:00:00Z", [], ["x"], ("x",), {}, float("nan")]
        rejected = 0
        for path, _ in list(places(self.document)):
            if not path:
                continue
            for value in wrong:
                document = changed(self.document, path, lambda where, key: where.__setitem__(key, value))
                rejected += isinstance(self.same(document, (path, value)), list)
            self.same(changed(self.document, path, lambda where, key: where.pop(key)), (path, "gone"))
            if isinstance(path[-1], str):
                self.same(changed(self.document, path, lambda where, key: where.__setitem__(key + "_x", 1)), (path, "extra"))
        self.assertGreater(rejected, 1000)

    def test_two_faults_give_the_same_first_error(self):
        top = [path for path, _ in places(self.document) if len(path) == 1]
        for first in top:
            for second in (("schema",), ("packet",), ("packet_sha256",), ("authority",)):
                document = changed(self.document, first, lambda where, key: where.__setitem__(key, 7))
                document = changed(document, second, lambda where, key: where.__setitem__(key, "wrong"))
                self.same(document, (first, second))

    def test_a_document_with_its_hashes_made_right_again(self):
        document = copy.deepcopy(self.document)
        document["packet"]["observation_id"] = "another-observation"
        self.assertIsInstance(self.same(document, "old hash"), list)
        document["packet_sha256"] = Packet.from_mapping(document["packet"]).sha256
        self.assertNotIsInstance(self.same(document, "new hash"), list)

    def test_values_that_are_not_plain_json_take_the_old_way(self):
        for path, value in list(places(self.document)):
            if isinstance(value, str) and path:
                document = changed(self.document, path, lambda where, key: where.__setitem__(key, Text(where[key])))
                with mock.patch.object(Packet, "from_mapping", wraps=Packet.from_mapping) as read:
                    try:
                        Attestation.from_mapping(document)
                    except Exception:  # noqa: BLE001 - refusing is fine, the way is what counts
                        continue
                    self.assertEqual(read.call_count, 2, path)
                self.same(document, (path, "subclass"))
        self.same(OrderedDict(self.document), "another mapping")
        for value in ({"a": [OrderedDict()]}, {1: "a"}, {"a": ("b",)}, {"a": Text("b")}, {Text("a"): 1}):
            with self.assertRaises(_single_read._NotPlainJson):
                _single_read._copy(value, budget=iter(range(99)))
        plain = {"a": [None, True, 1, 1.0, "b", {}]}
        out = _single_read._copy(plain, budget=iter(range(99)))
        self.assertEqual(out, plain)
        self.assertIsNot(out["a"], plain["a"])

        with self.assertRaises(_single_read._NotPlainJson):
            _single_read._copy([0] * 9, budget=iter(range(9)))

    def test_the_packet_is_read_from_the_copy_that_was_looked_at(self):
        seen = []

        def read(value):
            seen.append(value)
            return self.claim.packet

        with mock.patch.object(Packet, "from_mapping", side_effect=read):
            Attestation.from_mapping(self.document)
        self.assertEqual(seen, [self.document["packet"]])
        self.assertIsNot(seen[0], self.document["packet"])

    def test_the_packet_type_and_its_flags_are_still_asked(self):
        class Other(Packet):
            pass

        other = object.__new__(Other)
        for field in fields(Packet):
            object.__setattr__(other, field.name, getattr(self.claim.packet, field.name))
        with mock.patch.object(Packet, "from_mapping", return_value=other):
            with self.assertRaisesRegex(impl.PilotRuntimePreflightAttestationError, "exact Pilot"):
                Attestation.from_mapping(self.document)

    def test_a_document_that_is_too_deep_too_large_or_in_a_circle_is_refused_as_before(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        circle = []
        circle.extend([circle, circle])
        for label, value in (("deep", deep), ("circle", circle), ("large", [0] * 100_000)):
            for path in (("packet", "extra"), ("packet", "observation_id"), ("observer_host_id",)):
                document = copy.deepcopy(self.document)
                where = document
                for step in path[:-1]:
                    where = where[step]
                where[path[-1]] = value
                refused = self.same(document, (label, path))
                self.assertIs(refused[0][0].__name__.endswith("Error"), True)
                self.assertNotIn(RecursionError, [kind for kind, _ in refused], (label, path))

    def test_the_limits_leave_room_for_a_real_document(self):
        found = list(places(self.document))
        self.assertLess(len(found) * 8, _single_read._PLAIN_MAX_VALUES)
        self.assertLess(max(len(path) for path, _ in found) * 3, _single_read._PLAIN_MAX_DEPTH)

    def test_a_subclass_is_built_the_ordinary_way(self):
        class Child(Attestation):
            pass

        with mock.patch.object(Packet, "from_mapping", wraps=Packet.from_mapping) as read:
            self.assertIs(type(Child.from_mapping(self.document)), Child)
            self.assertEqual(read.call_count, 2)

    def test_changed_rules_count_at_once_and_so_does_changing_them_back(self):
        surface = self.claim.packet.to_dict()["selection_proof"]["selection"]["candidate_proof"]["candidate_id"]
        rules = (
            mock.patch.dict(candidate._EXPECTED_CANDIDATES[surface], {"path": "elsewhere"}),
            mock.patch.object(selection, "_MAX_NOTES", 0),
            mock.patch.object(requirements, "_ALLOWED_DECISIONS", frozenset()),
            mock.patch.object(impl, "_ID", __import__("re").compile("never")),
        )
        self.assertNotIsInstance(self.same(self.document, "before"), list)
        for number, rule in enumerate(rules):
            with rule:
                self.assertIsInstance(self.same(self.document, ("rule", number)), list, number)
            self.assertNotIsInstance(self.same(self.document, ("back", number)), list, number)

    def test_objects_are_new_and_do_not_follow_their_source(self):
        document = copy.deepcopy(self.document)
        one, two = Attestation.from_mapping(document), Attestation.from_mapping(document)
        self.assertIsNot(one, two)
        self.assertIsNot(one.packet, two.packet)
        self.assertIsNot(one.packet.selection_proof, two.packet.selection_proof)
        before = one.sha256
        for path, value in reversed(list(places(document))):
            if isinstance(value, (dict, list)):
                value.clear()
        self.assertEqual(one.sha256, before)

    def test_a_packet_that_was_changed_after_it_was_built_is_refused(self):
        out = Attestation.from_mapping(self.document)
        object.__setattr__(out.packet, "observation_id", "")
        with self.assertRaisesRegex(impl.PilotRuntimePreflightAttestationError, "replay validation failed"):
            replace(out)

    def test_the_signature_and_the_time_are_still_asked(self):
        claim = Attestation.from_mapping(self.document)
        verifier, signature = _authority(claim)
        ask = lambda **change: impl._verify_pilot_runtime_preflight_attestation(  # noqa: E731
            **{**dict(attestation=claim, signature=signature, verifier=verifier,
                      now_provider=lambda: "2026-09-14T08:24:00Z"), **change})
        self.assertTrue(ask().host_attestation_verified)
        with self.assertRaises(impl.PilotRuntimePreflightAttestationError):
            ask(now_provider=lambda: "2026-09-14T08:22:30Z")
        with self.assertRaises(impl.PilotRuntimePreflightAttestationError):
            ask(signature=replace(signature, signature_hex="0" * 128))
        # The same claim, read again after it was accepted, with its key revoked since.
        (key_id, key), = verifier._trusted_keys.items()
        revoked = type(verifier)(
            {key_id: replace(key, revoked_at_utc="2026-09-14T08:23:30Z")}, minimum_keyring_epoch=1
        )
        with self.assertRaises(impl.PilotRuntimePreflightAttestationError) as refused:
            ask(attestation=Attestation.from_mapping(self.document), verifier=revoked)
        self.assertIn("revoked", str(refused.exception) + str(refused.exception.__cause__))


if __name__ == "__main__":
    unittest.main()
