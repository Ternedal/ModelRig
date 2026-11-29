"""Regression tests for downstream Quest fixture preflight (no Unity needed).

One positive case plus one rejection per rule; each rejection asserts the
rule's own error text, so removing any rule fails the suite.
"""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scripts.kaliv_vr_fixture_preflight import inspect, inspect_bytes
from support.kaliv_vr_fixtures import BONES, glb, mutated, rigged_vrm


def vrm_ext(doc):
    return doc["extensions"]["VRMC_vrm"]


class FixturePreflightTests(unittest.TestCase):
    def rejects(self, data: bytes, message: str):
        with self.assertRaisesRegex(ValueError, message):
            inspect_bytes(data)

    def test_accepts_minimal_rigged_vrm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "avatar.vrm"
            path.write_bytes(rigged_vrm())
            result = inspect(path)
        self.assertEqual(result["status"], "structural preflight PASS")
        self.assertEqual(result["required_bones"], 15)
        self.assertEqual(result["skinned_mesh_nodes"], 1)

    def test_rejects_non_glb(self):
        self.rejects(b"not a VRM at all, just bytes", "Not a binary GLB")

    def test_rejects_wrong_glb_length(self):
        data = bytearray(rigged_vrm())
        struct.pack_into("<I", data, 8, len(data) + 4)
        self.rejects(bytes(data), "GLB v2 header/length")

    def test_rejects_wrong_glb_version(self):
        data = bytearray(rigged_vrm())
        struct.pack_into("<I", data, 4, 1)
        self.rejects(bytes(data), "GLB v2 header/length")

    def test_rejects_missing_json_chunk(self):
        data = bytearray(rigged_vrm())
        data[16:20] = b"BIN\x00"
        self.rejects(bytes(data), "GLB JSON chunk")

    def test_rejects_invalid_json(self):
        payload = b"{nope}  "
        data = struct.pack("<4sII", b"glTF", 2, 20 + len(payload)) + struct.pack("<I4s", len(payload), b"JSON") + payload
        self.rejects(data, "not valid JSON")

    def test_rejects_plain_glb(self):
        self.rejects(glb({"asset": {"version": "2.0"}, "nodes": []}), "extensionsUsed")

    def test_rejects_declared_but_missing_extension(self):
        self.rejects(mutated(lambda d: d["extensions"].pop("VRMC_vrm")), "Missing VRMC_vrm extension")

    def test_rejects_wrong_vrm_version(self):
        self.rejects(mutated(lambda d: vrm_ext(d).update(specVersion="0.0")), "specVersion")

    def test_rejects_missing_meta(self):
        self.rejects(mutated(lambda d: vrm_ext(d).pop("meta")), "meta is required")

    def test_rejects_missing_meta_name(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["meta"].update(name=" ")), "meta.name")

    def test_rejects_missing_meta_authors(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["meta"].update(authors=[])), "meta.authors")

    def test_rejects_missing_meta_license(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["meta"].pop("licenseUrl")), "meta.licenseUrl")

    def test_rejects_non_dict_humanoid(self):
        self.rejects(mutated(lambda d: vrm_ext(d).update(humanoid=[])), "humanBones is required")

    def test_rejects_each_missing_required_bone(self):
        for bone in BONES:
            with self.subTest(bone=bone):
                self.rejects(mutated(lambda d, b=bone: vrm_ext(d)["humanoid"]["humanBones"].pop(b)),
                             f"required humanoid bones: {bone}")

    def test_rejects_bone_node_out_of_range(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["humanoid"]["humanBones"]["head"].update(node=999)),
                     "required humanoid bones: head")

    def test_rejects_invalid_optional_bone(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["humanoid"]["humanBones"].update(neck={"node": -1})),
                     "Invalid humanoid bone entry: neck")

    def test_rejects_shared_bone_node(self):
        self.rejects(mutated(lambda d: vrm_ext(d)["humanoid"]["humanBones"]["spine"].update(node=0)),
                     "share node 0")

    def test_rejects_no_skin(self):
        self.rejects(mutated(lambda d: d.update(skins=[])), "No skin")

    def test_rejects_skin_without_skinned_mesh(self):
        self.rejects(mutated(lambda d: d["nodes"][-1].pop("skin")), "No mesh node uses a skin")

    def test_rejects_skinned_node_with_invalid_mesh(self):
        self.rejects(mutated(lambda d: d["nodes"][-1].update(mesh=5)), "invalid skin or mesh")

    def test_rejects_empty_skin_joints(self):
        self.rejects(mutated(lambda d: d["skins"][0].update(joints=[])), "Skin joints must be")

    def test_rejects_skin_without_hips(self):
        self.rejects(mutated(lambda d: d["skins"][0]["joints"].remove(0)), "hips bone")

    def test_rejects_mesh_without_primitives(self):
        self.rejects(mutated(lambda d: d["meshes"][0].update(primitives=[])), "no primitives")

    def test_rejects_missing_joints_attribute(self):
        self.rejects(mutated(lambda d: d["meshes"][0]["primitives"][0]["attributes"].pop("JOINTS_0")),
                     "JOINTS_0/WEIGHTS_0")

    def test_rejects_missing_weights_attribute(self):
        self.rejects(mutated(lambda d: d["meshes"][0]["primitives"][0]["attributes"].pop("WEIGHTS_0")),
                     "JOINTS_0/WEIGHTS_0")

    def test_cli_reports_fail_without_traceback(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.vrm"
            path.write_bytes(mutated(lambda d: vrm_ext(d).update(humanoid=[])))
            script = Path(__file__).resolve().parents[1] / "scripts" / "kaliv_vr_fixture_preflight.py"
            result = subprocess.run([sys.executable, str(script), str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: VRMC_vrm.humanoid.humanBones is required", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
