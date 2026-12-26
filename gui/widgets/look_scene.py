"""
A saved look's character for the Favourite book: loaded and put together apart from the Creator's own, so that
looking at a look never changes the character being made, and shown in a small 3D view of its own.
"""

from __future__ import annotations

import math
import queue
import threading
from functools import cached_property, partial
from types import SimpleNamespace

from PySide6 import QtCore, QtGui

from core.logger import get_logger
from gui.widgets.cartoon_render import Shading
from gui.widgets.face_makeup_data import hair_is, hair_with_preset, outfit_dye_key, saved_dyes, saved_preset
from gui.widgets.character_parts import CharacterParts
from gui.widgets.face_makeup_widgets import GHOST_ROLE, POSE_ROLE, SOCKETS_ROLE, TEXTURE_ROLE
from gui.widgets.face_makeup_workers import (
    _bake_worker,
    _load_hair_worker,
    _load_meshes_worker,
    _load_part_worker,
    _load_pose_worker,
)
from gui.widgets.scene_render import SceneRenderWidget

FRAME_INTERVAL = 33  # about 30 frames a second: the pieces are posed on the CPU
# What the camera frames, from the feet (0) to the top of the head (1): the whole character on the clothes page, from
# the hips up (a cowboy shot) on the face page. Measured on a recording of the game.
FULL_BODY = (-0.19, 1.14)
COWBOY = (0.60, 1.05)


class _Picked:
    """A list with one thing picked, read as the Creator reads its lists."""

    def __init__(self, data=None, roles=None, offered=()):
        self._data, self._roles, self._offered = data, roles or {}, offered

    def currentData(self):
        return self._data

    def currentIndex(self):
        return 0

    def itemData(self, _row, role):
        return self._roles.get(role)

    def findData(self, wanted):
        return 0 if wanted in self._offered else -1


class _Caught:
    """Stands in for a worker's signal: keeps what it emits."""

    def __init__(self):
        self.result = ()

    def emit(self, *result):
        self.result = result


def _run(worker, signal, *args, **kwargs):
    """Run one of the Creator's workers on this thread; returns what it would have emitted."""
    caught = _Caught()
    worker(*args, signals=SimpleNamespace(**{signal: caught}), **kwargs)
    return caught.result


def _load(jobs, cancelled, results):
    """
    The loading thread. It is given no Qt object, nor the scene: had it the last reference to one, Qt would delete
    that on this thread, which can crash the app. What it loads goes into a plain queue.
    """
    loaded = []
    for what, key, call in jobs:
        if cancelled.is_set():
            return
        try:
            loaded.append((what, key, call(loaded) if what == "dye" else call()))
        except Exception as exc:
            get_logger().exception("Favourite book: loading a look's %s failed", what)
            loaded.append((what, key, (None, None, None, str(exc))))
    results.put(loaded)


def _bake_look_dyes(library, dyes, known, loaded):
    """The look's outfit dyes baked into the shared cache (face_makeup_data.dye_outfit_items), on the loading thread."""
    from gui.widgets.face_makeup_data import dye_outfit_items

    pieces = dict(known)
    pieces.update({key: value[1] for what, key, value in loaded if what == "part" and value and len(value) > 1})
    for part_key, (path, texture, colours) in dyes.items():
        if pieces.get(part_key):
            dye_outfit_items(library, pieces[part_key], path, colours, texture=texture)
    return None, None, None, ""


class LookScene(CharacterParts):
    """
    A look (creator_favourites.capture) loaded off the interface's thread, one piece after another, reusing what the
    Creator has loaded. The pieces are put together by the Creator's own methods, run on this look's picks. The book
    asks with poll() whether it has loaded.
    """

    def __init__(self, dialog, state: dict):
        self.state = state
        self.shaded = dialog.shading_action.isChecked()  # HPMA shading, as in the Creator
        self._shown_items = (None, [], set())
        self._results: queue.SimpleQueue = queue.SimpleQueue()
        self.ready = False
        self.failed = False
        self.cancelled = threading.Event()
        self.library, self.options = dialog.library, dialog.options
        self.faces, self.files = dialog.faces, dialog.files
        self.preview_image = None
        self._pick(dialog, state)
        # What the Creator has loaded of it already (only that: this would keep the rest after the Creator drops it)
        worn = {self._part_key(*choice) for choice in self.wardrobe_choices()}
        worn.difference_update(getattr(dialog, "_failed_parts", ()))
        loaded = getattr(dialog, "part_items", {})
        self.part_items = {key: loaded[key] for key in worn if key in loaded}
        pose = self._pose_key(self.pose_clip_name())
        self.pose_clips, self.pose_props = (
            {key: value for key, value in getattr(dialog, name, {}).items() if key == pose}
            for name in ("pose_clips", "pose_props")
        )
        self.face_items, self.hair_items = dialog.face_items, getattr(dialog, "hair_items", None)
        self.dressed = None

    def _pick(self, dialog, state):
        """The look's picks, found in the game's own lists for its sex (the Creator's may show the other one)."""
        self.face = _Picked(state.get("face"))
        sex = self._sex()
        self.shape, self.skin = _Picked(state.get("shape")), _Picked(state.get("skin"))
        self.choices = {}
        for kind in dialog.choices:
            wanted = (state.get("choices") or {}).get(kind)
            found = (option for option in self.options[sex][kind] if option.row.get("id") == wanted)
            self.choices[kind] = _Picked(next(found, None) if wanted is not None else None)
        wanted = state.get("hair")
        hairs = sorted(self.options["hair"]["hairs"], key=lambda hair: hair["sex"] != sex)
        hair = next((hair for hair in hairs if hair_is(hair, wanted)), None)
        if hair is not None:
            hair = hair_with_preset(hair, saved_preset(hair, wanted, state.get("hair_preset")))
        self.hair = _Picked(hair)
        colours = []
        texts = list(state.get("hair_colours") or ()) + [None, None]
        for combo, text in zip((dialog.hair_color1, dialog.hair_color2), texts):  # the same for both sexes
            colours.append(_Picked(combo.itemData(combo.findText(text)) if text else None))
        self.hair_color1, self.hair_color2 = colours
        self.wardrobe = {}
        for kind in dialog.wardrobe:
            wanted = (state.get("wardrobe") or {}).get(kind)
            entries = [e for side in (sex, "male" if sex == "female" else "female")
                       for e in self.options["wardrobe"]["items"].get(side, {}).get(kind, ()) if wanted and e["path"] == wanted]
            texture = (state.get("recolours") or {}).get(kind)
            entry = next((e for e in entries if e.get("texture") == texture), entries[0] if entries else {})
            colours = [shown for shown, _hex in entry.get("colours") or ()]  # a pet's colour
            roles = {
                TEXTURE_ROLE: (texture if texture in colours else None) if colours else entry.get("texture"),
                SOCKETS_ROLE: entry.get("sockets") or [],
                POSE_ROLE: entry.get("idle"),
                GHOST_ROLE: entry.get("ghost"),
            }
            self.wardrobe[kind] = _Picked(entry.get("path"), roles)
        self.flipped = set(state.get("flipped") or ())
        self.pose = _Picked(state.get("pose"), offered=[e["clip"] for e in self.options.get("poses", {}).get(sex, [])])

    def _owl_preview(self):  # an owl's landing plays only when it is picked in the Creator
        return False

    def _size_two(self):
        return self.state.get("body_size") == 2

    @property
    def body_shape(self):
        return self.state.get("body_shape") or {}

    @cached_property
    def outfit_dyes(self):  # the look's mythic outfit dyes ({outfit_dye_key: dye})
        return saved_dyes(self.library, self.state.get("outfit_dyes"), self.wardrobe_choices())

    # loading

    def start(self):
        threading.Thread(target=_load, args=(self._jobs(), self.cancelled, self._results), daemon=True).start()

    def poll(self) -> bool:
        """Take in what has loaded (on the interface's thread); True once, when it has."""
        if self.cancelled.is_set() or self.ready or self.failed:
            return False
        try:
            results = self._results.get_nowait()
        except queue.Empty:
            return False
        self._finished(results)
        return True

    def cancel(self):
        """Not wanted any more: stops after the piece being loaded, and lets go of the rest."""
        self.cancelled.set()
        self.ready = False

    def _jobs(self) -> list:
        """
        (what it loads, its key, the call) of each piece still to load. The calls are made later, on the loading
        thread: partial keeps what each was given, where a lambda would see these variables' last values.
        """
        library, sex, jobs = self.library, self._sex(), []
        folder, shape = key = self._mesh_key()
        if self.face_items is None or self.face_items[0] != key:
            args = (_load_meshes_worker, "meshes", library, key, self.faces.get(folder, []), self.files.get(folder, []))
            jobs.append(("face", key, partial(_run, *args, shape)))
        path = self.hair_path()
        if path is not None and (self.hair_items is None or self.hair_items[0] != path):
            jobs.append(("hair", path, partial(_run, _load_hair_worker, "hair", library, path)))
        for piece, texture, sockets in self.wardrobe_choices():
            part = self._part_key(piece, texture, sockets)
            if part not in self.part_items:
                args = (_load_part_worker, "part", library, piece, texture, sockets)
                jobs.append(("part", part, partial(_run, *args, sex=sex, key=part)))
        name = self.pose_clip_name()
        pose = self._pose_key(name)
        if name and self.pose_clips.get(pose) is None:
            entry = self._pose_entry(name) or {}
            props = {"props": entry.get("props", []), "files": entry.get("prop_files", [])}
            jobs.append(("pose", pose, partial(_run, _load_pose_worker, "pose", library, pose, **props)))
        dyes = {}
        for piece, texture, sockets in self.wardrobe_choices() if self.outfit_dyes else ():
            colours = self.outfit_dyes.get(outfit_dye_key(library, piece, texture))
            if colours:
                dyes[self._part_key(piece, texture, sockets)] = (piece, texture, colours)
        if dyes:
            jobs.append(("dye", None, partial(_bake_look_dyes, library, dyes, dict(self.part_items))))
        bake = (_bake_worker, "baked", 0, library, folder, sex, self.look(), None, self._face_texture(folder))
        bake += (self.options["hair"], self.hair_choice())
        jobs.append(("makeup", None, partial(_run, *bake)))
        return jobs

    def _finished(self, results):
        for what, key, result in results:
            error = result[-1] if result else "nothing loaded"
            value = result[1] if len(result) > 1 else None
            if error:
                get_logger().warning("Favourite book: a look's %s (%s): %s", what, key, error)
            if what == "face":
                self.face_items = (key, value) if value else None
            elif what == "hair":
                self.hair_items = (key, value) if value else None
            elif what == "part":
                self.part_items[key] = value or []  # the rest of the look still shows
            elif what == "pose":
                value = value or {}
                self.pose_clips[key], self.pose_props[key] = value.get("clip"), value.get("props", [])
            elif value is not None:
                self.preview_image, self.dressed = value, result[2]
        self.failed = self.face_items is None or self.dressed is None
        self.ready = not self.failed

    # showing

    def show_in(self, view) -> list:
        """Put the character in a view; returns its objects."""
        items, clip, groups = self._scene_items()
        objects = self._sync_objects(view, items, clip)
        faces = {item["name"] for item in groups[0]}
        self._shown_items = (self.face.currentData(), list(zip(items, objects)), faces)
        return objects


class LookView(SceneRenderWidget):
    """
    A character on the book's page. The view is opaque and paints the page itself behind the character (its
    backdrop), and clicks go through to the book.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(1, 1)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.show_bones = self.show_grid = False
        self.frame_interval = FRAME_INTERVAL
        self.scene: LookScene | None = None  # the look in the view
        self.shading = Shading(self)
        self.shading.changed.connect(self._shade)
        self._body = (0.0, 1.0)
        self.hide()

    def show_scene(self, scene: LookScene):
        if scene is not self.scene:
            self.clear()
            self.scene = scene
            bounds = self.scene_bounds(scene.show_in(self))
            if bounds is not None:
                self._body = (float(bounds[0][1]), float(bounds[1][1]))
            self._shade()

    def _shade(self):
        """HPMA shading for the look in the view; without one, its textures are let go."""
        scene = self.scene
        if scene is None:
            self.shading.apply(self, None, [])  # nothing to load
        else:
            self.shading.apply(self, scene.library.index, scene._shadings() if scene.shaded else [])

    def clear(self):
        self._frame_timer.stop()
        self.remove_objects(list(self.objects))
        self.scene = None
        self._shade()

    def frame_character(self, zoom: float):
        """Point the camera at the character: the whole of it at 0, the cowboy shot at 1."""
        feet, top = self._body
        low, high = (a + (b - a) * zoom for a, b in zip(FULL_BODY, COWBOY))
        height = max(top - feet, 1e-3)
        camera = self.camera
        middle = QtGui.QVector4D(0, feet + height * (low + high) / 2, 0, 1)
        distance = height * (high - low) / 2 / math.tan(math.radians(camera.fov_y) / 2)
        distance = max(camera.min_dist, min(distance, camera.max_dist))
        if camera.pos() != middle or camera.dist != distance:
            camera.focus([middle.x(), middle.y(), middle.z()])
            camera.dist = distance
            self.update()
