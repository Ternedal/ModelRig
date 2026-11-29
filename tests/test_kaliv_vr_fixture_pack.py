"""Downstream fixture packaging tests; does not qualify a physical Quest avatar."""
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bodyrig.mrbody import IDENTITY_CONTENT_AUTHORITIES, validate_mrbody
from scripts.kaliv_vr_fixture_pack import package
from support.bodyrig_fixtures import png_fixture, vrm_fixture
from support.kaliv_vr_fixtures import mutated, rigged_vrm


class FixturePackageTests(unittest.TestCase):
    def test_builds_standard_validated_mrbody(self):
        vrm = rigged_vrm()
        data = package(vrm, png_fixture(), "Kaliv hologram test")
        inspection = validate_mrbody(data)
        self.assertEqual(inspection.name, "Kaliv hologram test")
        self.assertTrue(inspection.body_id.startswith("bodyid-"))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.read("avatar.vrm"), vrm)
            provenance = json.loads(archive.read("provenance.json"))
        self.assertEqual(provenance["pipeline"][0]["stage"], "fixture_packaging")

    def test_claims_no_canonical_identity_binding(self):
        data = package(rigged_vrm(), png_fixture(), "Test")
        self.assertIsNone(validate_mrbody(data).identity_content_id)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            pipeline = json.loads(archive.read("provenance.json"))["pipeline"]
        self.assertFalse([s for s in pipeline if s["stage"] == "identity_content"])
        self.assertFalse([s for s in pipeline if s["adapter"] in IDENTITY_CONTENT_AUTHORITIES])

    def test_deterministic_package(self):
        a = package(rigged_vrm("same"), png_fixture(), "Test")
        b = package(rigged_vrm("same"), png_fixture(), "Test")
        self.assertEqual(a, b)

    def test_rejects_plain_glb(self):
        with self.assertRaises(ValueError):
            package(b"not a VRM", png_fixture(), "Test")

    def test_rejects_vrm_that_fails_preflight(self):
        # The generic BodyRig test VRM has neither meta nor a rig: refused.
        with self.assertRaisesRegex(ValueError, "VRMC_vrm.meta is required"):
            package(vrm_fixture("unrigged"), png_fixture(), "Test")
        with self.assertRaisesRegex(ValueError, "No mesh node uses a skin"):
            package(mutated(lambda d: d["nodes"][-1].pop("skin")), png_fixture(), "Test")


if __name__ == "__main__":
    unittest.main()
