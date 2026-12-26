"""
The character code the Creator's window and the Favourite book's saved looks share (CharacterParts). Each user brings
its own lists (face, hair, wardrobe, pose) and library; tests.test_look_list checks nothing else is called.
"""

from __future__ import annotations

import ntpath
import re

from core.caches import cache_of
from core.logger import get_logger
from core.npk.accessory_sockets import apply_bind_offsets, snap_brooches
from gui.widgets.face_makeup_data import (
    OWL_PREVIEW,
    STANDARD_POSE,
    attachment_effects,
    effect_models,
    emote_pieces,
    emote_sex,
    choice_key,
    dress_face_items,
    dress_hair_items,
    dress_wardrobe_items,
    dye_outfit_items,
    outfit_dye_key,
    owl_clip,
    item_shading,
    pet_clip,
    not_brought,
    on_socket,
    own_idle_props,
    pose_items,
    prop_clip,
    worn_pose_props,
)
from gui.widgets.face_makeup_widgets import SOCKETS_ROLE, TEXTURE_ROLE, POSE_ROLE, LEISURE_ROLE, GHOST_ROLE


def _choice_of(combo, flipped) -> tuple[str, str | None, tuple]:
    """(mesh path, recolour texture or None, attachment ids) of the piece a wardrobe list has picked."""
    return (
        combo.currentData(),
        combo.itemData(combo.currentIndex(), TEXTURE_ROLE),
        tuple(combo.itemData(combo.currentIndex(), SOCKETS_ROLE) or ())
        + ((("flip",),) if combo.currentData() in flipped else ()),
    )


def _counterpart(path: str, sex: str) -> str:
    """The same piece in sex's own catalogue (female_clothes_298_fnlg in the girl folder -> male_clothes_298_fnlg)."""
    if sex == "male":
        return re.sub(r"(?i)(?<![a-z])female_", "male_", path.replace("\\girl\\", "\\boy\\"))
    return re.sub(r"(?i)(?<![a-z])male_", "female_", path.replace("\\boy\\", "\\girl\\"))


def _detail_key(option) -> str | None:
    """How a face detail (or None) is kept among what is flipped."""
    return f"detail|{option.id}" if option is not None else None


class CharacterParts:
    """
    The Creator's character put together: what is worn and played, and the pieces made from it, for FaceMakeupDialog
    and look_scene.LookScene, which each keep the state these read.
    """

    def _shadings(self) -> list:
        """(object, its parts' shading) of each piece shown: what Shading.apply takes. Also the Favourite book's."""
        folder, shown, faces = self._shown_items
        skin = self.library.skin_shading(folder)
        tone = self.library.skin_settings(folder, self._sex(), self.look())
        return [(obj, item_shading(item, skin, tone, item["name"] in faces)) for item, obj in shown]

    def _body_shape(self) -> dict:
        """The body sliders (name -> factor; empty when none is moved)."""
        from core.mesh_converter import body_size

        return body_size.clean_shape(getattr(self, "body_shape", None))

    def _size_deformer(self):
        """
        The body size II and body sliders' deform of the worn character when size II is chosen or a slider is moved,
        else None (cached per outfit and shape).
        """
        adult, shape = self._size_two(), self._body_shape()
        if self.library is None:
            return None
        from core.mesh_converter import body_size

        paths = tuple(self.wardrobe_paths()) + tuple(self.faces.get(self.face.currentData(), []))
        if not (adult or shape or body_size.head_moves(paths)):  # (the head's move on the other catalogue's outfit)
            return None
        key = (paths, adult, tuple(sorted(shape.items())))
        cache = cache_of(self, "_size_cache")
        if cache.get("paths") != key:
            notes = []
            try:
                deformer, _source = body_size.deformer_for(
                    lambda path: (self.library.index.read(path) or (None,))[0], list(paths), notes, shape, adult
                )
            except Exception as exc:
                deformer = None
                notes.append(str(exc))
            cache.clear()
            cache.update(paths=key, deformer=deformer, meshes={}, clips={})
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

    def _emote_sex(self) -> str:
        """Whose version of the poses plays: the worn outfit's (face_makeup_data.emote_sex), else the body's."""
        clothes = self.wardrobe.get("clothes")
        return emote_sex(clothes.currentData() if clothes is not None else None, self._sex())

    def _pose_key(self, name) -> tuple:
        """What a pose's clip and props are kept under: (sex, clip), and the body when it is the other sex's."""
        emote, sex = self._emote_sex(), self._sex()
        return (emote, name) if emote == sex else (emote, name, sex)

    def look(self):
        from core.npk.face_makeup import Look

        picked = {kind: combo.currentData() for kind, combo in self.choices.items()}
        flipped = _detail_key(picked["blush"]) in self.flipped
        return Look(skin=self.skin.currentData(), flipped=flipped, ghost=self._ghost(), **picked)

    def _ghost(self) -> int | None:
        """The special skin the worn outfit gives (face_makeup_data.ghost_of), or None."""
        clothes = self.wardrobe.get("clothes")
        if clothes is None or not clothes.currentData():
            return None
        return clothes.itemData(clothes.currentIndex(), GHOST_ROLE)

    def _bake_is_current(self) -> bool:
        """Whether the last bake was of the hairstyle worn now and the skin the worn outfit gives."""
        return self._dye_is_for_worn_hair() and (self.dressed or {}).get("ghost") == self._ghost()

    def _worn(self):
        """The wardrobe slots with a piece on, without those the Hide popup hides."""
        hidden = getattr(self, "hidden_slots", ())
        return [combo for kind, combo in self.wardrobe.items() if combo.currentData() and kind not in hidden]

    def wardrobe_paths(self) -> list[str]:
        return [combo.currentData() for combo in self._worn()]

    def wardrobe_choices(self) -> list[tuple[str, str | None, tuple]]:
        """(mesh path, recolour texture or None, attachment ids) of each piece worn (and not hidden)."""
        worn = [self._own_props(choice) for choice in (_choice_of(combo, self.flipped) for combo in self._worn())]
        changed = self._transformed()
        return worn + [(piece, None, ()) for piece in (changed or {}).get("pieces", ())]

    def _own_props(self, choice: tuple) -> tuple:
        """
        choice with the props of the wearer's own version of the piece, when it is the other catalogue's, as each
        version lists only its own sex's props. What an outfit's poses bring stays the outfit's ("emote").
        """
        from core.mesh_converter.body_size import sex_of

        path, texture, sockets = choice
        sex = self._sex()
        if not path or sex_of(path) in (None, sex):
            return choice
        own = _counterpart(path, sex).lower()
        items = self.options.get("wardrobe", {}).get("items", {})
        entry = next((e for kinds in items.values() for entries in kinds.values() for e in entries
                      if str(e.get("path") or "").lower() == own), None)
        flags = tuple(item for item in sockets if isinstance(item, tuple))  # ("flip",)
        own_ids = tuple((entry or {}).get("sockets") or ()) if entry is not None else tuple(
            item for item in sockets if not isinstance(item, tuple))
        if "\\clothes\\" in path.lower():
            kept = cache_of(self, "_emote_pieces")
            if path not in kept:
                listed = [item for item in sockets if not isinstance(item, tuple)]
                kept[path] = (emote_pieces(self.library, path, listed), emote_pieces(self.library, path, own_ids))
            theirs, mine = kept[path]
            own_ids = tuple(item for item in own_ids if item not in mine)
            if theirs:
                flags += (("emote", sex_of(path), tuple(sorted(theirs))),)
        elif entry is None:
            return choice
        return path, texture, own_ids + flags

    def _outfit_transform(self) -> dict | None:
        """The worn outfit's other look (face_makeup_data transform_of), or None."""
        return (self._worn_outfit_entry() or {}).get("transform")

    def _worn_outfit_entry(self) -> dict | None:
        """The worn outfit's wardrobe entry (its colour's, when it has one), or None."""
        clothes = self.wardrobe.get("clothes")
        path = clothes.currentData() if clothes is not None and "clothes" not in getattr(self, "hidden_slots", ()) else None
        if not path:
            return None
        texture = _choice_of(clothes, getattr(self, "flipped", {}))[1]
        entries = self.options.get("wardrobe", {}).get("items", {}).get(self._sex(), {}).get("clothes", [])
        found = [entry for entry in entries if entry["path"] == path]
        return next((entry for entry in found if entry.get("texture") == texture), found[0] if found else None)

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

    def _dye_is_for_worn_hair(self) -> bool:
        """Whether the last bake was of the hairstyle worn now: an outfit's other look changes it by itself."""
        return (self.dressed or {}).get("hair_of") == (self.worn_hair() or {}).get("folder")

    def _dyed_hair(self):
        """The worn hairstyle's dyed texture, or None (no dye, or the last bake was of another hairstyle)."""
        return (self.dressed or {}).get("hair") if self._dye_is_for_worn_hair() else None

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
        The poses() entry of a clip for the sex whose version plays, or None. An outfit's own idles have none: their
        props come from the rig's Triggers, with the wand as in its idle.
        """
        sex = self._emote_sex()
        entries = self.options.get("poses", {}).get(sex, [])
        found = next((entry for entry in entries if entry["clip"] == name), None) if name else None
        if found is None and name and str(name).lower().endswith("_off") and self._is_change_pose(name):
            on = str(name)[:-4] + "_on"  # the hood taken off: the pose of its putting on (no wand)
            found = next((dict(entry, clip=name) for entry in entries if entry["clip"].lower() == on.lower()), None)
        own = name and name in (self._leisure_clip(), self._own_idle())
        if found is not None and own and found.get("props"):
            clothes = self.wardrobe["clothes"]
            sockets = clothes.itemData(clothes.currentIndex(), SOCKETS_ROLE) or ()
            found = dict(found, props=worn_pose_props(self.library, sex, name, found["props"], sockets))
        if found is None and own:
            from core.npk import accessory_sockets

            sockets = accessory_sockets.for_library(self.library)
            files = list(sockets.triggers(sex).get(name.lower(), []))
            props = own_idle_props(self.library, sex, name, [gim for gim, _socket in files])
            found = {"clip": name, "wand": True, "props": props, "prop_files": files}
        added = self._clip_files(name)
        if name and name == self._leisure_clip():
            added = self._outfit_props(sex, name, (found or {}).get("prop_files") or []) + added
        added = [pair for pair in added if pair not in (found or {}).get("prop_files", [])]
        if added:
            found = dict(found or {"clip": name, "wand": True, "props": []})
            found["prop_files"] = list(found.get("prop_files") or []) + added
        return found

    def _outfit_props(self, sex: str, name: str, files) -> list:
        """A leisure clip's props that no file cues (Sockets.outfit_clip_props), without the models among files."""
        from core.npk import accessory_sockets

        stems = {ntpath.basename(gim).lower() for gim, _socket in files}
        pairs = accessory_sockets.for_library(self.library).outfit_clip_props(sex).get(name.lower(), [])
        return [pair for pair in pairs if ntpath.basename(pair[0]).lower() not in stems]

    def _held_clip(self, gim, name, period=None):
        """
        A prop without a clip of its own in the leisure idle, posed by another of its clips and turned with another
        model's (accessory_sockets.HELD_IN_LEISURE: Knight of the Bus's sign), or None.
        """
        from core.npk import accessory_sockets
        from core.npk.neox_anim import HeldClip

        if not name or name != self._leisure_clip():
            return None
        held = accessory_sockets.for_library(self.library).held_props(self._emote_sex()).get(str(gim).lower())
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
            props = getattr(self, "pose_props", {}).get(self._pose_key(name), [])
            shown += [dict(item, path=None, pose_prop=True) for item in not_brought(props, shown)]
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
            if not (attach or on_socket(item)) or (attach or {}).get("parent") is not None:
                continue
            if item["name"] in hidden or item.get("owl") or item.get("pet"):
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
        return getattr(self, "pose_clips", {}).get(self._pose_key(name)) if name else None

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
            prop_key = (attach["gim"], name, self._emote_sex())
            if prop_key not in own:
                if item.get("owl"):
                    own[prop_key] = owl_clip(self.library, attach["gim"], name, self._emote_sex())
                elif item.get("pet"):
                    own[prop_key] = pet_clip(self.library, attach["gim"], name)
                else:
                    idle = attach.get("rest_clip")
                    idle = getattr(self, "_effect_idles", {}).get(str(attach["gim"]).lower(), idle)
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
                if attach.get("parent") is None and not item.get("pet") and not attach.get("worn"):
                    playing = self._held(playing, prop, attach, item.get("owl"))
            cache[key] = (item["mesh"], character, playing)  # held, so the ids stay unique
        return cache[key][2]

    def _held(self, playing, prop, attach, owl=False):
        """
        A held prop's clip, moved along with the wearer's hands. The prop comes from the outfit, but the hands are the
        wearer's and can be elsewhere than its clip expects: in body size II, or in an outfit of the other sex.
        """
        from core.mesh_converter.body_size import AdultClip, SizedClip
        from core.npk.accessory_sockets import AttachedClip, HandHeldClip

        character = playing.character
        adjusted = isinstance(character, AdultClip)
        made, height = (character.clip, character.height) if adjusted else (character, 1.0)
        bone, moved = attach["bone"], getattr(made, "source", None) is not None
        if moved:  # the prop is made for the emote's own body, or for the wearer's version of the emote
            bone = attach.get("emote") or bone
            made = made.source if owl or "emote" in attach else made.own
        if made is None or not (moved or (adjusted and not owl)) or bone not in made.bone_names:
            return playing
        made = SizedClip(made, height)  # the height takes the prop along: only the rest moves it
        try:
            held = HandHeldClip(playing, AttachedClip(made, prop, bone, attach["offset"], attach["tag"]), height)
        except Exception:  # pylint: disable=broad-except
            get_logger().debug("Could not fit %s to the hands", attach.get("gim"), exc_info=True)
            return playing
        return held if held.hands else playing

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
            dressed = dress_wardrobe_items(cache[key], skin, self._sex(), self.library, self.skin.currentData(),
                                           self._ghost())
            dyes = getattr(self, "outfit_dyes", None)
            dye_key = outfit_dye_key(self.library, path, texture) if dyes else ""
            dye = dyes.get(dye_key) if dyes else None
            if dye:  # baked away from the window (_bake_dyes): only what is ready is shown
                dressed = dye_outfit_items(self.library, dressed, path, dye, wait=False, texture=texture)
                baked = any(str(part.get("texture", "")).endswith("_dyed.png") for item in dressed
                            for part in item.get("parts", ()))
                if not baked:
                    # a dye picked before these pieces had loaded: bake it now, once per dye
                    from PySide6 import QtCore

                    from core.npk import outfit_dye

                    wanted = (dye_key, outfit_dye.dye_key(outfit_dye.clean(dye)))
                    if wanted not in self.__dict__.setdefault("_dyes_asked", set()):
                        self._dyes_asked.add(wanted)
                        QtCore.QTimer.singleShot(0, self._dye_unbaked)
            for item in dressed:
                item.setdefault("path", path if not item.get("body_piece") else None)
                items.append(item)
        return items

    def _dye_unbaked(self):
        """A worn outfit's dye isn't baked yet. The Creator bakes it (FaceMakeupDialog); the book's looks are baked
        on their loading thread, so nothing is left for them."""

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
        [(attachment id, .sfx, rig socket)] the dress rows hang on the character in clip name (attachment_effects):
        the worn pieces' own, and those the clip's own outfit gives it, whatever is worn.
        """
        tables = getattr(self.library, "tables", None)
        if tables is None or not name:
            return []
        sex, entries = self._emote_sex(), [entry for choice in self.wardrobe_choices() for entry in choice[2]]
        found = attachment_effects(tables, [entry for entry in entries if isinstance(entry, int)], self._sex(), name)
        for entry in entries:
            if isinstance(entry, tuple) and entry[0] == "emote":
                found += attachment_effects(tables, entry[2], entry[1], name)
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
        (gim, socket, node looks) of the animated models in the effects clip name shows: drawn as props playing their
        own clip, each as its nodes draw it.
        """
        from core.npk.sfx_effects import model_looks, own_clips, pose_clip
        from core.npk.sfx_particles import copied_model
        from gui.widgets.face_makeup_data import animated_models

        if not name or "+" in name or self.library is None:
            return []
        sex = self._emote_sex()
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
                        if not clip:  # no clip named: it plays the pose's (or one named after it), when it has it
                            clip = pose_clip(self._read_bytes, gim, name)
                            if clip is None:
                                continue
                        if clip.lower() != name.lower():
                            if clip.lower() not in own_clips(self._read_bytes, gim) or copied_model(
                                    self._read_bytes, sfx, gim):
                                continue
                            idles[gim.lower()] = clip  # a clip of its own (an insect's idle), whatever the pose
                            self._effect_paths()[gim.lower()] = (sfx, starts.get((sfx, socket), [0.0]))
                        # with the looks of the nodes showing it (sfx_effects.model_looks): load_pose_props
                        looks = model_looks(self._read_bytes, sfx).get(gim.lower(), ())
                        same = next((i for i, entry in enumerate(found) if entry[:2] == (gim, socket)), None)
                        if same is None:
                            found.append((gim, socket, looks))
                        else:
                            found[same] = (gim, socket, found[same][2] + tuple(l for l in looks if l not in found[same][2]))
            except Exception:
                get_logger().debug("Could not read the models of the effects of %s", name, exc_info=True)
            cache[key] = found
        return cache[key]

    def _sides(self) -> dict:
        """The face's pictures by side, or the one for both."""
        return self.dressed.get("sides") or {None: self.preview_image}

    def _dressed_face(self) -> list[dict]:
        items, _eyes = dress_face_items(
            self.library,
            self.face_items[1],
            self._sex(),
            self.face.currentData().rsplit("\\", 1)[-1],
            self.look(),
            self._sides(),
            self.dressed.get("eye"),
            self.dressed.get("eyebrow"),
        )
        return items

    def _scene_items(self):
        """
        (pieces, clip, (face, hair and worn pieces)) of the loaded character as the 3D view shows it: its makeup,
        hair dye, pose, offsets and body size. The Favourite book's looks are put together by it too (look_scene).
        """
        items = self._dressed_face()
        hair = self.worn_hair()
        hair_items = getattr(self, "hair_items", None)
        face_count = len(items)
        hair_list = []
        if hair is not None and hair_items is not None and hair_items[0] == self.hair_path():
            hair_list = dress_hair_items(hair_items[1], hair, self._dyed_hair(), self.library, self._sex())
            items += hair_list
        wardrobe = self._posed_wardrobe(self.wardrobe_items(self._sides(), complete=False))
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
            items = self._seamed(items, sized=False)
        else:
            items = self._seamed(self._sized_items(items), sized=True)
        return items, clip, groups

    def _seamed(self, items, sized):
        """The face's neck stub fitted onto an outfit of the other catalogue (body_size.fit_neck_seam), cached."""
        from core.mesh_converter import body_size

        deformer = self._size_deformer()
        if deformer is None or not deformer.plan.get("moves"):
            return items
        key = (tuple(id(item["mesh"]) for item in items), sized)
        cache = self._size_cache
        if cache.get("seam_key") != key:
            seamed = body_size.fit_neck_seam(items, deformer, sized)
            cache.update(seam_key=key, seam={id(a["mesh"]): b["mesh"] for a, b in zip(items, seamed)},
                         seam_from=[item["mesh"] for item in items])  # keeps the ids its key uses alive
        meshes = cache["seam"]
        return [dict(item, mesh=meshes.get(id(item["mesh"]), item["mesh"])) for item in items]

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
            if obj is None:  # the same piece under another clip only takes on the clip
                known = next((k for k in cache if k[:3] == key[:3] and k not in keep), None)
                if known is not None and cache[known].play(playing):
                    obj = cache[key] = cache.pop(known)
                    view.show_again(obj)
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
