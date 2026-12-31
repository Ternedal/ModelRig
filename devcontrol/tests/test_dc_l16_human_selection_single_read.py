"""The human selection reads its candidate proof once."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT / "tests" / "support", ROOT / "devcontrol" / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from single_read_checks import SingleReadChecks  # noqa: E402


class Selection(SingleReadChecks, unittest.TestCase):
    name = "PilotIntegrationHumanSelection"


if __name__ == "__main__":
    unittest.main()
