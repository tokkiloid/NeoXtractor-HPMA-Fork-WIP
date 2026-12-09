"""
The Creator window's effects: the glows, particles, trails and effect meshes of the worn pieces and the playing pose,
placed on the character's sockets and kept in step with the clip, and the pose effects' export. A mixin of
FaceMakeupDialog, which holds the state these use (view3d, objects3d, library, the pose lists).
"""

from __future__ import annotations

import ntpath
import os

import numpy as np
from PySide6 import QtCore, QtWidgets

from core.caches import cache_of
from core.language import tr
from core.logger import get_logger


class CreatorEffects:
    """The effect half of FaceMakeupDialog (see the module's notes)."""

    def _update_effects(self, clip, items=()):
        """
        The effects the game's wardrobe mirror shows: the pose's cues and the effects the shown pieces' own models
        keep on their sockets (_bound_effects). Not the outfit's changzhu effect, which only the world shows.
        """
        pose = (self._sex(), self.pose_clip_name()) if clip is not None and self.pose_clip_name() else None
        bound = self._bound_effects(items, clip) if clip is not None else []
        bound_key = tuple((gim, name, sfx, id(playing)) for gim, name, sfx, _bone, _matrix, playing, _tag in bound)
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
        for gim, name, sfx, bone, matrix, playing, tag in bound:
            begun = starts.setdefault((gim, name, sfx), now)
            try:
                place = self._bound_place(playing, bone, matrix, tag)
                if place is not None:
                    instances.append(self._effect_instance(sfx, None, self._sex(), playing, begun, place=place))
            except Exception:
                get_logger().exception("Could not show the effect %s of %s", sfx, gim)
        for number, sfx, socket in hung:
            begun = starts.setdefault(("attachment", number, pose), now)
            try:
                instances.append(self._effect_instance(sfx, socket, self._sex(), clip, begun))
            except Exception:
                get_logger().exception("Could not show the effect %s of attachment %s", sfx, number)
        alive = {(gim, name, sfx) for gim, name, sfx, *_rest in bound}
        alive |= {("attachment", number, pose) for number, _sfx, _socket in hung}
        for key in [key for key in starts if key not in alive]:
            del starts[key]
        self._effect_shown = (clip, pose, bound_key, tuple(hung))
        self.view3d.set_effects([one for one in instances if one is not None])

    def _attachment_effects(self) -> list:
        """The attachment effects of the pose shown (_attachment_rows), but not those that are only models."""
        return [row for row in self._attachment_rows(self.pose_clip_name()) if not self._effect_models(row[1])]

    def _pose_effect_instances(self, sex, name, clip, now) -> list:
        """
        The effects a pose's cues start (the rig's Triggers, as in the game): each from its cue's time in the clip; an
        endless one plays on from the first time its cue is reached, the others again each time round the clip, and
        a Stop cue ends one until its start comes round again. The owl's two-clip preview has none.
        """
        from core.npk import sfx_particles

        if "+" in name:
            return []
        cues = self._cues(sex, name)
        length = max(float(getattr(clip, "duration", 0.0) or 0.0), 1e-3)
        read = self._read_bytes

        instances = []
        for cue in cues:
            if cue["spark"] == "Stop":
                continue
            stops = sorted(t for other in cues if other["spark"] == "Stop" and other["file"] == cue["file"]
                           and other["socket"] == cue["socket"] for t in other["at"])
            endless = sfx_particles.effect_endless(read, cue["file"])
            for at in cue["at"]:
                stop = next((t for t in stops if t > at), None)
                first = now + (at - now) % length  # the first time the clip reaches the cue

                def clock(time, at=at, stop=stop, first=first, endless=endless):
                    loop = time % length
                    if stop is not None:
                        return loop - at if at <= loop < stop else None
                    if endless:
                        return time - first if time >= first else None
                    return loop - at if loop >= at else None

                instance = self._effect_instance(cue["file"], cue["socket"], sex, clip, first, clock)
                if instance is not None:
                    instances.append(instance)
        return instances

    def _bound_effects(self, items, clip) -> list:
        """
        The effects the shown pieces' own models keep on their sockets (.gim Sockets with MustShow and a bound .sfx),
        plus those the piece's own Triggers start in the playing clip (Type 2, on one of its sockets).
        [(gim, socket, sfx, bone or "", 4x4 column-vector matrix to the bone, the piece's clip, the piece's tag)]
        """
        import xml.etree.ElementTree as ET

        cache = cache_of(self, "_bound_sockets")
        triggered = cache_of(self, "_piece_triggers")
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
                    values = [v for v in (socket.get("MatrixToBone") or "").strip("[] ").split(",") if v.strip()]
                    try:
                        matrix = np.asarray([float(v) for v in values], float).reshape(4, 4).T
                    except ValueError:
                        matrix = np.eye(4)
                    places[socket.get("Name") or ""] = (socket.get("BoneName") or "", matrix)
                    if socket.get("MustShow") not in ("true", "1"):
                        continue  # shown only when a clip's trigger asks for it
                    for bound in socket.iter("Object"):
                        sfx = (bound.get("Name") or "").replace("/", "\\")
                        if sfx.lower().endswith(".sfx"):
                            sockets.append((socket.get("Name") or "", sfx, socket.get("BoneName") or "", matrix))
                cues = {}
                actions = root.find("Triggers") if root is not None else None
                for action in actions if actions is not None else []:
                    for trigger in action.iter("trigger"):
                        sfx = (trigger.get("ObjectFileName") or "").replace("/", "\\")
                        name = trigger.get("SocketName") or ""
                        if (
                            trigger.get("Type") != "2"
                            or not sfx.lower().endswith(".sfx")
                            or trigger.get("EnableInGame") == "false"
                            or trigger.get("Spark") == "Stop"
                            or name not in places
                        ):
                            continue
                        cues.setdefault(action.tag.lower(), []).append((name, sfx) + places[name])
                if len(cache) > 64:
                    cache.clear()
                    triggered.clear()
                cache[gim], triggered[gim] = sockets, cues
            own_clip = str(attach.get("clip") or clip_name).lower()  # a piece playing its own idle: its cues
            shown = cache[gim] + [cue for cue in triggered.get(gim, {}).get(own_clip, []) if cue not in cache[gim]]
            if shown:
                playing = self._item_clip(item, clip)
                hung = item.get("socket_offset") if item.get("socket_bone") else None
                for name, sfx, bone, matrix in shown:
                    if hung is not None and not bone:  # a brooch's model space is where it hangs on its bone
                        bone, matrix = item["socket_bone"], np.asarray(hung, float).T @ matrix
                    found.append((gim, name, sfx, bone, matrix, playing, attach.get("tag")))
        return found

    def _bound_place(self, playing, bone, matrix, tag):
        """place(time) for an effect on a piece's own socket: on its bone as the piece's clip moves it (None: the
        bone isn't in the clip); a socket without a bone sits in the model's space."""
        from core.npk.accessory_sockets import bone_key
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
        if index is None:
            return lambda time: to_view @ matrix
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
            table = accessory_sockets.for_library(self.library).sockets(sex)
            if socket not in table or table[socket][0] not in clip.bone_names:
                return None
            bone, offset = table[socket]
            index, offset = list(clip.bone_names).index(bone), np.asarray(offset, float).T
            to_view = (self.objects3d[0].matrix if self.objects3d else np.eye(4)) @ MIRROR

            def place(time):
                return to_view @ clip.world_matrices(time)[index] @ offset

        for key, image in images.items():
            self.view3d.set_texture(key, image, key.split("|", 1)[1])
        return effect_render.EffectInstance(emitters, keys, place, path.rsplit("\\", 1)[-1], start, clock)

    def _effect_meshes(self, read, path, images) -> list:
        """
        [(MeshEmitter, texture key)] of an effect's mesh parts (its rings, rays and ribbons), each with the picture
        the effect gives it, else its model's own; images gets the pictures. Parts without one are left out. Parts
        with one of the game's effect shaders (core.npk.effect_shading) bring all that shader's pictures.
        """
        from core.npk import effect_shading, sfx_effects, sfx_particles
        from core.npk.stage_export import StageLoader
        from gui.widgets.effect_render import MESH_KEY
        from gui.widgets.scene_render import decode_image_bytes, pil_to_qimage

        loader, keys = StageLoader(self.library.index), {}

        def picture_of(path):
            """A picture's image; a .spr sheet gives its first frame (a guess: the game may play them on a mesh)."""
            data = read(path)
            if not data:
                return None
            if not path.lower().endswith(".spr"):
                return decode_image_bytes(data).convert("RGBA")
            sheet, frames = sfx_particles.sprite_frames(data.decode("utf8", "replace"))
            found = read(ntpath.join(ntpath.dirname(path), sheet)) if sheet and frames else None
            if not found:
                return None
            image = decode_image_bytes(found).convert("RGBA")
            x0, y0, x1, y1 = (int(round(v)) for v in frames[0])
            return image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else image

        def load(picture):
            key = f"{MESH_KEY}{picture.lower()}" if picture else None
            if key is not None and key not in images:
                image = picture_of(picture)
                images[key] = pil_to_qimage(image) if image is not None else None
            return key if key is not None and images[key] is not None else None

        def make(part):
            pose = getattr(self, "pose_clip_name", lambda: None)()
            posed = bool(pose) and sfx_effects.posed_model(read, part.gim, pose)
            if part.gim.lower().endswith(".gim") and (part.anim or posed):
                return None  # an animated model moves as a prop of the pose (_effect_props), not frozen here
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
                    shading.textures = [(path if load(path) else None, repeats) for path, repeats in shading.textures]
                    shading.opacity = max(0.0, min(1.0, (slots[0].get("alpha_val", 255) if slots else 255) / 255.0))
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
            data = pose_effects(_index(self.game, _game_options()), self._sex(), name.split("+"))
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
