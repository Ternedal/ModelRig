"""The execution-admission requirements, packet and attestation read their child once."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from kaliv_dev_control import _single_read  # noqa: E402
from rsi_pilot_execution_admission_attestation_contract import _claim  # noqa: E402
from single_read_checks import SingleReadChecks  # noqa: E402


class Case(SingleReadChecks):
    single_read = _single_read

    @classmethod
    def setUpClass(cls):
        temp, cls.claim = _claim()
        cls.addClassCleanup(temp.cleanup)
        cls.value = cls.pick(cls.claim)


class Requirements(Case, unittest.TestCase):
    field, hash_field = "start_receipt", "start_receipt_sha256"
    constructor_reads = 2
    pick = staticmethod(lambda claim: claim.packet.admission_requirements)


class Packet(Case, unittest.TestCase):
    field, hash_field = "admission_requirements", "admission_requirements_sha256"
    pick = staticmethod(lambda claim: claim.packet)


class Attestation(Case, unittest.TestCase):
    field, hash_field = "packet", "packet_sha256"
    pick = staticmethod(lambda claim: claim)


if __name__ == "__main__":
    unittest.main()
