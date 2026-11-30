"""Minimal rigged VRM 1.0 GLB for the Kaliv VR fixture tests (no Unity needed).

Structurally complete for scripts/kaliv_vr_fixture_preflight.py: a GLB with a
JSON chunk and an embedded BIN chunk, VRMC_vrm 1.0 with meta, the 15 required
humanoid bones on distinct nodes, and one skinned mesh node whose primitive
has real POSITION (VEC3 float), JOINTS_0 (VEC4 ubyte) and WEIGHTS_0 (VEC4
float) data for three vertices, each fully weighted to one skin joint.
"""
import copy
import json
import struct

BONES = (
    "hips", "spine", "head",
    "leftUpperArm", "leftLowerArm", "leftHand",
    "rightUpperArm", "rightLowerArm", "rightHand",
    "leftUpperLeg", "leftLowerLeg", "leftFoot",
    "rightUpperLeg", "rightLowerLeg", "rightFoot",
)
VERTICES = 3


def rigged_bin() -> bytes:
    positions = b"".join(struct.pack("<3f", float(i), 1.0, 0.0) for i in range(VERTICES))
    joints = b"".join(struct.pack("<4B", i, 0, 0, 0) for i in range(VERTICES))
    weights = b"".join(struct.pack("<4f", 1.0, 0.0, 0.0, 0.0) for _ in range(VERTICES))
    return positions + joints + weights   # 36 + 12 + 48 = 96 bytes, 4-aligned


def rigged_vrm_document(name: str = "Kaliv fixture") -> dict:
    bone_nodes = [{"name": bone} for bone in BONES]
    mesh_node = {"name": "body", "mesh": 0, "skin": 0}
    return {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["VRMC_vrm"],
        "extensions": {"VRMC_vrm": {
            "specVersion": "1.0",
            "meta": {"name": name, "authors": ["Kaliv tests"],
                     "licenseUrl": "https://vrm.dev/licenses/1.0/"},
            "humanoid": {"humanBones": {bone: {"node": i} for i, bone in enumerate(BONES)}},
        }},
        "nodes": bone_nodes + [mesh_node],
        "skins": [{"joints": list(range(len(BONES)))}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 1, "WEIGHTS_0": 2}}]}],
        "buffers": [{"byteLength": 96}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 12},
            {"buffer": 0, "byteOffset": 48, "byteLength": 48},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": VERTICES, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5121, "count": VERTICES, "type": "VEC4"},
            {"bufferView": 2, "componentType": 5126, "count": VERTICES, "type": "VEC4"},
        ],
    }


def glb(document: dict, binary: bytes | None = None) -> bytes:
    payload = json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    payload += b" " * (-len(payload) % 4)
    body = struct.pack("<I4s", len(payload), b"JSON") + payload
    if binary is not None:
        binary += b"\0" * (-len(binary) % 4)
        body += struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def rigged_vrm(name: str = "Kaliv fixture") -> bytes:
    return glb(rigged_vrm_document(name), rigged_bin())


def mutated(edit, binary: bytes | None = None) -> bytes:
    """GLB bytes of the rigged document after `edit(doc)`; the BIN data can be replaced."""
    doc = copy.deepcopy(rigged_vrm_document())
    edit(doc)
    return glb(doc, rigged_bin() if binary is None else binary)
