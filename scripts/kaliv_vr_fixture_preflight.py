#!/usr/bin/env python3
"""Fail-closed preflight for a Kaliv VR downstream avatar fixture.

Usage: python scripts/kaliv_vr_fixture_preflight.py path/to/avatar.vrm

Structural checks only: GLB v2 container, VRM 1.0 (VRMC_vrm) with the
required meta fields, the 15 required humanoid bones on distinct valid
nodes, and at least one skinned mesh whose skin includes the hips bone and
whose primitives carry JOINTS_0/WEIGHTS_0. It does not claim Unity/UniVRM
or Quest compatibility, rig quality or BodyRig pipeline completion.
"""
import argparse
import json
from pathlib import Path
import struct
import sys

REQUIRED_BONES = (
    "hips", "spine", "head",
    "leftUpperArm", "leftLowerArm", "leftHand",
    "rightUpperArm", "rightLowerArm", "rightHand",
    "leftUpperLeg", "leftLowerLeg", "leftFoot",
    "rightUpperLeg", "rightLowerLeg", "rightFoot",
)


def _index(value, length) -> bool:
    return type(value) is int and 0 <= value < length


def _glb_json(data: bytes) -> dict:
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("Not a binary GLB/VRM file")
    _magic, version, total = struct.unpack_from("<4sII", data)
    if version != 2 or total != len(data):
        raise ValueError("Invalid GLB v2 header/length")
    chunk_length, chunk_type = struct.unpack_from("<I4s", data, 12)
    if chunk_type != b"JSON" or 20 + chunk_length > len(data):
        raise ValueError("Missing/invalid GLB JSON chunk")
    try:
        doc = json.loads(data[20:20 + chunk_length].decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"GLB JSON chunk is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("GLB JSON chunk must be an object")
    return doc


def _vrm(doc: dict) -> dict:
    used = doc.get("extensionsUsed", [])
    if not isinstance(used, list) or "VRMC_vrm" not in used:
        raise ValueError("VRMC_vrm must be declared in extensionsUsed")
    extensions = doc.get("extensions", {})
    vrm = extensions.get("VRMC_vrm") if isinstance(extensions, dict) else None
    if not isinstance(vrm, dict):
        raise ValueError("Missing VRMC_vrm extension (VRM 1.0 required)")
    if vrm.get("specVersion") != "1.0":
        raise ValueError("VRM 1.0 specVersion required")
    return vrm


def _check_meta(vrm: dict) -> None:
    meta = vrm.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("VRMC_vrm.meta is required")
    if not isinstance(meta.get("name"), str) or not meta["name"].strip():
        raise ValueError("VRMC_vrm.meta.name is required")
    authors = meta.get("authors")
    if (not isinstance(authors, list) or not authors
            or not all(isinstance(a, str) and a.strip() for a in authors)):
        raise ValueError("VRMC_vrm.meta.authors must be a non-empty list of names")
    if not isinstance(meta.get("licenseUrl"), str) or not meta["licenseUrl"].strip():
        raise ValueError("VRMC_vrm.meta.licenseUrl is required")


def _humanoid_nodes(vrm: dict, node_count: int) -> dict:
    humanoid = vrm.get("humanoid")
    human = humanoid.get("humanBones") if isinstance(humanoid, dict) else None
    if not isinstance(human, dict):
        raise ValueError("VRMC_vrm.humanoid.humanBones is required")
    missing = [b for b in REQUIRED_BONES
               if not isinstance(human.get(b), dict)
               or not _index(human[b].get("node"), node_count)]
    if missing:
        raise ValueError("Missing/invalid required humanoid bones: " + ", ".join(missing))
    owners: dict[int, str] = {}
    for bone, spec in sorted(human.items()):
        if not isinstance(spec, dict) or not _index(spec.get("node"), node_count):
            raise ValueError(f"Invalid humanoid bone entry: {bone}")
        node = spec["node"]
        if node in owners:
            raise ValueError(f"Humanoid bones {owners[node]} and {bone} share node {node}")
        owners[node] = bone
    return {bone: human[bone]["node"] for bone in REQUIRED_BONES}


def _check_skinning(doc: dict, bones: dict) -> int:
    nodes = doc.get("nodes", [])
    skins = doc.get("skins", [])
    meshes = doc.get("meshes", [])
    accessors = doc.get("accessors", [])
    if not isinstance(skins, list) or not skins:
        raise ValueError("No skin: cannot animate humanoid mesh")
    skinned = 0
    for node in nodes:
        if not isinstance(node, dict) or "skin" not in node:
            continue
        skin_index, mesh_index = node.get("skin"), node.get("mesh")
        if not _index(skin_index, len(skins)) or not _index(mesh_index, len(meshes)):
            raise ValueError("Skinned node references an invalid skin or mesh")
        joints = skins[skin_index].get("joints") if isinstance(skins[skin_index], dict) else None
        if (not isinstance(joints, list) or not joints
                or not all(_index(j, len(nodes)) for j in joints)):
            raise ValueError("Skin joints must be a non-empty list of valid nodes")
        if bones["hips"] not in joints:
            raise ValueError("Skin joints do not include the humanoid hips bone")
        mesh = meshes[mesh_index]
        primitives = mesh.get("primitives") if isinstance(mesh, dict) else None
        if not isinstance(primitives, list) or not primitives:
            raise ValueError("Skinned mesh has no primitives")
        for primitive in primitives:
            attributes = primitive.get("attributes") if isinstance(primitive, dict) else None
            if (not isinstance(attributes, dict)
                    or not _index(attributes.get("JOINTS_0"), len(accessors))
                    or not _index(attributes.get("WEIGHTS_0"), len(accessors))):
                raise ValueError("Skinned primitive lacks valid JOINTS_0/WEIGHTS_0")
        skinned += 1
    if skinned == 0:
        raise ValueError("No mesh node uses a skin: cannot animate humanoid mesh")
    return skinned


def inspect_bytes(data: bytes) -> dict:
    """Validate VRM bytes; raise ValueError with the failing rule."""
    doc = _glb_json(data)
    vrm = _vrm(doc)
    _check_meta(vrm)
    nodes = doc.get("nodes", [])
    if not isinstance(nodes, list):
        raise ValueError("glTF nodes must be a list")
    bones = _humanoid_nodes(vrm, len(nodes))
    skinned = _check_skinning(doc, bones)
    return {"vrm_spec": vrm["specVersion"], "nodes": len(nodes),
            "skins": len(doc["skins"]), "skinned_mesh_nodes": skinned,
            "animations": len(doc.get("animations", [])),
            "required_bones": len(REQUIRED_BONES),
            "status": "structural preflight PASS"}


def inspect(path: Path) -> dict:
    return {"file": str(path), **inspect_bytes(path.read_bytes())}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("avatar", type=Path)
    args = p.parse_args()
    try:
        print(json.dumps(inspect(args.avatar), indent=2))
    except (OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
