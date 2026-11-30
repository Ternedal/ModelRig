"""Downstream fixture packaging tests; does not qualify a physical Quest avatar."""
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bodyrig.mrbody import (
    FIXTURE_IDENTITY_AUTHORITIES, MRBodyError, PERSON_IDENTITY_AUTHORITIES, validate_mrbody,
)
from bodyrig.profile_store import MRBodyProfileStore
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

    def test_binds_only_under_the_fixture_authority(self):
        data = package(rigged_vrm(), png_fixture(), "Test")
        inspection = validate_mrbody(data, expected_identity_id=validate_mrbody(data).body_id)
        self.assertEqual(inspection.identity_content_id, inspection.body_id)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            pipeline = json.loads(archive.read("provenance.json"))["pipeline"]
        identity = [s["adapter"] for s in pipeline if s["stage"] == "identity_content"]
        self.assertEqual(identity, sorted(FIXTURE_IDENTITY_AUTHORITIES))
        self.assertFalse([s for s in pipeline if s["adapter"] in PERSON_IDENTITY_AUTHORITIES])
        self.assertFalse(FIXTURE_IDENTITY_AUTHORITIES & PERSON_IDENTITY_AUTHORITIES)

    def test_installs_through_the_normal_body_store(self):
        # Package-to-store integration (Codex P1 on #2405).
        import tempfile
        data = package(rigged_vrm(), png_fixture(), "Kaliv hologram test")
        body_id = validate_mrbody(data).body_id
        for expected in (None, body_id):
            with self.subTest(expected_identity_id=expected), tempfile.TemporaryDirectory() as tmp:
                store = MRBodyProfileStore(Path(tmp))
                receipt = store.install(data, expected_identity_id=expected)
                self.assertEqual(receipt.body_id, body_id)
                self.assertEqual(store.load(body_id).archive_bytes, data)

    def test_store_rejects_a_fixture_for_another_identity(self):
        import tempfile
        data = package(rigged_vrm("a"), png_fixture(), "Test")
        other = validate_mrbody(package(rigged_vrm("b"), png_fixture(), "Test")).body_id
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(MRBodyError):
                MRBodyProfileStore(Path(tmp)).install(data, expected_identity_id=other)
            self.assertEqual(list(Path(tmp).glob("*.mrbody")), [])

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
