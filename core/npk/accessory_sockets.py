"""Accessories the game hangs on sockets instead of skinning them (earrings, hats, brooches, some glasses).

role_dress rows with bind_type 1 or 2 name their sockets, which live on the character rig as a bone plus a
MatrixToBone offset. Each copy is placed at local @ MatrixToBone @ bone_rest and parented to that bone.
"""

from __future__ import annotations

import copy
import ntpath
import threading

import numpy as np
from core.caches import Bounded, cache_of
from core.npk.game_xml import gim_mesh, parse, reader

SEP = "\\"
RIG_GIMS = {"male": "model\\character\\male\\male_fenli.gim", "female": "model\\character\\female\\female_fenli.gim"}
# Props of a leisure idle that no file links to it, posed by another clip of theirs: {(outfit's last name token, prop):
# (the clip giving its shape, the model and clip it turns with)}. Approximate.
HELD_IN_LEISURE = {
    ("glqs", "zhanpai"): (
        "shengli_pose_sz_glqs",
        "fx\\model\\character\\cloth\\qishibashi\\qsba_jiantou_ani01.gim",
        "idle_xiuxian_glqs_jiantou",
    )
}
# The sign's place and spin come from the girl's leisure arrows (qsbs_idlestanding02_f01.sfx); the boy's idle has none
HELD_SEXES = {("glqs", "zhanpai"): "female"}


def _prop(folder: str, name: str, socket: str) -> tuple[str, str]:
    owner = "girl" if folder.startswith(("female", "hudie")) else "boy"
    return SEP.join(["model", "character", "appearance", owner, "zhujuedaoju", folder, name + ".gim"]), socket


_OWLS = (("2haomaotouying", "mtyzy_maotouying02"), ("3haomaotouying", "mtyzy_maotouying03"),
         ("4haomaotouying", "mtyzy_maotouying04"))
# Leisure props no file cues: (sex, clip) -> [(model, socket)]. A socket the sex's rig lacks is taken from the other's.
# Most are matched by the socket's name and a clip of the same name on the model.
BORROWED_PROPS = {
    ("female", "idle_xiuxian_303_lxws"): [_prop("male_303_lxws", "wanjuche", "303_wanjuche")],
    ("male", "bqb_sz_xggk"): [_prop("male_weapon_77_xggk", "xiangzi", "xggk_xiangzi")],
    ("female", "idle_xiuxian_hyjxq"): [_prop("female_99_hyjxq", "changchangfandiao", "baozhi_hyjxq")],
    ("male", "idle_xiuxian_hyjxq"): [_prop("male_99_hyjxq", "changchangfandiao", "baozhi_hyjxq")],
    ("female", "idle_xiuxian_mtyzy"): [_prop("female_143_mtyzy", *owl) for owl in _OWLS],
    ("male", "idle_xiuxian_mtyzy"): [_prop("male_143_mtyzy", *owl) for owl in _OWLS],
    ("female", "idle_xiuxian_sqyd"): [_prop("female_86_sqyd", "shuzhuanghe", "hua_sqyd")],
    ("male", "idle_xiuxian_sqyd"): [_prop("male_86_sqyd", "shuzhuanghe", "hua_sqyd")],
    ("female", "idle_xiuxian_wsygy"): [_prop("female_114_wsygy", "huatong", "huatong")],
    ("male", "idle_xiuxian_wsygy"): [_prop("male_114_wsygy", "dianjita", "dianjita")],
    ("female", "bqb_sz_fengqing"): [_prop("hudie", "hudie", "hudie_fengqing")],
}
# Sheets the idles' effects and ribbons are moved by, not things to see (the effects draw them with their own models):
# {(outfit's last name token, prop)}
GUIDES = {("bkqlg", "qunbai"), ("sjzhq", "qunbai"), ("sjzhq", "sidai"), ("ghlg", "texiao"), ("ppg", "xian"),
          ("gxz", "xiuziyou"), ("gxz", "xiuzizuo")}
_LOCK = threading.RLock()  # pieces load on several threads; the game files are read one at a time
SKELETONS = {
    "male": "model\\character\\male\\male_fenli_b72732.skeleton",
    "female": "model\\character\\female\\female_fenli_5653f7.skeleton",
}


_RIGS: dict = Bounded(5)  # (id(index), sex) -> (index, the rig's parsed XML)


def rig_root(index, sex: str):
    """
    The character rig's parsed XML (its Sockets and Triggers), or None: read and decoded once per game index and sex,
    as it is large (about 1.5 s each time). Shared by the socket table, the rig's props and the pose cues; only read.
    """
    with _LOCK:
        key = (id(index), sex)
        kept = _RIGS.get(key)
        if kept is None or kept[0] is not index:
            found = index.read(RIG_GIMS[sex])
            data = found[0] if found is not None else None
            kept = _RIGS[key] = (index, parse(data) if data else None)
        return kept[1]


def bone_key(name: str) -> str:
    return str(name).strip().replace(" ", "_").strip("_").lower()  # "bip001 head " loads as bip001_head_ from a mesh


def for_library(library) -> "Sockets":
    """One shared Sockets per makeup library (created once, under the lock)."""
    with _LOCK:
        sockets = getattr(library, "_accessory_sockets", None)
        if sockets is None:
            sockets = library._accessory_sockets = Sockets(library.index, library.tables)
        return sockets


class Sockets:
    def __init__(self, index, tables):
        self.index = index
        self.tables = tables
        self._rows = None
        self._sockets: dict[str, dict] = {}
        self._triggers: dict[str, dict] = {}
        self._rest: dict[str, dict] = {}
        self._offsets: dict | None = None
        self._meshes: dict[str, str] = {}

    def row(self, mesh_path: str):
        """The role_dress row of a piece (by its .gim), or None."""
        with _LOCK:
            return self._row(mesh_path)

    def _row(self, mesh_path: str):
        rows = self._all_rows(mesh_path)
        return rows[0] if rows else None

    def _all_rows(self, mesh_path: str) -> list:
        """Every role_dress row of a piece, in table order (a model can be listed with different sockets)."""
        if self._rows is None:
            self._rows = {}
            for row in self.tables.keyed_rows("role_dress").values():
                if isinstance(row, dict) and row.get("model"):
                    self._rows.setdefault(row["model"].replace("/", "\\").lower(), []).append(row)
        return self._rows.get(mesh_path.rsplit(".", 1)[0].lower() + ".gim", [])

    def sockets(self, sex: str) -> dict:
        with _LOCK:
            return self._socket_table(sex)

    def triggers(self, sex: str) -> dict[str, list[tuple[str, str]]]:
        """
        {clip (lower case): [(model, socket)]} of the models the rig's Triggers spawn as a clip plays: the props the
        game's code brings (the sword of idle_shoucang_02 on shoucang_jian). Effects (.sfx) are left out.
        """
        with _LOCK:
            if sex not in self._triggers:
                result: dict[str, list[tuple[str, str]]] = {}
                rig = rig_root(self.index, sex)
                triggers = rig.find("Triggers") if rig is not None else None
                for clip in triggers if triggers is not None else []:
                    for trigger in clip.iter("trigger"):
                        path = (trigger.get("ObjectFileName") or "").replace("/", "\\")
                        pair = (path, trigger.get("SocketName") or "")
                        if trigger.get("Type") == "4" and path.lower().endswith(".gim") and pair[1]:
                            pairs = result.setdefault(clip.tag.lower(), [])
                            if pair not in pairs:
                                pairs.append(pair)
                self._triggers[sex] = result
            return self._triggers[sex]

    def outfit_clip_props(self, sex: str) -> dict[str, list[tuple[str, str]]]:
        """
        {leisure clip (lower case): [(model, socket)]} of props the rig's Triggers leave out: in the outfit's
        zhujuedaoju folder, with an animation for the clip and a socket named <outfit>_<prop>. Plus HELD_IN_LEISURE.
        """
        with _LOCK:
            cache = cache_of(self, "_leisure")
            if sex not in cache:
                folder = "model" + SEP + "character" + SEP + "appearance" + SEP + ("boy" if sex == "male" else "girl")
                head = (folder + SEP + "zhujuedaoju" + SEP).lower()
                sockets = {name.lower(): name for name in self._socket_table(sex)}
                result: dict[str, list[tuple[str, str]]] = {}
                held: dict[str, tuple[str, str, str]] = {}
                for path in self.index.manifest():
                    lower = path.lower()
                    if not lower.startswith(head) or not lower.endswith(".animation"):
                        continue
                    parts = path[len(head):].split(SEP)
                    if len(parts) != 3 or not parts[1].lower().startswith("animations_"):
                        continue
                    outfit, prop, clip = parts[0], parts[1][len("animations_"):], parts[2][: -len(".animation")]
                    token = outfit.lower().rsplit("_", 1)[-1]
                    if (token, prop.lower()) in GUIDES:
                        continue
                    shaped = HELD_IN_LEISURE.get((token, prop.lower()))
                    if shaped is not None and HELD_SEXES.get((token, prop.lower()), sex) != sex:
                        continue
                    if shaped is not None and clip.lower() == shaped[0]:
                        clip = "idle_xiuxian_" + token  # shown there, posed by held_props
                    elif not clip.lower().startswith("idle_xiuxian"):
                        continue
                    # the rig names the socket by the outfit's last word or by its number (303_wanjuche)
                    words = outfit.lower().split("_")
                    socket = sockets.get(token + "_" + prop.lower()) or next(
                        (sockets[w + "_" + prop.lower()] for w in words[1:-1] if w.isdigit()
                         and w + "_" + prop.lower() in sockets), None)
                    gim = path[: len(head)] + outfit + SEP + prop + ".gim"
                    if socket is None or self.index.locate(gim) is None:
                        continue
                    pairs = result.setdefault(clip.lower(), [])
                    if (gim, socket) not in pairs:
                        pairs.append((gim, socket))
                    if shaped is not None:
                        held[gim.lower()] = shaped
                other = "female" if sex == "male" else "male"
                for (borrower, clip), pairs in BORROWED_PROPS.items():
                    if borrower != sex:
                        continue
                    for gim, socket in pairs:
                        if socket not in self._socket_table(sex) or self.index.locate(gim) is None:
                            continue
                        if (gim, socket) not in result.setdefault(clip, []):
                            result[clip].append((gim, socket))
                cache_of(self, "_held")[sex] = held
                cache[sex] = result
            return cache[sex]

    def held_props(self, sex: str) -> dict[str, tuple[str, str, str]]:
        """{model (lower case): (clip giving its shape, model and clip it turns with)} of HELD_IN_LEISURE's props."""
        with _LOCK:
            self.outfit_clip_props(sex)
            return self.__dict__["_held"][sex]

    def _socket_table(self, sex: str) -> dict:
        if sex not in self._sockets:
            result = {}
            rig = rig_root(self.index, sex)
            if rig is not None:
                sockets = rig.find("Sockets")
                for socket in (sockets if sockets is not None else []):
                    matrix = socket_matrix(socket)
                    if matrix is None:
                        continue
                    result[socket.get("Name")] = (bone_key(socket.get("BoneName") or "biped"), matrix)
            self._sockets[sex] = result
            other = "female" if sex == "male" else "male"
            for (borrower, _clip), pairs in BORROWED_PROPS.items():
                for _gim, socket in pairs if borrower == sex else ():
                    if socket not in result and socket in self._socket_table(other):
                        result[socket] = self._socket_table(other)[socket]
        return self._sockets[sex]

    def rest(self, sex: str) -> dict:
        """Bone name -> rest pose (row-vector world matrix) of the character skeleton."""
        with _LOCK:
            return self._rest_table(sex)

    def _rest_table(self, sex: str) -> dict:
        if sex not in self._rest:
            from core.mesh_converter.character_anim import rest_worlds
            from core.npk import neox_anim

            found = self.index.read(SKELETONS[sex])
            result = {}
            if found is not None:
                skeleton = neox_anim.Skeleton(found[0])
                for name, world in zip(skeleton.bone_names, rest_worlds(skeleton)):
                    result[bone_key(name)] = world.T.copy()
            self._rest[sex] = result
        return self._rest[sex]

    def attach(self, items, mesh_path: str, sex: str, report: list, flip: bool = False):
        """
        The piece's items placed on its sockets (unchanged when the game skins it to the character). flip: on the
        sockets of the game's flip button (an earring on the other ear, a brooch on the other side).
        """
        rows = self._socket_rows(mesh_path)
        if not rows:
            return items
        sockets = self.sockets(sex)
        rest = self.rest(sex)
        row = self._fitting_row(rows, items, sockets, rest)
        if row is None:
            return items  # modelled in character space already: leave it there
        names = self._socket_names(row, flip)
        gim = mesh_path[:-5] + ".gim" if mesh_path.lower().endswith(".mesh") else mesh_path
        found = self.index.read(gim) if gim.lower().endswith(".gim") else None
        moving = found is not None and b"<SkeletonFile" in found[0]  # its own skeleton and idle (female_brooch_18_xh)
        placed = []
        for socket_name in names:
            socket = sockets.get(socket_name)
            if socket is None or socket[0] not in rest:
                report.append(f"{ntpath.basename(mesh_path)}: socket {socket_name} not found")
                continue
            bone, offset = socket
            place = offset @ rest[bone]
            suffix = socket_name.rsplit("_", 1)[-1] if len(names) > 1 else ""
            for item in items:
                placed.append(
                    dict(
                        item,
                        name=f"{item['name']}_{suffix}" if suffix else item["name"],
                        mesh=_place(item["mesh"], place, bone, rest[bone], suffix or socket_name),
                        socket_param=int(row.get("socket_param") or 0),
                        socket_bone=bone,
                        socket_sex=sex,
                        socket_offset=offset,
                        **(
                            {"attach": {"gim": gim, "bone": bone, "offset": offset, "tag": suffix or socket_name,
                                        "clip": "idle"}}
                            if moving and item["mesh"].bone_name and not item.get("attach")
                            else {}
                        ),
                    )
                )
        return placed or items

    @staticmethod
    def _socket_names(row, flip=False) -> list[str]:
        """The sockets a role_dress row hangs its piece on; flipped, those of bind_params_switch_earring."""
        if flip and row.get("bind_params_switch_earring"):
            return [n.strip() for n in row["bind_params_switch_earring"] if isinstance(n, str)]  # one has a space
        return [n for n in (row.get("bind_params") or [])[1:] if isinstance(n, str)]

    def _socket_rows(self, mesh_path: str) -> list[dict]:
        """The piece's role_dress rows that hang it on sockets (bind types 1 and 2)."""
        with _LOCK:
            return [row for row in self._all_rows(mesh_path) if row.get("bind_type") in (1, 2)]

    def can_flip(self, mesh_path: str) -> bool:
        """Whether flipping moves the piece (a pair on both ears only swaps them: the same model either way)."""
        rows = self._socket_rows(mesh_path)
        return any(set(self._socket_names(row, True)) != set(self._socket_names(row)) for row in rows)

    # A placed piece this far from its socket's bone (model units; a character is ~17 tall) is in the wrong
    # space: e.g. glasses modelled at head height but listed on a socket that adds the head's height again
    FAR_FROM_BONE = 4.0

    @staticmethod
    def _fitting_row(rows, items, sockets, rest):
        """
        Of the piece's socket rows, the one that puts it nearest its socket's bone (some models are listed twice);
        None when every row would carry it far away: it is already in character space.
        """
        points = [
            np.asarray(item["mesh"].position, float)
            for item in items
            if item.get("mesh") is not None and item["mesh"].position
        ]
        if not points:
            return rows[0]
        centre = np.r_[np.concatenate(points).mean(0), 1.0]
        best, best_distance = None, None
        for row in rows:
            names = [n for n in (row.get("bind_params") or [])[1:] if isinstance(n, str)]
            socket = sockets.get(names[0]) if names else None
            if socket is None or socket[0] not in rest:
                continue
            bone, offset = socket
            placed = (centre @ offset @ rest[bone])[:3]
            distance = float(np.linalg.norm(placed - rest[bone][3, :3]))
            if best_distance is None or distance < best_distance:
                best, best_distance = row, distance
        if best is None:
            return rows[0]  # sockets unknown: the first row; the missing socket is reported later
        return best if best_distance <= Sockets.FAR_FROM_BONE else None

    def mesh_of(self, path: str) -> str:
        """The mesh a worn piece's path means (a .gim names its mesh), lower case."""
        with _LOCK:
            key = path.replace("/", "\\").lower()
            if key not in self._meshes:
                is_gim = key.endswith(".gim")
                self._meshes[key] = gim_mesh(reader(self.index), path.replace("/", "\\")).lower() if is_gim else key
            return self._meshes[key]

    def bind_offsets(self) -> dict:
        """
        Accessory offsets of the role_dress_bind_info table: some hairstyles (item_type 1) and outfits (2) shift
        accessories with a matching socket_param. In the socket bone's axes, keyed by (socket_param, worn mesh).
        """
        with _LOCK:
            if self._offsets is None:
                self._offsets = {}
                try:
                    rows = self.tables.keyed_rows("role_dress_bind_info")
                    dresses = self.tables.keyed_rows("role_dress")
                except Exception:
                    rows, dresses = {}, {}
                for row in rows.values():
                    if not isinstance(row, dict) or not isinstance(row.get("offset"), (list, tuple)):
                        continue
                    dress = dresses.get(row.get("dress_id"))
                    if not isinstance(dress, dict) or not dress.get("model") or len(row["offset"]) != 3:
                        continue
                    key = (int(row.get("id") or 0), self.mesh_of(dress["model"]))
                    self._offsets.setdefault(key, np.asarray(row["offset"], float))
            return self._offsets


def apply_bind_offsets(library, items, worn_paths) -> list:
    """
    The items with every socketed hat / brooch moved by the game's offset for the worn hairstyle or outfit
    (worn_paths: their mesh or .gim paths). Items without an offset are returned as they are.
    """
    if not any(item.get("socket_param") for item in items):
        return items
    sockets = for_library(library)
    offsets = sockets.bind_offsets()
    worn = [sockets.mesh_of(path) for path in worn_paths if path]
    output = []
    for item in items:
        param = item.get("socket_param") or 0
        offset = next((offsets[(param, mesh)] for mesh in worn if (param, mesh) in offsets), None) if param else None
        rest = sockets.rest(item.get("socket_sex", "male")).get(item.get("socket_bone")) if offset is not None else None
        if offset is None or rest is None:
            output.append(item)
            continue
        shift = offset @ rest[:3, :3]  # bone axes -> character space (row vectors)
        moved = dict(item, mesh=_shifted(item["mesh"], shift))
        for holder, key in ((moved, "socket_offset"), (dict(moved.get("attach") or {}), "offset")):
            if holder.get(key) is not None:  # where it hangs on the bone moves the same (a nested piece's clip)
                matrix = np.asarray(holder[key], float).copy()
                matrix[3, :3] += offset
                holder[key] = matrix
                if key == "offset":
                    moved["attach"] = holder
        output.append(moved)
    return output


SNAP_REACH = 0.15  # model units: how far beside a brooch's back the clothes count as under it
SNAP_LIMIT = 1.0  # a brooch is not moved further than this (clothes far away are not what it sits on)
SNAP_SUNK = 0.25  # surfaces this far in front of its back still count as under it (it sank in); arms further out don't
_SNAPS: dict = Bounded(17)  # (pieces, clothes, clip): the snapped pieces, kept while the same ones are shown


def snap_brooches(library, items, clip=None, times: int = 4) -> list:
    """
    The items with every socketed brooch pushed along the chest's forward until it rests on the clothes. Matched by eye,
    not read from the files.
    """
    sockets = for_library(library)
    pins = [item for item in items if item.get("socket_bone") and "\\brooch\\" in str(item.get("path") or "").lower()
            and item.get("socket_offset") is not None]
    if not pins:
        return items
    clothes = [
        item for item in items
        if not item.get("socket_bone") and not item.get("attach") and item.get("mesh") is not None
        and (item.get("body_piece") or any(f"\\{kind}\\" in str(item.get("path") or "").lower()
                                           for kind in ("clothes", "body")))
    ]
    if not clothes:
        return items
    output = list(items)
    for pin in pins:
        group = [n for n, item in enumerate(output) if item.get("socket_bone") == pin["socket_bone"]
                 and "\\brooch\\" in str(item.get("path") or (item.get("attach") or {}).get("gim") or "").lower()]
        key = (tuple(id(output[n]["mesh"]) for n in group), tuple(id(item["mesh"]) for item in clothes), id(clip))
        kept = _SNAPS.get(key)
        if kept is None:
            try:
                local = _snap_shift(sockets, pin, clothes, clip, times)
            except Exception:  # a piece it can't measure stays where the files put it
                local = None
            moved = [_moved_on_bone(sockets, output[n], local) if local is not None else output[n] for n in group]
            kept = _SNAPS[key] = (moved, [output[n] for n in group], clothes, clip)  # the inputs keep the ids valid
        for n, item in zip(group, kept[0]):
            output[n] = item
    return output


def _snap_shift(sockets, pin, clothes, clip, times):
    """The move (socket bone axes) that rests the brooch on the clothes; None when nothing is under it."""
    sex = pin.get("socket_sex", "female")
    bone = pin["socket_bone"]
    rest = np.asarray(sockets.rest(sex)[bone], float)
    offset = np.asarray(pin["socket_offset"], float)
    axis_local = np.array([0.0, 0.0, 1.0])  # the chest's forward, in the spine bone's axes (the socket's tilts up)
    positions = np.asarray(pin["mesh"].position, float)
    moments = [None] if clip is None else [clip.duration * k / max(times, 1) for k in range(max(times, 1))]
    gaps = []
    for moment in moments:
        if moment is None:
            to_world = np.eye(4)
        else:
            names = list(clip.bone_names)
            if bone not in names:
                return None
            # column vectors: the brooch rides its bone rigidly
            to_world = clip.world_matrices(moment)[names.index(bone)] @ np.linalg.inv(rest.T)
        pin_world = (np.c_[positions, np.ones(len(positions))] @ to_world.T)[:, :3]
        axis = (to_world[:3, :3] @ (axis_local @ rest[:3, :3]))
        axis /= max(float(np.linalg.norm(axis)), 1e-9)
        surface = np.concatenate([_posed_points(item["mesh"], clip, moment, pin_world) for item in clothes])
        if not len(surface):
            continue
        depth = pin_world @ axis
        back = pin_world[depth <= np.quantile(depth, 0.15)]
        best = None
        sideways = surface - np.outer(surface @ axis, axis)
        for point in back:
            across = np.linalg.norm(sideways - (point - (point @ axis) * axis), axis=1)
            depths = surface[across < SNAP_REACH] @ axis
            depths = depths[depths < point @ axis + SNAP_SUNK]  # not the hands and arms in front of it
            if len(depths):
                gap = float(point @ axis - depths.max())
                best = gap if best is None else min(best, gap)
        if best is not None:
            gaps.append(best)
    if not gaps:
        return None
    gap = min(gaps)
    if abs(gap) > SNAP_LIMIT:
        return None
    return -gap * axis_local


def _posed_points(mesh, clip, moment, near, reach: float = 1.5) -> np.ndarray:
    """The mesh's points within reach of the near points, skinned to the clip at a moment (rest without one)."""
    points = np.asarray(mesh.position, float)
    if not len(points):
        return np.zeros((0, 3))
    if clip is None or moment is None:
        low, high = near.min(0) - reach, near.max(0) + reach
        return points[np.all((points >= low) & (points <= high), axis=1)]
    names = list(clip.bone_names)
    own = list(mesh.bone_name or [])
    binds = getattr(mesh, "skin_bind", None) or mesh.bone_matrix
    if not own or not binds or not mesh.vertex_bone:
        return np.zeros((0, 3))
    world = clip.world_matrices(moment)
    skins = np.tile(np.eye(4), (len(own), 1, 1))
    for number, name in enumerate(own):
        if name in names:
            bind = np.asarray(binds[number], float).T
            if abs(np.linalg.det(bind)) > 1e-12:
                skins[number] = world[names.index(name)] @ np.linalg.inv(bind)
    joints = np.asarray(mesh.vertex_bone, int)[:, :4]
    weights = np.asarray(mesh.vertex_weight, float)[:, :4]
    joints = np.where((joints >= 0) & (joints < len(own)), joints, 0)
    homogeneous = np.c_[points, np.ones(len(points))]
    posed = np.einsum("nk,nkij,nj->ni", weights, skins[joints], homogeneous)[:, :3]
    low, high = near.min(0) - reach, near.max(0) + reach
    return posed[np.all((posed >= low) & (posed <= high), axis=1)]


def _moved_on_bone(sockets, item, local) -> dict:
    """A placed piece moved by local (its socket bone's axes), with where it hangs on the bone."""
    sex = item.get("socket_sex", "female")
    rest = np.asarray(sockets.rest(sex)[item["socket_bone"]], float)
    moved = dict(item, mesh=_shifted(item["mesh"], local @ rest[:3, :3]))
    if moved.get("socket_offset") is not None:
        matrix = np.asarray(moved["socket_offset"], float).copy()
        matrix[3, :3] += local
        moved["socket_offset"] = matrix
    if moved.get("attach") and moved["attach"].get("offset") is not None:
        attach = dict(moved["attach"])
        matrix = np.asarray(attach["offset"], float).copy()
        matrix[3, :3] += local
        attach["offset"] = matrix
        moved["attach"] = attach
    return moved


def _shifted(mesh, shift: np.ndarray):
    """A copy of a placed piece moved by shift, its own bones with it (the socket's bone, last, stays)."""
    moved = copy.copy(mesh)
    moved.position = [tuple(p) for p in np.asarray(mesh.position, float) + shift]
    matrices = [np.asarray(m, float).copy() for m in (mesh.bone_matrix or [])]
    for matrix in matrices[:-1]:
        matrix[3, :3] += shift
    moved.bone_matrix = [m.astype(np.float32) for m in matrices]
    return moved


def _place(mesh, place: np.ndarray, bone: str, bone_rest: np.ndarray, tag: str):
    """A copy of the mesh moved by `place`, its own bones renamed and hung under the socket's bone."""
    shaped = copy.copy(mesh)
    count = len(mesh.position)
    positions = np.c_[np.asarray(mesh.position, float), np.ones(count)] @ place
    shaped.position = [tuple(p) for p in positions[:, :3]]
    linear = place[:3, :3]
    if mesh.normal and len(mesh.normal) == count:
        normals = np.asarray(mesh.normal, float) @ np.linalg.inv(linear).T
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
        shaped.normal = [tuple(n) for n in normals]
    if np.linalg.det(linear) < 0:  # a mirrored socket (the right ear): keep faces outward
        shaped.face = [(a, c, b) for a, b, c in mesh.face]
    own = list(mesh.bone_name or [])
    names = [f"{tag}_{bone_key(n)}" for n in own] + [bone]
    parents = [(p if 0 <= p < len(own) else len(own)) for p in (mesh.bone_parent or [-1] * len(own))] + [-1]
    binds = [np.asarray(m, float) @ place for m in (mesh.bone_matrix or [])] + [bone_rest]
    shaped.bone_name = names
    shaped.bone_parent = parents
    shaped.bone_matrix = [m.astype(np.float32) for m in binds]
    if own and mesh.vertex_bone and len(mesh.vertex_bone) == count:
        shaped.vertex_bone = [tuple(b) for b in mesh.vertex_bone]
        shaped.vertex_weight = [tuple(w) for w in mesh.vertex_weight]
    else:  # an unskinned piece: all of it on the socket's bone
        shaped.vertex_bone = [(len(own), 0, 0, 0)] * count
        shaped.vertex_weight = [(1.0, 0.0, 0.0, 0.0)] * count
    try:
        shaped.bone_count = len(names)
        shaped.bone_exist = 1
    except AttributeError:
        pass
    return shaped


class PathClip:
    """
    A prop's clip carried along the effect node that shows it. part: the effect's MeshPart (at(age) -> matrix, None:
    prop hidden); starts: cue times in the character clip of duration length. Plays once per loop of the clip.
    """

    def __init__(self, prop, part, starts, length: float):
        self.prop, self.part = prop, part
        self.starts = sorted(float(t) for t in starts) or [0.0]
        self.length = max(float(length or 0.0), 1e-3)
        self.bone_names, self.parents = prop.bone_names, prop.parents
        self.duration = getattr(prop, "duration", self.length)
        self.name = getattr(prop, "name", "")

    def carried(self, time: float) -> np.ndarray:
        """The column-vector matrix the effect node puts the prop at (all zeros: hidden)."""
        loop = time % self.length
        begun = [t for t in self.starts if t <= loop]
        matrix = self.part.at(loop - begun[-1]) if begun else None
        return np.zeros((4, 4)) if matrix is None else np.asarray(matrix, float).T

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        world = self.carried(time) @ self.prop.world_matrices(time)
        return world if root is None else np.asarray(root, float) @ world


def socket_matrix(socket, fallback=None):
    """
    A .gim socket's MatrixToBone ("[a, b, ...]": 16 numbers, row vectors) as a 4x4 matrix; fallback when it is
    missing or can't be read.
    """
    values = [v for v in (socket.get("MatrixToBone") or "").strip("[] ").split(",") if v.strip()]
    try:
        return np.asarray([float(v) for v in values], float).reshape(4, 4)
    except ValueError:
        return fallback


def keeps_size(socket) -> bool:
    """Whether what a socket carries takes its bone's size (BindType: 1 place, 2 turn, 4 size)."""
    try:
        return bool(int(socket.get("BindType") or 7) & 4)
    except ValueError:
        return True


def unscaled(matrix: np.ndarray) -> np.ndarray:
    """A 4x4 column-vector matrix with its axes made unit long: its place and turn alone."""
    result = np.array(matrix, float)
    result[:3, :3] /= np.maximum(np.linalg.norm(result[:3, :3], axis=0), 1e-12)
    return result


class HandHeldClip:
    """
    A prop's AttachedClip following the wearer's hands, for bodies other than the one its clip was made for. Against
    reference (the prop on that body) it moves by how far the hands are from those, each counted by how near it is; past
    FAR, not at all.
    """

    NEAR, FAR = 2.5, 4.0
    # the bones a prop is held by or worn on: the hands and the head
    HANDS = ("bip001_l_hand", "bip001_r_hand", "bip001_head")

    def __init__(self, attached: "AttachedClip", reference: "AttachedClip", size: float = 1.0):
        """size: the wearer's height against the clip's (the reference is played at that size too)."""
        self.attached, self.reference, self.size = attached, reference, float(size)
        self.name, self.duration = attached.name, attached.duration
        self.bone_names, self.parents = attached.bone_names, attached.parents
        self.own = len(attached.prop.bone_names)
        names = [bone_key(n) for n in attached.character.bone_names]
        ref_names = [bone_key(n) for n in reference.character.bone_names]
        self.hands = [(names.index(h), ref_names.index(h)) for h in self.HANDS if h in names and h in ref_names]
        self.motion = (attached.motion, reference.motion, self.size)
        self._last = None
        self._corrections: dict[int, np.ndarray] = {}

    def gap(self, time: float) -> np.ndarray:
        """How far the prop moves at time: the hands' moves, weighted by their nearness in the reference."""
        if not self.hands or not self.own:
            return np.zeros(3)
        bones = self.reference.world_matrices(time)[: self.own, :3, 3]
        own_world = self.attached.character.world_matrices(time)
        ref_world = self.reference.character.world_matrices(time)
        moves, distances = [], []
        for own_hand, ref_hand in self.hands:
            at = ref_world[ref_hand][:3, 3]
            distances.append(np.linalg.norm(bones - at, axis=1).min())
            moves.append(own_world[own_hand][:3, 3] - at)
        distances = np.maximum(np.asarray(distances), 1e-3)
        weights = (distances.min() / distances) ** 8
        weights /= weights.sum()
        reach = np.clip((self.FAR - distances.min() / self.size) / (self.FAR - self.NEAR), 0.0, 1.0)
        return reach * (weights[:, None] * np.asarray(moves)).sum(axis=0)

    RATE = 60.0  # corrections kept per second of the clip: the reference body is played once, not every frame

    def _correction(self, step: int) -> np.ndarray:
        """How far each prop bone moves at step / RATE: to where the reference holds it, plus the hands' gap."""
        found = self._corrections.get(step)
        if found is None:
            time = step / self.RATE
            held = self.reference.world_matrices(time)[: self.own, :3, 3]
            shown = self.attached.world_matrices(time)[: self.own, :3, 3]
            found = self._corrections[step] = held + self.gap(time) - shown
        return found

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        """As Clip.world_matrices (the last result is kept the same way); don't modify the returned array."""
        last = self._last
        if last is None or last[0] != time:
            world = np.array(self.attached.world_matrices(time), copy=True)
            at = max(0.0, float(time))
            looped = getattr(self.attached.character, "loop", True) and (self.duration or 0) > 0
            at = (at % self.duration if looped else at) * self.RATE
            step = int(at)
            blend = at - step
            correction = self._correction(step) * (1.0 - blend) + self._correction(step + 1) * blend
            world[: self.own, :3, 3] += correction
            last = self._last = (time, world)
        return last[1] if root is None else np.asarray(root, float) @ last[1]


class AttachedClip:
    """
    A prop's own clip (the doll of idle_276_sylg, the rose sword of idle_298_fnlg) played on its socket: its bones,
    named as _place names them, move by the prop's clip under the character clip's socket bone.
    """

    def __init__(self, character, prop, bone: str, offset: np.ndarray, tag: str):
        self.character, self.prop = character, prop
        self.name = getattr(character, "name", "")
        self.socket = list(character.bone_names).index(bone)
        self.offset = np.asarray(offset, float).T  # row-vector -> column-vector
        own = len(prop.bone_names)
        self.bone_names = [f"{tag}_{bone_key(n)}" for n in prop.bone_names] + [bone]
        self.parents = [(p if 0 <= p < own else own) for p in prop.parents] + [-1]
        self.duration = character.duration
        # Clips with equal ones move alike, only their bones' names differ (an effect's copies of one cape)
        self.motion = (id(character), id(prop), self.socket, self.offset.tobytes())
        self._last = None

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        """As Clip.world_matrices (the last result is kept the same way); don't modify the returned array."""
        last = self._last
        if last is None or last[0] != time:
            socket = self.character.world_matrices(time)[self.socket]
            world = np.concatenate([socket @ self.offset @ self.prop.world_matrices(time), socket[None]])
            last = self._last = (time, world)
        return last[1] if root is None else np.asarray(root, float) @ last[1]
