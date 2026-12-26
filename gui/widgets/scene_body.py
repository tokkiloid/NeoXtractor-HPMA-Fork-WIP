"""
The Creator's body sliders in the Scene Viewer, for any model with the game's human (biped) rig: the same round Body
button and panel (creator_body.BodyPanel). They shape the selected model and every piece on its rig, solved on its own
bones (body_size.rig_deformer); each model keeps its own shape, and the export takes it as shown. At rest only.
"""

from __future__ import annotations

import os
import threading

import numpy as np
from PySide6 import QtCore, QtGui

from core.language import tr
from core.logger import get_logger
from core.mesh_converter import body_size

MARGIN = 14  # from the view's edges, in pixels
# the game's pictures the button and panel draw (creator_body, creator_buttons), cut from the UI sheets
SHEET_SPRITES = (
    "pic_tongyong_anniu03_001",  # BUTTON_DISC
    "pic_mofacaifeng_tiaose_xian01_fen01",  # the sliders' line
    "pic_mofacaifeng_tiaose_xian01_fen02",  # and its star
    "btn_tongyong_changgui",  # Reset
    "btn_tongyong_jinyong",
)
LOOSE = ("bg_huixiang_youdi",)  # the panel's backdrop


def _bone_places(mesh) -> dict:
    """bone key -> its rest position (from the mesh's bind)."""
    places = {}
    for index, name in enumerate(mesh.bone_name or ()):
        if index < len(mesh.bone_matrix or ()):
            places[body_size.bone_key(name)] = np.asarray(mesh.bone_matrix[index], float).reshape(4, 4)[3, :3]
    return places


class _Sprites(QtCore.QObject):
    loaded = QtCore.Signal(object)


class SceneBody(QtCore.QObject):
    """The Body button and panel over the Scene Viewer's 3D view."""

    def __init__(self, window):
        super().__init__(window)
        from gui.widgets.creator_body import BodyPanel
        from gui.widgets.creator_buttons import _RoundButton
        from gui.widgets.face_makeup_widgets import BODY_FIGURE, BODY_UNITS, BUTTON_DISC

        self.window, self.view = window, window.view
        self.sprites: dict = {}  # shared with the button and the panel: filled in place when the game's art is read
        figure = self._kept_figure(BODY_FIGURE)
        if figure is not None:
            self.sprites[BODY_FIGURE] = figure
        self.fonts: dict = {}
        self._loading = False
        self._signals = _Sprites(self)
        self._signals.loaded.connect(self._sprites_loaded)
        self.target = []  # the pieces of the rig the sliders shape now

        self.button = _RoundButton(tr("Body"), self.sprites, 60, sprite=BODY_FIGURE, text="")
        self.button.set_units(BODY_UNITS)
        self.button.backdrop = BUTTON_DISC
        self.button.set_grows(self.button.update)
        self.button.setCheckable(True)
        self.button.setParent(self.view)
        self.button.hide()
        self.button.toggled.connect(self._toggled)
        self.panel = BodyPanel(self.sprites, self.fonts, self.view)
        self.panel.hide()
        self.panel.changed.connect(self._shape_changed)
        self.panel.set_measure(self._height)
        self.view.installEventFilter(self)
        window.tree.itemSelectionChanged.connect(self.refresh)

    @staticmethod
    def _kept_figure(name):
        from core.utils import get_application_path

        picture = QtGui.QPixmap(os.path.join(get_application_path(), "data", "creator", "body", name + ".png"))
        return None if picture.isNull() else picture

    # the game's art, read once when a human model is first picked
    def _load_art(self):
        if self._loading:
            return
        self._loading = True
        index = self.window._game_index()
        archive = self.window.archive()
        game = None
        try:
            from core.npk.stage_export import game_root_for

            game = game_root_for(archive.file_path) if archive is not None and getattr(archive, "file_path", None) else None
        except Exception:
            get_logger().debug("Scene Viewer body: no game folder", exc_info=True)
        if game is not None:
            try:
                from gui.widgets.face_makeup_widgets import game_fonts

                self.fonts.update(game_fonts(game))
            except Exception:
                get_logger().debug("Scene Viewer body: the game's fonts were not read", exc_info=True)
        if index is None:
            return

        def work():
            from gui.widgets.face_makeup_workers import LOOSE_SPRITES, read_loose_sprites, read_sheet_sprites

            try:
                sprites = read_sheet_sprites(index, SHEET_SPRITES.__contains__, SHEET_SPRITES)
                read_loose_sprites(index, {name: LOOSE_SPRITES[name] for name in LOOSE if name in LOOSE_SPRITES}, sprites)
            except Exception:
                get_logger().exception("Scene Viewer body: the game's art could not be read")
                return
            try:
                self._signals.loaded.emit(sprites)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _sprites_loaded(self, sprites):
        from gui.widgets.scene_render import pil_to_qimage

        for name, image in sprites.items():
            self.sprites[name] = QtGui.QPixmap.fromImage(pil_to_qimage(image))
        self.panel.rescale()
        self.button.update()
        self._place()

    def _rig_of(self, obj) -> list:
        """obj and every other piece on the same rig: placed alike, their shared bones at the same rest places."""
        mine = _bone_places(self._base(obj))
        if not any(name.startswith("bip001") for name in mine):
            return []
        members = []
        for other in self.window._objects.values():
            if other is not obj and not np.allclose(other.neox_matrix, obj.neox_matrix, atol=1e-4):
                continue
            places = _bone_places(self._base(other))
            shared = [name for name in places if name in mine and name.startswith("bip001")]
            if shared and all(np.allclose(places[name], mine[name], atol=1e-3) for name in shared):
                members.append(other)
        names = set()
        for member in members:
            names.update(_bone_places(self._base(member)))
        return members if body_size.is_human_rig(names) else []

    @staticmethod
    def _base(obj):
        """The model as loaded, before the sliders."""
        return getattr(obj, "body_base", None) or obj.mesh

    def refresh(self):
        """Show the button for a picked human model; the panel follows its shape."""
        selected = self.window.selected_objects()
        target = next((rig for rig in map(self._rig_of, selected) if rig), [])
        if not selected:  # nothing picked: the last model stays while it is in the scene
            target = [obj for obj in self.target if obj.id in self.window._objects]
        self.target = target
        if target:
            self._load_art()
            self.panel.set_shape(getattr(target[0], "body_shape", {}) or {})
        else:
            self.button.setChecked(False)
        self.button.setVisible(bool(target))
        self._place()

    def _shape_changed(self, shape: dict):
        shape = body_size.clean_shape(shape)
        if not self.target:
            return
        bases = [self._base(obj) for obj in self.target]
        try:
            deformer = body_size.rig_deformer(bases, shape, self._chain(self.target))
        except Exception:
            get_logger().exception("Scene Viewer body: the shape could not be made")
            return
        for obj, base in zip(self.target, bases):
            obj.body_base = base
            obj.body_shape = dict(shape)
            obj.set_mesh(deformer.apply(base) if deformer is not None else base)
        self.view._bones_dirty = True
        self.view.update()
        self.panel.refresh_height()

    def _chain(self, pieces) -> dict | None:
        """
        The model's bone chain (body_size.skeleton_chain): a .skeleton beside one of its pieces (the canon
        characters), else the player's deformer skeleton for pieces in the boy or girl folders; None: BIPED_CHAIN.
        """
        index = self.window._game_index()
        if index is None:
            return None
        cache = self.__dict__.setdefault("_chains", {})
        for obj in pieces:
            path = (obj.path or "").lower()
            if not path:
                continue
            folder = path.rsplit("\\", 1)[0] + "\\"
            if folder not in cache:
                cache[folder] = None
                try:
                    found = [p for p in index.manifest() if p.lower().startswith(folder) and p.lower().endswith(".skeleton")
                             and "\\" not in p[len(folder):]]
                    sex = body_size.sex_of(path)
                    if not found and sex is not None and "\\appearance\\" in path:
                        found = [body_size.DEFORMER_SKELETONS[sex]]
                    if found:
                        from core.npk import neox_anim

                        data = index.read(found[0])
                        data = data[0] if isinstance(data, tuple) else data
                        cache[folder] = body_size.skeleton_chain(neox_anim.Skeleton(data)) if data else None
                except Exception:
                    get_logger().debug("Scene Viewer body: no skeleton for %s", path, exc_info=True)
            if cache[folder]:
                return cache[folder]
        return None

    def _height(self):
        """The model's height in model units as shown (lowest to highest point), or None."""
        lows, highs = [], []
        for obj in self.target:
            if obj.id in self.window._objects and obj.mesh.position:
                heights = np.asarray(obj.mesh.position, float).reshape(-1, 3)[:, 1]
                lows.append(heights.min())
                highs.append(heights.max())
        return (max(highs) - min(lows)) if highs else None

    def _toggled(self, on: bool):
        if on and not self.target:
            self.button.setChecked(False)
            return
        if on:
            self.panel.show()
            self.panel.raise_()
            self.panel.refresh_height()
        else:
            self.panel.close_animated()
        self._place()

    def _place(self):
        rect = self.view.rect()
        self.button.move(rect.width() - self.button.width() - MARGIN, rect.height() - self.button.height() - MARGIN)
        self.button.raise_()
        self.panel.resize(self.panel.sizeHint())
        self.panel.move(rect.width() - self.panel.width(), MARGIN)

    def eventFilter(self, obj, event):
        if obj is self.view and event.type() == QtCore.QEvent.Type.Resize:
            self._place()
        return False
