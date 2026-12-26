"""
The Creator window's effects: those of the worn pieces and the playing pose, placed on the character's sockets in step
with the clip, and the pose effects' export. A mixin of FaceMakeupDialog, which holds the state.
"""

from __future__ import annotations

import copy
import os

import numpy as np
from PySide6 import QtCore, QtWidgets

from core.caches import cache_of
from core.language import tr
from core.logger import get_logger
from core.mesh_converter.moved_clip import worn_name


def _loop_length(playing) -> float:
    """How long a piece's clip takes to come round: its own animation's length, else the character clip's."""
    own = getattr(getattr(playing, "attached", playing), "prop", None)
    return max(float(getattr(own, "duration", 0.0) or getattr(playing, "duration", 0.0) or 0.0), 1e-3)


def _on_body(item) -> bool:
    """Whether a shown piece is the character, or worn or carried on its body; not a pet, an owl or a prop beside it."""
    attach = item.get("attach") or {}
    if item.get("owl") or item.get("pet"):
        return False
    if attach.get("parent") is not None:
        return _on_body(attach["parent"])
    return not attach or str(attach.get("bone") or "").lower() not in ("", "biped")


def _fade_of(parts):
    """fade(time) of a SceneObject: parts are ([(start in the clip, ShaderControl)], the clip's length) pairs."""

    def fade(time):
        opacity, dissolve, playing = 1.0, None, False
        for controls, length in parts:
            for at, control in controls:
                look = control.look(time % length - at)
                if look is not None:
                    playing, opacity, dissolve = True, opacity * look[0], look[1] or dissolve
        return (opacity, dissolve) if playing else None

    return fade


def _skinned(library, gim, clip_name, mesh, corners):
    """age -> (positions, normals) of a model's corners as its own clip moves them, or None without one."""
    from core.npk.accessory_sockets import bone_key
    from gui.widgets.face_makeup_data import prop_clip
    from gui.widgets.scene_render import SceneObject

    clip = prop_clip(library, gim, clip_name) if clip_name else None
    if clip is None:
        return None
    spelled = {bone_key(name): name for name in clip.bone_names}  # "bip001 head", bip001_head in the mesh (a wolf's)
    mesh = copy.copy(mesh)
    mesh.bone_name = [spelled.get(bone_key(name), name) for name in mesh.bone_name or []]
    model = SceneObject(gim, mesh)
    if not model.set_animation(clip):
        return None

    def skinned(age):
        data = model.pose(age, False)[corners, :6].astype(float)
        data[:, (0, 3)] *= -1  # out of the viewer's mirrored space
        return data[:, :3], data[:, 3:]

    return skinned


class CreatorEffects:
    """The effect half of FaceMakeupDialog (see the module's notes)."""

    def _update_effects(self, clip, items=()):
        """
        The effects the game's wardrobe mirror shows: the pose's cues and those the shown pieces keep on their
        sockets. The outfit's changzhu (lasting) effect is left out: the game shows it only in the world.
        """
        pose = (self._emote_sex(), self.pose_clip_name()) if clip is not None and self.pose_clip_name() else None
        bound = self._bound_effects(items, clip) if clip is not None else []
        bound_key = tuple((gim, name, sfx, id(playing), cue) for gim, name, sfx, _b, _m, playing, _tag, cue in bound)
        self._update_fades(clip, items, bound)
        hung = self._attachment_effects() if clip is not None else []
        shown = getattr(self, "_effect_shown", None)  # (clip, pose, bound_key, hung)
        if shown is not None and shown[0] is clip and shown[1:] == (pose, bound_key, tuple(hung)):
            return
        now = self.view3d.animation_time()
        instances = []
        if pose is not None:
            try:
                instances.extend(self._pose_effect_instances(pose[0], pose[1], clip, now))
            except Exception:
                get_logger().exception("Could not show the effects of %s", pose[1])
        starts = cache_of(self, "_bound_starts")  # a piece's effect plays on while it is shown
        for gim, name, sfx, bone, matrix, playing, tag, cue in bound:
            begun = starts.setdefault((gim, name, sfx, cue), now)
            try:
                sized = (gim, name) not in cache_of(self, "_unsized_sockets")
                place = self._bound_place(playing, bone, matrix, tag, sized)
                clocks = [(begun, None)] if cue is None else self._cue_clocks(sfx, *cue, _loop_length(playing), begun)
                for first, clock in clocks if place is not None else ():
                    instances.append(self._effect_instance(sfx, None, self._sex(), playing, first, clock, place))
            except Exception:
                get_logger().exception("Could not show the effect %s of %s", sfx, gim)
        for number, sfx, socket in hung:
            begun = starts.setdefault(("attachment", number, pose), now)
            try:
                instances.append(self._effect_instance(sfx, socket, self._emote_sex(), clip, begun))
            except Exception:
                get_logger().exception("Could not show the effect %s of attachment %s", sfx, number)
        alive = {(gim, name, sfx, cue) for gim, name, sfx, *_rest, cue in bound}
        alive |= {("attachment", number, pose) for number, _sfx, _socket in hung}
        for key in [key for key in starts if key not in alive]:
            del starts[key]
        self._effect_shown = (clip, pose, bound_key, tuple(hung))
        self.view3d.set_effects([one for one in instances if one is not None])

    def _update_fades(self, clip, items, bound):
        """
        What effects do to a whole piece (sfx_effects.ShaderControl): the pose's cues to the character and all on its
        body (A Garden in Song), a piece's own cues to the piece (Rare Antiquities' bottle).
        """
        sex, pose = self._emote_sex(), self.pose_clip_name() if clip is not None else None
        body = []  # (start in the clip, control)
        for cue in self._cues(sex, pose) if pose and "+" not in pose else ():
            if cue["spark"] != "Stop":
                body += [(at, control) for control in self._shader_controls(cue["file"]) for at in cue["at"]]
        for obj, item in zip(self.objects3d, items):
            attach = item.get("attach") or {}
            gim = str(attach.get("gim") or item.get("path") or "")
            gim = gim[:-5] + ".gim" if gim.lower().endswith(".mesh") else gim
            own, playing = [], None
            for name, _socket, sfx, _bone, _matrix, moved, tag, cue in bound:
                if name == gim and tag == attach.get("tag") and cue is not None:
                    playing = moved
                    own += [(at, control) for control in self._shader_controls(sfx) for at in cue[0]]
            parts = [(body, _loop_length(clip))] if body and _on_body(item) else []
            parts += [(own, _loop_length(playing))] if own else []
            obj.fade = _fade_of(parts) if parts else None
            obj.dissolve_picture = next((c.picture for some, _length in parts for _at, c in some if c.picture), None)

    def _shader_controls(self, sfx) -> list:
        from core.npk import sfx_effects

        cache = cache_of(self, "_shader_controls_cache")
        if sfx not in cache:
            cache[sfx] = sfx_effects.shader_controls(self._read_bytes, sfx)
        return cache[sfx]

    def _attachment_effects(self) -> list:
        """The attachment effects of the pose shown (_attachment_rows), but not those that are only models."""
        return [row for row in self._attachment_rows(self.pose_clip_name()) if not self._effect_models(row[1])]

    def _pose_effect_instances(self, sex, name, clip, now) -> list:
        """
        The effects a pose's cues start (the rig's Triggers), each from its cue's time: an endless one plays on, the
        others again each time round the clip; a Stop cue ends one until its start. The owl's preview has none.
        """
        if "+" in name:
            return []
        cues = self._cues(sex, name)
        length = max(float(getattr(clip, "duration", 0.0) or 0.0), 1e-3)

        instances = []
        for cue in cues:
            if cue["spark"] == "Stop":
                continue
            stops = [t for other in cues if other["spark"] == "Stop" and other["file"] == cue["file"]
                     and other["socket"] == cue["socket"] for t in other["at"]]
            for first, clock in self._cue_clocks(cue["file"], cue["at"], stops, length, now):
                instance = self._effect_instance(cue["file"], cue["socket"], sex, clip, first, clock)
                if instance is not None:
                    instances.append(instance)
        return instances

    def _cue_clocks(self, sfx, starts, stops, length, now) -> list:
        """
        [(first time, clock)] of an effect cued at starts (seconds into a clip length long), ended at stops: an
        endless one plays on from the first time its cue is reached, the others again each time round the clip.
        """
        from core.npk import sfx_particles

        endless = sfx_particles.effect_endless(self._read_bytes, sfx)
        found = []
        for at in starts:
            stop = min((t for t in stops if t > at), default=None)
            first = now + (at - now) % length  # the first time the clip reaches the cue

            def clock(time, at=at, stop=stop, first=first):
                loop = time % length
                if stop is not None:
                    return loop - at if at <= loop < stop else None
                if endless:
                    return time - first if time >= first else None
                return loop - at if loop >= at else None

            found.append((first, clock))
        return found

    def _bound_effects(self, items, clip) -> list:
        """
        The effects the shown pieces keep on their sockets (MustShow and a bound .sfx), and those their own Triggers
        start in the playing clip, at the event's time in the piece's own animation or from the clip's start.
        [(gim, socket, sfx, bone or "", 4x4 column-vector matrix to the bone, the piece's clip, the piece's tag,
        (start times, stop times) or None: always on)]
        """
        import xml.etree.ElementTree as ET
        from core.npk import accessory_sockets
        from core.npk.pose_effects import piece_event_times

        cache = cache_of(self, "_bound_sockets")
        triggered = cache_of(self, "_piece_triggers")
        unsized = cache_of(self, "_unsized_sockets")  # {(gim, socket): True} of those that leave out their bone's size
        clip_name = (self.pose_clip_name() or "").lower()
        found = []
        for item in items:
            attach = item.get("attach") or {}
            gim = str(attach.get("gim") or item.get("path") or "")
            if gim.lower().endswith(".mesh"):
                gim = gim[:-5] + ".gim"
            if not gim.lower().endswith(".gim"):
                continue
            if gim not in cache:
                sockets = []
                hit = self.library.index.read(gim)
                try:
                    root = ET.fromstring(hit[0]) if hit is not None else None
                except ET.ParseError:
                    root = None
                table = root.find("Sockets") if root is not None else None
                places = {}
                for socket in table if table is not None else []:
                    matrix = accessory_sockets.socket_matrix(socket, np.eye(4)).T
                    places[socket.get("Name") or ""] = (socket.get("BoneName") or "", matrix)
                    if not accessory_sockets.keeps_size(socket):
                        unsized[(gim, socket.get("Name") or "")] = True
                    if socket.get("MustShow") not in ("true", "1"):
                        continue  # shown only when a clip's trigger asks for it
                    for bound in socket.iter("Object"):
                        sfx = (bound.get("Name") or "").replace("/", "\\")
                        if sfx.lower().endswith(".sfx"):
                            sockets.append((socket.get("Name") or "", sfx, socket.get("BoneName") or "", matrix))
                cues = {}
                actions = root.find("Triggers") if root is not None else None
                for action in actions if actions is not None else []:
                    timed = {}  # (socket, sfx) -> [start times, stop times]
                    times = None
                    for step in action:
                        for trigger in step.iter("trigger"):
                            sfx = (trigger.get("ObjectFileName") or "").replace("/", "\\")
                            name = trigger.get("SocketName") or ""
                            if (
                                trigger.get("Type") != "2"
                                or not sfx.lower().endswith(".sfx")
                                or trigger.get("EnableInGame") == "false"
                                or name not in places
                            ):
                                continue
                            if times is None:
                                times = piece_event_times(self._read_bytes, gim, root, action.tag)
                            stop = trigger.get("Spark") == "Stop"
                            at = times.get(step.tag) or ([] if stop else [0.0])
                            timed.setdefault((name, sfx), [set(), set()])[stop].update(at)
                    cues[action.tag.lower()] = [
                        (name, sfx) + places[name] + ((tuple(sorted(begin)), tuple(sorted(end))),)
                        for (name, sfx), (begin, end) in timed.items() if begin
                    ]
                if len(cache) > 64:
                    cache.clear()
                    triggered.clear()
                cache[gim], triggered[gim] = sockets, cues
            own_clip = str(attach.get("clip") or clip_name).lower()  # a piece playing its own idle: its cues
            always = {entry[:2] for entry in cache[gim]}
            shown = [entry + (None,) for entry in cache[gim]]
            shown += [cue for cue in triggered.get(gim, {}).get(own_clip, []) if cue[:2] not in always]
            if shown:
                playing = self._item_clip(item, clip)
                hung = item.get("socket_offset") if item.get("socket_bone") else None
                for name, sfx, bone, matrix, cue in shown:
                    if hung is not None and not bone:  # a brooch's model space is where it hangs on its bone
                        bone, matrix = item["socket_bone"], np.asarray(hung, float).T @ matrix
                    found.append((gim, name, sfx, bone, matrix, playing, attach.get("tag"), cue))
        return found

    def _bound_place(self, playing, bone, matrix, tag, sized=True):
        """
        place(time) for an effect on a piece's own socket: on its bone as the piece's clip moves it (None: the bone
        isn't in the clip); a socket without a bone sits in the model's space. sized False: it leaves out the bone's
        size.
        """
        from core.npk.accessory_sockets import bone_key, unscaled
        from gui.widgets.scene_render import MIRROR

        names = list(getattr(playing, "bone_names", ()) or ())
        index = None
        if bone:
            for candidate in ((f"{tag}_{bone_key(bone)}",) if tag else ()) + (bone, bone_key(bone)):
                if candidate in names:
                    index = names.index(candidate)
                    break
            if index is None:
                return None
        to_view = (self.objects3d[0].matrix if self.objects3d else np.eye(4)) @ MIRROR
        height = getattr(getattr(self, "_size_deformer", lambda: None)(), "height", 1.0)
        tall = np.diag([height, height, height, 1.0])
        if index is None:
            to_view = to_view @ tall
            return lambda time: to_view @ matrix
        if not sized:
            return lambda time: to_view @ unscaled(playing.world_matrices(time)[index] @ matrix) @ tall
        return lambda time: to_view @ playing.world_matrices(time)[index] @ matrix

    def _effect_instance(self, path, socket, sex, clip, start, clock=None, place=None):
        """
        An effect's particles on a socket of the character, moving with the clip, or where place(time) puts it
        (None: nothing to show).
        """
        from core.npk import accessory_sockets, sfx_particles
        from gui.widgets import effect_render
        from gui.widgets.scene_render import MIRROR, decode_image_bytes, pil_to_qimage

        read = self._read_bytes
        cache = cache_of(self, "_effect_cache", 9)
        if path not in cache:
            emitters, keys, images = sfx_particles.read_emitters(read, path), [], {}
            for emitter in emitters:
                picture, key = sfx_particles.load_frames(read, emitter), None
                data = read(picture) if picture else None
                if data:
                    try:
                        image = decode_image_bytes(data).convert("RGBA")
                    except Exception:
                        image = None
                    if image is not None:
                        sfx_particles.normalise_frames(emitter, *image.size)
                        key = f"effect|{picture.lower()}"
                        images[key] = pil_to_qimage(image)
                keys.append(key)
            pairs = [(emitter, key) for emitter, key in zip(emitters, keys) if key is not None]  # no picture: none
            pairs += self._effect_meshes(read, path, images)
            emitters, keys = [emitter for emitter, _key in pairs], [key for _emitter, key in pairs]
            cache[path] = (emitters, keys, images)
        emitters, keys, images = cache[path]
        if not emitters:
            return None
        if place is None:
            sockets, own = accessory_sockets.for_library(self.library), self._sex()
            if socket not in sockets.sockets(sex):
                sex = own  # a worn piece's, which only the wearer's rig has
            bone, offset = sockets.sockets(sex).get(socket, (None, None))
            if bone is not None and sex != own:
                bone = worn_name(bone, sockets.rest(own))
            if bone not in clip.bone_names:
                return None
            index, offset = list(clip.bone_names).index(bone), np.asarray(offset, float).T
            to_view = (self.objects3d[0].matrix if self.objects3d else np.eye(4)) @ MIRROR

            def place(time):
                return to_view @ clip.world_matrices(time)[index] @ offset

        for key, image in images.items():
            self.view3d.set_texture(key, image, key.split("|", 1)[1])
        return effect_render.EffectInstance(emitters, keys, place, path.rsplit("\\", 1)[-1], start, clock)

    def _effect_meshes(self, read, path, images) -> list:
        """
        [(MeshEmitter, texture key)] of an effect's mesh parts, each with the picture the effect gives it, else its
        model's; parts without one are left out, shaded ones bring all their shader's pictures. images gets the
        pictures.
        """
        from core.npk import effect_shading, sfx_effects, sfx_particles
        from core.npk.stage_export import StageLoader
        from gui.widgets.effect_render import MESH_KEY
        from gui.widgets.scene_render import decode_image_bytes, pil_to_qimage

        loader, keys = StageLoader(self.library.index), {}

        def picture_of(path, whole=False):
            """
            A picture's image; a .spr sheet gives its first frame, or its whole sheet when whole (the
            sequence shaders step through its cells themselves).
            """
            data = read(path)
            if not data:
                return None
            if not path.lower().endswith(".spr"):
                return decode_image_bytes(data).convert("RGBA")
            sheet, frames = sfx_particles.sprite_frames(data.decode("utf8", "replace"))
            found = sfx_particles.sheet_picture(read, path, sheet) if frames else None
            if not found:
                return None
            image = decode_image_bytes(read(found)).convert("RGBA")
            x0, y0, x1, y1 = (int(round(v)) for v in frames[0])
            return image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 and not whole else image

        def load(picture, whole=False):
            key = f"{MESH_KEY}{picture.lower()}" if picture else None
            if key is not None and key not in images:
                image = picture_of(picture, whole)
                images[key] = pil_to_qimage(image) if image is not None else None
            return key if key is not None and images[key] is not None else None

        def make(part):
            pose = getattr(self, "pose_clip_name", lambda: None)()
            as_prop, clip_name = sfx_effects.model_clip(read, part.gim, part.anim, pose)
            if as_prop and (clip_name == (pose or "").lower() or not sfx_particles.copied_model(read, path, part.gim)):
                return None  # it moves as a prop of the pose (_effect_props)
            try:
                model = loader.model(part.gim)
                if not model or model[0].face is None or not len(model[0].face):
                    return None
                mesh, slots = model
                sfx_effects.follow_material(part, slots[0].get("mode") if slots else None)
                shading = effect_shading.for_part(read, part)
                if shading is None and effect_shading.unshown(read, part.gim):
                    return None  # a shader that can't be drawn plain (effect_shading.UNSHOWN)
                if shading is not None:
                    whole = shading.kind in (effect_shading.SEQUENCE, effect_shading.SEQUENCE_NOISE)
                    shading.textures = [(path if load(path, whole) else None, repeats)
                                        for path, repeats in shading.textures]
                    shading.opacity = max(0.0, min(1.0, (slots[0].get("alpha_val", 255) if slots else 255) / 255.0))
                    for name, path_of in shading.wobble_textures.items():
                        image = picture_of(path_of)
                        if image is not None:
                            shading.wobble_pictures[name] = effect_shading.red_of(image)
                    picture = shading.textures[0][0]
                else:
                    picture = part.texture or next((s.get("texture") for s in slots if s.get("texture")), None)
                key = load(picture)
                if key is None and shading is None:
                    return None  # a shaded part without a main picture draws on white (Frosted Plumes' branch)
                positions = np.asarray(mesh.position, float).reshape(-1, 3)
                corners = np.asarray(mesh.face, int).reshape(-1)
                uvs = np.asarray(mesh.uv, float).reshape(-1, 2) if mesh.uv else np.zeros((0, 2))
                if len(uvs) != len(positions):
                    uvs = np.zeros((len(positions), 2))
                skinned = _skinned(self.library, part.gim, clip_name, mesh, corners)
                if skinned is not None:
                    made = sfx_effects.SkinnedMeshEmitter(part, skinned, uvs[corners], shading)
                else:
                    normals = np.asarray(mesh.normal, float).reshape(-1, 3) if mesh.normal else None
                    normals = normals[corners] if normals is not None and len(normals) == len(positions) else None
                    made = sfx_effects.MeshEmitter(part, positions[corners], uvs[corners], shading, normals)
                made.one_sided = shading is not None and bool(slots) and str(slots[0].get("cull")) == "2"
                keys[id(made)] = key
                return made
            except Exception:
                get_logger().exception("Could not read the mesh %s of %s", part.gim, path)
                return None

        found = sfx_particles.read_meshes(read, path, make)
        for key in [key for key, image in images.items() if image is None]:
            del images[key]

        def key_of(emitter):
            return keys[id(emitter)] if id(emitter) in keys else key_of(emitter.inner)

        return [(emitter, key_of(emitter)) for emitter in found]

    def _export_pose_effects(self):
        """The chosen pose's effect cues and the .sfx trees they use, as JSON (from PR 4 by Cindy-Master)."""
        import json

        from core.npk.pose_effects import pose_effects
        from gui.widgets.character_anim_export import _game_options, _index

        name = self.pose_clip_name()
        if not name:
            QtWidgets.QMessageBox.information(
                self, tr("Pose effects"), tr("Pick a pose first (or an outfit that has its own idle).")
            )
            return
        dest, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Save pose effect data"), f"{name.split('+', 1)[0]}.neox-vfx-source.json", "JSON (*.json)"
        )
        if not dest:
            return
        try:
            data = pose_effects(_index(self.game, _game_options()), self._emote_sex(), name.split("+"))
            payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            target = QtCore.QSaveFile(dest)
            if not target.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(target.errorString())
            if target.write(payload) != len(payload) or not target.commit():
                raise OSError(target.errorString())
        except (OSError, ValueError, SyntaxError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(self, tr("Pose effects"), str(exc))
            return
        self.show_toast(tr("Saved the pose effects successfully at") + "\n" + os.path.dirname(os.path.abspath(dest)))
