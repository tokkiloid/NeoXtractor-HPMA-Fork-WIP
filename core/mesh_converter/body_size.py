"""
Character body size: the game's "size 0" (as modelled) and "size 1" (the adult body, plan1). An outfit's .sdm lists
plan1's bone scales; they are applied on the biped of model/character/skeleton_deformer/<sex>.skeleton and copied to the
meshes' flat skeleton by bone name.
"""

from __future__ import annotations

import copy
import json
import re

import numpy as np

from core.mesh_converter.rig_fit import bent

ADULT_PLAN = "plan1"
DEFAULT_OUTFITS = {
    "male": "model\\character\\appearance\\boy\\high\\clothes\\male_clothes_01_chuangjue\\"
    "male_clothes_01_chuangjue.sdm",
    "female": "model\\character\\appearance\\girl\\high\\clothes\\female_clothes_01_chuangjue\\"
    "female_clothes_01_chuangjue.sdm",
}
DEFORMER_SKELETONS = {
    "male": "model\\character\\skeleton_deformer\\male.skeleton",
    "female": "model\\character\\skeleton_deformer\\female.skeleton",
}
GROUND_BONES = ("bip001_l_toe0", "bip001_r_toe0", "bip001_l_foot", "bip001_r_foot",
                "bip001_leg1_foot_toe", "bip001_leg2_foot_toe", "bip001_hub1_leg1_foot", "bip001_hub1_leg2_foot")  # biped, CAT
HIP_BONE = "bip001_pelvis"


# The body sliders (not in the game) stretch bones as the game's size II plans do, x being along the bone. "height"
# scales the finished character about the ground instead.
SLIDERS = (
    ("height", (), (1, 1, 1), True),
    ("head", ("bip001 head",), (1, 1, 1), True),
    ("neck", ("bip001 neck",), (1, 0, 0), False),
    ("neck_width", ("bip001 neck",), (0, 1, 1), False),  # across the bone: the neck and what is skinned to it
    ("shoulders", ("bip001 l clavicle",), (1, 0, 0), False),
    ("torso", ("bip001 spine", "bip001 spine1"), (1, 0, 0), False),
    ("arms", ("bip001 l upperarm", "bip001 l forearm"), (1, 0, 0), False),
    ("legs", ("bip001 l thigh", "bip001 l calf"), (1, 0, 0), False),
)
SLIDER_RANGE = (0.8, 1.2)
HEIGHT_RANGE = (0.5, 1.5)
CM_PER_UNIT = 10.0  # assumed: one model unit is 10 cm
# Offsets for an outfit of the other catalogue. A girl's outfit on a boy has its neck 0.20 further back, and is raised
# by 0.10 from spine1 up so that neck accessories stay visible. The other way round needs none.
HEAD_SHIFT = {"male": {"bip001_spine1": (0.0, 0.10, 0.0), "bip001_neck": (0.0, -0.10, -0.20)}}


def clean_shape(shape) -> dict:
    """Slider name -> factor, only the ones that change something and are known."""
    known = {name for name, *_rest in SLIDERS}
    result = {}
    for name, value in (shape or {}).items():
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if name in known and abs(value - 1.0) > 1e-4 and value > 0:
            result[name] = round(value, 4)
    return result


def shaped_plan(plan: dict | None, shape) -> dict | None:
    """plan (or none: as modelled) with the sliders' stretches multiplied in."""
    shape = clean_shape(shape)
    if not shape:
        return plan
    base = dict(plan or {"symmetry": True})
    rows: dict[str, list] = {}
    order: list[str] = []
    for name, sx, sy, sz, carry in (plan or {}).get("skeleton_list", []):
        key = bone_key(name)
        if key not in rows:
            order.append(key)
            rows[key] = [name, 1.0, 1.0, 1.0, False]
        row = rows[key]
        row[1:4] = [row[1] * sx, row[2] * sy, row[3] * sz]
        row[4] = row[4] or bool(carry)
    for name, bones, axes, carry in SLIDERS:
        if name not in shape:
            continue
        factor = shape[name]
        for bone in bones:
            key = bone_key(bone)
            if key not in rows:
                order.append(key)
                rows[key] = [bone, 1.0, 1.0, 1.0, False]
            row = rows[key]
            row[1:4] = [v * (factor if axis else 1.0) for v, axis in zip(row[1:4], axes)]
            row[4] = row[4] or carry
    base["height"] = float(base.get("height", 1.0)) * shape.get("height", 1.0)
    base["symmetry"] = True
    base["skeleton_list"] = [rows[key] for key in order]
    return base


def bone_key(name: str) -> str:
    return name.strip().replace(" ", "_").lower()


def sex_of(path: str) -> str | None:
    lower = path.lower()
    name = lower.rsplit("\\", 1)[-1]
    if "\\girl\\" in lower or name.startswith("female"):
        return "female"
    if "\\boy\\" in lower or name.startswith("male"):
        return "male"
    return None


def read_plan(read, sdm_path: str, plan: str = ADULT_PLAN) -> dict | None:
    data = read(sdm_path)
    if not data:
        return None
    try:
        plans = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data).get("plan_map", {})
    except ValueError:
        return None
    return plans.get(plan)


def wearer_of(mesh_paths) -> str | None:
    """Whose body it is: the face's sex (\\body\\ paths), else the first piece's."""
    worn = [sex_of(p) for p in mesh_paths if "\\body\\" in p.lower() and sex_of(p)]
    if worn:
        return worn[0]
    sexes = [s for s in (sex_of(p) for p in mesh_paths) if s]
    return sexes[0] if sexes else None


def head_moves(mesh_paths) -> dict:
    """{bone: world move at rest}: the neck's (and so the head's) when an outfit of the other catalogue is worn
    (HEAD_SHIFT), else {}."""
    mesh_paths = [p for p in mesh_paths if p]
    sex = wearer_of(mesh_paths)
    shift = HEAD_SHIFT.get(sex)
    if shift is None:
        return {}
    other = any("\\clothes\\" in p.lower() and sex_of(p) not in (sex, None) for p in mesh_paths)
    return dict(shift) if other else {}


def plan_for(read, mesh_paths, report: list) -> tuple[dict | None, str | None, str]:
    """
    (plan, sex, where it came from): the first outfit's own adult plan, else the starter outfit's. An outfit of the
    other catalogue brings no plan.
    """
    sexes = [s for s in (sex_of(p) for p in mesh_paths) if s]
    worn = [sex_of(p) for p in mesh_paths if "\\body\\" in p.lower() and sex_of(p)]
    sex = worn[0] if worn else sexes[0] if sexes else None
    for path in mesh_paths:
        if "\\clothes\\" in path.lower() and sex_of(path) in (sex, None):
            plan = read_plan(read, path.rsplit(".", 1)[0] + ".sdm")
            if plan:
                return plan, sex_of(path) or sex, path.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
    if sex is None:
        return None, None, ""
    plan = read_plan(read, DEFAULT_OUTFITS[sex])
    if plan:
        report.append(
            "Adult size: no outfit with an adult plan in this export, so the starter outfit's "
            "adult proportions are used."
        )
    return plan, sex, DEFAULT_OUTFITS[sex].rsplit("\\", 1)[-1][:-4]


class BodyDeformer:
    """One plan's deform, solved on the deformer skeleton; apply() carries it to any mesh of the character."""

    def __init__(self, plan: dict, deformer_skeleton):
        from core.mesh_converter.character_anim import rest_worlds

        worlds = rest_worlds(deformer_skeleton)
        names = [bone_key(n) for n in deformer_skeleton.bone_names]
        binds = {name: worlds[i].T.copy() for i, name in enumerate(names)}  # row-vector
        parents = {name: (names[p] if p >= 0 else None) for name, p in zip(names, deformer_skeleton.parents)}
        self._solve(plan, names, parents, binds)

    @classmethod
    def from_bones(cls, plan: dict, names: list, parents: dict, binds: dict) -> "BodyDeformer":
        """The deform solved on a model's own bones (rig_bones), for rigs without the game's deformer skeleton."""
        deformer = cls.__new__(cls)
        deformer._solve(plan, names, parents, binds)
        return deformer

    def _solve(self, plan: dict, names: list, parents: dict, binds: dict):
        """names: parents before children; parents: name -> parent name or None; binds: name -> row-vector world."""
        self.plan = plan
        self.height = float(plan.get("height", 1.0))  # the whole body's size, on top of every stretch
        size = np.diag([self.height] * 3 + [1.0])
        entries: dict[str, tuple[np.ndarray, bool]] = {}
        for name, sx, sy, sz, carry in plan.get("skeleton_list", []):
            key = bone_key(name)
            entries[key] = (np.array([sx, sy, sz], float), bool(carry))
            if plan.get("symmetry", True) and "_l_" in key:
                entries.setdefault(key.replace("_l_", "_r_"), (np.array([sx, sy, sz], float), bool(carry)))
        self.entries = entries
        moves = {bone_key(k): np.asarray(v, float) for k, v in (plan.get("moves") or {}).items()}
        effective, carried, positions = {}, {}, {}
        for name in names:  # skeleton files list parents before children
            parent = parents[name]
            own, carry = entries.get(name, (np.ones(3), False))
            inherited = carried.get(parent, np.ones(3))
            effective[name] = own * inherited
            carried[name] = inherited * own if carry else inherited
            if parent is None:
                positions[name] = binds[name][3, :3].copy()
                continue
            parent_bind = binds[parent]
            offset = (binds[name][3, :3] - parent_bind[3, :3]) @ np.linalg.inv(parent_bind[:3, :3])
            positions[name] = positions[parent] + (offset * effective[parent]) @ parent_bind[:3, :3]
            if name in moves:  # carried on to its children, which are placed from it
                positions[name] = positions[name] + moves[name]
        ground = [b for b in GROUND_BONES if b in positions]
        shift = (min(binds[b][3, 1] for b in ground) - min(positions[b][1] for b in ground)) if ground else 0.0
        self.shift = shift
        self.effective = effective  # each deformer bone's own stretch (x along the bone)
        self.hip_height = (positions[HIP_BONE][1] + shift) * self.height if HIP_BONE in positions else None
        # World-space map per deformer bone: a rest-pose point bound to it -> its adult position; shapes: without height
        self.parents = dict(parents)
        self.maps: dict[str, np.ndarray] = {}
        self.shapes: dict[str, np.ndarray] = {}
        for name in names:
            new_bind = binds[name].copy()
            new_bind[3, :3] = positions[name] + [0.0, shift, 0.0]
            stretch = np.diag(list(effective[name]) + [1.0])
            self.shapes[name] = np.linalg.inv(binds[name]) @ stretch @ new_bind
            self.maps[name] = self.shapes[name] @ size

    def posed(self, clip) -> "AdultClip":
        """The clip played in this body, on the original (size I) meshes, as the game deforms its skeleton."""
        return AdultClip(clip, self)

    def bone_map(self, mesh, index: int, cache: dict) -> np.ndarray:
        """The map for one of a mesh's bones: its own, else its nearest deformed ancestor's."""
        if index in cache:
            return cache[index]
        name = bone_key(mesh.bone_name[index])
        result = self.maps.get(name)
        if result is None:
            parent = mesh.bone_parent[index] if index < len(mesh.bone_parent) else -1
            result = (
                self.bone_map(mesh, parent, cache)
                if 0 <= parent < len(mesh.bone_name) and parent != index
                else np.diag([self.height] * 3 + [1.0])
            )
        cache[index] = result
        return result

    def apply(self, mesh):
        """A copy of `mesh` in the adult body (vertices, normals and bind pose); the original is untouched."""
        if not mesh.bone_name or not mesh.bone_matrix or not mesh.vertex_bone:
            if self.height == 1.0 or not mesh.position:
                return mesh
            shaped = copy.copy(mesh)  # no bones: nothing to stretch, but it grows with the rest
            shaped.position = [tuple(p) for p in np.asarray(mesh.position, float) * self.height]
            return shaped
        count = len(mesh.bone_name)
        cache: dict[int, np.ndarray] = {}
        skins = np.tile(np.diag([self.height] * 3 + [1.0]), (count + 1, 1, 1))
        binds = []
        for index in range(count):
            mapping = self.bone_map(mesh, index, cache)
            skins[index] = mapping
            bind = np.asarray(mesh.bone_matrix[index], float) if index < len(mesh.bone_matrix) else np.eye(4)
            moved = bind @ mapping
            new_bind = bind.copy()
            new_bind[3, :3] = moved[3, :3]  # bones move; their axes stay
            binds.append(new_bind.astype(np.float32))
        shaped = bent(mesh, skins)
        shaped.bone_matrix = binds
        return shaped


# The body sliders on any model with the game's human (biped) rig, solved on its own rest pose. The bone chain comes
# from its skeleton (skeleton_chain), else from BIPED_CHAIN.
HUMAN_BONES = ("bip001_head", "bip001_spine", "bip001_l_thigh", "bip001_l_upperarm")
BIPED_CHAIN = {"bip001": "biped", "bip001_pelvis": "bip001", "bip001_spine": "bip001_pelvis",
               "bip001_spine1": "bip001_spine", "bip001_spine2": "bip001_spine1", "bip001_neck": "bip001_spine2",
               "bip001_head": "bip001_neck"}
for _side in ("l", "r"):
    BIPED_CHAIN.update({
        f"bip001_{_side}_clavicle": "bip001_spine2", f"bip001_{_side}_upperarm": f"bip001_{_side}_clavicle",
        f"bip001_{_side}_forearm": f"bip001_{_side}_upperarm", f"bip001_{_side}_hand": f"bip001_{_side}_forearm",
        f"bip001_{_side}_thigh": "bip001_pelvis", f"bip001_{_side}_calf": f"bip001_{_side}_thigh",
        f"bip001_{_side}_foot": f"bip001_{_side}_calf", f"bip001_{_side}_toe0": f"bip001_{_side}_foot",
    })


# The other human rig (3ds Max CAT): every bone hangs on the root, so the chain is given here, read from where each
# bone's skin sits. Approximate.
CAT_ROOT = "bip001_hub1"
CAT_CHAIN = {CAT_ROOT: "biped", "bip001_hub1_spine1_t1": CAT_ROOT, "bip001_hub1_spine1": "bip001_hub1_spine1_t1",
             "bip001_spine1_spine1_t1": "bip001_hub1_spine1", "bip001_hub1_spine1_spine1": "bip001_spine1_spine1_t1"}
CAT_NEXT = {"bip001_hub1_spine1_t1": "bip001_hub1_spine1", "bip001_hub1_spine1": "bip001_spine1_spine1_t1",
            "bip001_spine1_spine1_t1": "bip001_hub1_spine1_spine1"}
CAT_ALIASES = {"bip001_head": ["bip001_hub1_spine1_spine1"], "bip001_neck": ["bip001_spine1_spine1_t1"],
               "bip001_spine": ["bip001_hub1_spine1_t1"], "bip001_spine1": ["bip001_hub1_spine1"]}
for _side in ("1", "2"):
    _arm, _leg = f"bip001_spine1_arm{_side}_", f"bip001_hub1_leg{_side}_"
    _limbs = ((_arm, ("clavicle", "upper1", "upper2", "lower1", "lower2", "hand")),
              (_leg, ("upper1", "upper2", "lower1", "lower2", "foot")))
    for _prefix, _parts in _limbs:
        _parent = "bip001_hub1_spine1" if _prefix == _arm else CAT_ROOT
        for _part in _parts:
            CAT_CHAIN[_prefix + _part] = _parent
            if _parent != CAT_ROOT and _parent != "bip001_hub1_spine1":
                CAT_NEXT[_parent] = _prefix + _part
            _parent = _prefix + _part
    CAT_CHAIN[f"bip001_leg{_side}_foot_toe"] = _leg + "foot"
    CAT_NEXT[_leg + "upper1"] = _leg + "upper2"
    for _biped, _parts in (("l_clavicle", ("clavicle",)), ("l_upperarm", ("upper1", "upper2")),
                           ("l_forearm", ("lower1", "lower2"))):
        CAT_ALIASES.setdefault("bip001_" + _biped, []).extend(_arm + part for part in _parts)
    for _biped, _parts in (("l_thigh", ("upper1", "upper2")), ("l_calf", ("lower1", "lower2"))):
        CAT_ALIASES.setdefault("bip001_" + _biped, []).extend(_leg + part for part in _parts)
CAT_HUMAN = (CAT_ROOT, "bip001_hub1_spine1", "bip001_hub1_spine1_spine1", "bip001_spine1_arm1_upper1",
             "bip001_hub1_leg1_upper1")


def _skin_owners(meshes, loose, core, binds) -> dict:
    """
    For bones without a chain of their own (a CAT rig's hair, fingers, robe): the chain bone they share the most skin
    with, else the nearest one at rest.
    """
    shared: dict[str, dict[str, float]] = {name: {} for name in loose}
    for mesh in meshes:
        names = [bone_key(n) for n in (mesh.bone_name or ())]
        for bones, weights in zip(mesh.vertex_bone or (), mesh.vertex_weight or ()):
            here = [(names[b], w) for b, w in zip(bones, weights) if 0 <= b < len(names) and w > 0]
            for name, weight in here:
                if name in shared:
                    for other, other_weight in here:
                        if other in core:
                            shared[name][other] = shared[name].get(other, 0.0) + min(weight, other_weight)
    owners = {}
    for name in loose:
        if shared[name]:
            owners[name] = max(shared[name], key=shared[name].get)
        else:
            place = binds[name][3, :3]
            owners[name] = min(core, key=lambda c: float(np.linalg.norm(binds[c][3, :3] - place)))
    return owners


def skeleton_chain(skeleton) -> dict:
    """bone key -> its parent's key (None: a root) in a neox_anim.Skeleton."""
    names = [bone_key(n) for n in skeleton.bone_names]
    return {name: (names[p] if 0 <= p < len(names) else None) for name, p in zip(names, skeleton.parents)}


def rig_bones(meshes, chain: dict | None = None) -> tuple[list, dict, dict]:
    """
    (names parents-first, name -> parent name or None, name -> row-vector bind) of these meshes' bones. chain: the
    skeleton's parents, else BIPED_CHAIN; the meshes' own for the rest.
    """
    own: dict[str, str | None] = {}
    binds: dict[str, np.ndarray] = {}
    for mesh in meshes:
        names = [bone_key(n) for n in (mesh.bone_name or ())]
        for index, name in enumerate(names):
            if name in binds or index >= len(mesh.bone_matrix or ()):
                continue
            parent = mesh.bone_parent[index] if index < len(mesh.bone_parent or ()) else -1
            own[name] = names[parent] if 0 <= parent < len(names) and parent != index else None
            binds[name] = np.asarray(mesh.bone_matrix[index], float).reshape(4, 4)
    cat = CAT_ROOT in binds
    chain = CAT_CHAIN if cat else (chain if chain else BIPED_CHAIN)
    parents: dict[str, str | None] = {}
    for name in binds:
        parent = chain[name] if name in chain else own.get(name)
        steps = 0
        while parent is not None and parent not in binds and steps < 64:  # past bones the model lacks
            parent = chain.get(parent, BIPED_CHAIN.get(parent))
            steps += 1
        parents[name] = parent if parent in binds and parent != name else None
    if cat:  # the rest hang on the root: each follows the chain bone it is skinned with
        core = [name for name in binds if name in CAT_CHAIN]
        loose = [name for name in binds if name not in CAT_CHAIN and parents[name] in (None, "biped")
                 and name != "biped"]
        if core:
            parents.update(_skin_owners(meshes, loose, core, binds))
    order, placed = [], set()

    def place(name, seen=()):
        if name in placed or name in seen:
            return
        parent = parents.get(name)
        if parent is not None:
            place(parent, (*seen, name))
        placed.add(name)
        order.append(name)

    for name in parents:
        place(name)
    return order, parents, binds


def is_human_rig(names) -> bool:
    found = set(names)
    return all(bone in found for bone in HUMAN_BONES) or all(bone in found for bone in CAT_HUMAN)


def _cat_plan(plan: dict, binds: dict) -> dict:
    """A biped plan on a CAT rig: each row on its CAT bones (both sides), stretched along each bone's own length."""
    rows = []
    for name, sx, sy, sz, carry in plan.get("skeleton_list", []):
        for bone in CAT_ALIASES.get(bone_key(name), [name]):
            stretch = [sx, sy, sz]
            following = CAT_NEXT.get(bone)
            while following is not None and following not in binds:  # a segment the model lacks (upper2)
                following = CAT_NEXT.get(following)
            if bone in binds and following in binds:  # its length axis: towards the next bone, in its own frame
                along = (binds[following][3, :3] - binds[bone][3, :3]) @ np.linalg.inv(binds[bone][:3, :3])
                axis = int(np.argmax(np.abs(along)))
                stretch[0], stretch[axis] = stretch[axis], stretch[0]
            rows.append([bone, *stretch, carry])
    return dict(plan, symmetry=False, skeleton_list=rows)


def rig_deformer(meshes, shape, chain: dict | None = None) -> "BodyDeformer | None":
    """The body sliders' deform for a model made of these meshes (one rig), or None (no change, or not a human rig)."""
    plan = shaped_plan(None, shape)
    if plan is None:
        return None
    names, parents, binds = rig_bones(meshes, chain)
    if not is_human_rig(names):
        return None
    if CAT_ROOT in binds:
        plan = _cat_plan(plan, binds)
    return BodyDeformer.from_bones(plan, names, parents, binds)


class AdultClip:
    """
    A neox_anim.Clip played in the adult body on the size I meshes, with the clip's interface. Each bone sits where its
    parent on the deformer's chain puts it, that parent stretched along its animated axes; other bones follow the
    nearest known one. The height scales the whole posed body last.
    """

    def __init__(self, clip, deformer: BodyDeformer):
        from core.mesh_converter.character_anim import rest_worlds

        self.clip, self.name, self.loop, self.duration = clip, clip.name, clip.loop, clip.duration
        self.bone_names, self.parents = clip.bone_names, clip.parents
        self.height = deformer.height
        rest = rest_worlds(clip.skeleton)  # column-vector
        count = len(rest)
        keys = [bone_key(name) for name in self.bone_names[:count]]
        at = {}
        for index, key in enumerate(keys):
            if key in deformer.shapes:
                at.setdefault(key, index)
        # The deformed bones, parents before children, each with its deformer parent among the clip's bones
        owned, above = [], []
        for key in deformer.shapes:
            if key not in at:
                continue
            parent = deformer.parents.get(key)
            while parent is not None and parent not in at:
                parent = deformer.parents.get(parent)
            owned.append(at[key])
            above.append(at[parent] if parent is not None else -1)
        self._owned, self._above = np.array(owned, int), np.array(above, int)
        self._stretch = np.tile(np.eye(4), (count, 1, 1))
        adult = rest[:, :3, 3].copy()
        for index in owned:
            adult[index] = (deformer.shapes[keys[index]].T @ rest[index][:, 3])[:3]  # bones move; their axes stay
            self._stretch[index, :3, :3] = np.diag(deformer.effective.get(keys[index], np.ones(3)))
        # What the parent's stretch alone leaves out of a bone's adult rest offset (its parent's axes)
        self._scales = np.ones((len(owned), 3))
        self._offsets = np.zeros((len(owned), 3))
        for number, (index, parent) in enumerate(zip(owned, above)):
            if parent < 0:
                self._offsets[number] = adult[index] - rest[index][:3, 3]
                continue
            axes = np.linalg.inv(rest[parent][:3, :3])
            self._scales[number] = deformer.effective.get(keys[parent], np.ones(3))
            before = axes @ (rest[index][:3, 3] - rest[parent][:3, 3])
            self._offsets[number] = axes @ (adult[index] - adult[parent]) - before * self._scales[number]
        deformed = set(owned)
        owners = []
        for index in range(count):
            parent = self.parents[index] if index < len(self.parents) else -1
            owners.append(index if index in deformed else owners[parent] if 0 <= parent < index else -1)
        self._owners = np.array(owners, int)

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        """As Clip.world_matrices (the last result is kept the same way); don't modify the returned array."""
        last = getattr(self, "_last_world", None)
        if last is None or last[0] != time:
            last = self._last_world = (time, self._posed(time))
        return last[1] if root is None else np.asarray(root, float) @ last[1]

    def _posed(self, time: float) -> np.ndarray:
        world = np.array(self.clip.world_matrices(time), float)
        count = len(world)
        # Bones a clip hides by scaling them to nothing (the owl clips) have no inverse and stay as they are
        inverse = np.tile(np.eye(4), (count, 1, 1))
        usable = np.abs(np.linalg.det(world)) > 1e-12
        inverse[usable] = np.linalg.inv(world[usable])
        owned, above = self._owned, self._above
        places = world[:, :3, 3].copy()
        if len(owned):
            moves = places[owned] + self._offsets  # a top bone: its rest move
            hung = above >= 0
            parents = above[hung]
            local = np.einsum("nij,nj->ni", inverse[parents][:, :3, :3], places[owned[hung]] - places[parents])
            carried = np.einsum("nij,nj->ni", world[parents][:, :3, :3],
                                local * self._scales[hung] + self._offsets[hung])
            lost = ~usable[parents]
            carried[lost] = (places[owned[hung]] - places[parents])[lost]
            moves[hung] = carried
            for index, parent, move in zip(owned.tolist(), above.tolist(), moves):
                places[index] = move if parent < 0 else places[parent] + move
        adult = world.copy()
        adult[:, :3, 3] = places
        shaped = adult @ np.where(usable[:, None, None], self._stretch[:count], np.eye(4))
        owners = self._owners[:count]
        ridden = np.flatnonzero((owners >= 0) & (owners != np.arange(count)))
        if len(ridden):  # carried rigidly by their owner, with its stretch
            shaped[ridden] = shaped[owners[ridden]] @ inverse[owners[ridden]] @ world[ridden]
        shaped[:, :3, :] *= self.height
        return shaped


class SizedClip:
    """A clip played bigger or smaller as one piece, about the ground under the character."""

    def __init__(self, clip, size: float):
        self.clip, self.name, self.duration, self.size = clip, clip.name, clip.duration, float(size)
        self.bone_names, self.parents = clip.bone_names, clip.parents

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        world = np.array(self.clip.world_matrices(time), float)
        world[:, :3, :] *= self.size
        return world if root is None else np.asarray(root, float) @ world


def deformer_for(read, mesh_paths, report: list, shape=None, adult: bool = True):
    """
    (BodyDeformer, source name) for a character made of these meshes, or (None, ""). adult: body size II;
    shape: the body sliders, on top of either size.
    """
    from core.npk import neox_anim

    shape = clean_shape(shape)
    notes: list = []
    plan, sex, source = plan_for(read, mesh_paths, notes)
    if adult:
        report.extend(notes)
    else:
        plan, source = None, ""
    plan = shaped_plan(plan, shape)
    if shape:
        source = (source + " + " if source else "") + "body sliders"
    moves = head_moves(mesh_paths)
    if moves:
        plan = dict(plan or {"symmetry": True, "skeleton_list": []}, moves=moves)
        sex = sex or wearer_of(mesh_paths)
        source = (source + " + " if source else "") + "head on the other catalogue's outfit"
    if plan is None or sex is None:
        return None, ""
    data = read(DEFORMER_SKELETONS[sex])
    if not data:
        report.append("Adult size: the game's deformer skeleton is missing.")
        return None, ""
    return BodyDeformer(plan, neox_anim.Skeleton(data)), source


# The neck seam (both catalogues): a girl's outfit skin stops lower than a boy's face reaches. The neck stub's open edge
# is pulled onto the skin's neck edge at the same angle, fading out over SEAM_BLEND upwards.
SEAM_BLEND = 0.35
SEAM_REACH = 0.6  # how far above its lowest point the stub's bottom edge may lie
# how far below the stub the skin's neck edge may lie, so that a V neckline isn't taken for it; angles left without an
# edge take their neighbours'
SEAM_DROP = 0.25
# how much wider than the stub the skin's edge may be: a wide opening is closed by the outfit's collar instead
SEAM_WIDEN = 0.2
_FACE_NAME = re.compile(r"(?:^|[\\/ ])(?:male|female)_body_\d+", re.I)


def _open_edge(points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """
    The vertices on a mesh's open edges (edges used by one triangle), vertices at one place counted as one, so the
    UV seams (split vertices) don't count as edges.
    """
    _, weld = np.unique(np.round(points / 1e-4).astype(np.int64), axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    welded = weld[faces]
    edges = np.sort(np.concatenate([welded[:, [0, 1]], welded[:, [1, 2]], welded[:, [2, 0]]]), axis=1)
    edges = edges[edges[:, 0] != edges[:, 1]]
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    return np.flatnonzero(np.isin(weld, unique[counts == 1]))


def _ring(points: np.ndarray, centre: np.ndarray, bins: int = 12):
    """
    (radius, height) of points around a vertical axis through centre, per angle bin (np.nan when empty): the
    innermost ones of each bin (the neck edge, not a shoulder or sleeve edge further out).
    """
    angle = np.arctan2(points[:, 0] - centre[0], points[:, 2] - centre[1])
    radius = np.hypot(points[:, 0] - centre[0], points[:, 2] - centre[1])
    slot = ((angle + np.pi) / (2 * np.pi) * bins).astype(int) % bins
    rings = np.full((bins, 2), np.nan)
    for k in range(bins):
        here = slot == k
        if here.any():
            here &= radius <= radius[here].min() + 0.08
            rings[k] = radius[here].mean(), points[here, 1].mean()
    return rings


def _filled(values: np.ndarray) -> np.ndarray:
    """Empty angle bins filled from their neighbours (around the circle)."""
    good = ~np.isnan(values)
    if good.sum() < 2:
        return values
    index = np.arange(len(values))
    return np.interp(index, index[good], values[good], period=len(values))


def neck_seam_offsets(face, skin) -> np.ndarray | None:
    """
    Per-vertex moves (rest pose, world) that bring face's neck stub onto skin's neck edge, or None when either edge
    isn't found. Both meshes as worn.
    """
    points = np.asarray(face.position, float)
    tris = np.asarray(face.face, int).reshape(-1, 3)
    skin_points = np.asarray(skin.position, float)
    skin_tris = np.asarray(skin.face, int).reshape(-1, 3)
    if not len(points) or not len(tris) or not len(skin_points) or not len(skin_tris):
        return None
    bottom = points[:, 1].min()
    edge = _open_edge(points, tris)
    edge = edge[points[edge, 1] < bottom + SEAM_REACH]
    if len(edge) < 8:
        return None
    centre = points[edge][:, [0, 2]].mean(axis=0)
    reach = np.hypot(*(points[edge][:, [0, 2]] - centre).T).max() * 2.5
    skin_edge = _open_edge(skin_points, skin_tris)
    near = skin_edge[(np.hypot(*(skin_points[skin_edge][:, [0, 2]] - centre).T) < reach)
                     & (skin_points[skin_edge, 1] > bottom - SEAM_DROP)
                     & (skin_points[skin_edge, 1] < bottom + SEAM_REACH + 0.3)]
    if len(near) < 8:
        return None
    own, target = _ring(points[edge], centre), _ring(skin_points[near], centre)
    if np.isnan(target[:, 0]).sum() > len(target) // 2 or np.isnan(own[:, 0]).sum() > len(own) // 2:
        return None
    own = np.c_[_filled(own[:, 0]), _filled(own[:, 1])]
    target[target[:, 0] > own[:, 0] + SEAM_WIDEN] = np.nan  # an opening, not the neck's edge
    if np.isnan(target[:, 0]).sum() > len(target) // 2:
        return None
    target = np.c_[_filled(target[:, 0]), _filled(target[:, 1])]
    bins = len(own)
    angle = np.arctan2(points[:, 0] - centre[0], points[:, 2] - centre[1])
    at = (angle + np.pi) / (2 * np.pi) * bins - 0.5
    pick = lambda column: np.interp(at, np.arange(bins), column, period=bins)  # noqa: E731
    radius = np.hypot(points[:, 0] - centre[0], points[:, 2] - centre[1])
    own_r, own_y, to_r, to_y = pick(own[:, 0]), pick(own[:, 1]), pick(target[:, 0]), pick(target[:, 1])
    weight = np.clip(1.0 - (points[:, 1] - own_y) / SEAM_BLEND, 0.0, 1.0)
    weight = weight * weight * (3 - 2 * weight)
    weight[points[:, 1] > bottom + SEAM_REACH + SEAM_BLEND] = 0.0
    if not weight.any():
        return None
    out = np.zeros_like(points)
    flat = np.c_[np.sin(angle), np.cos(angle)]
    out[:, [0, 2]] = flat * ((to_r - own_r) * (radius / np.maximum(own_r, 1e-6)))[:, None]
    out[:, 1] = to_y - own_y
    return out * weight[:, None]


def fit_neck_seam(items, deformer=None, sized: bool = True) -> list:
    """
    items with the face's neck stub pulled onto the outfit skin's neck edge, for an outfit of the other catalogue
    (head_moves). sized: the meshes already have the deformer applied.
    """
    if deformer is None or not deformer.plan.get("moves"):
        return list(items)
    face = next((i for i in items if _FACE_NAME.search(str(i.get("name") or "")) and "only_body" not in
                 str(i.get("name") or "").lower()), None)
    skin = next((i for i in items if i.get("body_piece") or str(i.get("name") or "").lower().startswith("only_body")),
                None)
    if face is None or skin is None or face.get("mesh") is None or skin.get("mesh") is None:
        return list(items)
    height = deformer.height

    def worn(mesh):
        """The mesh as worn, at its own height (the reaches below are measured there)."""
        mesh = mesh if sized else deformer.apply(mesh)
        if height != 1.0:
            mesh = copy.copy(mesh)
            mesh.position = [tuple(p) for p in np.asarray(mesh.position, float) / height]
        return mesh

    grown = height if sized else 1.0  # the meshes as given are that much bigger
    try:
        moves = neck_seam_offsets(worn(face["mesh"]), worn(skin["mesh"]))
    except Exception:  # pylint: disable=broad-except
        return list(items)
    if moves is None:  # no edge to meet (a wide opening): the neck stays, the pieces inside it still come out
        moves = np.zeros((len(face["mesh"].position), 3))
    seamed = copy.copy(face["mesh"])
    seamed.position = [tuple(p) for p in np.asarray(face["mesh"].position, float) + moves * grown]
    neck = np.asarray(worn(face["mesh"]).position, float) + moves
    face_tris = np.asarray(face["mesh"].face, int).reshape(-1, 3) if face["mesh"].face else None
    output = []
    for item in items:
        if item is face:
            output.append(dict(item, mesh=seamed))
            continue
        mesh = item.get("mesh")
        if item is skin or mesh is None or item.get("attach") or item.get("socket_bone") or not mesh.position:
            output.append(item)
            continue
        try:
            pushed = neck_push_offsets(np.asarray(worn(mesh).position, float), neck, face_tris)
        except Exception:  # pylint: disable=broad-except
            pushed = None
        if pushed is None:
            output.append(item)
            continue
        moved = copy.copy(mesh)
        moved.position = [tuple(p) for p in np.asarray(mesh.position, float) + pushed * grown]
        output.append(dict(item, mesh=moved))
    return output


# The other catalogue's neck pieces (collars, chokers) can sit inside a boy's thicker neck. What lies inside it, from
# its bottom up NECK_BAND, is pushed out to NECK_GAP outside it.
NECK_BAND = 0.6
NECK_GAP = 0.03


def neck_push_offsets(points: np.ndarray, neck: np.ndarray, tris=None) -> np.ndarray | None:
    """
    Per-vertex moves putting points inside the neck on its outside, or None when nothing is inside. face: the mesh as
    worn; tris: its triangles, sampled too.
    """
    bottom = neck[:, 1].min()
    if tris is not None and len(tris):
        corners = neck[tris]
        low = corners[:, :, 1].min(axis=1) < bottom + NECK_BAND + 0.2
        corners = corners[low]
        neck = np.vstack([neck, corners.mean(axis=1)] + [(corners[:, i] + corners[:, (i + 1) % 3]) / 2 for i in range(3)]
                         + [corners[:, i] * 0.75 + corners[:, (i + 1) % 3] * 0.25 for i in range(3)]
                         + [corners[:, i] * 0.25 + corners[:, (i + 1) % 3] * 0.75 for i in range(3)])
    stub = neck[neck[:, 1] < bottom + NECK_BAND + 0.1]
    centre = stub[stub[:, 1] < bottom + 0.3][:, [0, 2]].mean(axis=0)
    stub = stub[np.hypot(*(stub[:, [0, 2]] - centre).T) < 0.7]
    step, bins = 0.05, 24
    rows = int(np.ceil((NECK_BAND + 0.1) / step))
    grid = np.full((rows, bins), np.nan)
    angle = np.arctan2(stub[:, 0] - centre[0], stub[:, 2] - centre[1])
    radius = np.hypot(stub[:, 0] - centre[0], stub[:, 2] - centre[1])
    slot = ((angle + np.pi) / (2 * np.pi) * bins).astype(int) % bins
    level = np.clip(((stub[:, 1] - bottom) / step).astype(int), 0, rows - 1)
    for r, k, value in zip(level, slot, radius):
        if np.isnan(grid[r, k]) or value > grid[r, k]:
            grid[r, k] = value  # the outside of the neck
    for r in range(rows):
        grid[r] = _filled(grid[r])
    known = [r for r in range(rows) if not np.isnan(grid[r]).any()]
    for r in range(rows):  # a height without enough of the neck: the nearest one's
        if np.isnan(grid[r]).any() and known:
            grid[r] = grid[min(known, key=lambda k: abs(k - r))]
    inside = (points[:, 1] >= bottom) & (points[:, 1] <= bottom + NECK_BAND)
    if not inside.any():
        return None
    at = np.flatnonzero(inside)
    p_angle = np.arctan2(points[at, 0] - centre[0], points[at, 2] - centre[1])
    p_radius = np.hypot(points[at, 0] - centre[0], points[at, 2] - centre[1])
    p_level = np.clip(((points[at, 1] - bottom) / step).astype(int), 0, rows - 1)
    p_slot = (p_angle + np.pi) / (2 * np.pi) * bins - 0.5
    surface = np.array([np.interp(s, np.arange(bins), grid[r], period=bins) if not np.isnan(grid[r]).all() else np.nan
                        for s, r in zip(p_slot, p_level)])
    push = ~np.isnan(surface) & (p_radius < surface + NECK_GAP)
    if not push.any():
        return None
    out = np.zeros_like(points)
    grow = (surface[push] + NECK_GAP) - p_radius[push]
    out[at[push], 0] = np.sin(p_angle[push]) * grow
    out[at[push], 2] = np.cos(p_angle[push]) * grow
    return out


def adult_items(read, items, mesh_paths, report: list, shape=None, adult: bool = True) -> list[dict]:
    """
    The export items with their meshes in the adult body and the body sliders' shape. mesh_paths: the parts' game paths,
    among them the outfit. Unchanged when no plan applies.
    """
    deformer, source = deformer_for(read, [path for path in mesh_paths if path], report, shape, adult)
    if deformer is None:
        report.append("Adult size: no adult body plan found for these parts; exported at their original size.")
        return list(items)
    note = f", hips at {deformer.hip_height:.2f}" if deformer.hip_height is not None else ""
    what = "Body size II (grown-up)" if adult else "Body shape"
    report.append(f"{what} from {source}: {len(deformer.entries)} bone scales{note}.")
    return fit_neck_seam([dict(item, mesh=deformer.apply(item["mesh"])) for item in items], deformer)
