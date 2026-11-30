#!/usr/bin/env python3
"""Fail-closed preflight for a Kaliv VR downstream avatar fixture.

Usage: python scripts/kaliv_vr_fixture_preflight.py path/to/avatar.vrm

Structural checks only: a self-contained GLB v2 container (every chunk,
the embedded BIN buffer and every buffer view), VRM 1.0 (VRMC_vrm) with the
required meta fields, the 15 required humanoid bones on distinct valid
nodes, and at least one skinned mesh whose skin includes the hips bone and
whose primitives carry POSITION/JOINTS_0/WEIGHTS_0 accessors with the right
types, matching counts and in-bounds data. The joint indices and weights
themselves are read and checked. It does not claim Unity/UniVRM or Quest
compatibility, rig quality or BodyRig pipeline completion.
"""
import argparse
import json
import math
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


# glTF component types: (struct code, byte size).
_COMPONENTS = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2),
               5125: ("I", 4), 5126: ("f", 4)}
_TYPE_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _index(value, length) -> bool:
    return type(value) is int and 0 <= value < length


def _list(doc: dict, key: str) -> list:
    """A top-level glTF array: absent means empty; anything but a list is rejected."""
    value = doc.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"glTF {key} must be a list")
    return value


def _glb_chunks(data: bytes) -> tuple[dict, bytes | None]:
    """Parse the whole GLB container: JSON chunk first, optional BIN second, no trailing bytes."""
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("Not a binary GLB/VRM file")
    _magic, version, total = struct.unpack_from("<4sII", data)
    if version != 2 or total != len(data):
        raise ValueError("Invalid GLB v2 header/length")
    chunks, offset = [], 12
    while offset < total:
        if offset + 8 > total:
            raise ValueError("Truncated GLB chunk header")
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, offset)
        end = offset + 8 + chunk_length
        if chunk_length % 4 or end > total:
            raise ValueError("Invalid GLB chunk length/alignment")
        chunks.append((chunk_type, data[offset + 8:end]))
        offset = end
    if not chunks or chunks[0][0] != b"JSON":
        raise ValueError("Missing/invalid GLB JSON chunk")
    if b"JSON" in [t for t, _ in chunks[1:]]:
        raise ValueError("GLB must contain exactly one JSON chunk")
    if b"BIN\x00" in [t for t, _ in chunks[2:]]:
        raise ValueError("GLB BIN chunk must be the single chunk after JSON")
    try:
        doc = json.loads(chunks[0][1].decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"GLB JSON chunk is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError("GLB JSON chunk must be an object")
    binary = chunks[1][1] if len(chunks) > 1 and chunks[1][0] == b"BIN\x00" else None
    return doc, binary


def _buffer_views(doc: dict, binary: bytes | None) -> list:
    """Every buffer must be the embedded BIN chunk; every view must lie inside it."""
    buffers = _list(doc, "buffers")
    views = _list(doc, "bufferViews")
    for i, buf in enumerate(buffers):
        if not isinstance(buf, dict) or "uri" in buf:
            raise ValueError(f"buffer {i}: only the embedded GLB BIN buffer is allowed")
        if i != 0 or binary is None:
            raise ValueError(f"buffer {i}: no GLB BIN chunk backs it")
        length = buf.get("byteLength")
        if type(length) is not int or not 0 < length <= len(binary):
            raise ValueError(f"buffer {i}: byteLength exceeds the GLB BIN chunk")
    for i, view in enumerate(views):
        if not isinstance(view, dict) or not _index(view.get("buffer"), len(buffers)):
            raise ValueError(f"bufferView {i}: invalid buffer reference")
        offset, length = view.get("byteOffset", 0), view.get("byteLength")
        stride = view.get("byteStride")
        if (type(offset) is not int or type(length) is not int or offset < 0 or length <= 0
                or offset + length > buffers[view["buffer"]]["byteLength"]
                or (stride is not None and (type(stride) is not int or not 4 <= stride <= 252))):
            raise ValueError(f"bufferView {i}: out of bounds or invalid stride")
    return views


def _read_accessor(doc: dict, views: list, binary: bytes, index: int, label: str,
                   types: tuple, components: tuple) -> list:
    """Validate one accessor and return its elements as tuples."""
    accessors = _list(doc, "accessors")
    if not _index(index, len(accessors)) or not isinstance(accessors[index], dict):
        raise ValueError(f"{label}: invalid accessor reference")
    acc = accessors[index]
    kind, component, count = acc.get("type"), acc.get("componentType"), acc.get("count")
    if kind not in types or component not in components:
        raise ValueError(f"{label}: accessor must be {'/'.join(types)} of {components}")
    if type(count) is not int or count <= 0:
        raise ValueError(f"{label}: accessor count must be positive")
    if "sparse" in acc or not _index(acc.get("bufferView"), len(views)):
        raise ValueError(f"{label}: accessor needs a dense bufferView")
    code, size = _COMPONENTS[component]
    width = _TYPE_WIDTH[kind]
    element = size * width
    view = views[acc["bufferView"]]
    stride = view.get("byteStride") or element
    offset = acc.get("byteOffset", 0)
    if type(offset) is not int or offset < 0 or offset % size or stride < element:
        raise ValueError(f"{label}: accessor offset/stride invalid")
    if offset + stride * (count - 1) + element > view["byteLength"]:
        raise ValueError(f"{label}: accessor data exceeds its bufferView")
    base = view.get("byteOffset", 0) + offset
    # glTF 2.0 3.6.2.4: the absolute start (bufferView offset + accessor offset) and the
    # stride must be multiples of the component size; vertex attributes must also be
    # 4-byte aligned. A relative check alone misses a misaligned bufferView.
    if base % size or stride % size:
        raise ValueError(f"{label}: accessor data not aligned to its component size")
    if base % 4 or stride % 4:
        raise ValueError(f"{label}: vertex attribute data must be 4-byte aligned")
    fmt = "<" + code * width
    return [struct.unpack_from(fmt, binary, base + i * stride) for i in range(count)]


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


def _check_skinning(doc: dict, bones: dict, views: list, binary: bytes | None) -> int:
    nodes = _list(doc, "nodes")
    skins = _list(doc, "skins")
    meshes = _list(doc, "meshes")
    if not skins:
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
            if (not isinstance(attributes, dict) or "POSITION" not in attributes
                    or "JOINTS_0" not in attributes or "WEIGHTS_0" not in attributes):
                raise ValueError("Skinned primitive lacks POSITION/JOINTS_0/WEIGHTS_0")
            if binary is None:
                raise ValueError("Skinned primitive has no GLB BIN data")
            positions = _read_accessor(doc, views, binary, attributes["POSITION"],
                                       "POSITION", ("VEC3",), (5126,))
            joint_rows = _read_accessor(doc, views, binary, attributes["JOINTS_0"],
                                        "JOINTS_0", ("VEC4",), (5121, 5123))
            weight_rows = _read_accessor(doc, views, binary, attributes["WEIGHTS_0"],
                                         "WEIGHTS_0", ("VEC4",), (5126, 5121, 5123))
            if not len(positions) == len(joint_rows) == len(weight_rows):
                raise ValueError("POSITION/JOINTS_0/WEIGHTS_0 counts differ")
            weights_acc = doc["accessors"][attributes["WEIGHTS_0"]]
            scale = 1.0
            if weights_acc["componentType"] != 5126:
                if weights_acc.get("normalized") is not True:
                    raise ValueError("WEIGHTS_0: integer weights must be normalized")
                scale = 255.0 if weights_acc["componentType"] == 5121 else 65535.0
            for row_joints, row_weights in zip(joint_rows, weight_rows):
                values = [w / scale for w in row_weights]
                if not all(math.isfinite(w) and w >= 0 for w in values):
                    raise ValueError("WEIGHTS_0: weights must be finite and non-negative")
                if abs(sum(values) - 1.0) > 0.01:
                    raise ValueError("WEIGHTS_0: weights per vertex must sum to 1")
                if any(j >= len(joints) for j in row_joints):
                    raise ValueError("JOINTS_0: joint index outside the skin")
        skinned += 1
    if skinned == 0:
        raise ValueError("No mesh node uses a skin: cannot animate humanoid mesh")
    return skinned


def inspect_bytes(data: bytes) -> dict:
    """Validate VRM bytes; raise ValueError with the failing rule."""
    doc, binary = _glb_chunks(data)
    vrm = _vrm(doc)
    _check_meta(vrm)
    nodes = _list(doc, "nodes")
    views = _buffer_views(doc, binary)
    bones = _humanoid_nodes(vrm, len(nodes))
    skinned = _check_skinning(doc, bones, views, binary)
    return {"vrm_spec": vrm["specVersion"], "nodes": len(nodes),
            "skins": len(doc["skins"]), "skinned_mesh_nodes": skinned,
            "animations": len(_list(doc, "animations")),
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
