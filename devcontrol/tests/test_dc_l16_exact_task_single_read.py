"""The exact-task requirements, revalidation packet and attestation read their child once."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from kaliv_dev_control import _single_read  # noqa: E402
from rsi_pilot_exact_task_execution_revalidation_attestation_contract import (  # noqa: E402
    _claim,
    _material,
)
from single_read_checks import SingleReadChecks  # noqa: E402


class Case(SingleReadChecks):
    single_read = _single_read

    @classmethod
    def setUpClass(cls):
        temp, *_, packet = _material()
        cls.addClassCleanup(temp.cleanup)
        cls.value = cls.pick(_claim(packet))


class Requirements(Case, unittest.TestCase):
    field, hash_field = "admission_attestation_proof", "admission_attestation_proof_sha256"
    constructor_reads = 2
    pick = staticmethod(lambda claim: claim.packet.execution_authorization_proof.authorization.execution_requirements)


class Packet(Case, unittest.TestCase):
    field, hash_field = "execution_authorization_proof", "execution_authorization_proof_sha256"
    constructor_reads = 2
    pick = staticmethod(lambda claim: claim.packet)


class Attestation(Case, unittest.TestCase):
    field, hash_field = "packet", "packet_sha256"
    pick = staticmethod(lambda claim: claim)


if __name__ == "__main__":
    unittest.main()
