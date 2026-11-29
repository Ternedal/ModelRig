"""Minimal rigged VRM 1.0 GLB for the Kaliv VR fixture tests (no Unity needed).

Structurally complete for scripts/kaliv_vr_fixture_preflight.py: VRMC_vrm 1.0
with meta, the 15 required humanoid bones on distinct nodes, and one skinned
mesh node whose primitive carries JOINTS_0/WEIGHTS_0. It is not a renderable
avatar: accessors have no buffer data.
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
        "accessors": [
            {"componentType": 5126, "count": 1, "type": "VEC3"},
            {"componentType": 5121, "count": 1, "type": "VEC4"},
            {"componentType": 5126, "count": 1, "type": "VEC4"},
        ],
    }


def glb(document: dict) -> bytes:
    payload = json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    payload += b" " * (-len(payload) % 4)
    header = struct.pack("<4sII", b"glTF", 2, 20 + len(payload))
    return header + struct.pack("<I4s", len(payload), b"JSON") + payload


def rigged_vrm(name: str = "Kaliv fixture") -> bytes:
    return glb(rigged_vrm_document(name))


def mutated(edit) -> bytes:
    """Return GLB bytes of the rigged document after `edit(doc)`."""
    doc = copy.deepcopy(rigged_vrm_document())
    edit(doc)
    return glb(doc)
