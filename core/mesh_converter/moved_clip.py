"""
The outfit's emote stays the same even if the face is changed, for example from male to female, as its skirt and ribbons
only move out of the legs' way in that one (the game never mixes them). The body turns as in the emote, on the wearer's
own bone lengths. The outfit's cloth bones move as in the emote too; the wearer's face, hair and own cloth keep to the
version for the wearer's own body.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from core.mesh_converter.rig_fit import FINGER, RENAMED, is_body

# The clips hang limbs flat on helper bones (upper, lower): each bone's real parent
PARENTS = {
    "bip001": "biped", "lower": "bip001", "upper": "lower", "bip001_spine": "upper", "bip001_spine1": "bip001_spine",
    "bip001_neck": "bip001_spine1", "bip001_head": "bip001_neck", "bip001_prop1": "bip001_r_hand",
    "bip001_prop2": "bip001_l_hand", "bip001_prop3": "lower",
}
for _side in ("l", "r"):
    _bone = f"bip001_{_side}_"
    PARENTS.update({
        _bone + "thigh": "lower", _bone + "calf": _bone + "thigh", _bone + "foot": _bone + "calf",
        _bone + "toe0": _bone + "foot", _bone + "clavicle": "bip001_spine1", _bone + "upperarm": _bone + "clavicle",
        _bone + "forearm": _bone + "upperarm", _bone + "hand": _bone + "forearm",
    })
    for _finger in "012":
        _base = f"{_bone}finger{_finger}"
        PARENTS.update({_base: _bone + "hand", _base + "1": _base})
PROPS = ("bip001_prop1", "bip001_prop2", "bip001_prop3")
HIPS, FEET = "bip001", ("bip001_l_foot", "bip001_r_foot")
STANDING, LIFTED = 0.4, 1.2  # how far the lower foot is off the ground: standing on it, hanging free


def of_emote(name: str) -> bool:
    """Whether a bone moves as the emote's body does, not as the wearer's own version has it."""
    return is_body(name) or name in PROPS


def worn_name(name: str, wearer_bones) -> str:
    """What a bone of the emote's rig is called in a MovedClip, as rig_fit names it on the pieces it fits."""
    return RENAMED.format(name) if name in wearer_bones and not of_emote(name) else name


def _inverses(matrices: np.ndarray) -> np.ndarray:
    """The matrices' inverses; what a clip hides by scaling it to nothing has none and gives the identity."""
    found = np.tile(np.eye(4), (len(matrices), 1, 1))
    with np.errstate(invalid="ignore"):  # numpy may warn about the hidden ones
        usable = np.abs(np.linalg.det(matrices)) > 1e-12
    found[usable] = np.linalg.inv(matrices[usable])
    return found


class MovedClip:
    """
    source, a neox_anim.Clip of the emote's rig, played on the wearer's skeleton; own: the wearer's version of the
    emote (None: the face and hair keep still). It has the interface of a Clip.
    """

    def __init__(self, source, own, skeleton, bone_names):
        from core.mesh_converter.character_anim import rest_worlds

        self.source, self.own = source, own
        self.name, self.loop, self.duration = source.name, source.loop, source.duration
        self.frame_count, self.frame_rate = source.frame_count, source.frame_rate
        mine, theirs = list(bone_names), list(source.bone_names)
        at, there = {name: i for i, name in enumerate(mine)}, {name: i for i, name in enumerate(theirs)}
        # The emote's cloth bones come after the wearer's own, hung from the same body bones
        extra = [i for i, name in enumerate(theirs) if not of_emote(name)]
        place = {i: len(mine) + number for number, i in enumerate(extra)}
        place.update({i: at[name] for name, i in there.items() if of_emote(name) and name in at})

        def parent_of(index):
            parent = source.parents[index]
            while parent >= 0 and parent not in place:
                parent = source.parents[parent]
            return place.get(parent, -1)

        self.bone_names = mine + [worn_name(theirs[i], at) for i in extra]
        self.parents = list(skeleton.parents) + [parent_of(i) for i in extra]
        self.skeleton = SimpleNamespace(
            bone_names=self.bone_names, parents=self.parents,
            **{part: np.concatenate([getattr(skeleton, part)[: len(mine)], getattr(source.skeleton, part)[extra]])
               for part in ("positions", "rotations", "scales")},
        )
        self._extra = np.array(extra, int)
        rest, their_rest = rest_worlds(skeleton), rest_worlds(source.skeleton)
        inverse, their_inverse = _inverses(rest), _inverses(their_rest)
        shared = [name for name in PARENTS if name in at and name in there]
        self._size = rest[at[HIPS]][1, 3] / max(their_rest[there[HIPS]][1, 3], 1e-6)  # the wearer's leg length to hers
        self._hips = (at[HIPS], there[HIPS], rest[at[HIPS]][:3, 3], their_rest[there[HIPS]][:3, 3])
        self._feet = [(at[foot], there[foot], rest[at[foot]][1, 3], their_rest[there[foot]][1, 3]) for foot in FEET]
        self._root = [(at[name], there[name]) for name in ("biped",) if name in at and name in there]
        # (bone, its parent, both in the emote's rig, held like a prop, rest offset on the wearer, in the emote, the
        # hand, the emote's hand and the finger's rest turn between the rigs)
        steps = []
        for name in shared:
            parent = PARENTS[name]
            if name == HIPS or parent not in at or parent not in there:
                continue
            bone, above, their_bone, their_above = at[name], at[parent], there[name], there[parent]
            hand = FINGER.fullmatch(name) and f"bip001_{name.split('_')[1]}_hand"
            turn = (-1, -1, np.eye(3))
            if hand:  # the rigs turn the fingers differently: a finger bends by as much as in the emote
                turn = (at[hand], there[hand], (inverse[at[hand]] @ rest[bone])[:3, :3] @ np.linalg.inv(
                    (their_inverse[there[hand]] @ their_rest[their_bone])[:3, :3]))
            steps.append((bone, above, their_bone, their_above, name in PROPS,
                          (inverse[above] @ rest[bone])[:3, 3],
                          (their_inverse[their_above] @ their_rest[their_bone])[:3, 3], *turn))
        placed = {step[0] for step in steps} | {at[HIPS]} | {bone for bone, _their in self._root}
        self._moved = [at[HIPS]] + [step[0] for step in steps]
        self._steps = self._in_order(steps, {at[HIPS]} | {bone for bone, _their in self._root})
        self._turned = np.array(sorted({step[3] for step in steps} | {step[8] for step in steps if step[8] >= 0}), int)
        self._levels = self._by_depth([i for i in range(len(self.bone_names)) if i not in placed], placed)
        self._last = None

    @staticmethod
    def _in_order(steps, ready) -> list:
        """The steps in groups that can be placed at once, every bone after its parent: [(array of each part)]."""
        found, left, ready = [], list(steps), set(ready)
        while left:
            now = [step for step in left if step[1] in ready] or left
            found.append(tuple(np.array(part) for part in zip(*now)))
            ready |= {step[0] for step in now}
            left = [step for step in left if step[0] not in ready]
        return found

    def _by_depth(self, bones, placed) -> list:
        """The bones that follow their own rig's parent, in groups that can be placed at once: [(bones, parents)]."""
        levels, ready, left = [], set(placed) | {-1}, list(bones)
        while left:
            now = [bone for bone in left if self.parents[bone] in ready] or left
            levels.append((np.array(now, int), np.array([self.parents[bone] for bone in now], int)))
            ready |= set(now)
            left = [bone for bone in left if bone not in ready]
        return levels

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        """As Clip.world_matrices (the last result is kept the same way); don't modify the returned array."""
        last = self._last
        if last is None or last[0] != time:
            last = self._last = (time, self._posed(time))
        return last[1] if root is None else np.asarray(root, float) @ last[1]

    def _posed(self, time: float) -> np.ndarray:
        theirs = self.source.world_matrices(time)
        inverse = np.tile(np.eye(4), (len(theirs), 1, 1))
        inverse[self._turned] = _inverses(theirs[self._turned])  # the bones others hang from
        world = np.tile(np.eye(4), (len(self.bone_names), 1, 1))
        for bone, their_bone in self._root:
            world[bone] = theirs[their_bone]
        hips, their_hips, rest, their_rest = self._hips
        world[hips] = theirs[their_hips]
        world[hips][:3, 3] = rest + (theirs[their_hips][:3, 3] - their_rest) * self._size
        for step in self._steps:
            bones, above, their_bones, their_above, props, offsets, their_offsets, hands, their_hands, turns = step
            own = inverse[their_above] @ theirs[their_bones]
            placed = theirs[their_bones].copy()
            finger = hands >= 0
            if finger.any():
                bent = (inverse[their_hands[finger]] @ theirs[their_bones[finger]])[:, :3, :3]
                placed[finger, :3, :3] = world[hands[finger]][:, :3, :3] @ turns[finger] @ bent
            reach = offsets + (own[:, :3, 3] - their_offsets) * self._size
            parents = world[above]
            placed[:, :3, 3] = (parents[:, :3, :3] @ reach[:, :, None])[:, :, 0] + parents[:, :3, 3]
            if props.any():  # held as in the emote's hand
                placed[props] = parents[props] @ own[props]
            loose = np.linalg.norm(theirs[their_above][:, :3, :3], axis=1).min(1) < 1e-3
            if loose.any():  # what it hangs from is hidden (scaled to nothing): it keeps its distance from it
                placed[loose] = theirs[their_bones[loose]]
                placed[loose, :3, 3] += parents[loose, :3, 3] - theirs[their_above[loose]][:, :3, 3]
            world[bones] = placed
        # On the ground the feet stay on it; off it (on a prop, flying, falling) the hips are where the emote has them
        rise = min(theirs[their_foot][1, 3] - at_rest for _foot, their_foot, _own, at_rest in self._feet)
        lift = rise - min(world[foot][1, 3] - at_rest for foot, _their, at_rest, _their_rest in self._feet)
        free = np.clip((abs(rise) - STANDING) / (LIFTED - STANDING), 0.0, 1.0)
        free = free * free * (3.0 - 2.0 * free)
        move = np.array([0.0, lift, 0.0]) * (1.0 - free) + (theirs[their_hips][:3, 3] - world[hips][:3, 3]) * free
        world[self._moved, :3, 3] += move
        local = np.tile(np.eye(4), (len(world), 1, 1))
        count = len(world) - len(self._extra)
        local[:count] = self._still[:count] if self.own is None else self.own.local_matrices(time)[:count]
        local[count:] = self.source.local_matrices(time)[self._extra]
        for bones, parents in self._levels:
            world[bones] = np.where((parents >= 0)[:, None, None], world[parents], np.eye(4)) @ local[bones]
        return world

    @property
    def _still(self) -> np.ndarray:
        """The wearer's rest pose, bone by bone."""
        kept = self.__dict__.get("_rest_local")
        if kept is None:
            from core.npk.neox_anim import quaternion_matrices

            kept = np.tile(np.eye(4), (len(self.bone_names), 1, 1))
            kept[:, :3, :3] = quaternion_matrices(self.skeleton.rotations) * self.skeleton.scales[:, None, :]
            kept[:, :3, 3] = self.skeleton.positions
            self.__dict__["_rest_local"] = kept
        return kept


__all__ = ["MovedClip", "of_emote", "worn_name"]
