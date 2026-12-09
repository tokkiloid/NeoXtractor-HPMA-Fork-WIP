"""
FBX Format Converter

A self-contained binary FBX 7.4 writer (no Autodesk SDK needed): meshes with normals and UVs, materials with their
textures, the skeleton as LimbNode models, a skin deformer per mesh (one cluster per bone it uses) and a bind pose.

From NeoXtractor's main branch (commit cbb4d02, the FBX export by jaylac23), modified in 2026: see NOTICE.md. This
version writes this branch's MeshData and several pieces at once (one model and material per part, each with its
texture), all skinned to one skeleton.

Coordinates match the viewers and the GLB export: NeoX meshes are left-handed, so X is mirrored and the triangle
winding reversed for a right-handed, Y-up scene. HPMA units are about 10 cm (a woman is some 17 units tall), so the
file is scaled by 0.1 to metres. UV V is flipped (FBX's origin is bottom-left).

HPMA skeletons are stored flat (most biped bones hang straight off "upper" or "lower"), so the export
rebuilds the biped chains and numbered cloth / hair chains: posing an arm then carries the hand, and Blender
draws each bone towards its child. Every bone at the end of a chain gets a non-deforming "_end" bone, as
Blender's own exporter adds, so it is drawn with a length and direction too (Blender's "Ignore Leaf Bones"
import option drops them again). The bind pose and skin weights are unchanged.

A clip (neox_anim.Clip, sampled by model_export) becomes the file's take, every frame keyed. Where it squashes a
bone unevenly, a "<bone>_scale" child carries the squash and the skin, so the rebuilt chains do not shear.
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from collections import Counter
from typing import Any

import numpy as np

from core.mesh_converter.model_export import face_ranges
from core.mesh_loader import MeshData

NAME = "Kaydara (FBX) Format"
EXTENSION = ".fbx"

_FBX_VERSION = 7400

# Fixed header/footer identifiers. Binary FBX readers (including the Autodesk SDK) accept this
# FileId/CreationTime/footer combination; it is the same set Blender's FBX exporter writes.
_FILE_ID = b"\x28\xb3\x2a\xeb\xb6\x24\xcc\xc2\xbf\xc8\xb0\x2a\xa9\x2b\xfc\xf1"
_TIME_ID = "1970-01-01 10:00:00:000"
_FOOT_ID = b"\xfa\xbc\xab\x09\xd0\xc8\xd4\x66\xb1\x76\xfb\x83\x1c\xf7\x26\x7e"
_FOOTER_MAGIC = b"\xf8\x5a\x8c\x6a\xde\xf5\xd9\x7e\xec\xe9\x0c\xe3\x75\x8f\x29\x0b"

_FLIP_X = np.diag([-1.0, 1.0, 1.0, 1.0])  # NeoX left-handed space -> right-handed, as the viewer does
_SCALE = 0.1  # HPMA units (about 10 cm) -> metres
_GROUPS = {"biped", "upper", "lower", "kk_face"}  # holders the game hangs many unrelated bones from


# -- binary FBX node encoding


class _Node:
    """A node of the FBX document tree."""

    __slots__ = ("name", "props", "children")

    def __init__(self, name: str, *props: tuple[str, Any]):
        self.name = name
        self.props = list(props)
        self.children: list[_Node] = []

    def add(self, name: str, *props: tuple[str, Any]) -> _Node:
        """Append and return a child node."""
        child = _Node(name, *props)
        self.children.append(child)
        return child


# Property helpers -> (type code, value)
def _i32(v: int):
    return ("I", int(v))


def _i64(v: int):
    return ("L", int(v))


def _f64(v: float):
    return ("D", float(v))


def _bool(v: bool):
    return ("C", bool(v))


def _str(v: str | bytes):
    return ("S", v)


def _raw(v: bytes):
    return ("R", v)


def _f64_arr(v):
    return ("d", np.asarray(v, dtype="<f8").ravel())


def _i32_arr(v):
    return ("i", np.asarray(v, dtype="<i4").ravel())


def _i64_arr(v):
    return ("l", np.asarray(v, dtype="<i8").ravel())


def _f32_arr(v):
    return ("f", np.asarray(v, dtype="<f4").ravel())


def _encode_prop(code: str, value: Any) -> bytes:
    if code == "C":
        return b"C" + struct.pack("<?", value)
    if code == "I":
        return b"I" + struct.pack("<i", value)
    if code == "L":
        return b"L" + struct.pack("<q", value)
    if code == "D":
        return b"D" + struct.pack("<d", value)
    if code in ("S", "R"):
        data = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        return code.encode() + struct.pack("<I", len(data)) + data
    if code in ("d", "f", "i", "l"):
        raw = value.tobytes()
        if len(raw) > 128:
            packed = zlib.compress(raw, 6)
            return code.encode() + struct.pack("<III", len(value), 1, len(packed)) + packed
        return code.encode() + struct.pack("<III", len(value), 0, len(raw)) + raw
    raise ValueError(f"Unsupported FBX property type {code!r}")


_NULL_RECORD = b"\x00" * 13  # 3 x uint32 + uint8 for FBX < 7.5


def _encode_node(node: _Node, offset: int) -> bytes:
    """Encode a node (and its children) located at absolute file `offset`."""
    name = node.name.encode("ascii")
    props = b"".join(_encode_prop(c, v) for c, v in node.props)
    header_len = 13 + len(name)
    body = bytearray(props)
    child_offset = offset + header_len + len(props)
    for child in node.children:
        encoded = _encode_node(child, child_offset)
        body += encoded
        child_offset += len(encoded)
    if node.children or not node.props:
        body += _NULL_RECORD
    end_offset = offset + header_len + len(body)
    return struct.pack("<III", end_offset, len(node.props), len(props)) + struct.pack("<B", len(name)) + name + body


def _encode_document(nodes: list[_Node]) -> bytes:
    out = bytearray(b"Kaydara FBX Binary  \x00\x1a\x00")
    out += struct.pack("<I", _FBX_VERSION)
    for node in nodes:
        out += _encode_node(node, len(out))
    out += _NULL_RECORD
    out += _FOOT_ID + b"\x00" * 4
    pad = ((len(out) + 15) & ~15) - len(out)
    out += b"\x00" * (pad if pad else 16)
    out += struct.pack("<I", _FBX_VERSION)
    out += b"\x00" * 120
    out += _FOOTER_MAGIC
    return bytes(out)


# -- scene helpers


def _obj_name(name: str, cls: str) -> bytes:
    """Binary FBX object names are 'Name\\x00\\x01Class'."""
    return name.encode("utf-8", "replace") + b"\x00\x01" + cls.encode("ascii")


def _p(parent: _Node, name: str, ptype: str, label: str, flags: str, *values):
    """Add a Properties70 'P' entry."""
    parent.add("P", _str(name), _str(ptype), _str(label), _str(flags), *values)


def _fbx_matrix(m: np.ndarray) -> tuple[str, Any]:
    """FBX stores 4x4 matrices column-major (translation at elements 12..14)."""
    return _f64_arr(np.asarray(m, dtype=np.float64).T)


def _decompose(local: np.ndarray):
    """Split a column-vector 4x4 matrix into translation, XYZ euler (degrees), scale."""
    t = local[:3, 3]
    basis = local[:3, :3]
    scale = np.linalg.norm(basis, axis=0)
    scale[scale == 0] = 1.0
    if np.linalg.det(basis) < 0:
        scale[0] = -scale[0]
    r = basis / scale
    # FBX eEulerXYZ: R = Rz * Ry * Rx
    sy = max(-1.0, min(1.0, -r[2, 0]))
    ry = math.asin(sy)
    if abs(sy) < 0.999999:
        rx = math.atan2(r[2, 1], r[2, 2])
        rz = math.atan2(r[1, 0], r[0, 0])
    else:  # gimbal lock
        rx = math.atan2(-r[1, 2], r[1, 1])
        rz = 0.0
    return t, np.degrees([rx, ry, rz]), scale


def _unique_names(names: list[str], fallback: str = "bone") -> list[str]:
    seen: dict[str, int] = {}
    result = []
    for name in names:
        name = name or fallback
        if name in seen:
            seen[name] += 1
            name = f"{name}.{seen[name]:03d}"
        else:
            seen[name] = 0
        result.append(name)
    return result


def _biped_parents() -> dict[str, tuple[str, ...]]:
    """Biped bone -> its parent in a standard 3ds Max biped chain (first one present wins)."""
    chain = {
        "bip001_spine1": ("bip001_spine",),
        "bip001_neck": ("bip001_spine2", "bip001_spine1", "bip001_spine"),
        "bip001_head": ("bip001_neck",),
        "bip001_spine2": ("bip001_spine1",),
    }
    for side in "lr":
        bip = f"bip001_{side}_"
        chain.update(
            {
                bip + "clavicle": ("bip001_neck", "bip001_spine2", "bip001_spine1"),
                bip + "upperarm": (bip + "clavicle",),
                bip + "forearm": (bip + "upperarm",),
                bip + "hand": (bip + "forearm",),
                bip + "calf": (bip + "thigh",),
                bip + "foot": (bip + "calf",),
                bip + "toe0": (bip + "foot",),
            }
        )
        for finger in range(5):
            chain[f"{bip}finger{finger}"] = (bip + "hand",)
            chain[f"{bip}finger{finger}1"] = (f"{bip}finger{finger}",)
            chain[f"{bip}finger{finger}2"] = (f"{bip}finger{finger}1",)
    return chain


_NUMBERED = re.compile(r"^(.*?)(\d+)([^\d]*)$")


def _rechain(names: list[str], parents: list[int]) -> list[int]:
    """Parents with the flattened biped and the numbered cloth / hair chains (bone_x_01 → bone_x_02 ...) rebuilt.

    A bone moves only under a bone that hangs, directly or further down, from its current parent, so it stays
    in the same part of the body; a move that would make a loop is skipped."""
    index = {name.lower(): i for i, name in enumerate(names)}
    result = list(parents)

    def under(bone, ancestor):
        while bone != -1:
            if bone == ancestor:
                return True
            bone = result[bone]
        return False

    def move(i, target):
        if target is not None and target != i and under(target, result[i]) and not under(target, i):
            result[i] = target

    for name, choices in _biped_parents().items():
        if name in index:
            move(index[name], next((index[c] for c in choices if c in index), None))
    for i, name in enumerate(names):
        found = _NUMBERED.match(name.lower())
        if not found or not found.group(1).startswith("bone_"):  # cloth / hair chains, not the face controls
            continue
        head, digits, tail = found.groups()
        if int(digits) > 0:
            previous = index.get(f"{head}{int(digits) - 1:0{len(digits)}d}{tail}")
            if previous is not None and parents[previous] == parents[i]:  # siblings in the game's skeleton
                move(i, previous)
    return result


def _skeleton(mesh: MeshData):
    """
    (names, right-handed global binds, parents, the game's parents) of the mesh's bones, the chains rebuilt and
    the _end bones added; empty when it has no rig.
    """
    count = len(mesh.bone_name)
    if not (mesh.has_bones and count and len(mesh.bone_matrix) >= count):
        return [], [], [], []
    names = _unique_names(list(mesh.bone_name))
    # NeoX matrices are row-vector (translation in the last row): transpose, then mirror X
    binds = [_FLIP_X @ np.asarray(m, dtype=np.float64).reshape(4, 4).T @ _FLIP_X for m in mesh.bone_matrix[:count]]
    for bind in binds:
        bind[:3, 3] *= _SCALE
    parents = [
        p if (p is not None and 0 <= p < count and p != i) else -1 for i, p in enumerate(list(mesh.bone_parent)[:count])
    ]
    parents += [-1] * (count - len(parents))
    for i in range(count):  # break parent cycles so every bone hangs off a root
        seen, j = set(), i
        while parents[j] != -1:
            if j in seen:
                parents[i] = -1
                break
            seen.add(j)
            j = parents[j]
    return _leaf_ends(names, binds, _rechain(names, parents), parents)


def _leaf_ends(names: list[str], binds: list, parents: list[int], game_parents: list[int]):
    """The skeleton plus an "_end" bone past each bone with no children, so viewers can draw it.

    At the end of a chain (its parent has no other child) the end carries on from the parent as far again; any
    other bone points along its own -X (the way HPMA bones point down their chains) for 2% of the skeleton's
    height."""
    count = len(names)
    heights = [bind[1, 3] for bind in binds]
    short = 0.02 * (max(heights) - min(heights) or 1.0)
    children = Counter(parents)
    names, binds, parents, game_parents = list(names), list(binds), list(parents), list(game_parents)
    for i in range(count):
        if i in children or parents[i] == -1:
            continue
        parent = parents[i]
        offset = (np.linalg.inv(binds[i]) @ np.append(2 * binds[i][:3, 3] - binds[parent][:3, 3], 1.0))[:3]
        length = np.linalg.norm(offset)
        if children[parent] > 1 or names[parent].lower() in _GROUPS or not short * 0.1 < length < short * 10:
            offset = np.array([-short, 0.0, 0.0])
        end = binds[i].copy()
        end[:3, 3] = (binds[i] @ np.append(offset, 1.0))[:3]
        names.append(names[i] + "_end")
        binds.append(end)
        parents.append(i)
        game_parents.append(i)
    return _unique_names(names), binds, parents, game_parents


def _influences(mesh: MeshData, vertex_count: int, bone_count: int):
    """(joints, weights) arrays of shape (vertices, 4); unused slots have joint -1."""
    joints = np.full((vertex_count, 4), -1, np.int64)
    weights = np.zeros((vertex_count, 4))
    bones = np.asarray(mesh.vertex_bone[:vertex_count])
    shares = np.asarray(mesh.vertex_weight[:vertex_count])
    if bones.ndim != 2 or shares.ndim != 2:  # no per-vertex rows to skin with
        return joints, weights
    rows, slots = min(len(bones), len(shares)), min(4, bones.shape[1], shares.shape[1])
    bones = bones[:rows, :slots].astype(np.int64)
    shares = shares[:rows, :slots].astype(np.float64)
    valid = (bones >= 0) & (bones < bone_count) & (shares > 0)
    joints[:rows, :slots] = np.where(valid, bones, -1)
    weights[:rows, :slots] = np.where(valid, shares, 0.0)
    return joints, weights


# -- animation

_KTIME = 46186158000  # FBX time units a second
_KEY_LINEAR = 1 << 2  # KeyAttrFlags: linear interpolation (every frame is keyed)


def _held(frames: np.ndarray, whole: np.ndarray) -> np.ndarray:
    """frames, with each that is not whole replaced by the last whole one before it, else by the first after it."""
    if whole.all() or not whole.any():
        return frames
    last = np.maximum.accumulate(np.where(whole, np.arange(len(whole)), -1))
    return frames[np.where(last < 0, whole.argmax(), last)]


def _turns(basis: np.ndarray):
    """
    (the (frames, 3, 3) basis without its scale, the scales). Where it is shrunk to nothing (as games hide a prop),
    the scale is 0 and it stays turned as it last was: the basis no longer tells.
    """
    scales = np.linalg.norm(basis, axis=1)
    whole = (scales > 1e-9).all(axis=1)
    scales[np.linalg.det(basis) < 0, 0] *= -1
    turns = basis / np.where(whole[:, None], scales, 1.0)[:, None, :]
    if not whole.any():
        turns = np.repeat(np.eye(3)[None], len(basis), 0)
    return _held(turns, whole), scales


def _local_frames(parent: np.ndarray, world: np.ndarray, rest: np.ndarray) -> np.ndarray:
    """
    The (frames, 4, 4) world matrices from the parent's. While the parent is shrunk to nothing, its children are too,
    wherever they are in it: they keep their last place, or rest when it always is.
    """
    whole = (np.linalg.norm(parent[:, :3, :3], axis=1) > 1e-9).all(axis=1)
    if not whole.any():
        return np.repeat(rest[None], len(world), 0)
    local = np.linalg.inv(np.where(whole[:, None, None], parent, np.eye(4))) @ world
    return _held(local, whole)


def _decompose_frames(matrices: np.ndarray):
    """(translations, XYZ eulers in degrees, scales) of a (frames, 4, 4) stack, kept continuous frame to frame."""
    translations = matrices[:, :3, 3]
    r, scales = _turns(matrices[:, :3, :3])
    sy = np.clip(-r[:, 2, 0], -1.0, 1.0)
    ry = np.arcsin(sy)
    locked = np.abs(sy) >= 0.999999
    rx = np.where(locked, np.arctan2(-r[:, 1, 2], r[:, 1, 1]), np.arctan2(r[:, 2, 1], r[:, 2, 2]))
    rz = np.where(locked, 0.0, np.arctan2(r[:, 1, 0], r[:, 0, 0]))
    eulers = np.degrees(np.stack([rx, ry, rz], axis=1))
    for k in range(1, len(eulers)):  # the nearer of the two equal solutions, without 360 degree jumps
        previous = eulers[k - 1]
        x, y, z = eulers[k]
        best = None
        for option in ((x, y, z), (x + 180.0, 180.0 - y, z + 180.0)):
            option = np.asarray(option)
            option = option - 360.0 * np.round((option - previous) / 360.0)
            if best is None or np.abs(option - previous).sum() < np.abs(best - previous).sum():
                best = option
        eulers[k] = best
    return translations, eulers, scales


def _bone_worlds(binds: list, game_parents: list[int], given: dict, frames: int) -> list:
    """Every bone's right-handed world matrix per frame: the clip's, or kept on its game parent as in the bind pose."""
    worlds: list = [None] * len(binds)

    def world(i):
        if worlds[i] is None:
            if i in given:
                worlds[i] = given[i]
            elif game_parents[i] == -1:
                worlds[i] = np.repeat(binds[i][None], frames, 0)
            else:
                parent = game_parents[i]
                worlds[i] = world(parent) @ (np.linalg.inv(binds[parent]) @ binds[i])
        return worlds[i]

    for i in range(len(binds)):
        world(i)
    return worlds


def _sample(binds: list, game_parents: list[int], animation: dict):
    """
    (worlds per bone, frame rate, take name) of a baked clip. animation: name, rate (frames a second) and worlds
    ({bone: (frames, 4, 4) NeoX column-vector model matrices}); the bones it leaves out follow their game parents.
    """
    given = {}
    for bone, matrices in animation["worlds"].items():
        if 0 <= bone < len(binds):
            right = _FLIP_X @ np.asarray(matrices, np.float64) @ _FLIP_X
            right[:, :3, 3] *= _SCALE
            given[bone] = right
    frames = max(len(m) for m in given.values())
    given = {bone: np.concatenate([m, np.repeat(m[-1:], frames - len(m), 0)]) for bone, m in given.items()}
    worlds = _bone_worlds(binds, game_parents, given, frames)
    return worlds, float(animation.get("rate") or 30.0), str(animation.get("name") or "Take 001")


def _scale_twins(names: list[str], binds: list, parents: list[int], sampled):
    """
    A clip that squashes a bone unevenly (HPMA idles squash the neck, the clavicles...) would shear that bone's
    children, which translation / rotation / scale keys cannot hold. Such a bone keeps its place in the chain without
    the squash, and a "<bone>_scale" child at the same spot carries the squash and the bone's skin, so the chain and
    the deformation both stay exact. Returns (names, binds, parents, sampled, the bone carrying each bone's skin).
    """
    worlds, rate, take = sampled
    chain, skin = list(worlds), list(range(len(names)))
    names, binds, parents = list(names), list(binds), list(parents)
    has_children = set(parents)
    for i in range(len(worlds)):
        norms = np.linalg.norm(worlds[i][:, :3, :3], axis=1)  # each axis' scale, per frame
        if i not in has_children or np.ptp(norms, axis=1).max() <= 1e-4:
            continue
        chain[i] = worlds[i].copy()
        chain[i][:, :3, :3] = _held(
            worlds[i][:, :3, :3] / np.maximum(norms, 1e-9)[:, None, :], (norms > 1e-9).all(axis=1)
        )
        names.append(names[i] + "_scale")
        binds.append(binds[i])
        parents.append(i)
        chain.append(worlds[i])
        skin[i] = len(names) - 1
    return _unique_names(names), binds, parents, (chain, rate, take), skin


def _add_animation(objects, connections, count, new_id, bone_ids, binds, parents, sampled) -> tuple[str, int, float]:
    """
    The sampled clip (see _sample) as one take: a curve node for each moving bone's translation, rotation and scale,
    one key a frame. Returns (take name, stop time, frame rate).
    """
    worlds, rate, name = sampled
    frames = len(worlds[0])
    times = np.round(np.arange(frames) / rate * _KTIME).astype(np.int64)

    stack_id, layer_id = new_id(), new_id()
    stack = objects.add("AnimationStack", _i64(stack_id), _str(_obj_name(name, "AnimStack")), _str(""))
    props = stack.add("Properties70")
    for key in ("LocalStop", "ReferenceStop"):
        _p(props, key, "KTime", "Time", "", _i64(int(times[-1])))
    objects.add("AnimationLayer", _i64(layer_id), _str(_obj_name("BaseLayer", "AnimLayer")), _str(""))
    connections.append((layer_id, stack_id))
    count("AnimationStack")
    count("AnimationLayer")
    for i, bone_id in enumerate(bone_ids):
        parent = parents[i]
        rest = binds[i] if parent == -1 else np.linalg.inv(binds[parent]) @ binds[i]
        local = worlds[i] if parent == -1 else _local_frames(worlds[parent], worlds[i], rest)
        if np.allclose(local, rest[None], atol=1e-6):
            continue  # holds its bind pose: no curves
        for prop, values in zip(("Lcl Translation", "Lcl Rotation", "Lcl Scaling"), _decompose_frames(local)):
            node_id = new_id()
            node_name = _str(_obj_name(prop[4], "AnimCurveNode"))  # T, R or S
            node = objects.add("AnimationCurveNode", _i64(node_id), node_name, _str(""))
            node_props = node.add("Properties70")
            connections += [(node_id, layer_id), (node_id, bone_id, prop)]
            count("AnimationCurveNode")
            for axis, column in zip("XYZ", values.T):
                _p(node_props, f"d|{axis}", "Number", "", "A", _f64(column[0]))
                curve_id = new_id()
                curve = objects.add("AnimationCurve", _i64(curve_id), _str(_obj_name("", "AnimCurve")), _str(""))
                curve.add("Default", _f64(column[0]))
                curve.add("KeyVer", _i32(4008))
                curve.add("KeyTime", _i64_arr(times))
                curve.add("KeyValueFloat", _f32_arr(column))
                curve.add("KeyAttrFlags", _i32_arr([_KEY_LINEAR]))
                curve.add("KeyAttrDataFloat", _f32_arr([0.0, 0.0, 0.0, 0.0]))
                curve.add("KeyAttrRefCount", _i32_arr([frames]))
                connections.append((curve_id, node_id, f"d|{axis}"))
                count("AnimationCurve")
    return name, int(times[-1]), rate


# -- conversion


def convert(mesh_data: MeshData, flip_uv: bool = True) -> bytes:
    """One mesh (the mesh viewer's Save As) as FBX 7.4 binary, with a plain material per sub-mesh."""
    return convert_scene(mesh_data, None, flip_uv)


def convert_scene(
    mesh: MeshData, materials: list[dict] | None = None, flip_uv: bool = True, animation: dict | None = None
) -> bytes:
    """
    A mesh as FBX 7.4 binary: one model per sub-mesh (mesh.mesh), all skinned to the mesh's skeleton.
    materials: one per sub-mesh, as model_export.merge lists them: part_name (the model's name), name (the
    material's), texture (path relative to the FBX), texture_path (absolute) and alpha ("OPAQUE", "MASK", "BLEND").
    animation: a baked clip for the skeleton (see _add_animation), written as the file's take.
    """
    positions = np.asarray(mesh.position, dtype=np.float64).reshape(-1, 3) * [-_SCALE, _SCALE, _SCALE]
    vertex_count = len(positions)
    if vertex_count == 0:
        raise ValueError("Mesh has no vertices to export")
    normals = None
    if len(mesh.normal) == vertex_count:
        normals = np.asarray(mesh.normal, dtype=np.float64).reshape(-1, 3) * [-1.0, 1.0, 1.0]
    uvs = None
    if len(mesh.uv) >= vertex_count:
        uvs = np.asarray(mesh.uv[:vertex_count], dtype=np.float64).reshape(-1, 2).copy()
        if flip_uv:
            uvs[:, 1] = 1.0 - uvs[:, 1]
    all_faces = np.asarray(mesh.face, dtype=np.int64).reshape(-1, 3)
    ranges = face_ranges(mesh)
    if materials is None or len(materials) != len(ranges):
        materials = [{"part_name": f"NeoXMesh_{n}" if len(ranges) > 1 else "NeoXMesh"} for n in range(len(ranges))]

    next_id = [1000000]

    def new_id() -> int:
        next_id[0] += 1
        return next_id[0]

    objects = _Node("Objects")
    connections: list[tuple] = []  # (child, parent) or (child, parent, property)
    counts: dict[str, int] = {}

    def count(kind: str, number: int = 1):
        counts[kind] = counts.get(kind, 0) + number

    # The skeleton: LimbNode models in the bind pose
    names, binds, parents, game_parents = _skeleton(mesh)
    sampled = _sample(binds, game_parents, animation) if names and animation and animation.get("worlds") else None
    skin_bone = list(range(len(names)))  # the bone each bone's skin weights go to
    if sampled is not None:
        names, binds, parents, sampled, skin_bone = _scale_twins(names, binds, parents, sampled)
    bone_ids = [new_id() for _ in names]
    for i, name in enumerate(names):
        attr_id = new_id()
        attr = objects.add("NodeAttribute", _i64(attr_id), _str(_obj_name(name, "NodeAttribute")), _str("LimbNode"))
        _p(attr.add("Properties70"), "Size", "double", "Number", "", _f64(1.0))
        attr.add("TypeFlags", _str("Skeleton"))
        parent_bind = binds[parents[i]] if parents[i] != -1 else np.eye(4)
        t, r, s = _decompose(np.linalg.inv(parent_bind) @ binds[i])
        bone = objects.add("Model", _i64(bone_ids[i]), _str(_obj_name(name, "Model")), _str("LimbNode"))
        bone.add("Version", _i32(232))
        props = bone.add("Properties70")
        _p(props, "Lcl Translation", "Lcl Translation", "", "A", *map(_f64, t))
        _p(props, "Lcl Rotation", "Lcl Rotation", "", "A", *map(_f64, r))
        _p(props, "Lcl Scaling", "Lcl Scaling", "", "A", *map(_f64, s))
        bone.add("Shading", _bool(True))
        bone.add("Culling", _str("CullingOff"))
        connections.append((attr_id, bone_ids[i]))
        connections.append((bone_ids[i], bone_ids[parents[i]] if parents[i] != -1 else 0))
    count("NodeAttribute", len(names))
    count("Model", len(names))
    joints, weights = _influences(mesh, vertex_count, len(names)) if names else (None, None)

    # One model, geometry and material per sub-mesh
    model_names = _unique_names([m.get("part_name") or m.get("name") or "mesh" for m in materials], "mesh")
    material_names = _unique_names([m.get("name") or m.get("part_name") or "material" for m in materials], "material")
    textures: dict[str, int] = {}  # texture path -> Texture id, shared by the materials that use it
    pose_nodes: list[tuple[int, np.ndarray]] = [(bone_id, bind) for bone_id, bind in zip(bone_ids, binds)]
    start = 0
    for number, face_count in enumerate(ranges):
        faces = all_faces[start : start + face_count]
        start += face_count
        faces = faces[((faces >= 0) & (faces < vertex_count)).all(axis=1)]
        if not len(faces):
            continue
        used = np.unique(faces)
        remap = np.full(vertex_count, -1, np.int64)
        remap[used] = np.arange(len(used))
        local_faces = remap[faces][:, [0, 2, 1]]  # reverse the winding after the X mirror
        polygon_vertex_index = local_faces.astype(np.int32)
        polygon_vertex_index[:, 2] = ~polygon_vertex_index[:, 2]  # end-of-polygon marker

        material_info = materials[number]
        model_id, geometry_id, material_id = new_id(), new_id(), new_id()
        geometry = objects.add(
            "Geometry", _i64(geometry_id), _str(_obj_name(model_names[number], "Geometry")), _str("Mesh")
        )
        geometry.add("Properties70")
        geometry.add("GeometryVersion", _i32(124))
        geometry.add("Vertices", _f64_arr(positions[used]))
        geometry.add("PolygonVertexIndex", _i32_arr(polygon_vertex_index))
        layer = _Node("Layer", _i32(0))
        layer.add("Version", _i32(100))
        if normals is not None:
            element = geometry.add("LayerElementNormal", _i32(0))
            element.add("Version", _i32(101))
            element.add("Name", _str(""))
            element.add("MappingInformationType", _str("ByVertice"))
            element.add("ReferenceInformationType", _str("Direct"))
            element.add("Normals", _f64_arr(normals[used]))
            reference = layer.add("LayerElement")
            reference.add("Type", _str("LayerElementNormal"))
            reference.add("TypedIndex", _i32(0))
        if uvs is not None:
            element = geometry.add("LayerElementUV", _i32(0))
            element.add("Version", _i32(101))
            element.add("Name", _str("UVMap"))
            element.add("MappingInformationType", _str("ByPolygonVertex"))
            element.add("ReferenceInformationType", _str("IndexToDirect"))
            element.add("UV", _f64_arr(uvs[used]))
            element.add("UVIndex", _i32_arr(local_faces))
            reference = layer.add("LayerElement")
            reference.add("Type", _str("LayerElementUV"))
            reference.add("TypedIndex", _i32(0))
        element = geometry.add("LayerElementMaterial", _i32(0))
        element.add("Version", _i32(101))
        element.add("Name", _str(""))
        element.add("MappingInformationType", _str("AllSame"))
        element.add("ReferenceInformationType", _str("IndexToDirect"))
        element.add("Materials", _i32_arr([0]))
        reference = layer.add("LayerElement")
        reference.add("Type", _str("LayerElementMaterial"))
        reference.add("TypedIndex", _i32(0))
        geometry.children.append(layer)

        model = objects.add("Model", _i64(model_id), _str(_obj_name(model_names[number], "Model")), _str("Mesh"))
        model.add("Version", _i32(232))
        _p(model.add("Properties70"), "DefaultAttributeIndex", "int", "Integer", "", _i32(0))
        model.add("Shading", _bool(True))
        model.add("Culling", _str("CullingOff"))

        material = objects.add(
            "Material", _i64(material_id), _str(_obj_name(material_names[number], "Material")), _str("")
        )
        material.add("Version", _i32(102))
        material.add("ShadingModel", _str("phong"))
        material.add("MultiLayer", _i32(0))
        props = material.add("Properties70")
        _p(props, "DiffuseColor", "Color", "", "A", _f64(1.0), _f64(1.0), _f64(1.0))
        connections += [(model_id, 0), (geometry_id, model_id), (material_id, model_id)]
        count("Model")
        count("Geometry")
        count("Material")
        pose_nodes.append((model_id, np.eye(4)))

        texture = material_info.get("texture")
        if texture:
            if texture not in textures:
                textures[texture] = _add_texture(objects, connections, new_id, texture, material_info)
                count("Texture")
                count("Video")
            connections.append((textures[texture], material_id, "DiffuseColor"))
            if material_info.get("alpha") in ("MASK", "BLEND"):
                connections.append((textures[texture], material_id, "TransparentColor"))

        if names:  # the skin: a cluster for each bone this piece is weighted to
            skin_id = new_id()
            skin = objects.add("Deformer", _i64(skin_id), _str(_obj_name("Skin", "Deformer")), _str("Skin"))
            skin.add("Version", _i32(101))
            skin.add("Link_DeformAcuracy", _f64(50.0))
            connections.append((skin_id, geometry_id))
            count("Deformer")
            piece_joints, piece_weights = joints[used], weights[used]
            for weighted in np.unique(piece_joints[piece_weights > 0]):
                share = np.where(piece_joints == weighted, piece_weights, 0.0).sum(axis=1)  # a bone twice: summed
                indices = np.nonzero(share > 0)[0]
                bone = skin_bone[weighted]
                cluster_id = new_id()
                cluster = objects.add(
                    "Deformer", _i64(cluster_id), _str(_obj_name(names[bone], "SubDeformer")), _str("Cluster")
                )
                cluster.add("Version", _i32(100))
                cluster.add("UserData", _str(""), _str(""))
                cluster.add("Indexes", _i32_arr(indices))
                cluster.add("Weights", _f64_arr(share[indices]))
                cluster.add("Transform", _fbx_matrix(np.linalg.inv(binds[bone])))
                cluster.add("TransformLink", _fbx_matrix(binds[bone]))
                connections += [(cluster_id, skin_id), (bone_ids[bone], cluster_id)]
                count("Deformer")

    if not counts.get("Geometry"):
        raise ValueError("Mesh has no valid faces to export")
    if names:
        pose = objects.add("Pose", _i64(new_id()), _str(_obj_name("BindPose", "Pose")), _str("BindPose"))
        pose.add("Type", _str("BindPose"))
        pose.add("Version", _i32(100))
        pose.add("NbPoseNodes", _i32(len(pose_nodes)))
        for node_id, matrix in pose_nodes:
            node = pose.add("PoseNode")
            node.add("Node", _i64(node_id))
            node.add("Matrix", _fbx_matrix(matrix))
        count("Pose")
    take = None
    if sampled is not None:
        take = _add_animation(objects, connections, count, new_id, bone_ids, binds, parents, sampled)
    return _document(objects, connections, counts, new_id, take)


def _add_texture(objects: _Node, connections: list, new_id, texture: str, info: dict) -> int:
    """A Texture with its Video (the image file beside the FBX); returns the Texture's id."""
    path = str(info.get("texture_path") or texture)
    name = texture.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    texture_id, video_id = new_id(), new_id()
    video = objects.add("Video", _i64(video_id), _str(_obj_name(name, "Video")), _str("Clip"))
    video.add("Type", _str("Clip"))
    _p(video.add("Properties70"), "Path", "KString", "XRefUrl", "", _str(path))
    video.add("UseMipMap", _i32(0))
    video.add("Filename", _str(path))
    video.add("RelativeFilename", _str(texture))
    node = objects.add("Texture", _i64(texture_id), _str(_obj_name(name, "Texture")), _str(""))
    node.add("Type", _str("TextureVideoClip"))
    node.add("Version", _i32(202))
    node.add("TextureName", _str(_obj_name(name, "Texture")))
    props = node.add("Properties70")
    _p(props, "UseMaterial", "bool", "", "", _i32(1))
    if info.get("alpha") in ("MASK", "BLEND"):
        _p(props, "AlphaSource", "enum", "", "", _i32(2))  # the image's own alpha
    node.add("Media", _str(_obj_name(name, "Video")))
    node.add("FileName", _str(path))
    node.add("RelativeFilename", _str(texture))
    node.add("ModelUVTranslation", _f64(0.0), _f64(0.0))
    node.add("ModelUVScaling", _f64(1.0), _f64(1.0))
    node.add("Texture_Alpha_Source", _str("Alpha_Black" if info.get("alpha") in ("MASK", "BLEND") else "None"))
    node.add("Cropping", _i32(0), _i32(0), _i32(0), _i32(0))
    connections.append((video_id, texture_id))
    return texture_id


def _document(objects: _Node, connections: list, counts: dict, new_id, take=None) -> bytes:
    """The whole file around the objects; take: (name, stop time, frame rate) of its animation, if any."""
    header = _Node("FBXHeaderExtension")
    header.add("FBXHeaderVersion", _i32(1003))
    header.add("FBXVersion", _i32(_FBX_VERSION))
    header.add("EncryptionType", _i32(0))
    stamp = header.add("CreationTimeStamp")
    stamp.add("Version", _i32(1000))
    for key, value in (("Year", 1970), ("Month", 1), ("Day", 1), ("Hour", 10), ("Minute", 0), ("Second", 0)):
        stamp.add(key, _i32(value))
    stamp.add("Millisecond", _i32(0))
    header.add("Creator", _str("NeoXtractor"))

    global_settings = _Node("GlobalSettings")
    global_settings.add("Version", _i32(1000))
    props = global_settings.add("Properties70")
    for name, value in (
        ("UpAxis", 1),
        ("UpAxisSign", 1),
        ("FrontAxis", 2),
        ("FrontAxisSign", 1),
        ("CoordAxis", 0),
        ("CoordAxisSign", 1),
        ("OriginalUpAxis", 1),
        ("OriginalUpAxisSign", 1),
    ):
        _p(props, name, "int", "Integer", "", _i32(value))
    # 1 unit = 1 metre (FBX's scale factor is in centimetres); the geometry is scaled to metres above
    _p(props, "UnitScaleFactor", "double", "Number", "", _f64(100.0))
    _p(props, "OriginalUnitScaleFactor", "double", "Number", "", _f64(100.0))
    take_name, stop, rate = take or ("", 0, 30.0)
    if take:  # custom frame rate (TimeMode 14), the take's length
        _p(props, "TimeMode", "enum", "", "", _i32(14))
        _p(props, "CustomFrameRate", "double", "Number", "", _f64(rate))
        _p(props, "TimeSpanStart", "KTime", "Time", "", _i64(0))
        _p(props, "TimeSpanStop", "KTime", "Time", "", _i64(stop))

    documents = _Node("Documents")
    documents.add("Count", _i32(1))
    document = documents.add("Document", _i64(new_id()), _str(_obj_name("", "Scene")), _str("Scene"))
    props = document.add("Properties70")
    _p(props, "SourceObject", "object", "", "")
    _p(props, "ActiveAnimStackName", "KString", "", "", _str(take_name))
    document.add("RootNode", _i64(0))

    definitions = _Node("Definitions")
    definitions.add("Version", _i32(100))
    definitions.add("Count", _i32(1 + sum(counts.values())))
    definitions.add("ObjectType", _str("GlobalSettings")).add("Count", _i32(1))
    for type_name, number in counts.items():
        definitions.add("ObjectType", _str(type_name)).add("Count", _i32(number))

    takes = _Node("Takes")
    if take:
        takes.add("Current", _str(take_name))
        entry = takes.add("Take", _str(take_name))
        entry.add("FileName", _str(f"{take_name}.tak"))
        entry.add("LocalTime", _i64(0), _i64(stop))
        entry.add("ReferenceTime", _i64(0), _i64(stop))

    connection_node = _Node("Connections")
    for connection in connections:
        if len(connection) == 3:  # a texture on a material property
            connection_node.add("C", _str("OP"), _i64(connection[0]), _i64(connection[1]), _str(connection[2]))
        else:
            connection_node.add("C", _str("OO"), _i64(connection[0]), _i64(connection[1]))

    return _encode_document(
        [
            header,
            _Node("FileId", _raw(_FILE_ID)),
            _Node("CreationTime", _str(_TIME_ID)),
            _Node("Creator", _str("NeoXtractor")),
            global_settings,
            documents,
            _Node("References"),
            definitions,
            objects,
            connection_node,
            takes,
        ]
    )
