"""
The character code the Creator's window and the Favourite book's saved looks share (CharacterParts): what is worn,
the playing pose and its props, the pieces as the 3D view shows them. Each user brings its own lists (face, hair,
wardrobe, pose) and library; tests.test_look_list checks this code calls nothing only one of them has.
"""

from __future__ import annotations

import ntpath

from core.caches import cache_of
from core.logger import get_logger
from core.npk.accessory_sockets import apply_bind_offsets, snap_brooches
from gui.widgets.face_makeup_data import (
    OWL_PREVIEW,
    STANDARD_POSE,
    attachment_effects,
    effect_models,
    choice_key,
    dress_face_items,
    dress_hair_items,
    dress_wardrobe_items,
    owl_clip,
    item_shading,
    pet_clip,
    not_brought,
    pose_items,
    prop_clip,
)
from gui.widgets.face_makeup_widgets import SOCKETS_ROLE, TEXTURE_ROLE, POSE_ROLE, LEISURE_ROLE


def _choice_of(combo, flipped) -> tuple[str, str | None, tuple]:
    """(mesh path, recolour texture or None, attachment ids) of the piece a wardrobe list has picked."""
    return (
        combo.currentData(),
        combo.itemData(combo.currentIndex(), TEXTURE_ROLE),
        tuple(combo.itemData(combo.currentIndex(), SOCKETS_ROLE) or ())
        + ((("flip",),) if combo.currentData() in flipped else ()),
    )


def _detail_key(option) -> str | None:
    """How a face detail (or None) is kept among what is flipped."""
    return f"detail|{option.id}" if option is not None else None


class CharacterParts:
    """
    The Creator's character put together: what is worn and played, and the pieces made from it. Shared by its window
    (FaceMakeupDialog) and the Favourite book's saved looks (look_scene.LookScene), which each keep the state these
    read (library, options, the picked lists, the loaded pieces and poses).
    """

    def _shadings(self) -> list:
        """(object, its parts' shading) of each piece shown: what Shading.apply takes. Also the Favourite book's."""
        folder, shown, faces = self._shown_items
        skin = self.library.skin_shading(folder)
        tone = self.library.skin_settings(folder, self._sex(), self.look())
        return [(obj, item_shading(item, skin, tone, item["name"] in faces)) for item, obj in shown]

    def _size_deformer(self):
        """The body size II deform of the worn character when size II is chosen, else None (cached per outfit)."""
        if not self._size_two() or self.library is None:
            return None
        from core.mesh_converter import body_size

        paths = tuple(self.wardrobe_paths()) + tuple(self.faces.get(self.face.currentData(), []))
        cache = cache_of(self, "_size_cache")
        if cache.get("paths") != paths:
            notes = []
            try:
                deformer, _source = body_size.deformer_for(
                    lambda path: (self.library.index.read(path) or (None,))[0], list(paths), notes
                )
            except Exception as exc:
                deformer = None
                notes.append(str(exc))
            cache.clear()
            cache.update(paths=paths, deformer=deformer, meshes={}, clips={})
        return cache["deformer"]

    def _sized_items(self, items):
        """The 3D pieces in body size II when it is chosen (the export's own deform, cached per mesh)."""
        deformer = self._size_deformer()
        if deformer is None:
            return items
        meshes = self._size_cache["meshes"]
        sized = []
        for item in items:
            key = id(item["mesh"])
            if key not in meshes:
                meshes[key] = (item["mesh"], deformer.apply(item["mesh"]))
            sized.append(dict(item, mesh=meshes[key][1]))
        live = {id(item["mesh"]) for item in items}
        for key in [k for k in meshes if k not in live]:
            del meshes[key]
        return sized

    def _sex(self):
        from core.npk.face_makeup import face_sex

        return face_sex(self.face.currentData() or "")

    def look(self):
        from core.npk.face_makeup import Look

        picked = {kind: combo.currentData() for kind, combo in self.choices.items()}
        return Look(skin=self.skin.currentData(), flipped=_detail_key(picked["blush"]) in self.flipped, **picked)

    def _worn(self):
        """The wardrobe slots with a piece on, without those the Hide popup hides."""
        hidden = getattr(self, "hidden_slots", ())
        return [combo for kind, combo in self.wardrobe.items() if combo.currentData() and kind not in hidden]

    def wardrobe_paths(self) -> list[str]:
        return [combo.currentData() for combo in self._worn()]

    def wardrobe_choices(self) -> list[tuple[str, str | None, tuple]]:
        """(mesh path, recolour texture or None, attachment ids) of each piece worn (and not hidden)."""
        worn = [_choice_of(combo, self.flipped) for combo in self._worn()]
        changed = self._transformed()
        return worn + [(piece, None, ()) for piece in (changed or {}).get("pieces", ())]

    def _outfit_transform(self) -> dict | None:
        """The worn outfit's other look (face_makeup_data transform_of), or None."""
        clothes = self.wardrobe.get("clothes")
        path = clothes.currentData() if clothes is not None and "clothes" not in getattr(self, "hidden_slots", ()) else None
        if not path:
            return None
        texture = _choice_of(clothes, getattr(self, "flipped", {}))[1]
        entries = self.options.get("wardrobe", {}).get("items", {}).get(self._sex(), {}).get("clothes", [])
        found = [entry for entry in entries if entry["path"] == path]
        entry = next((entry for entry in found if entry.get("texture") == texture), found[0] if found else None)
        return (entry or {}).get("transform")

    def _transformed(self) -> dict | None:
        """
        The worn outfit's other look, or None; an outfit with one wears it by default. Its change pose
        (_start_hood_switch) flips it, and the outfit's path is then kept among the look's flipped ones.
        """
        clothes = self.wardrobe.get("clothes")
        if clothes is not None and clothes.currentData() in getattr(self, "flipped", ()):
            return None
        return self._outfit_transform()

    def _change_pose_clips(self) -> set:
        """The change clips of every outfit with another look: offered only while their outfit is worn, as its switch."""
        options = self.options
        kept = self.__dict__.get("_change_clips_of")
        if kept is None or kept[0] is not options:
            found = set()
            for kinds in options.get("wardrobe", {}).get("items", {}).values():
                for entry in kinds.get("clothes", []):
                    clip = str((entry.get("transform") or {}).get("clip") or "").lower()
                    if clip:
                        found |= {clip, clip + "_on", clip + "_off"}
            kept = self.__dict__["_change_clips_of"] = (options, found)
        return kept[1]

    def _worn_change_clips(self) -> set:
        """The worn outfit's change clips (with _on and _off), or none."""
        clip = str((self._outfit_transform() or {}).get("clip") or "").lower()
        return {clip, clip + "_on", clip + "_off"} if clip else set()

    def _is_change_pose(self, name) -> bool:
        """Whether a pose is an outfit's change pose: a switch, never kept as a look's pose."""
        return bool(name) and str(name).lower() in self._change_pose_clips()

    def worn_hair(self):
        """
        The hairstyle worn: the chosen one, or in an outfit's other look the one that look puts on (Dark Fantasy's
        hood hair, female_hair_182_wyds_02), dyed as the hairstyle its dye folder belongs to.
        """
        hair = self.hair.currentData()
        swap = (self._transformed() or {}).get("hair")
        if not swap or not swap.get("folder"):
            return hair
        folder = swap["folder"].lower()
        base = next((h for h in self.options["hair"]["hairs"] if h["folder"].lower() == folder), None)
        return dict(base, mesh=swap["mesh"]) if base is not None else hair

    def _change_files(self, name) -> list:
        """
        The models an outfit's change clip (<trans_ani>_on / _off) brings, only while that outfit is worn: the same
        pose in other outfits shows none.
        """
        if not name:
            return []
        lower = name.lower()
        change = self._outfit_transform()
        clip = str((change or {}).get("clip") or "").lower()
        if not clip or lower not in (clip, clip + "_on", clip + "_off"):
            return []
        return [tuple(pair) for pair in change.get("props", ())]

    def hair_path(self):
        """The hairstyle's mesh, or its trimmed version from the chosen hat."""
        hair = self.worn_hair()
        if hair is None:
            return None
        hat = self.wardrobe["hat"].currentData() if "hat" not in getattr(self, "hidden_slots", ()) else None
        if hat:
            masks = self.options["wardrobe"]["masks"].get(hat.rsplit("\\", 1)[0].lower(), {})
            stem = hair["folder"].rsplit("\\", 1)[-1].lower()
            if stem in masks:
                return masks[stem]
        return hair["mesh"]

    def pose_clip_name(self) -> str | None:
        """
        The clip that plays: the chosen pose, or with none chosen the worn outfit's own idle (its second one with
        Leisure idle on, when it has one), else the Standard pose (as in the game).
        """
        if self._owl_preview():
            return OWL_PREVIEW
        switch = getattr(self, "_hood_switch", None)  # Cautious Camouflage taking the hood off or putting it on
        if switch:
            return switch
        choice = self.pose.currentData()
        if choice:
            return choice
        clothes = self.wardrobe.get("clothes")
        worn = clothes is not None and clothes.currentData()
        own = clothes.itemData(clothes.currentIndex(), POSE_ROLE) if worn else None
        leisure = self._leisure_clip()
        return leisure or own or (STANDARD_POSE if self.pose.findData(STANDARD_POSE) >= 0 else None)

    def _leisure_clip(self) -> str | None:
        """The worn outfit's second idle while Leisure idle is on, or None."""
        clothes = self.wardrobe.get("clothes")
        action = getattr(self, "leisure_action", None)
        if clothes is None or not clothes.currentData() or action is None or not action.isChecked():
            return None
        return clothes.itemData(clothes.currentIndex(), LEISURE_ROLE) or None

    def _own_idle(self) -> str | None:
        """The worn outfit's own idle (role_dress idle_action), or None."""
        clothes = self.wardrobe.get("clothes")
        if clothes is None or not clothes.currentData():
            return None
        return clothes.itemData(clothes.currentIndex(), POSE_ROLE) or None

    def _pose_entry(self, name) -> dict | None:
        """
        The poses() entry of a clip for the current sex, or None. An outfit's own idles have none: their props come
        from the rig's Triggers, with the wand as in its idle.
        """
        entries = self.options.get("poses", {}).get(self._sex(), [])
        found = next((entry for entry in entries if entry["clip"] == name), None) if name else None
        if found is None and name and str(name).lower().endswith("_off") and self._is_change_pose(name):
            on = str(name)[:-4] + "_on"  # the hood taken off: the pose of its putting on (no wand)
            found = next((dict(entry, clip=name) for entry in entries if entry["clip"].lower() == on.lower()), None)
        if found is None and name and name in (self._leisure_clip(), self._own_idle()):
            from core.npk import accessory_sockets

            sockets = accessory_sockets.for_library(self.library)
            files = list(sockets.triggers(self._sex()).get(name.lower(), []))
            if name == self._leisure_clip():
                stems = {ntpath.basename(gim).lower() for gim, _socket in files}
                files += [pair for pair in sockets.outfit_clip_props(self._sex()).get(name.lower(), [])
                          if ntpath.basename(pair[0]).lower() not in stems]
            found = {"clip": name, "wand": True, "props": [], "prop_files": files}
        added = [pair for pair in self._clip_files(name) if pair not in (found or {}).get("prop_files", [])]
        if added:
            found = dict(found or {"clip": name, "wand": True, "props": []})
            found["prop_files"] = list(found.get("prop_files") or []) + added
        return found

    def _held_clip(self, gim, name, period=None):
        """
        A prop without a clip of its own in the leisure idle, posed by another of its clips and turned with another
        model's (accessory_sockets.HELD_IN_LEISURE: Knight of the Bus's sign), or None.
        """
        from core.npk import accessory_sockets
        from core.npk.neox_anim import HeldClip

        if not name or name != self._leisure_clip():
            return None
        held = accessory_sockets.for_library(self.library).held_props(self._sex()).get(str(gim).lower())
        if not held:
            return None
        shaped, turner, turning = held
        clip = prop_clip(self.library, gim, shaped)
        turn = prop_clip(self.library, turner, turning) if clip is not None else None
        return HeldClip(clip, turn, period) if clip is not None else None

    def _pose_settings(self):
        """(clip, wand shown, prop ids, prop files) of the playing pose, as export_face takes them."""
        name = self.pose_clip_name()
        entry = self._pose_entry(name) or {}
        return name, entry.get("wand", True), entry.get("props", []), entry.get("prop_files", [])

    def _posed_wardrobe(self, wardrobe):
        """
        The worn pieces as the playing pose shows them: props of other clips and, for poses without a wand, the
        wand put away; the pose's own props come along unless the worn outfit brings them.
        """
        name, wand, _props, _files = self._pose_settings()
        shown = pose_items(wardrobe, name, wand)
        if self._change_files(name):  # the change clip brings the hood itself: the worn one comes later
            pieces = {piece.lower() for piece in (self._transformed() or {}).get("pieces", ())}
            shown = [item for item in shown if str(item.get("path") or "").lower() not in pieces]
        if name:
            props = getattr(self, "pose_props", {}).get((self._sex(), name), [])
            shown += [dict(item, path=None) for item in not_brought(props, shown)]
        return shown + self._nested_props(shown)

    def _nested_props(self, items) -> list:
        """
        The models the shown props keep on their own sockets (face_makeup_data.nested_items), made once each. Owls
        and pets have none: theirs are the shop's (the letter and gift box an owl brings, a Niffler's chest and coin).
        """
        from gui.widgets.face_makeup_data import nested_items

        cache = cache_of(self, "_nested_cache")
        hidden = getattr(getattr(self, "layers", None), "hidden", ())  # a favourite's scene hides nothing
        found = []
        for item in items:
            attach = item.get("attach")
            socketed = item.get("socket_bone") and item.get("socket_offset") is not None
            if (not attach and not socketed) or (attach or {}).get("parent") is not None or item["name"] in hidden:
                continue
            if item.get("owl") or item.get("pet"):
                continue
            key = ((attach or {}).get("gim") or item.get("path"), id(item["mesh"]))
            if key not in cache:
                try:
                    cache[key] = (item, nested_items(self.library, item))
                except Exception:
                    get_logger().exception("Could not read what %s carries", attach.get("gim"))
                    cache[key] = (item, [])
                if len(cache) > 32:
                    cache.pop(next(iter(cache)))
            found += cache[key][1]
        return found

    def _shown_pose(self):
        """The loaded clip of the chosen pose, or None (no pose, or still loading)."""
        name = self.pose_clip_name()
        return getattr(self, "pose_clips", {}).get((self._sex(), name)) if name else None

    def _item_clip(self, item, clip):
        """
        The clip a piece plays: a prop with its own clip for the pose (its .animconfig names it) plays that on its
        socket, the rest the character's. Built once per piece and clip, so the view keeps its objects.
        """
        attach = item.get("attach")
        if clip is None or not attach:
            return clip
        cache = cache_of(self, "_attached_clips")
        if cache and next(iter(cache.values()))[1] is not clip:
            cache.clear()  # the view plays one character clip: pieces built for an earlier one are let go
        key = (id(item["mesh"]), id(clip))
        if key not in cache:
            character = clip
            if attach.get("parent") is not None:  # a model on a prop's own bone: it rides the prop's clip
                clip = self._item_clip(attach["parent"], character)
            from core.npk.accessory_sockets import AttachedClip
            from core.npk.neox_anim import SequenceClip

            own = cache_of(self, "_prop_clips")
            name = attach.get("clip") or self.pose_clip_name()  # a pet plays its own idle whatever the pose
            prop_key = (attach["gim"], name, self._sex())
            if prop_key not in own:
                if item.get("owl"):
                    own[prop_key] = owl_clip(self.library, attach["gim"], name, self._sex())
                elif item.get("pet"):
                    own[prop_key] = pet_clip(self.library, attach["gim"], name)
                else:
                    idle = getattr(self, "_effect_idles", {}).get(str(attach["gim"]).lower())
                    own[prop_key] = (
                        prop_clip(self.library, attach["gim"], name)
                        or (prop_clip(self.library, attach["gim"], idle) if idle else None)
                        or self._held_clip(attach["gim"], name, getattr(clip, "duration", None))
                    )
            prop = own[prop_key] = own.pop(prop_key)  # now its newest (see _forget_old)
            prop = self._carried(attach["gim"], prop, getattr(character, "duration", None))
            switch = getattr(getattr(clip, "clip", clip), "switch", None)  # the character's landing length
            if isinstance(prop, SequenceClip) and switch is not None:
                prop = SequenceClip(prop.first, prop.then, switch)
            playing = clip
            if prop is not None and attach["bone"] in clip.bone_names:
                playing = AttachedClip(clip, prop, attach["bone"], attach["offset"], attach["tag"])
            cache[key] = (item["mesh"], character, playing)  # held, so the ids stay unique
        return cache[key][2]

    def _part_key(self, path, texture, sockets=()) -> str:
        """A loaded piece is the wearer's: socketed pieces hang on that sex's rig (shared brooches, ...)."""
        flipped = "|flip" if ("flip",) in sockets else ""
        return f"{choice_key(path, texture)}|{self._sex()}{flipped}"

    def wardrobe_items(self, sides, complete=True):
        """
        Returns the dressed items for the chosen pieces. With complete=True, it returns None until every piece has
        loaded; or else it returns only the pieces that are ready.
        """
        cache = getattr(self, "part_items", {})
        skin = sides.get(None) or sides.get("left")
        items = []
        for path, texture, sockets in self.wardrobe_choices():
            key = self._part_key(path, texture, sockets)
            if key not in cache:
                if complete:
                    return None
                continue
            for item in dress_wardrobe_items(cache[key], skin):
                item.setdefault("path", path if not item.get("body_piece") else None)
                items.append(item)
        return items

    def worn_for_offsets(self) -> list[str]:
        """The hairstyle (its own model, not a hat's trimmed copy) and outfit the game's accessory offsets key on."""
        hair = self.worn_hair()
        clothes = self.wardrobe["clothes"].currentData() if "clothes" in self.wardrobe else None
        return [path for path in ((hair or {}).get("mesh") if isinstance(hair, dict) else None, clothes) if path]

    def hair_choice(self):
        hair = self.worn_hair()
        if hair is None:
            return None
        return (hair, self.hair_color1.currentData(), self.hair_color2.currentData())

    def _face_texture(self, folder):
        """The face's own texture, for faces without skin-tone variants."""
        stem = folder.rsplit("\\", 1)[-1]
        for path in self.files.get(folder, []):
            name = path.rsplit("\\", 1)[-1].lower()
            if (
                name.startswith(stem.lower())
                and name.endswith((".dds", ".tga", ".png"))
                and "_ao" not in name
                and "mask" not in name
                and "eyes" not in name
                and "eyebrow" not in name
            ):
                return path
        return None

    def _mesh_key(self):
        return (self.face.currentData(), self.shape.currentData())

    def _attachment_rows(self, name) -> list:
        """
        [(attachment id, .sfx, rig socket)] the dress rows hang on the character in clip name
        (face_makeup_data.attachment_effects): the worn pieces' own, and those the clip's own outfit gives it,
        whatever is worn.
        """
        tables = getattr(self.library, "tables", None)
        if tables is None or not name:
            return []
        sex = self._sex()
        worn = [number for _path, _texture, entries in self.wardrobe_choices() for number in entries
                if isinstance(number, int)]
        found = attachment_effects(tables, worn, sex, name)
        lower = name.lower()
        entries = self.options.get("wardrobe", {}).get("items", {}).get(sex, {}).get("clothes", [])
        owner = next((entry for entry in entries if lower in (str(entry.get("idle") or "").lower(),
                                                              str(entry.get("leisure") or "").lower())), None)
        if owner is not None:
            seen = {row[0] for row in found}
            found += [row for row in attachment_effects(tables, owner.get("sockets") or [], sex, name, True)
                      if row[0] not in seen]
        return found

    def _read_bytes(self, path):
        """A game file's bytes, or None."""
        hit = self.library.index.read(path)
        return hit[0] if hit is not None else None

    def _cues(self, sex, name) -> list:
        """The rig's effect cues of a clip (core.npk.pose_effects), worked out once per sex and clip."""
        from core.npk.pose_effects import pose_effects

        cues_of = cache_of(self, "_pose_cues", 17)
        if (sex, name) not in cues_of:
            cues_of[(sex, name)] = pose_effects(self.library.index, sex, [name])["cues"]
        return cues_of[(sex, name)]

    def _effect_models(self, sfx) -> list:
        """face_makeup_data.effect_models of an effect, read once."""
        cache = cache_of(self, "_effect_models_cache")
        if sfx not in cache:
            try:
                cache[sfx] = effect_models(self._read_bytes, sfx)
            except Exception:
                get_logger().debug("Could not read the models of %s", sfx, exc_info=True)
                cache[sfx] = []
        return cache[sfx]

    def _attachment_models(self, name) -> list:
        """(gim, socket) of the attachment effects of clip name that are only animated models: props of the pose."""
        return [(gim, socket) for _number, sfx, socket in self._attachment_rows(name) for gim in self._effect_models(sfx)]

    def _clip_files(self, name) -> list:
        """
        The models clip name brings besides its own props: the worn outfit's change models, attachment models, and
        the animated models its effects hold (_effect_props).
        """
        files = self._change_files(name)
        files = files + [pair for pair in self._attachment_models(name) if pair not in files]
        return files + [pair for pair in self._effect_props(name) if pair not in files]

    def _effect_paths(self) -> dict:
        """{.gim (lower case): (effect, cue times)} of the effect props playing a clip of their own (_effect_props)."""
        return cache_of(self, "_effect_path_of")

    def _carried(self, gim: str, prop, length):
        """
        prop carried along the effect node that shows gim (accessory_sockets.PathClip), as the game flies Organza
        Formalwear's insect round its path, or prop itself.
        """
        from core.npk import sfx_particles
        from core.npk.accessory_sockets import PathClip

        found = self._effect_paths().get(gim.lower())
        if prop is None or found is None:
            return prop
        sfx, starts = found
        parts = cache_of(self, "_path_parts")
        if (sfx, gim.lower()) not in parts:
            try:
                meshes = sfx_particles.read_meshes(
                    self._read_bytes, sfx, lambda part: part if part.gim.lower() == gim.lower() else None)
            except Exception:
                get_logger().debug("Could not read the path of %s in %s", gim, sfx, exc_info=True)
                meshes = []
            parts[(sfx, gim.lower())] = meshes[0] if meshes else None
        part = parts[(sfx, gim.lower())]
        return prop if part is None else PathClip(prop, part, starts, length)

    def _effect_props(self, name) -> list:
        """
        (gim, socket) of the animated models in the effects clip name shows (cue and attachment effects): drawn as
        props playing their own clip, not effect meshes frozen in their rest pose.
        """
        from core.npk.sfx_effects import own_clips
        from gui.widgets.face_makeup_data import animated_models

        if not name or "+" in name or self.library is None:
            return []
        sex = self._sex()
        cache = cache_of(self, "_effect_props_cache", 33)
        key = (sex, name.lower(), tuple(self._attachment_rows(name)))
        if key not in cache:
            found = []
            try:
                cues = [cue for cue in self._cues(sex, name) if cue["spark"] != "Stop"]
                sources = [(cue["file"], cue["socket"]) for cue in cues]
                starts = {(cue["file"], cue["socket"]): cue["at"] for cue in cues}
                sources += [(sfx, socket) for _number, sfx, socket in self._attachment_rows(name)]
                idles = cache_of(self, "_effect_idles")
                for sfx, socket in sources:
                    for gim, clip in animated_models(self._read_bytes, sfx):
                        if not clip:  # no clip named: it plays the pose's, when it has it
                            if name.lower() not in own_clips(self._read_bytes, gim):
                                continue
                            clip = name
                        if clip.lower() != name.lower():
                            if clip.lower() not in own_clips(self._read_bytes, gim):
                                continue
                            idles[gim.lower()] = clip  # a clip of its own (an insect's idle), whatever the pose
                            self._effect_paths()[gim.lower()] = (sfx, starts.get((sfx, socket), [0.0]))
                        if (gim, socket) not in found:
                            found.append((gim, socket))
            except Exception:
                get_logger().debug("Could not read the models of the effects of %s", name, exc_info=True)
            cache[key] = found
        return cache[key]

    def _scene_items(self):
        """
        (pieces, clip, (face, hair and worn pieces)) of the loaded character as the 3D view shows it: its makeup,
        hair dye, pose, offsets and body size. The Favourite book's looks are put together by it too (look_scene).
        """
        face = self.face.currentData().rsplit("\\", 1)[-1]
        look = self.look()
        sides = self.dressed.get("sides") or {None: self.preview_image}
        items, _eyes = dress_face_items(
            self.library,
            self.face_items[1],
            self._sex(),
            face,
            look,
            sides,
            self.dressed.get("eye"),
            self.dressed.get("eyebrow"),
        )
        hair = self.worn_hair()
        hair_items = getattr(self, "hair_items", None)
        face_count = len(items)
        hair_list = []
        if hair is not None and hair_items is not None and hair_items[0] == self.hair_path():
            hair_list = dress_hair_items(hair_items[1], hair, self.dressed.get("hair"))
            items += hair_list
        wardrobe = self._posed_wardrobe(self.wardrobe_items(sides, complete=False))
        items += wardrobe
        groups = (items[:face_count], hair_list, wardrobe)
        items = apply_bind_offsets(self.library, items, self.worn_for_offsets())
        clip = self._shown_pose()
        items = snap_brooches(self.library, items, clip)  # on the clothes, as the game shows them
        deformer = self._size_deformer()
        if clip is not None and deformer is not None:
            # A pose in size II: the game deforms the skeleton as it plays, so the pieces stay in size I
            clips = self._size_cache["clips"]
            if id(clip) not in clips:
                clips[id(clip)] = (clip, deformer.posed(clip))
            clip = clips[id(clip)][1]
        else:
            items = self._sized_items(items)
        return items, clip, groups

    def _sync_objects(self, view, items, clip) -> list:
        """Show the pieces in a 3D view; returns its objects."""
        from gui.widgets.scene_render import SceneObject, pil_to_qimage

        # Keep the pieces that did not change (same mesh, same textures): only new ones are uploaded,
        # so the view never goes blank while one piece is swapped
        cache = cache_of(self, "_object_cache")
        textures = cache_of(self, "_texture_keys")
        objects, keep = [], set()
        for item in items:
            images = [part.get("image") for part in item["parts"]]
            playing = self._item_clip(item, clip)
            key = (id(item["mesh"]), item["name"], tuple(id(i) if i is not None else 0 for i in images), id(playing))
            obj = cache.get(key)
            if obj is None:
                obj = SceneObject(item["name"], item["mesh"])
                # Props on sockets lie far from the hand until their clip places them: F frames the character
                obj.frame = not item.get("attach")
                if playing is not None:
                    obj.set_animation(playing)
                for number, part in enumerate(obj.parts):
                    info = item["parts"][number] if number < len(item["parts"]) else None
                    image = info.get("image") if info else None
                    if image is None:
                        continue
                    if id(image) not in textures:
                        self.generation3d = getattr(self, "generation3d", 0) + 1
                        textures[id(image)] = (f"makeup:{self.generation3d}", image)  # held, so ids stay unique
                    texture_key = textures[id(image)][0]
                    qimage = pil_to_qimage(image) if texture_key not in view.textures else None
                    part.texture_key = view.set_texture(texture_key, qimage, info.get("texture") or "")
                    part.alpha = info.get("alpha", "OPAQUE")
                    part.cutoff = info.get("cutoff", 0.5)
                cache[key] = obj
                view.add_object(obj)
            objects.append(obj)
            keep.add(key)
        attached = self.__dict__.get("_attached_clips", {})  # they hold their pieces' meshes
        shown = {id(item["mesh"]) for item in items}
        for key in [key for key in attached if key[0] not in shown]:
            del attached[key]
        stale = [key for key in cache if key not in keep]
        if stale:
            view.remove_objects([cache.pop(key) for key in stale])
            used = {id(part.get("image")) for item in items for part in item["parts"] if part.get("image") is not None}
            for image_id in [i for i in textures if i not in used]:
                del textures[image_id]
        return objects
