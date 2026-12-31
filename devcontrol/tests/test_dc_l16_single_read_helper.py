"""The copy that is made first: exact built-in JSON values, within a budget."""
from __future__ import annotations

import sys
import tracemalloc
import unittest
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from kaliv_dev_control._single_read import _PLAIN_MAX_DEPTH, _PLAIN_MAX_VALUES, plain_json_copy  # noqa: E402
from single_read_baseline import Dict, Text, load, places  # noqa: E402


def nested(depth):
    out = []
    for _ in range(depth):
        out = [out]
    return out


class Copy(unittest.TestCase):
    def test_only_exact_built_in_values(self):
        for value in (OrderedDict(), Dict(), ("a",), Text("a"), {1: "a"}, {Text("a"): 1}, {"a"}, b"a", object()):
            self.assertIsNone(plain_json_copy(value), value)
            self.assertIsNone(plain_json_copy({"a": [value]}), value)
        plain = {"a": [None, True, 1, 1.0, "b", {}], "c": {"d": []}}
        out = plain_json_copy(plain)
        self.assertEqual(out, plain)
        self.assertIsNot(out["a"], plain["a"])
        self.assertIsNot(out["c"]["d"], plain["c"]["d"])

    def test_both_limits_are_where_they_say(self):
        many = _PLAIN_MAX_VALUES
        for fits, over in (
            ([0] * many, [0] * (many + 1)),
            (dict.fromkeys(map(str, range(many))), dict.fromkeys(map(str, range(many + 1)))),
            # Together, not one by one: two containers and what is in them.
            ([[0] * 100, [0] * (many - 102)], [[0] * 100, [0] * (many - 101)]),
            (nested(_PLAIN_MAX_DEPTH - 1), nested(_PLAIN_MAX_DEPTH)),
        ):
            self.assertEqual(plain_json_copy(fits), fits)
            self.assertIsNone(plain_json_copy(over))

    def test_a_container_that_is_too_large_is_never_copied(self):
        shared = [0] * 3000
        huge = {
            "list": [0] * 1_000_000,
            "dict": dict.fromkeys(range(300_000), "x"),
            "inside": {"a": {"b": [0] * 1_000_000}},
            "the same one again and again": [shared] * 1000,
        }
        for name, value in huge.items():
            tracemalloc.start()
            try:
                self.assertIsNone(plain_json_copy(value))
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertLess(peak, 512 * 1024, name)

    def test_a_circle_and_a_very_deep_document_are_left_alone(self):
        circle = []
        circle.extend([circle, circle])
        self.assertIsNone(plain_json_copy(circle))
        self.assertIsNone(plain_json_copy(nested(5000)))

    def test_the_limits_leave_room_for_the_largest_real_document(self):
        document = load()["document"]
        found = list(places(document))
        self.assertLess(len(found) * 4, _PLAIN_MAX_VALUES)
        self.assertLess(max(len(path) for path, _ in found) * 3, _PLAIN_MAX_DEPTH)
        self.assertEqual(plain_json_copy(document), document)


if __name__ == "__main__":
    unittest.main()
