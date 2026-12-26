"""
A piece of the other catalogue fitted onto the wearer (a girl's outfit, hair or hat on a boy, or the reverse; not in the
game). Both rigs have the same body bones, so its points move from its rig's onto the wearer's, stretched along each
bone. The piece's own bones (cloth, hair) follow the body bone they hang from; those the wearer's rig has too are
renamed, or its poses would move them.
"""

from __future__ import annotations

import copy
import re

import numpy as np

# lower, upper: the hips and the spine's root; not the prop bones: the rigs place those differently
BODY = re.compile(r"biped|lower|upper|bip001(?:_(?!prop)\w+)?")
RENAMED = "{}_fit"
# Each stretched bone and the bone its length is measured to (x runs along the bone in these rigs)
CHAINS = {"bip001_spine": "bip001_spine1", "bip001_spine1": "bip001_neck", "bip001_neck": "bip001_head"}
for _side in ("l", "r"):
    CHAINS.update({
        f"bip001_{_side}_clavicle": f"bip001_{_side}_upperarm",
        f"bip001_{_side}_upperarm": f"bip001_{_side}_forearm",
        f"bip001_{_side}_forearm": f"bip001_{_side}_hand",
        f"bip001_{_side}_thigh": f"bip001_{_side}_calf",
        f"bip001_{_side}_calf": f"bip001_{_side}_foot",
    })


def is_body(name: str) -> bool:
    return bool(BODY.fullmatch(name or ""))


HEAD = "bip001_head"
SKULL_BANDS = (1.3, 1.5)  # heights above the head bone (along it) where both faces have forehead and temples
BAND = 0.2


def skull_landmarks(points) -> tuple[float, float, float] | None:
    """
    (forehead front, temple half-width, top) of a face mesh in its head bone's frame (x up, y across, z forward): what
    two heads can be compared by, as the faces are masks without the back of the skull.
    """
    points = np.asarray(points, float)
    fronts, widths = [], []
    for low in SKULL_BANDS:
        band = points[(points[:, 0] > low) & (points[:, 0] < low + BAND)]
        if not len(band):
            return None
        fronts.append(band[:, 2].max())
        widths.append(np.abs(band[:, 1]).max())
    return float(np.mean(fronts)), float(np.mean(widths)), float(points[:, 0].max())


def head_map(own, wearer) -> np.ndarray | None:
    """
    The change, in the head bone's frame (row vectors), that puts what sits on one head onto the other: forward by
    the foreheads' difference, wider by the temples', up by the tops'. None when either is unknown.
    """
    if not own or not wearer:
        return None
    result = np.eye(4)
    result[1, 1] = wearer[1] / own[1]
    result[3, 0] = wearer[2] - own[2]
    result[3, 2] = wearer[0] - own[0]
    return result


def stretch(name: str, rest_from: dict, rest_to: dict) -> float:
    """How much longer the wearer's bone is than the piece's rig's (1 for bones without a measured length)."""
    child = CHAINS.get(name)
    if child is None or any(b not in r for b in (name, child) for r in (rest_from, rest_to)):
        return 1.0
    before = np.linalg.norm(np.asarray(rest_from[child], float)[3, :3] - np.asarray(rest_from[name], float)[3, :3])
    after = np.linalg.norm(np.asarray(rest_to[child], float)[3, :3] - np.asarray(rest_to[name], float)[3, :3])
    return float(after / before) if before > 1e-6 else 1.0


FINGER = re.compile(r"bip001_([lr])_finger\d+")


def _hand_of(name: str) -> str | None:
    found = FINGER.fullmatch(name or "")
    return f"bip001_{found.group(1)}_hand" if found else None


def fit(mesh, rest_from: dict, rest_to: dict, head=None):
    """
    A copy of a skinned mesh moved from one rig's body to the other's (rests: bone name -> row-vector rest matrix);
    the mesh itself when they share no body bone. head: head_map() of the two heads, for what hangs from the head.
    """
    if not mesh.bone_name or not mesh.bone_matrix or not mesh.vertex_bone:
        return mesh
    names = list(mesh.bone_name)
    count = min(len(names), len(mesh.bone_matrix))
    if not any(is_body(n) and n in rest_to and n in rest_from for n in names[:count]):
        return mesh
    binds = [np.asarray(m, float) for m in mesh.bone_matrix[:count]]
    maps: dict[int, np.ndarray] = {}  # bone -> point map (row vectors)
    moves: dict[int, np.ndarray] = {}  # bone -> rigid move, for binds

    def solve(index, depth=0):
        if index in maps:
            return maps[index], moves[index]
        name = names[index]
        hand = _hand_of(name)
        if hand is not None and name in rest_to and hand in names[:count] and names.index(hand) != index:
            # Fingers go along with the hand as they are: moving each one alone would stretch the skin between them
            point = solve(names.index(hand), depth + 1)[0]
            move = np.linalg.inv(binds[index]) @ np.asarray(rest_to[name], float)
        elif is_body(name) and name in rest_to and name in rest_from:
            target = np.asarray(rest_to[name], float)
            scale = np.diag([stretch(name, rest_from, rest_to), 1.0, 1.0, 1.0])
            # the piece's own bind of the bone, not the rig's: they are the same for body bones
            shape = head if name == HEAD and head is not None else np.eye(4)
            point, move = np.linalg.inv(binds[index]) @ scale @ shape @ target, np.linalg.inv(binds[index]) @ target
        else:
            parent = mesh.bone_parent[index] if index < len(mesh.bone_parent) else -1
            if 0 <= parent < count and parent != index and depth < 64:
                point, move = solve(parent, depth + 1)  # cloth and hair bones go along with their body bone
            else:
                point = move = np.eye(4)
        maps[index], moves[index] = point, move
        return point, move

    skins = np.tile(np.eye(4), (count + 1, 1, 1))
    new_binds = []
    for index in range(count):
        point, move = solve(index)
        skins[index] = point
        new_binds.append((binds[index] @ move).astype(np.float32))
    fitted = bent(mesh, skins)
    fitted.bone_matrix = new_binds + [np.asarray(m, np.float32) for m in mesh.bone_matrix[count:]]
    fitted.skin_bind = None  # poses skin against the new bind: the piece is the wearer's now
    fitted.bone_name = [RENAMED.format(n) if not is_body(n) and n in rest_to else n for n in names]
    return fitted


def vertex_moves(mesh, skins: np.ndarray) -> tuple[np.ndarray, list[tuple]]:
    """
    (each vertex's own matrix, the moved positions): its bones' matrices (skins[bone], 4x4, row vectors; the last one
    for vertices with no bone) mixed by its weights.
    """
    count = len(skins) - 1
    vertex_count = len(mesh.position)
    joints = np.full((vertex_count, 4), count, np.int64)
    weights = np.zeros((vertex_count, 4))
    for row, (b, w) in enumerate(zip(mesh.vertex_bone, mesh.vertex_weight)):
        b, w = list(b)[:4], list(w)[:4]
        joints[row, : len(b)] = b
        weights[row, : len(w)] = w
    joints = np.where((joints < 0) | (joints >= count), count, joints)
    blend = np.einsum("vk,vkij->vij", weights, skins[joints])
    total = weights.sum(1)
    blend[total <= 0] = np.eye(4)
    blend[total > 0] /= total[total > 0, None, None]
    positions = np.c_[np.asarray(mesh.position, float), np.ones(vertex_count)]
    return blend, [tuple(p) for p in np.einsum("vi,vij->vj", positions, blend)[:, :3]]


def bent(mesh, skins: np.ndarray):
    """A copy of mesh with its vertices moved by skins (vertex_moves), its normals too; bind pose and bones stay."""
    blend, positions = vertex_moves(mesh, skins)
    shaped = copy.copy(mesh)
    shaped.position = positions
    if mesh.normal and len(mesh.normal) == len(positions):
        normals = np.einsum(
            "vi,vij->vj", np.asarray(mesh.normal, float), np.linalg.inv(blend[:, :3, :3]).transpose(0, 2, 1)
        )
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
        shaped.normal = [tuple(n) for n in normals]
    return shaped
