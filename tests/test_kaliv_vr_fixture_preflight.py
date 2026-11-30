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
from support.kaliv_vr_fixtures import BONES, glb, mutated, rigged_bin, rigged_vrm, rigged_vrm_document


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

    # ---- ChatGPT P2.1 on 36b821cf: accessor CONTENT, not just indices ----

    def test_rejects_skinned_mesh_without_bin_chunk(self):
        self.rejects(glb(rigged_vrm_document()), "no GLB BIN chunk backs it")

    def test_rejects_external_buffer_uri(self):
        self.rejects(mutated(lambda d: d["buffers"][0].update(uri="avatar.bin")), "only the embedded GLB BIN")

    def test_rejects_buffer_longer_than_bin(self):
        self.rejects(mutated(lambda d: d["buffers"][0].update(byteLength=200)), "exceeds the GLB BIN chunk")

    def test_rejects_buffer_view_out_of_bounds(self):
        self.rejects(mutated(lambda d: d["bufferViews"][2].update(byteLength=64)), "bufferView 2: out of bounds")

    def test_rejects_accessor_data_beyond_view(self):
        self.rejects(mutated(lambda d: d["accessors"][2].update(count=4)), "exceeds its bufferView")

    def test_rejects_accessor_without_buffer_view(self):
        self.rejects(mutated(lambda d: d["accessors"][1].pop("bufferView")), "JOINTS_0: accessor needs a dense bufferView")

    def test_rejects_sparse_accessor(self):
        self.rejects(mutated(lambda d: d["accessors"][2].update(sparse={})), "WEIGHTS_0: accessor needs a dense")

    def test_rejects_wrong_joint_component_type(self):
        self.rejects(mutated(lambda d: d["accessors"][1].update(componentType=5126)), "JOINTS_0: accessor must be")

    def test_rejects_wrong_weight_type(self):
        self.rejects(mutated(lambda d: d["accessors"][2].update(type="VEC3")), "WEIGHTS_0: accessor must be")

    def test_rejects_wrong_position_type(self):
        self.rejects(mutated(lambda d: d["accessors"][0].update(type="VEC2")), "POSITION: accessor must be")

    def test_rejects_missing_position(self):
        self.rejects(mutated(lambda d: d["meshes"][0]["primitives"][0]["attributes"].pop("POSITION")),
                     "POSITION/JOINTS_0/WEIGHTS_0")

    def test_rejects_count_mismatch(self):
        def edit(d):
            d["accessors"][0].update(count=2)
        self.rejects(mutated(edit), "counts differ")

    def test_rejects_weights_not_summing_to_one(self):
        binary = bytearray(rigged_bin())
        struct.pack_into("<4f", binary, 48, 0.5, 0.0, 0.0, 0.0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "sum to 1")

    def test_rejects_negative_weight(self):
        binary = bytearray(rigged_bin())
        struct.pack_into("<4f", binary, 48, 1.5, -0.5, 0.0, 0.0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "finite and non-negative")

    def test_rejects_nan_weight(self):
        binary = bytearray(rigged_bin())
        struct.pack_into("<4f", binary, 48, float("nan"), 0.0, 0.0, 0.0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "finite and non-negative")

    def test_rejects_infinite_weight(self):
        binary = bytearray(rigged_bin())
        struct.pack_into("<4f", binary, 48, float("inf"), 0.0, 0.0, 0.0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "finite and non-negative")

    def test_rejects_zero_vertex_primitive(self):
        self.rejects(mutated(lambda d: [a.update(count=0) for a in d["accessors"]]), "count must be positive")

    def test_rejects_joint_index_outside_skin(self):
        binary = bytearray(rigged_bin())
        struct.pack_into("<4B", binary, 36, 200, 0, 0, 0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "joint index outside the skin")

    def test_rejects_unweighted_joint_index_outside_skin(self):
        # Index 200 carries weight 0.0; it must still name a real skin joint.
        binary = bytearray(rigged_bin())
        struct.pack_into("<4B", binary, 36, 0, 200, 0, 0)
        self.rejects(mutated(lambda d: None, bytes(binary)), "joint index outside the skin")

    def test_rejects_misaligned_buffer_view(self):
        # Shift the POSITION view by 2 bytes: the accessor's relative offset is 0, but the
        # absolute start is not a multiple of the 4-byte float component.
        def edit(d):
            d["bufferViews"][0].update(byteOffset=2, byteLength=36)
        self.rejects(mutated(edit), "POSITION: accessor data not aligned to its component size")

    def test_rejects_stride_not_multiple_of_component(self):
        # Two vertices: stride 18 fits the 48-byte weights view (18 + 16 <= 48), so only the
        # stride-alignment rule can reject it.
        def edit(d):
            d["bufferViews"][2].update(byteStride=18)
            for accessor in d["accessors"]:
                accessor.update(count=2)
        self.rejects(mutated(edit), "WEIGHTS_0: accessor data not aligned to its component size")

    def test_rejects_vertex_attribute_not_four_byte_aligned(self):
        # JOINTS_0 is ubyte: component-aligned at any offset, but vertex attributes need 4.
        def edit(d):
            d["bufferViews"][1].update(byteOffset=37, byteLength=11)
            d["accessors"][1].update(count=2)
            d["accessors"][0].update(count=2)
            d["accessors"][2].update(count=2)
        self.rejects(mutated(edit), "JOINTS_0: vertex attribute data must be 4-byte aligned")

    def test_rejects_unnormalized_integer_weights(self):
        def edit(d):
            d["accessors"][2].update(componentType=5121)
            d["bufferViews"][2].update(byteLength=12)
            d["buffers"][0].update(byteLength=60)
        binary = rigged_bin()[:48] + b"".join(struct.pack("<4B", 255, 0, 0, 0) for _ in range(3))
        self.rejects(mutated(edit, binary), "must be normalized")

    def test_accepts_normalized_integer_weights(self):
        def edit(d):
            d["accessors"][2].update(componentType=5121, normalized=True)
            d["bufferViews"][2].update(byteLength=12)
            d["buffers"][0].update(byteLength=60)
        binary = rigged_bin()[:48] + b"".join(struct.pack("<4B", 255, 0, 0, 0) for _ in range(3))
        self.assertEqual(inspect_bytes(mutated(edit, binary))["status"], "structural preflight PASS")

    # ---- ChatGPT P2.2: the whole GLB container ----

    def test_rejects_trailing_bytes_after_chunks(self):
        data = bytearray(rigged_vrm() + b"\0\0\0\0")
        struct.pack_into("<I", data, 8, len(data))
        self.rejects(bytes(data), "Truncated GLB chunk header")

    def test_rejects_misaligned_chunk(self):
        good = rigged_vrm()
        json_len = struct.unpack_from("<I", good, 12)[0]
        data = bytearray(good)
        struct.pack_into("<I", data, 20 + json_len, 95)   # BIN chunk length not 4-aligned
        self.rejects(bytes(data), "chunk length/alignment")

    def test_rejects_chunk_beyond_file(self):
        good = rigged_vrm()
        json_len = struct.unpack_from("<I", good, 12)[0]
        data = bytearray(good)
        struct.pack_into("<I", data, 20 + json_len, 1000)
        self.rejects(bytes(data), "chunk length/alignment")

    def test_rejects_second_json_chunk(self):
        extra = struct.pack("<I4s", 4, b"JSON") + b"{}  "
        data = bytearray(rigged_vrm() + extra)
        struct.pack_into("<I", data, 8, len(data))
        self.rejects(bytes(data), "exactly one JSON chunk")

    def test_rejects_bin_chunk_out_of_place(self):
        extra = struct.pack("<I4s", 4, b"XTRA") + b"\0\0\0\0" + struct.pack("<I4s", 4, b"BIN\0") + b"\0\0\0\0"
        data = bytearray(rigged_vrm() + extra)
        struct.pack_into("<I", data, 8, len(data))
        self.rejects(bytes(data), "single chunk after JSON")

    # ---- ChatGPT P2.3: null / wrong-typed arrays fail cleanly ----

    def test_rejects_non_list_arrays_with_value_error(self):
        for key in ("nodes", "skins", "meshes", "accessors", "bufferViews", "buffers", "animations"):
            with self.subTest(key=key):
                self.rejects(mutated(lambda d, k=key: d.update({k: None})), f"glTF {key} must be a list")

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
