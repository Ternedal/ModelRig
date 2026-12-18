"""#2595: boolean literals in the Consciousness Core contracts refuse numbers.

    PYTHONPATH=worker python3 tests/worker_consciousness_core_strict_literals.py

Pydantic validates Literal[False] by equality, so 0 and 0.0 used to pass a field
pinned to false (and 1 a field pinned to true), also with strict=True. These tests
build a valid object, swap one pinned field at a time for each wrong value, and
require a ValidationError. They also pin that the JSON schema did not change.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ConfigDict, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from app.consciousness_core import contracts  # noqa: E402
from app.consciousness_core.strict_literals import StrictFalse, StrictTrue  # noqa: E402

WRONG_FOR_FALSE = [0, 0.0, 1, 1.0, "false", "", None, True]
WRONG_FOR_TRUE = [1, 1.0, 0, "true", None, False]


class _F(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    v: StrictFalse


class _T(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    v: StrictTrue


def _pinned_fields(model: type[BaseModel]) -> dict[str, bool]:
    """Fields whose annotation is StrictFalse/StrictTrue, with the value they pin."""
    pinned: dict[str, bool] = {}
    for name, field in model.model_fields.items():
        args = get_args(field.annotation)
        if len(args) == 1 and isinstance(args[0], bool):
            pinned[name] = args[0]
    return pinned


class StrictLiteralTypes(unittest.TestCase):
    def test_false_accepts_only_false(self) -> None:
        self.assertIs(_F.model_validate({"v": False}).v, False)
        self.assertIs(_F.model_validate_json('{"v": false}').v, False)
        for wrong in WRONG_FOR_FALSE:
            with self.subTest(value=wrong), self.assertRaises(ValidationError):
                _F.model_validate({"v": wrong})
        for raw in ('{"v": 0}', '{"v": 0.0}', '{"v": "false"}', '{"v": null}'):
            with self.subTest(json=raw), self.assertRaises(ValidationError):
                _F.model_validate_json(raw)

    def test_true_accepts_only_true(self) -> None:
        self.assertIs(_T.model_validate({"v": True}).v, True)
        self.assertIs(_T.model_validate_json('{"v": true}').v, True)
        for wrong in WRONG_FOR_TRUE:
            with self.subTest(value=wrong), self.assertRaises(ValidationError):
                _T.model_validate({"v": wrong})
        with self.assertRaises(ValidationError):
            _T.model_validate_json('{"v": 1}')

    def test_schema_is_the_plain_boolean_const(self) -> None:
        self.assertEqual(_F.model_json_schema()["properties"]["v"], {"const": False, "title": "V", "type": "boolean"})
        self.assertEqual(_T.model_json_schema()["properties"]["v"], {"const": True, "title": "V", "type": "boolean"})


class ContractsUseStrictLiterals(unittest.TestCase):
    """Every authority/activation pin in contracts.py refuses a number."""

    EXPECTED = {
        "CognitiveProfile": {
            "ephemeral": True,
            "identity_authority": False,
            "persistent_state_authority": False,
            "action_authority": False,
            "production_activation": False,
        },
        "ThoughtRequest": {"production_activation": False},
        "ProposalAuthority": {
            "identity": False,
            "persistent_state": False,
            "durable_memory": False,
            "action": False,
        },
        "ThoughtProposal": {"production_activation": False},
    }

    def test_no_bare_boolean_literal_left(self) -> None:
        source = Path(contracts.__file__).read_text(encoding="utf-8")
        self.assertNotIn("Literal[False]", source)
        self.assertNotIn("Literal[True]", source)

    def test_the_pinned_fields_are_the_expected_ones(self) -> None:
        for model_name, expected in self.EXPECTED.items():
            model = getattr(contracts, model_name)
            with self.subTest(model=model_name):
                self.assertEqual(_pinned_fields(model), expected)

    def test_each_pin_refuses_a_number(self) -> None:
        for model_name, pins in self.EXPECTED.items():
            model = getattr(contracts, model_name)
            for field, pinned in pins.items():
                adapter = model.model_fields[field]
                wrong_values = WRONG_FOR_TRUE if pinned else WRONG_FOR_FALSE
                for wrong in wrong_values:
                    with self.subTest(model=model_name, field=field, value=wrong):
                        # Validate the field on its own: a whole model would also fail on
                        # other required fields and prove nothing about this one.
                        from pydantic import TypeAdapter

                        ta = TypeAdapter(adapter.rebuild_annotation())
                        with self.assertRaises(ValidationError):
                            ta.validate_python(wrong, strict=True)
                        self.assertIs(ta.validate_python(pinned, strict=True), pinned)


if __name__ == "__main__":
    unittest.main(verbosity=1)
