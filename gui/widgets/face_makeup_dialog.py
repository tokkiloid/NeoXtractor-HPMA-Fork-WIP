"""
Main Character Creator: build a character like the game's editor (face, shape, skin tone, makeup, eyes, hair and
dye, outfit and accessories), preview it in 3D and export it as GLB / PMX / OBJ.
"""

from __future__ import annotations

import math
import ntpath
import os
import re
import threading
import numpy as np
import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets
from core import language
from core.caches import cache_of
from core.language import tr
from core.logger import get_logger
from gui.widgets.face_makeup_data import (  # noqa: F401
    KINDS,
    OWL_POSE,
    OWL_PREVIEW,
    WARDROBE,
    _hair_data,
    _library,
    _wardrobe,
    dress_face_items,
    dress_hair_items,
    dress_wardrobe_items,
    dye_outfit_items,
    hair_with_preset,
    load_face_items,
    load_wardrobe_items,
    outfit_colormap,
    colour_version,
    outfit_dye_key,
    owl_clip,
    pet_clip,
    pose_items,
    prop_clip,
    prop_key,
    is_pose_prop,
    saved_dyes,
    write_props,
    write_alone_pmx_vmd,
    write_pet_pmx_vmd,
    release_caches,
)
from gui.widgets.cartoon_render import SETTING as SHADING_SETTING, Shading
from gui.widgets.character_parts import CharacterParts, _choice_of, _detail_key  # noqa: F401  (also their old home)
from gui.widgets.creator_buttons import dye_seal
from gui.widgets.creator_effects import CreatorEffects
from gui.widgets.creator_motion import Departure, Entrance, TabGlow
from gui.widgets.creator_poses import LEISURE_SETTING, CreatorPoses
from gui.widgets.creator_pointer import GamePointer
from gui.widgets.creator_switch import SWITCH_SIZE, SexSwitch, TapGlows
from gui.widgets.flat_stage import SETTING as STAGE_SETTING, STAGES, load_worker as load_stage_worker
from gui.widgets.face_makeup_widgets import (  # noqa: F401
    ARROW_UNITS,
    BROWSE_UNITS,
    BUTTON_DISC,
    CREATOR_STYLE,
    FACE_ITEM,
    FILTER_X_AT,
    FILTER_X_UNITS,
    FLIP_DETAIL_PARTS,
    FLIP_UNITS,
    PC_SCREEN,
    RESET_UNITS,
    SORT_DISC,
    SORT_UNITS,
    VIEW_BUTTONS_UP,
    VIEW_BUTTONS_X,
    BODY_FIGURE,
    BODY_UNITS,
    FAVOURITE_UNITS,
    ICON_ROLE,
    TAB_GAP_UNITS,
    TAB_ICON_UNITS,
    TAB_UNITS,
    RARITY_ROLE,
    SHORT_LABELS,
    SOCKETS_ROLE,
    TEXTURE_ROLE,
    COLOURS_ROLE,
    TRAIT_ROLE,
    ORDER_ROLE,
    POSE_ROLE,
    LEISURE_ROLE,
    GHOST_ROLE,
    SORT_ROLE,
    TAGS_ROLE,
    LIST_BACK,
    LOCAL_ROLE,
    RAIL_BACK,
    STRIP_BACK,
    TAB_SPARK,
    _AllTiles,
    _DragScroll,
    _FavouriteButton,
    _FilterButton,
    _FilterPanel,
    _GameMenu,
    _FilterRow,
    _MenuBack,
    _PlateBar,
    _PlateButton,
    _ScrollMarker,
    _WordTab,
    _WordTabBar,
    game_font_style,
    item_text,
    game_fonts,
    _ArrowButton,
    _ExpandArrow,
    _RoundButton,
    _SearchBox,
    _SlotTabs,
    _DetailsSmoke,
    _LayerPanel,
    _HidePopup,
    _Backdrop,
    _BodySizeButton,
    _ItemTitle,
    _EmptyNote,
    _SwatchPopup,
    DYE_PRESETS,
    _TabSparkles,
    _Tiles,
    _sprite,
    gu,
    list_width,
    rail_width,
    scaled_style,
    set_ui_scale,
    tuned,
    ui_scale,
)
from gui.widgets.face_makeup_workers import (  # noqa: F401
    _Signals,
    _bake_worker,
    _load,
    _load_hair_worker,
    _load_icons,
    _load_item_icons,
    _load_meshes_worker,
    _load_part_worker,
    _load_ui_sprites_early,
    export_face,
)

COLOURS_OVER, COLOURS_TOP = 13, 74  # the hair colours: this far over the list's edge, this far down (units)
ARROW_PAST = 56  # the list's arrow is this much further right beside them
PRESET_SWATCHES = 8  # basic hairstyles have up to eight preset colours (some can also be dyed, as in the game)
PET_SWATCHES = 6  # a pet's own colours and its dyes (the game has up to four)


# Pieces and pose clips kept besides the ones in use, so that going back to a recent one is quick
RECENT_PIECES = 6
RECENT_CLIPS = 6


def _kept_pictures() -> dict:
    """Button pictures kept with the app (data/creator/...), name -> QPixmap: they show at once."""
    from core.utils import get_application_path  # pylint: disable=import-outside-toplevel
    from gui.widgets.creator_buttons import TAILOR_BAND, TAILOR_ICON  # pylint: disable=import-outside-toplevel

    kept = {}
    for folder, name in (("body", BODY_FIGURE), ("tailor", TAILOR_ICON), ("tailor", TAILOR_BAND)):
        picture = QtGui.QPixmap(os.path.join(get_application_path(), "data", "creator", folder, name + ".png"))
        if not picture.isNull():
            kept[name] = picture
    return kept


def _keep_recent(cache: dict, used, recent: int) -> None:
    """Drop a cache's oldest entries: the used ones stay (now its newest), and so do the `recent` latest others."""
    for key in used:
        if key in cache:
            cache[key] = cache.pop(key)
    others = [key for key in cache if key not in used]
    for key in others[: max(0, len(others) - recent)]:
        del cache[key]


_TRIMMED: dict = {}


def _trimmed(pixmap):
    """
    The sprite cut to its visible pixels: the rail sprites carry different empty margins, so scaled as they are the
    coat looks big and the face small; trimmed, every icon fills the button's box the same way.
    """
    if pixmap is None:
        return None
    key = pixmap.cacheKey()
    if key not in _TRIMMED:
        image = pixmap.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes())
        pixels = pixels.reshape(image.height(), image.bytesPerLine())[:, : image.width() * 4]
        visible = pixels[:, 3::4] > 24  # its alpha: all at once, as pixel by pixel froze the window for seconds
        if not visible.any():
            _TRIMMED[key] = pixmap
        else:
            rows, columns = np.flatnonzero(visible.any(axis=1)), np.flatnonzero(visible.any(axis=0))
            left, top, right, bottom = int(columns[0]), int(rows[0]), int(columns[-1]), int(rows[-1])
            side = max(right - left, bottom - top) + 1  # square, centred: tall and wide icons stay in shape
            cx, cy = (left + right) / 2, (top + bottom) / 2
            box = QtCore.QRect(int(cx - side / 2), int(cy - side / 2), side, side)
            square = QtGui.QPixmap(side, side)
            square.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(square)
            painter.drawPixmap(0, 0, pixmap, box.x(), box.y(), side, side)
            painter.end()
            _TRIMMED[key] = square
    return _TRIMMED[key]


def game_tables_tag_names(library) -> dict:
    """{tag key: the game's name} (cached by game_tables); {} before the game data is loaded."""
    if library is None:
        return {}
    from core.npk import game_tables

    return game_tables.tag_names(library.tables)


class _PageStack(QtWidgets.QStackedWidget):
    """The list's pages, as tall as the shown one: a stack takes its tallest page's height, so a short or
    searched list could be scrolled far into blank space."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(lambda _number: self.updateGeometry())

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()

    def minimumSizeHint(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()


def _mesh_name(path: str | None) -> str:
    return (path or "").replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()


class FaceMakeupDialog(CharacterParts, CreatorPoses, CreatorEffects, QtWidgets.QDialog):
    def __init__(self, main_window, game, folder=None):
        # No owner, like NeoXtractor's viewer windows: its own taskbar button, minimised and switched to on its own
        super().__init__(None)
        settings = self._settings()
        if not _creators(main_window):  # beside another one it keeps that one's language: they share the game data
            language.use(settings.get(language.SETTING, "en") if settings is not None else "en")
        self.main_window = main_window
        self.game = game
        self.wanted_folder = folder
        self.library = None
        self.faces: dict[str, list[str]] = {}
        self.files: dict[str, list[str]] = {}
        self.options: dict[str, dict] = {}
        self.generation = 0
        self.preview_image = None
        self.setWindowTitle(tr("Main Character Creator"))
        self.setWindowFlag(QtCore.Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)
        screen = QtGui.QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 1600, 1000)
        self.resize(max(1280, int(area.width() * 0.94)), max(800, int(area.height() * 0.92)))
        self.fonts = game_fonts(game)  # the game's own title and text faces, when installed
        if self.fonts.get("body"):
            self.setFont(QtGui.QFont(self.fonts["body"]))
        self._scaled_to = None  # the scale everything was last sized for (see _apply_scale)
        self._scale_timer = QtCore.QTimer(self)
        self._scale_timer.setSingleShot(True)
        self._scale_timer.setInterval(60)
        self._scale_timer.timeout.connect(self._apply_scale)

        self._make_lists()

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sprites: dict[str, QtGui.QPixmap] = {}  # the game's UI sprites, filled once they load
        self.sprites.update(_kept_pictures())

        self._build_bars()
        # What is on the other side: the mesh paths of earrings and brooches, the _detail_key of face details
        self.flipped: set[str] = set()
        self.all_catalogues = False  # both sexes' lists, whichever body is worn (the switch's non-binary disc)

        self._build_panels(root)

        self._build_overlays()
        self._build_flip_buttons()

        self.hidden_slots: set[str] = set()  # worn pieces the Hide popup takes off the character
        self.hide_popup = _HidePopup(self.sprites, self)
        self.hide_popup.toggled.connect(self._hide_slot)
        self.entrance, self.departure = Entrance(self, ui_scale), Departure(self, ui_scale)
        from gui.widgets.creator_toast import Toast

        self.toast = Toast(self, ui_scale, lambda: self.fonts)  # "Exported ... successfully", as the game tells
        self._close_now = False
        self.expand_arrow = _ExpandArrow(self.sprites, self.stage)
        self.expand_arrow.clicked.connect(self._toggle_expanded)
        self.list_expanded = False

        self.notes = QtWidgets.QLabel(tr("Loading the game's makeup data…"), self.stage)
        self.notes.setObjectName("creatorNotes")
        self.notes.setWordWrap(True)
        self.notes.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._panels_hidden = False
        self._update_size_button()

        self.face_items = None  # (key, items) of the loaded face meshes
        self.dressed = None  # the last bake for the 3D view
        self.objects3d = []
        self._focused_face = None
        self.eye_preview = QtWidgets.QLabel(self.preview)  # iris inset, bottom-right of the preview
        self.eye_preview.setFixedSize(150, 150)
        self.eye_preview.setStyleSheet("background: #202020; border: 1px solid #444")
        self.eye_preview.hide()
        self.eye_image = None
        self.brow_preview = QtWidgets.QLabel(self.preview)  # eyebrow inset, above the iris
        self.brow_preview.setFixedSize(150, 150)
        self.brow_preview.setStyleSheet("background: #202020; border: 1px solid #444")
        self.brow_preview.hide()
        self.brow_image = None
        self.hair_preview = QtWidgets.QLabel(self.preview)  # the dyed hair texture, appears above the eyebrow
        self.hair_preview.setFixedSize(150, 150)
        self.hair_preview.setStyleSheet("background: #202020; border: 1px solid #444")
        self.hair_preview.hide()
        self.list_drag = _DragScroll(self.panel_scroll)
        self.filter_drag = _DragScroll(self.filter_scroll)
        self.list_drag.watch_children()
        self.skin_drag = _DragScroll(self.skin_column)
        self.rail_drag = _DragScroll(self.rail_scroll)
        self.rail_drag.watch_children()
        self._show_category(self.category_number("all"))

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._bake)
        self._signals = _Signals(self)
        self._signals.loaded.connect(self._loaded)
        self._signals.icons.connect(self._set_icons)
        self._signals.baked.connect(self._baked)
        self._signals.meshes.connect(self._meshes_loaded)
        self._signals.hair.connect(self._hair_loaded)
        self._signals.part.connect(self._part_loaded)
        self._signals.item_icons.connect(self._item_icons_loaded)
        self._signals.ui_sprites.connect(self._ui_sprites_loaded)
        self._signals.pose.connect(self._pose_loaded)
        self._signals.stage.connect(self._stage_loaded)
        self._signals.tap.connect(self.tap_glows.set_parts)
        self._signals.pointers.connect(self.game_pointer.set_pointers)
        from gui.widgets.character_anim_export import _game_options

        opened = self.entrance.over  # the sprites first, then the opening animation, then the rest
        threading.Thread(target=_load, args=(game, self._signals, _game_options(), opened), daemon=True).start()
        threading.Thread(target=_load_ui_sprites_early, args=(game, self._signals, opened), daemon=True).start()

    def _make_lists(self):
        """The choices' combo boxes: the rest of the window reads them, the panels show most as tile grids."""
        # The choices live in combo boxes (the rest of the dialog reads them); the panels show most of them as
        # tile grids that share the combo's item list
        def combo(tip=None, visible=20):
            box = QtWidgets.QComboBox()
            box.setMaxVisibleItems(visible)
            if tip:
                box.setToolTip(tip)
            return box

        self.face = combo()
        self.shape = combo()
        self.skin = combo()
        self.preset = combo()  # the game's face presets (face model + shape), shown as tiles
        self.choices: dict[str, QtWidgets.QComboBox] = {kind: combo() for kind, _label in KINDS}
        self.hair = combo("A dyeable hairstyle, shown on the head and exported with the face.")
        self.hair_color1 = combo("Main hair colour (where the dye mask is red).")
        self.hair_color2 = combo(
            "Second colour: two-tone hair blends from it to the main colour. "
            "Leave on \"Same as colour 1\" for one colour."
        )
        self.wardrobe: dict[str, QtWidgets.QComboBox] = {kind: combo() for kind, _label in WARDROBE}
        self.pose = combo("A standing pose, played in the 3D view.")
        for box in (self.preset, self.pose, self.wardrobe["earring"], self.wardrobe["glasses"], *self.choices.values()):
            box.setProperty(FACE_ITEM, True)  # the game's face part: larger icons

    def _build_bars(self):
        """The bars floating on the stage: the 3D / Texture switch with the look menu (top right), and add to scene /
        save / export (bottom right)."""
        # Floating bars (put on the stage below): view switch + look popover (top right), scene / save / export
        self.view_bar = _WordTabBar(self.sprites)
        self.view_bar.setObjectName("creatorViewBar")
        bar = self.view_bar.row
        self.view_buttons = QtWidgets.QButtonGroup(self)
        for number, (label, tip) in enumerate((("3D", "The character in 3D"), ("Texture", "The baked face texture"))):
            button = _WordTab(self.sprites, tr(label))
            button.setAccessibleDescription(tr(tip))
            button.setChecked(number == 0)
            self.view_buttons.addButton(button, number)
            bar.addWidget(button)
        options = _ArrowButton(self.sprites)
        options.setAccessibleName(tr("Look and preview options"))
        options.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        popover = _GameMenu(self.sprites, "hide", options)
        popover.addAction(tr("Random look")).triggered.connect(lambda _checked=False: self._randomize())
        popover.addAction(tr("Clear makeup")).triggered.connect(lambda _checked=False: self._clear())
        popover.addSeparator()
        self.shading_action = popover.addAction(tr("HPMA shading"))
        self.shading_action.setCheckable(True)
        self.shading_action.setToolTip(
            tr("Light characters as the game does, in the Favourite book too. Exports do not change.")
        )
        popover.setToolTipsVisible(True)
        settings = self._settings()
        self.shading_action.setChecked(settings is None or bool(settings.get(SHADING_SETTING, True)))
        self.shading_action.toggled.connect(self._shading_toggled)
        self.leisure_action = popover.addAction(tr("Leisure idle"))
        self.leisure_action.setCheckable(True)
        self.leisure_action.setToolTip(
            tr("With no pose chosen, the outfit plays its second idle, with the props the game shows in it.")
        )
        self.leisure_action.setChecked(settings is not None and bool(settings.get(LEISURE_SETTING, False)))
        self.leisure_action.toggled.connect(self._leisure_toggled)
        self.shading = Shading(self)
        self.shading.changed.connect(self._update_shading)
        popover.addSeparator()
        self.stage_actions = QtGui.QActionGroup(self)
        saved = settings.get(STAGE_SETTING, "") if settings is not None else ""
        for key, label in [("", "None")] + [(key, stage[0]) for key, stage in STAGES.items()]:
            action = self.stage_actions.addAction(popover.addAction(tr(label)))
            action.setCheckable(True)
            action.setData(key)
            action.setChecked(key == (saved if saved in STAGES else ""))
            if key:
                action.setToolTip(
                    tr("Drag to turn the character, scroll to zoom. Close up, right-drag looks up or down.")
                )
        self.stage_actions.triggered.connect(self._stage_picked)
        self.own_app = QtWidgets.QApplication.instance().property("creator_app")  # creator_app.App, or None
        if self.own_app is not None:  # NeoXtractor has the language in its settings
            popover.addSeparator()
            for code, name in language.LANGUAGES.items():
                if code != language.current():
                    popover.addAction(name).triggered.connect(
                        lambda _checked=False, code=code: self.own_app.use_language(code)
                    )
        options.setMenu(popover)
        bar.addWidget(options)

        self.action_bar = _PlateBar()
        add_scene = _PlateButton(self.sprites, tr("Add to Scene Viewer"), arrow=False)
        add_scene.setAccessibleDescription(
            tr("Put this character (shape, makeup, eyes, eyebrows, dyed hair and outfit) into the "
            "Scene Viewer, to export it together with other parts.")
        )
        add_scene.clicked.connect(self._add_to_scene)
        save = _PlateButton(self.sprites, tr("Save texture"))
        save.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        save_menu = _GameMenu(self.sprites, "dropdown", save)
        for label, tip, slot in (
            ("Face texture as PNG", "The face texture with the makeup baked in.", self._save_texture),
            (
                "Makeup only as PNGs",
                "The makeup without the face: see-through images as big as the face texture, in the same place. "
                "One each for lips, eyebrow, blush and eyeshadow, one with all of them, and the face without makeup.",
                self._save_makeup_layers,
            ),
            (
                "Eye texture as PNG",
                "The iris texture (like eye_01.png) with the chosen eye type and colour.",
                self._save_eye_texture,
            ),
            (
                "Eyebrow texture as PNG",
                "The separate eyebrow mesh's texture in the chosen eyebrow colour.",
                self._save_eyebrow_texture,
            ),
            (
                "Hair texture as PNG",
                "The chosen hairstyle's texture in the chosen dye colours.",
                self._save_hair_texture,
            ),
            (
                "Outfit texture as PNG",
                "The worn outfit's texture in the chosen dye colours (mythic outfits that can be dyed).",
                self._save_outfit_texture,
            ),
        ):
            action = save_menu.addAction(tr(label))
            action.setToolTip(tr(tip))
            action.triggered.connect(lambda _checked=False, slot=slot: slot())
        save_menu.setToolTipsVisible(True)
        save.setMenu(save_menu)
        export = _PlateButton(self.sprites, tr("Export"))
        export.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        export_menu = _GameMenu(self.sprites, "dropdown", export)
        for label, fmt in (("PMX", "pmx"), ("FBX", "fbx"), ("OBJ", "obj")):  # GLB: through the Scene Viewer
            export_menu.addAction(tr(label)).triggered.connect(lambda _checked=False, fmt=fmt: self._export(fmt))
        for label, fmt, tip in (
            ("Pose as VMD", "vmd", "The chosen pose as an MMD motion for the PMX this exports."),
            ("Pose as FBX", "fbx_character", "The chosen pose on the game's default character, as FBX."),
        ):
            action = export_menu.addAction(tr(label))
            action.setToolTip(tr(tip))
            action.triggered.connect(lambda _checked=False, fmt=fmt: self._export_pose(fmt))
        action = export_menu.addAction(tr("Pose effects (source JSON)"))
        action.setToolTip(tr("The chosen pose's effect cues, sockets, effect trees and motion paths, as JSON."))
        action.triggered.connect(self._export_pose_effects)
        export_menu.setToolTipsVisible(True)
        try:  # the PMX switches only change PMX exports: in their own submenu
            from core.mesh_converter.formats.pmx import pmx_option_actions

            pmx_menu = _GameMenu(self.sprites, "dropdown", export_menu, tr("PMX options"))
            export_menu.addMenu(pmx_menu)
            self.pmx_actions = pmx_option_actions(pmx_menu)
            for action in self.pmx_actions:  # shown in the app's language (the switches go by setting, not text)
                action.setText(tr(action.text()))
                action.setToolTip(tr(action.toolTip()))
                pmx_menu.addAction(action)
            pmx_menu.setToolTipsVisible(True)
        except Exception:
            self.pmx_actions = ()
        export.setMenu(export_menu)
        for button in (add_scene, save, export):
            self.action_bar.row.addWidget(button)
        self.export_buttons = [add_scene, save, export]
        for button in self.export_buttons:
            button.setEnabled(False)

    def _build_panels(self, root):
        """The stage filling the window, and over it the icon rail with the Favourite book, the item list with its
        title, search and Filter, and one rail button and list page per category."""
        # The stage (3D view or texture, with floating buttons) fills the window; over it: icon rail | item list
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root.addLayout(body, 1)
        self.rail = QtWidgets.QFrame()
        self.rail.setObjectName("creatorRail")
        # The buttons keep the game's size and scroll (wheel or drag, no bar) when the window is too short
        rail_frame = QtWidgets.QVBoxLayout(self.rail)
        rail_frame.setContentsMargins(0, 0, 0, 0)
        self.rail_scroll = QtWidgets.QScrollArea()
        self.rail_scroll.setWidgetResizable(True)
        self.rail_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.rail_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rail_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rail_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.rail_buttons = QtWidgets.QWidget()
        self.rail_scroll.setWidget(self.rail_buttons)
        rail_frame.addWidget(self.rail_scroll)
        # The game's Favourite book under the rail: saved looks (creator_favourites)
        self.favourite_button = _FavouriteButton()
        self.favourite_button.set_grows(self._draw_favourite)
        self.favourite_button.setObjectName("creatorFavourite")
        self.favourite_button.setText(tr("Favourite"))
        self.favourite_button.setAccessibleDescription(tr("Saved looks"))
        self.favourite_button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.favourite_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.favourite_button.setStyleSheet(
            "QToolButton#creatorFavourite { background: transparent; border: none; color: #d9cdb4; }"
            "QToolButton#creatorFavourite:hover { color: #ffffff; }"
            "QToolButton#creatorFavourite:disabled { color: #7d7566; }"
        )
        self.favourite_button.setEnabled(False)  # until there is a character to save, or lists to wear a look from
        self.favourite_button.clicked.connect(self._open_favourites)
        rail_frame.addWidget(self.favourite_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        rail_layout = QtWidgets.QVBoxLayout(self.rail_buttons)
        rail_layout.setContentsMargins(0, 6, 0, 6)
        body.addWidget(self.rail)
        self.panel = QtWidgets.QFrame()
        self.panel.setObjectName("creatorPanel")
        panel_layout = QtWidgets.QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(0, 8, 4, 8)  # the pages keep their own margin (room for halos)
        panel_layout.setSpacing(4)
        self.panel_title = QtWidgets.QLabel()
        self.panel_title.setObjectName("creatorTitle")
        self.panel_title.setContentsMargins(8, 0, 0, 0)
        self.panel_title.setText(tr("New Look Mirror"))
        panel_layout.addWidget(self.panel_title)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setAccessibleName(tr("Search by name or file"))
        self.filter.setClearButtonEnabled(False)
        self.filter.textChanged.connect(self._filter_changed)
        self.search_box = _SearchBox(self.filter, self.sprites)
        self.search_box.hide()  # shown with the expanded list
        self.search_row = QtWidgets.QHBoxLayout()
        self.search_row.setContentsMargins(8, 0, 0, 0)
        self.search_row.addWidget(self.search_box)
        panel_layout.addLayout(self.search_row)
        self.slot_strip = QtWidgets.QWidget()
        strip_layout = QtWidgets.QVBoxLayout(self.slot_strip)
        strip_layout.setContentsMargins(16, 12, 4, 0)
        self.slot_stack = QtWidgets.QStackedWidget()
        strip_layout.addWidget(self.slot_stack)
        panel_layout.addWidget(self.slot_strip)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # scrolled by drag or wheel
        self.pages = _PageStack()
        scroll.setWidget(self.pages)
        panel_layout.addWidget(scroll, 1)
        self.panel_scroll = scroll
        self.empty_note = _EmptyNote(self.sprites, scroll)  # the game's crest when nothing is left to show
        # The game's Filter under the list: it opens the Rarity / Trait checklists in the list's place
        self.filter_panel = _FilterPanel(self.sprites)
        self.filter_panel.changed.connect(self._item_filter_changed)
        # The open Filter: one layer over the list and the scene from under the title, the search
        # bar on top (it moves in while the Filter is open), then the checklists, on the game's fading backdrop
        self.filter_overlay = _Backdrop(self.sprites, self)
        overlay_layout = QtWidgets.QVBoxLayout(self.filter_overlay)
        overlay_layout.setContentsMargins(0, 8, 0, 8)
        overlay_layout.setSpacing(4)
        self.filter_search_row = QtWidgets.QHBoxLayout()
        self.filter_search_row.setContentsMargins(8, 0, 70, 0)
        overlay_layout.addLayout(self.filter_search_row)
        self.filter_overlay.hide()
        self.filter_scroll = QtWidgets.QScrollArea()
        self.filter_scroll.setWidgetResizable(True)
        self.filter_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.filter_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filter_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.filter_scroll.setWidget(self.filter_panel)
        overlay_layout.addWidget(self.filter_scroll, 1)
        self.filter_panel.set_wide(True)
        self.filter_button = _FilterButton(self.sprites)
        self.filter_button.setObjectName("creatorFilter")
        self.filter_button.setCheckable(True)
        self.filter_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.filter_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.filter_button.setAccessibleDescription(tr("Show only some rarities or traits"))
        self.filter_button.toggled.connect(self._toggle_filter_panel)
        # As in the game: "Filtered" with an X inside its box to clear it while the Filter hides something
        self.filter_reset = _RoundButton(
            tr("Clear the filter"), self.sprites, sprite="pic_goumaijinbi_guanbi", text="×"
        )
        self.filter_reset.setParent(self.filter_button)
        self.filter_reset.backdrop = SORT_DISC
        self.filter_reset.set_units(FILTER_X_UNITS)
        self.filter_reset.clicked.connect(self.filter_panel.reset)
        self.filter_reset.hide()
        self.rare_first = True  # Mythic first
        self.sort_button = _RoundButton(
            tr("Rarest first (click for the most common first)"), self.sprites, 56, sprite="icon_shengxu", text="⇅"
        )
        self.sort_button.backdrop = SORT_DISC
        self.sort_button.set_units(SORT_UNITS)
        self.sort_button.set_grows(self.sort_button.update)
        self.sort_button.clicked.connect(self._flip_sort)
        self.filter_bar = QtWidgets.QWidget()
        self.filter_bar.setObjectName("creatorFilterBar")  # see-through: it also sits on the open Filter's gradient
        filter_row = QtWidgets.QHBoxLayout(self.filter_bar)
        filter_row.setContentsMargins(0, 0, 0, 0)  # the Filter's own clear border keeps its box off the edge
        filter_row.setSpacing(0)
        filter_row.addWidget(self.filter_button)
        filter_row.addWidget(self.sort_button)
        filter_row.addStretch(1)
        panel_layout.addWidget(self.filter_bar)
        self._update_filter_button()
        self.scroll_marker = _ScrollMarker(self.panel_scroll, self.sprites, self.panel)  # shown while scrolling
        body.addWidget(self.panel)
        body.addStretch(1)
        self.stage = QtWidgets.QWidget(self)
        self.stage.installEventFilter(self)
        self.rail_back = _MenuBack(self.sprites, self.rail, self, RAIL_BACK)
        self.strip_back = _MenuBack(self.sprites, self.rail, self, STRIP_BACK)
        self.list_back = _MenuBack(self.sprites, self.panel, self, LIST_BACK)
        # the strip's picture is over the rail's soft one, and that over the list's
        for widget in (self.strip_back, self.rail_back, self.list_back, self.stage):
            widget.lower()

        self.tabs = QtWidgets.QStackedWidget(self.stage)
        self.view3d = None
        self._shown_items = (None, [], set())  # the face, its (piece, object) pairs, its own pieces' names
        try:
            from gui.widgets.scene_render import SceneRenderWidget

            self.view3d = SceneRenderWidget()
            self.view3d.show_grid = False
            self.view3d.show_bones = False
            self.tabs.addWidget(self.view3d)
        except Exception as exc:
            self.tabs.addWidget(QtWidgets.QLabel(f"3D preview unavailable: {exc}"))
        self.texture_page = QtWidgets.QWidget()
        texture_layout = QtWidgets.QVBoxLayout(self.texture_page)
        self.preview = QtWidgets.QLabel("…")
        self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(200, 200)
        self.preview.setStyleSheet("background: #202020; color: #888")
        texture_layout.addWidget(self.preview, 1)
        self.tabs.addWidget(self.texture_page)
        self.view_buttons.idClicked.connect(self.tabs.setCurrentIndex)
        self.view_bar.setParent(self.stage)
        self.action_bar.setParent(self.stage)
        self.tabs.currentChanged.connect(lambda _i: (self._layout_overlays(), self._show_preview()))

        # Categories: one rail button each, with the game's wardrobe icon
        labels = dict(KINDS)
        wardrobe_labels = dict(WARDROBE)
        # The rail follows the game's order. Glasses and earrings, scarf and brooch, iris and eye colour, and eyeshadow
        # and blush share a button each and switch with icon tabs.
        wardrobe_icons = {
            "clothes": "pic_duijiaoxiang_tubiao1",
            "hat": "pic_fuzhuangdian_shaixuan_maozi",
            "earring": "icon_ershi",
            "glasses": "icon_yanjing",
            "scarf": "pic_fuzhuangdian_shaixuan_weijin",
            "brooch": "icon_huizhang",
            "bag": "icon_beibao_01",
            "wand": "icon_yimaojian_huanmozhang",
            "owl": "icon_yimaojian_huanmaotouying",
            "pet": "pic_shenqidongwu",
        }

        def ward(kind):
            return ("tiles", wardrobe_labels.get(kind, kind), self.wardrobe[kind], wardrobe_icons.get(kind))

        by_key = {
            "all": ("All", [("all", "All", None, None)], "pic_yimaojian_quanbu", None),
            "face": ("Face", [("tiles", "Face", self.preset, None)], "icon_lianxing", self.preset),
            "eyes": (
                "Eyes",
                [
                    ("tiles", labels["eyetype"], self.choices["eyetype"], "pic_zr_yanzhu_01"),
                    ("tiles", labels["eyecolor"], self.choices["eyecolor"], "icon_fuzhuang_tiaosepan"),
                ],
                "icon_tongkongxijie",
                None,
            ),
            "makeup": (
                "Makeup",
                [
                    ("tiles", labels["eyeshadow"], self.choices["eyeshadow"], "pic_zr_tongkong_01"),
                    ("tiles", labels["blush"], self.choices["blush"], "icon_mianbuxijie"),
                ],
                "icon_mianbuxijie",
                None,
            ),
            "lips": (labels["lips"], [("tiles", labels["lips"], self.choices["lips"], None)], "icon_chunse", None),
            "brows": (
                labels["eyebrow"],
                [("tiles", labels["eyebrow"], self.choices["eyebrow"], None)],
                "icon_meimao",
                None,
            ),
            "hair": ("Hairstyle", [("tiles", "Hairstyle", self.hair, None)], "pic_fuzhuangdian_shaixuan_toufa", None),
            "pose": ("Pose", [("tiles", "Pose", self.pose, None)], "pic_fuzhuangdian_shaixuan_zhanzi", None),
        }
        for kind in ("clothes", "hat", "bag", "wand", "owl", "pet"):
            if kind in self.wardrobe:
                by_key[kind] = (wardrobe_labels[kind], [ward(kind)], wardrobe_icons[kind], None)
        for first, second in (("glasses", "earring"), ("scarf", "brooch")):
            if first in self.wardrobe:
                rows = [ward(first)] + ([ward(second)] if second in self.wardrobe else [])
                by_key[first] = (wardrobe_labels[first], rows, wardrobe_icons[first], None)
        order = (
            "all",
            "clothes",
            "hair",
            "hat",
            "glasses",
            "scarf",
            "face",
            "eyes",
            "makeup",
            "lips",
            "brows",
            "bag",
            "wand",
            "owl",
            "pet",
            "pose",
        )
        categories = [(key,) + by_key[key] for key in order if key in by_key]
        all_sources = (
            [(self.wardrobe["clothes"], True), (self.hair, True)]
            + [
                (self.wardrobe[kind], True)
                for kind in ("hat", "glasses", "scarf", "earring", "brooch", "bag", "wand")
                if kind in self.wardrobe
            ]
            + [(self.preset, False)]
        )
        notes_for = {
            "clothes": "An outfit brings the body piece it is worn with (neck, hands…) in the face's skin tone.",
            "hat": "With a hat, the hairstyle's trimmed version from the hat is used.",
            "face": "Face shapes are the game's edited versions of this face; newer faces have none.",
            "wand": "Held in the right hand: it follows the hand when a pose plays.",
            "owl": "The owl lands on the hand; any other change ends it. The owl pose shows it again.",
            "pet": "On the shoulder or at the feet, playing its own idle whatever the pose; None sends it away.",
            "pose": "Plays in the 3D view; with None, the outfit's own idle or the Standard pose. Export saves it.",
        }
        self.category_buttons = QtWidgets.QButtonGroup(self)
        self.page_layouts = []  # rescaled with the window
        self.category_buttons.setExclusive(False)
        self.categories = []  # (key, title, sprite, title combo)
        for number, (key, title, rows, sprite, title_combo) in enumerate(categories):
            page = QtWidgets.QWidget()
            page_layout = QtWidgets.QVBoxLayout(page)
            page_layout.setContentsMargins(16, 12, 4, 0)  # room for the picked tile's halo
            self.page_layouts.append(page_layout)
            page_layout.setSpacing(4)
            tile_rows = [(label, box) for kind, label, box, _tab in rows if kind == "tiles"]
            slot_bar, sections, form = None, [], None
            if len(tile_rows) > 1:  # pages with more than one list: the icon tabs switch which one shows
                slot_bar = _SlotTabs(self.sprites)
            self.slot_stack.addWidget(slot_bar if slot_bar is not None else QtWidgets.QWidget())
            for kind, label, box, tab in rows:
                if kind == "all":
                    self.all_tiles = _AllTiles(all_sources, self.sprites)
                    self.all_tiles.item_filter = self.filter_panel.passes
                    page_layout.addWidget(self.all_tiles)
                    continue
                if kind == "tiles":
                    form = None
                    section = QtWidgets.QWidget()
                    section_layout = QtWidgets.QVBoxLayout(section)
                    section_layout.setContentsMargins(0, 0, 0, 0)
                    if slot_bar is not None:  # the tab names the slot, the stage title the item
                        slot_bar.addTab(SHORT_LABELS.get(label, label), tab)
                    tiles = _Tiles(box, self.sprites)
                    tiles.item_filter = self.filter_panel.passes
                    section_layout.addWidget(tiles)
                    page_layout.addWidget(section)
                    sections.append(section)
                else:
                    if form is None:
                        form = QtWidgets.QFormLayout()
                        page_layout.addLayout(form)
                    form.addRow(label, box)
            page_layout.addStretch(1)
            if slot_bar is not None:

                def pick_slot(index, sections=sections, number=number):
                    for i, section in enumerate(sections):
                        section.setVisible(i == index)
                    self.panel_scroll.verticalScrollBar().setValue(0)
                    self._update_title()
                    QtCore.QTimer.singleShot(0, self._pop_lists)

                slot_bar.currentChanged.connect(pick_slot)
                pick_slot(0)
            self.pages.addWidget(page)
            button = QtWidgets.QToolButton()
            button.setText(tr(title)[:5])
            button.setAccessibleName(tr(title))  # it is only an icon
            button.setAccessibleDescription(tr(notes_for[key]) if key in notes_for else "")
            button.setCheckable(True)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)  # no focus box: only the glow marks the choice
            self.category_buttons.addButton(button, number)
            rail_layout.addWidget(button)
            boxes = [box for kind, _label, box, _tab in rows if kind == "tiles"]
            self.categories.append(
                {
                    "key": key,
                    "title": title,
                    "sprite": sprite,
                    "boxes": boxes,
                    "slots": slot_bar,
                    "title_combo": title_combo,
                    "slot_titles": [label for kind, label, _box, _tab in rows if kind == "tiles"],
                }
            )
            for box in boxes + ([title_combo] if title_combo is not None else []):
                box.currentIndexChanged.connect(self._update_title)
        rail_layout.addStretch(1)
        self.pages.currentChanged.connect(self._show_slot_tabs)
        self._show_slot_tabs(self.pages.currentIndex())
        self.category_buttons.idClicked.connect(self._category_clicked)
        self.rail_sparkles = _TabSparkles(self.rail_buttons)  # the game's dots drifting over the picked tab
        self.rail_glow = TabGlow(self.rail_buttons, ui_scale, self.rail_sparkles)

    def _build_overlays(self):
        """What floats over the stage: the boy / girl switch, the wand pointer, the hair dye and preset colours, the body
        size switch, the item's name and the view controls."""
        # Floating over the stage: round buttons (hair dye, body size), the item's name, view controls, notes
        # Female / Male, drawn like the 3D / Texture switch: the face presets and every list follow it
        def switch_scale():
            return ui_scale() * SWITCH_SIZE

        self.sex_switch = SexSwitch(self.sprites, switch_scale, self.stage)
        self.sex_switch.picked.connect(self._sex_picked)
        # The body sliders: a button opens them on the right, under the item's name
        from gui.widgets.creator_body import BodyPanel

        self.body_shape = {}
        # a round button in the view row, after the eye; no ring when on
        self.body_button = _RoundButton(tr("Body"), self.sprites, 60, sprite=BODY_FIGURE, text="")
        self.body_button.set_units(BODY_UNITS)
        self.body_button.backdrop = BUTTON_DISC
        self.body_button.set_grows(self.body_button.update)
        self.body_button.setCheckable(True)
        self.body_panel = BodyPanel(self.sprites, self.fonts, self.stage)
        self.body_panel.shaded = False  # the smoke behind the name and Layers is behind it too
        self.body_panel.hide()
        self.body_panel.changed.connect(self._body_shape_changed)
        self.body_panel.set_measure(self._body_height)
        self.body_panel.closed.connect(self._layout_overlays)
        self.body_button.toggled.connect(self._body_toggled)
        # The mythic outfit dye: a placeholder button opens the game's tailor screen (creator_tailor)
        from gui.widgets.creator_dye import DyeBaker
        from gui.widgets.creator_tailor import TailorScreen

        self.outfit_dyes = {}  # outfit_dye_key (mesh path and colour version) -> {slot: colour}
        self._dye_path = None
        from gui.widgets.creator_buttons import TailorEntry

        self.dye_button = TailorEntry(self.sprites, self.fonts, self.stage)  # the game's spool and the tailor's name
        self.dye_button.hide()
        self.dye_button.clicked.connect(self._open_tailor)
        self.tailor = TailorScreen(getattr(self, "fonts", None), self.view3d if self.view3d is not None else self.stage)
        self.tailor.hide()
        self.tailor.changed.connect(self._outfit_dye_changed)
        self.tailor.save_requested.connect(self._save_outfit_texture)
        self.tailor.told.connect(self.show_toast)
        self.tailor.sharing.common = lambda name: _sprite(self.sprites, name)
        self.tailor.sharing.name_of = self._outfit_named
        self.tailor.left.connect(self._close_tailor)
        self.tailor.loaded.connect(self._place_tailor_camera)
        self._tailor_hidden = None  # the widgets the tailor screen hid, while it is open
        self._tailor_ahead = False  # its loading ahead of time was asked for
        self._tailor_timer = QtCore.QTimer(self, singleShot=True, interval=1500)  # once the outfit itself has loaded
        self._tailor_timer.timeout.connect(self._load_tailor_ahead)
        self.dye_baker = DyeBaker(self)
        self.dye_baker.done.connect(self._update_3d)
        # As in the game: its wand for a pointer, and a glow at every click
        self.tap_glows = TapGlows(self.sprites, switch_scale, self)
        self.game_pointer = GamePointer(self)
        self.game_pointer.clicked.connect(self.tap_glows.play)
        self.side_column = QtWidgets.QWidget(self.stage)
        self.side_column.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.side_column.setAutoFillBackground(False)
        side = QtWidgets.QVBoxLayout(self.side_column)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(6)
        self.dye_original = _RoundButton(tr("Original hair colour"), self.sprites, sprite="pic_chuangjue_wu", text="—")
        self.dye_original.dye = "original"
        self.dye_original.clicked.connect(self._dye_original)
        self.dye_buttons = []
        for number, tip in enumerate(("Hair colour (main)", "Second hair colour (two-tone)")):
            button = _RoundButton(tip, self.sprites, text=str(number + 1))
            button.dye = "seal"
            button.clicked.connect(lambda _checked=False, number=number: self._pick_dye(number))
            self.dye_buttons.append(button)
        self.dye_add = _RoundButton(
            tr("Add a second colour (two-tone hair)"), self.sprites, sprite="pic_jd_tianjia", text="+"
        )
        self.dye_add.dye = "add"
        self.dye_add.first = True  # with no colour yet, the "+" picks the main one (as the game: ⊘ and "+")
        self.dye_add.clicked.connect(lambda: self._pick_dye(0 if self.dye_add.first else 1))
        # Some basic hairstyles can't be dyed, so the game offers preset colours as swatches instead
        self.preset_buttons = QtWidgets.QButtonGroup(self)
        for number in range(PRESET_SWATCHES):
            button = _RoundButton(tr("Preset hair colour"), self.sprites, text="")
            button.dye, button.seal = "seal", DYE_PRESETS[number]
            button.setCheckable(True)
            button.hide()
            self.preset_buttons.addButton(button, number)
        self.preset_buttons.idClicked.connect(self._pick_hair_preset)
        # A pet's colours (its .mvar variants), as the game's swatches beside the Pet list
        self.pet_colour_buttons = QtWidgets.QButtonGroup(self)
        for number in range(PET_SWATCHES):
            button = _RoundButton(tr("Pet colour"), self.sprites, text="")
            button.setCheckable(True)
            button.hide()
            self.pet_colour_buttons.addButton(button, number)
        self.pet_colour_buttons.idClicked.connect(self._pick_pet_colour)
        # The game's body size switch sits beside the outfit's name (placed in _layout_overlays)
        self.size_button = _BodySizeButton(self.sprites, self.stage)
        self.size_button.clicked.connect(lambda: self._size_clicked(0 if self.size_button.number == 2 else 1))
        self.size_button.hide()
        self.dye_widgets = [self.dye_original] + self.dye_buttons + [self.dye_add]
        for widget in self.dye_widgets + self.preset_buttons.buttons() + self.pet_colour_buttons.buttons():
            side.addWidget(widget)
        for combo in (self.hair, self.hair_color1, self.hair_color2):
            combo.currentIndexChanged.connect(self._update_dye_buttons)
        if "pet" in self.wardrobe:
            self.wardrobe["pet"].currentIndexChanged.connect(self._update_dye_buttons)

        self.skin_column = QtWidgets.QScrollArea(self.stage)  # skin tones, beside the face tiles
        self.skin_column.setObjectName("creatorSkins")
        self.skin_column.setWidgetResizable(True)
        self.skin_column.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.skin_column.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.skin_column.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.skin_column.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.skin_holder = QtWidgets.QWidget()
        self.skin_layout = QtWidgets.QVBoxLayout(self.skin_holder)
        self.skin_layout.setContentsMargins(0, 0, 0, 0)
        self.skin_layout.setSpacing(4)
        self.skin_column.setWidget(self.skin_holder)
        self.skin_buttons = QtWidgets.QButtonGroup(self)
        self.skin_buttons.idClicked.connect(lambda row: self.skin.setCurrentIndex(row))
        self.skin.currentIndexChanged.connect(self._update_skin_buttons)
        self.skin_column.hide()

        self.details_smoke = _DetailsSmoke(self.sprites, self.stage)
        self.details_smoke.hide()
        self.layers = _LayerPanel(self.sprites, self.stage, self.fonts)  # hide pieces from the view and the exports
        self.layers.changed.connect(self._update_3d)
        self.layers.export_wanted.connect(self._export_group)
        self.layers.alone_wanted.connect(self._export_alone)
        self.layers.props_wanted.connect(self._export_props)
        for folded in (self.layers.title.toggled, self.layers.tree.itemExpanded, self.layers.tree.itemCollapsed):
            folded.connect(lambda _what: self._layout_overlays())
        self.layers.hide()
        self.item_title = _ItemTitle(self.sprites, self.fonts, self.stage)
        self.view_controls = QtWidgets.QWidget(self.stage)
        self.view_controls.setObjectName("creatorViewControls")
        self.view_controls.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.view_controls.setAutoFillBackground(False)
        self.view_button_row = []  # placed by _place_view_buttons
        for tip, sprite, text, slot, units in (
            ("Reset the view", "pic_rukou_chongzhi", "⟲", self._reset_view, RESET_UNITS),
            ("Hide the hat or the scarf", "pic_waiguan_yulan1", "◉", self._show_hide_popup, BROWSE_UNITS),
            ("Collapse the item list", "pic_zhiboxin_jiantou", "«", self._toggle_list, ARROW_UNITS),
        ):
            button = _RoundButton(tr(tip), self.sprites, 60, sprite=sprite, text=text)
            button.setParent(self.view_controls)
            button.set_units(units)
            if sprite == "pic_zhiboxin_jiantou":
                button.bare = True
                self.collapse_button = button
            else:
                button.backdrop = BUTTON_DISC
                button.set_grows(button.update)
            button.clicked.connect(slot)
            self.view_button_row.append(button)
        self.body_button.setParent(self.view_controls)
        self.view_button_row.insert(2, self.body_button)
        self._place_view_buttons()

    def _build_flip_buttons(self):
        """The flip buttons, bottom right: what is worn goes on the other side, when it can."""
        # The flip buttons, bottom right: what is worn goes on the other side (when it can). The game has them for
        # earrings and brooches.
        self.flip_controls = QtWidgets.QWidget(self.stage)
        self.flip_controls.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        flips = QtWidgets.QHBoxLayout(self.flip_controls)
        flips.setContentsMargins(0, 0, 0, 0)
        flips.setSpacing(8)
        self.flip_buttons = {}
        for kind, tip, sprite in self.FLIPPABLE:
            button = _RoundButton(tr(tip), self.sprites, 60, sprite=sprite, text="\u21c4")
            button.backdrop = BUTTON_DISC
            button.set_units(FLIP_UNITS)
            button.parts = FLIP_DETAIL_PARTS if kind == "blush" else ()
            button.set_grows(button.update)
            button.path = None
            button.clicked.connect(lambda _checked=False, button=button: self._flip(button.path))
            button.hide()
            flips.addWidget(button)
            self.flip_buttons[kind] = button
        self.flip_controls.hide()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "stage", None) and event.type() == QtCore.QEvent.Type.Resize:
            self._layout_overlays()
        return super().eventFilter(obj, event)

    def menu_width(self) -> int:
        """How much of the stage's left the rail and the list cover (as they will be once Qt lays them out)."""
        return sum(part.minimumWidth() for part in (self.rail, self.panel) if not part.isHidden())

    def _layout_overlays(self):
        book = getattr(self, "favourites_book", None)
        if book is not None and book.isVisible():  # the Favourite book covers the window
            book.setGeometry(self.rect())
            book.raise_()
        if not hasattr(self, "notes"):
            return
        rect, menu = self.stage.rect(), self.menu_width()
        self.tabs.setGeometry(rect)
        if self.view3d is not None:
            self.view3d.set_covered(menu)
        hair = bool(getattr(self, "categories", None)) and self.pages.currentIndex() == self.category_number("hair")
        self.side_column.layout().setSpacing(0 if hair else 6)
        self.side_column.adjustSize()
        # the hair's colours where the game has them, close to the list
        self.side_column.move(menu - gu(COLOURS_OVER) if hair else menu + 12, gu(COLOURS_TOP) if hair else 12)
        side_right = self.side_column.geometry().right() + 8 if self.side_column.isVisibleTo(self.stage) else menu
        if hasattr(self, "skin_column"):
            needed = self.skin_holder.sizeHint().height()
            self.skin_column.setGeometry(menu + 12, 12, 76, max(60, min(needed + 2, rect.height() - 80)))
            if self.skin_column.isVisibleTo(self.stage):
                side_right = max(side_right, self.skin_column.geometry().right() + 8)
            self.skin_column.raise_()
        # the whole bottom row is level with reset and the eye, where the game has them
        line = rect.height() - gu(VIEW_BUTTONS_UP)
        texture = self.tabs.currentIndex() == 1  # the texture's own button there, the 3D view's in 3D
        for button, for_texture in zip(self.export_buttons, (False, True, False)):
            button.setHidden(for_texture != texture)
        if self.own_app is not None:
            self.export_buttons[0].hide()  # the Scene Viewer is NeoXtractor's
        self.action_bar.layout().activate()
        self.action_bar.adjustSize()
        self.action_bar.move(rect.width() - self.action_bar.width(), 0)
        actions = self.action_bar.box()
        self.action_bar.move(self.action_bar.x(), line - actions.y() - actions.height() // 2)
        actions = self.action_bar.box()
        self.place_view_controls()
        # the boy and girl switch: bottom left, as in the game, over the round buttons and right of any column there
        switch_top = self.view_controls.y() - self._view_shift.y() - self.sex_switch.height() - 8
        switch_left = menu + 12
        for column in (self.side_column, getattr(self, "skin_column", None)):
            if column is not None and column.isVisibleTo(self.stage) and column.geometry().bottom() > switch_top:
                switch_left = max(switch_left, column.geometry().right() + 10)
        self.sex_switch.move(switch_left - self.sex_switch.edge(), switch_top)
        right = self.sex_switch.mapTo(self.stage, self.sex_switch.disc_right())
        self.dye_button.rescale()
        self.dye_button.move(right.x() + gu(14), right.y() - self.dye_button.height() // 2)
        self.flip_controls.adjustSize()
        self.flip_controls.move(
            actions.left() - self.flip_controls.width() - 12,
            line - self.flip_controls.height() // 2,
        )
        # the 3D / Texture switch at the bottom, in the middle (just above when the bottom row is too narrow)
        self.view_bar.adjustSize()
        self.view_bar.layout().activate()
        tab = self.view_buttons.button(0).geometry()
        words = tab.y() + tab.height() // 2  # their middle, not the bar's: it has a line under them
        left_edge = self.view_controls.geometry().right() + 16
        right_of = self.flip_controls if self.flip_controls.isVisibleTo(self.stage) else self.action_bar
        right_edge = (actions if right_of is self.action_bar else right_of.geometry()).left() - 16
        middle = (menu + rect.width() - self.view_bar.width()) // 2
        x = max(left_edge, min(middle, right_edge - self.view_bar.width()))
        if right_edge - left_edge >= self.view_bar.width():
            y = line - words
        else:
            y = actions.top() - self.view_bar.height() - 10
        self.view_bar.move(x, y)
        self.texture_page.layout().setContentsMargins(side_right + 8, 20, 8, self.action_bar.height() + 20)
        title_width = max(240, min(340, rect.width() - side_right - 40))
        title_width = self.item_title.used_width(title_width)  # as wide as its widest line: flush with the corner
        self.item_title.resize(title_width, self.item_title.fit(title_width))
        # the name and Layers start on one line, where the game's details column does (a wider name: further left)
        details = min(rect.width() - gu(358), rect.width() - self.item_title.width() - 16)
        self.item_title.move(details, 16)
        self.item_title.setVisible(self.tabs.currentIndex() == 0 and bool(self.item_title.text()))
        # the body size switch: left of the name, on the Clothes list only (as in the game)
        key = self.categories[max(0, self.pages.currentIndex())]["key"] if getattr(self, "categories", None) else ""
        self.size_button.setVisible(self.item_title.isVisible() and key == "clothes" and not self._panels_hidden)
        self.size_button.move(self.item_title.x() - self.size_button.width() - 6, self.item_title.y() + 14)  # by line 1
        # Layers, or the body sliders in its place while they are open: close under the tags
        top = self.item_title.geometry().bottom() - tuned(2) if self.item_title.isVisible() else 16
        self.body_panel.set_heading(tr("Body Adjustments"))
        body_left = details - self.body_panel.words_left()  # its words in line with the name; its shade to the edge
        self.body_panel.resize(rect.width() - body_left, self.body_panel.sizeHint().height())
        self.body_panel.move(body_left, top)
        if hasattr(self, "layers"):
            room = max(60, actions.top() - 12 - top)
            height = min(self.layers.sizeHint().height(), room)
            self.layers.setFixedHeight(height)
            self.layers.move(details, top)
            shown = self.tabs.currentIndex() == 0 and bool(self.layers._groups)
            sliders = self.body_panel.isVisible()  # they take its place while open
            self.layers.setVisible(shown and not sliders)
            # the smoke is as large when Layers is folded as when it is open
            words = self.body_panel.height() if sliders else min(self.layers.full_height(), room)
            self.details_smoke.cover(details, top + words)
            self.details_smoke.setVisible(shown or sliders)
            self.details_smoke.raise_()
            self.layers.raise_()
        if self.body_panel.isVisible():
            self.body_panel.raise_()
        left = self.view_controls.geometry().right() + 12
        self.notes.setFixedWidth(max(200, min(520, rect.width() - left - self.action_bar.width() - 36)))
        self.notes.adjustSize()
        self.notes.move(left, rect.height() - self.notes.height() - 12)
        self.notes.hide()
        if hasattr(self, "collapse_button"):  # « while the list is open, » when it is folded away
            flipped = not self.panel.isHidden()
            if self.collapse_button.flipped != flipped:
                self.collapse_button.flipped = flipped
                self.collapse_button.update()
        if hasattr(self, "expand_arrow"):
            self.expand_arrow.setVisible(not self.panel.isHidden())
            past = gu(ARROW_PAST) if hair and self.side_column.isVisibleTo(self.stage) else 0  # right of the colours
            self.expand_arrow.move(menu + past, max(0, (rect.height() - self.expand_arrow.height()) // 2))
        for widget in (
            self.side_column,
            self.sex_switch,
            self.body_panel,
            self.dye_button,
            self.item_title,
            self.size_button,
            self.view_controls,
            self.flip_controls,
            self.notes,
            self.view_bar,
            self.action_bar,
        ):
            widget.raise_()
        if hasattr(self, "expand_arrow"):
            self.expand_arrow.raise_()
        if getattr(self, "_tailor_hidden", None) is not None:
            self._keep_tailor_clear()

    def _set_notes(self, text):
        """The creator's status messages (loading, missing pieces, errors) go to the log, not onto the 3D view."""
        if text and text != getattr(self, "_last_note", None):
            get_logger().info("Main Character Creator: %s", text)
        self._last_note = text
        self.notes.setText(text)
        self._layout_overlays()

    def _category_clicked(self, number):
        if self.pages.currentIndex() == number and not self.panel.isHidden():
            self.panel.hide()  # clicking the open category folds the list away
            self.category_buttons.button(number).setChecked(True)
            self._layout_overlays()
            return
        self._show_category(number)

    def _show_slot_tabs(self, number):
        """The fixed tab strip shows the shown page's tabs, and goes away for pages with one list."""
        if 0 <= number < len(self.categories):
            self.slot_stack.setCurrentIndex(number)
            self.slot_strip.setVisible(self.categories[number]["slots"] is not None)

    def _show_category(self, number):
        if number is None:
            number = max(0, self.pages.currentIndex())
        for button in self.category_buttons.buttons():
            button.setChecked(self.category_buttons.id(button) == number)
        QtCore.QTimer.singleShot(0, self._place_rail_glow)
        if self.filter.text():
            self.filter.clear()
        self.pages.setCurrentIndex(number)
        category = self.categories[number]
        self.panel_scroll.verticalScrollBar().setValue(0)
        if not self._panels_hidden:
            self.panel.show()
        key = category["key"]
        for widget in self.dye_widgets:
            widget.setVisible(key == "hair")
        self.side_column.setVisible(not self._panels_hidden and key in ("hair", "pet"))  # hair dye, pet colours
        self.skin_column.setVisible(not self._panels_hidden and key == "face")
        self.sex_switch.setVisible(not self._panels_hidden)
        self.body_button.setVisible(not self._panels_hidden)
        if self._panels_hidden:
            self.body_panel.hide()
        elif self.body_button.isChecked():
            self.body_panel.show()  # (closing is the panel's own fade, from _body_toggled)
        self._refresh_dye()
        self._update_dye_buttons()
        self._update_title()
        self._layout_overlays()
        QtCore.QTimer.singleShot(0, self._show_preview)
        QtCore.QTimer.singleShot(0, self._pop_lists)

    def _open_favourites(self):
        """The Favourite book over the window: this sex's saved looks to wear, save, rename or delete."""
        from gui.widgets.creator_favourites import FavouritesBook

        if self.sex_switch.playing() or not self.face.currentData():
            return  # the character changes or loads in a moment: it could be the other sex's

        if getattr(self, "favourites_book", None) is None:
            self.favourites_book = FavouritesBook(self)
        self.favourites_book.open()

    def _pop_lists(self):
        """The shown list's tiles pop in, as the game's do when a list opens (or its Filter changes)."""
        self._update_empty_note()
        page = self.pages.currentWidget()
        for tiles in page.findChildren(_Tiles) if page is not None else []:
            if tiles.isVisible():
                tiles.play_pop()

    def queue_empty_note(self):
        """One crest check once the event loop is free, however many lists refresh before then."""
        if not getattr(self, "_empty_note_queued", False):
            self._empty_note_queued = True
            QtCore.QTimer.singleShot(0, self._queued_empty_note)

    def _queued_empty_note(self):
        self._empty_note_queued = False
        if shiboken6.isValid(self):
            self._update_empty_note()

    def _update_empty_note(self):
        """The crest over the list while its search or Filter leaves no item to show."""
        if not hasattr(self, "empty_note") or not hasattr(self, "pages"):
            return  # still being built
        page = self.pages.currentWidget()
        shown = [tiles for tiles in page.findChildren(_Tiles) if tiles.isVisible()] if page is not None else []
        empty = bool(shown) and not any(tiles.has_shown_items() for tiles in shown)
        if empty:
            self.empty_note.top = tuned(24) + gu(130)  # under the first row (the "None" tile always stays)
            self.empty_note.place()
        self.empty_note.setVisible(empty)

    def _apply_style(self):
        """The window's style at its size. Once the game's glow marks the picked tab, the tab's own mark is off."""
        style = scaled_style(CREATOR_STYLE + game_font_style(self.fonts))
        if getattr(self, "_rail_glow_of", None) is not None:
            style += "\n#creatorRail QToolButton:checked { background: transparent; border-left: none; }\n"
        self.setStyleSheet(style)

    def _place_rail_glow(self):
        """The game's selection glow behind the checked rail button, its bright bar on the side facing the list."""
        glow = getattr(self, "rail_glow", None)
        sprite = _sprite(self.sprites, "pic_fuzhuangdian_xuanzhongguang")
        button = next((b for b in self.category_buttons.buttons() if b.isChecked()), None)
        if glow is None or sprite is None or button is None:
            if glow is not None:
                glow.hide()
                self.rail_sparkles.hide()
            return
        if getattr(self, "_rail_glow_of", None) is not sprite:
            # stored with the bar along the bottom: a quarter turn puts it on the right, pointer facing the list
            glow.setPixmap(sprite.transformed(QtGui.QTransform().rotate(-90)))
            self._rail_glow_of = sprite
            self._apply_style()
        rect = button.geometry()
        glow.setGeometry(0, rect.top() - 4, self.rail_buttons.width(), rect.height() + 8)
        glow.set_glow(_sprite(self.sprites, "pic_button_choose_guang"))
        glow.show()
        glow.lower()
        glow.picked(button)
        spark = _sprite(self.sprites, TAB_SPARK)
        if getattr(self, "_sparkles_of", None) is not spark:
            self.rail_sparkles.set_texture(spark)
            self._sparkles_of = spark
        self.rail_sparkles.place(rect)

    def category_number(self, key: str) -> int:
        """The rail position of a category ("all", "face", "hair", "clothes", ...)."""
        return next((number for number, category in enumerate(self.categories) if category["key"] == key), 0)

    def _filter_changed(self, text):
        page = self.pages.currentWidget()
        for tiles in page.findChildren(_Tiles) if page is not None else []:
            tiles.apply_filter(text)
        self.panel_scroll.verticalScrollBar().setValue(0)  # what is found is at the top, not where the list was
        self._update_empty_note()

    def _toggle_filter_panel(self, shown):
        if shown:
            # the overlay borrows the title, search box and Filter bar: blank stand-ins keep the list where it is
            borrowed = [self.panel_title, self.filter_bar] + ([self.search_box] if self.search_box.isVisible() else [])
            self._filter_gaps = [gap for gap in map(self._stand_in, borrowed) if gap is not None]
            self.filter_overlay.layout().insertWidget(0, self.panel_title)
            self.filter_search_row.addWidget(self.search_box)
            self.search_box.show()
            self.filter_overlay.layout().addWidget(self.filter_bar)
            self._place_filter()
            self.filter_overlay.show()
            self.filter_overlay.raise_()
        else:
            self.filter_overlay.hide()
            for gap in getattr(self, "_filter_gaps", []):
                gap.hide()
                gap.setParent(None)  # out of its layout now, not when it is deleted
                gap.deleteLater()
            self._filter_gaps = []
            self.search_row.addWidget(self.search_box)
            self.search_box.setVisible(self.list_expanded)
            self.panel.layout().addWidget(self.filter_bar)
            self.panel.layout().insertWidget(0, self.panel_title)
        self._update_filter_button()

    @staticmethod
    def _stand_in(widget) -> QtWidgets.QWidget | None:
        """An empty widget of the same size in the widget's place in its box layout (or a nested one), else None."""
        parent = widget.parentWidget()
        layouts = [parent.layout()] if parent is not None and parent.layout() is not None else []
        while layouts:
            layout = layouts.pop()
            index = layout.indexOf(widget)
            if index >= 0 and isinstance(layout, QtWidgets.QBoxLayout):
                gap = QtWidgets.QWidget()
                gap.setFixedSize(widget.size())
                layout.insertWidget(index, gap)
                return gap
            layouts += [layout.itemAt(i).layout() for i in range(layout.count()) if layout.itemAt(i).layout()]
        return None

    def _place_filter(self):
        """From under the title to the bottom (behind the Filter button), a bit wider than the expanded list."""
        if not hasattr(self, "filter_overlay") or not self.panel.isVisible():
            return
        top = self.panel.mapTo(self, QtCore.QPoint(0, 0)).y()
        left = self.panel.mapTo(self, QtCore.QPoint(0, 0)).x()
        bottom = self.panel.mapTo(self, QtCore.QPoint(0, self.panel.height())).y()
        self.filter_overlay.setGeometry(left, top, list_width(True) + tuned(60), max(160, bottom - top))
        # the lines spread down the whole height (the Trait column has the most: All + 7)
        lines = 1 + max(len(rows) for _h, _a, rows in self.filter_panel.columns.values())
        self.filter_panel.set_row_height(
            (
                bottom
                - top
                - self.panel_title.sizeHint().height()
                - 50
                - 56
                - 24
                - self.filter_bar.sizeHint().height()
                - 16
            )
            // max(1, lines)
        )

    def _item_filter_changed(self):
        for tiles in self.pages.findChildren(_Tiles):
            tiles.apply_filter(tiles._filter)
        self.panel_scroll.verticalScrollBar().setValue(0)
        self._update_filter_button()
        QtCore.QTimer.singleShot(0, self._pop_lists)  # the list comes in again, as in the game

    def _update_filter_button(self):
        """'Filter', or 'Filtered' in a lit box with an X to clear it while it hides something."""
        active = self.filter_panel.active()
        self.filter_button.setText(tr("Filtered" if active else "Filter"))
        self.filter_button.active = active
        self.filter_button.update()
        if hasattr(self, "filter_reset"):
            self.filter_reset.setVisible(active)

    def _sorted_combos(self):
        return [self.preset, self.hair, self.pose] + list(self.choices.values()) + list(self.wardrobe.values())

    def _sort_lists(self):
        """
        Sorting every item list by rarity. Mythic first (or Basic first if click on the sort button), keeping the hpma
        order within each rarity. Each list keeps its current pick.
        """
        for combo in self._sorted_combos():
            model = combo.model()
            if not hasattr(model, "setSortRole"):
                continue
            for row in range(model.rowCount()):
                index = model.index(row, 0)  # indexes, not QStandardItem wrappers (see _AllTiles)
                if model.data(index, ORDER_ROLE) is None:  # first sort after filling: remember the data order
                    model.setData(index, row, ORDER_ROLE)
                if model.data(index, QtCore.Qt.ItemDataRole.UserRole) is None:
                    key = -1  # "None"
                else:
                    rarity = model.data(index, RARITY_ROLE)
                    rarity = rarity if rarity in (1, 2, 3, 4, 5) else 1
                    key = (5 - rarity if self.rare_first else rarity) * 1_000_000 + int(model.data(index, ORDER_ROLE))
                model.setData(index, key, SORT_ROLE)
            model.setSortRole(SORT_ROLE)
            model.sort(0, QtCore.Qt.SortOrder.AscendingOrder)

    def _flip_sort(self):
        self.rare_first = not self.rare_first
        self.sort_button.sprite = "icon_shengxu" if self.rare_first else "icon_jiangxu"
        self.sort_button.setAccessibleName(
            tr("Rarest first (click for the most common first)")
            if self.rare_first
            else tr("Most common first (click for the rarest first)")
        )
        self.sort_button.update()
        self._sort_lists()

    @staticmethod
    def _category_title(category) -> str:
        """The list's title: the category, or the picked half of a paired one (Glasses / Earrings ...)."""
        slots = category.get("slots")
        titles = category.get("slot_titles") or []
        if slots is not None and 0 <= slots.currentIndex() < len(titles):
            return titles[slots.currentIndex()]
        return category["title"]

    def _current_combo(self):
        if not getattr(self, "categories", None):
            return None
        category = self.categories[max(0, self.pages.currentIndex())]
        if category["key"] == "all":  # every list at once: the stage title names the last item picked there
            return getattr(getattr(self, "all_tiles", None), "last_combo", None)
        if category["title_combo"] is not None:
            return category["title_combo"]
        boxes = category["boxes"]
        slot = category["slots"].currentIndex() if category["slots"] is not None else 0
        return boxes[max(0, min(slot, len(boxes) - 1))] if boxes else None

    def _update_title(self, *_args):
        if not hasattr(self, "item_title"):
            return
        combo = self._current_combo()
        text = item_text(combo, combo.currentIndex()) if combo is not None and combo.currentIndex() >= 0 else ""
        name = text.partition("  ·  ")[0]
        category = self.categories[max(0, self.pages.currentIndex())]
        if category["key"] == "all":
            category = next((c for c in self.categories if combo in c["boxes"]), category)
        if combo is not None and combo.currentData() is None and combo is not self.face:
            self.item_title.set_item("", ())
        else:
            # the game's tags (type, traits) by their own names; the category when the item has none
            keys = combo.itemData(combo.currentIndex(), TAGS_ROLE) if combo is not None else None
            names = game_tables_tag_names(self.library) if keys else {}
            tags = [names[k] for k in (keys or ()) if k in names] or [tr(self._category_title(category))]
            self.item_title.set_item(name.strip().upper(), tags)
        if hasattr(self, "flip_buttons"):
            self._show_flips()
        self._layout_overlays()

    def _reset_view(self):
        if self.view3d is not None and self.objects3d:
            self.view3d.focus(self.objects3d)
            self.view3d.update()

    def _toggle_panels(self):
        self._panels_hidden = not self._panels_hidden
        self.rail.setVisible(not self._panels_hidden)
        self.panel.setVisible(not self._panels_hidden)
        self.item_title.setVisible(not self._panels_hidden)
        self._show_category(self.pages.currentIndex())
        if self._panels_hidden:
            self.panel.hide()
            self.side_column.hide()
            self.skin_column.hide()
            self.sex_switch.hide()
            self.body_button.hide()
            self.body_panel.hide()
            self.dye_button.hide()
        self._layout_overlays()

    def _toggle_expanded(self):
        """
        Switches between the wide list (five tiles across, with the search bar on top) and the narrow one (two across).
        Folding it back also clears the search.
        """
        self.list_expanded = not self.list_expanded
        self.panel.setFixedWidth(list_width(self.list_expanded))
        self.search_box.setVisible(self.list_expanded or self.filter_overlay.isVisible())
        self.expand_arrow.set_expanded(self.list_expanded)
        if not self.list_expanded and self.filter.text():
            self.filter.clear()
        self._layout_overlays()
        QtCore.QTimer.singleShot(0, self._reflow_tiles)  # once the panel has its new width

    def _reflow_tiles(self):
        """Every grid laid out again for the panel's width, so none keeps its old columns."""
        self.pages.layout().activate() if self.pages.layout() is not None else None
        for tiles in self.pages.findChildren(_Tiles):
            tiles.reflow()

    def _show_hide_popup(self):
        self.hide_popup.show_above(self.sender() or self.view_controls)

    def _hide_slot(self, kind, hidden):
        """Hide Hat / Hide Scarf: the piece stays picked but leaves the view and the exports."""
        (self.hidden_slots.add if hidden else self.hidden_slots.discard)(kind)
        self._wardrobe_changed()

    def _toggle_list(self):
        if self._panels_hidden:
            self._toggle_panels()
            return
        self.panel.setVisible(self.panel.isHidden())
        self._layout_overlays()

    def _update_dye_buttons(self, *_args):
        if not hasattr(self, "dye_buttons"):
            return
        from core.npk.hair_dye import hex_color

        for button, combo in zip(self.dye_buttons, (self.hair_color1, self.hair_color2)):
            rgb = combo.currentData()
            button.color = hex_color(rgb) if rgb is not None else None
            button.seal = self._dye_seal(rgb) if rgb is not None else None
            button.setAccessibleName(language.shown(combo.currentText()) or tr("Hair colour"))
            button.update()
        self.dye_original.setCheckable(True)
        self.dye_original.setChecked(self.hair_color1.currentData() is None and self.hair_color2.currentData() is None)
        hair = self.hair.currentData()
        dyeable = not isinstance(hair, dict) or bool(hair.get("qs"))  # basic hairstyles have preset colours
        on_hair = self.categories[max(0, self.pages.currentIndex())]["key"] == "hair"
        hair_page = on_hair and dyeable
        two_tone = self.hair_color2.currentData() is not None
        dyed = two_tone or self.hair_color1.currentData() is not None
        self.dye_original.setVisible(hair_page)
        self.dye_buttons[0].setVisible(hair_page and dyed)
        self.dye_buttons[1].setVisible(hair_page and two_tone)
        self.dye_add.setVisible(hair_page and not two_tone)
        self.dye_add.first = not dyed
        self.dye_add.setAccessibleName(
            tr("Hair colour") if not dyed else tr("Add a second colour (two-tone hair)")
        )
        presets = len(hair.get("presets") or ()) if isinstance(hair, dict) and not dyeable and on_hair else 0
        for number, button in enumerate(self.preset_buttons.buttons()):
            button.setVisible(number < presets)
            if number < presets:
                button.setChecked(number == hair.get("preset", 0))
                button.update()
        on_pet = self.categories[max(0, self.pages.currentIndex())]["key"] == "pet"
        pets = self.wardrobe.get("pet")
        row = pets.currentIndex() if pets is not None else -1
        colours = (pets.itemData(row, COLOURS_ROLE) or []) if on_pet and row > 0 else []
        worn = pets.itemData(row, TEXTURE_ROLE) if row > 0 else None
        for number, button in enumerate(self.pet_colour_buttons.buttons()):
            button.setVisible(number < len(colours))
            if number < len(colours):
                button.color = colours[number][1]
                button.setChecked(colours[number][0] == worn)
                button.update()
        self._layout_overlays()

    def _pick_pet_colour(self, number):
        """Wear the chosen pet in one of its colours (None: its own)."""
        pets = self.wardrobe.get("pet")
        row = pets.currentIndex() if pets is not None else -1
        colours = (pets.itemData(row, COLOURS_ROLE) or []) if row > 0 else []
        if number >= len(colours) or pets.itemData(row, TEXTURE_ROLE) == colours[number][0]:
            self._update_dye_buttons()
            return
        pets.setItemData(row, colours[number][0], TEXTURE_ROLE)
        self._update_dye_buttons()
        self._schedule()  # the pet reloads in its new colours

    def _dye_seal(self, rgb):
        cache = cache_of(self, "_dye_seals")
        rgb = tuple(rgb)
        if cache.get(rgb) is None:
            cache[rgb] = dye_seal(self.sprites, rgb)
        return cache[rgb]

    def _pick_hair_preset(self, number):
        """Wear a basic hairstyle using one of its preset colours."""
        hair = self.hair.currentData()
        if not isinstance(hair, dict) or number >= len(hair.get("presets") or ()):
            return
        self.hair.setItemData(self.hair.currentIndex(), hair_with_preset(hair, number))
        self._update_dye_buttons()
        self._schedule()  # the hair reloads (its model) and re-bakes (its texture)

    def _rebuild_skin_buttons(self, *_args):
        """One round swatch per skin tone of this face, in the game's order, with the game's swatch icon."""
        for button in self.skin_buttons.buttons():
            self.skin_buttons.removeButton(button)
            # out of the column first: the drag scroll re-watches the column's buttons right after, and a filter
            # left on a button being deleted crashed the app (a face change rebuilds these buttons)
            if getattr(self, "skin_drag", None) is not None:
                button.removeEventFilter(self.skin_drag)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        icons = (self.options or {}).get("skin_icons", {}).get(self._sex(), {}) if self.library else {}
        QtCore.QTimer.singleShot(0, lambda: getattr(self, "skin_drag", None) and self.skin_drag.watch_children())
        rows = []
        for row in range(self.skin.count()):
            number = self.skin.itemData(row)
            order, icon = icons.get(number, (10000 + row, "")) if number is not None else (-1, "")
            rows.append((order, row, icon))
        for _order, row, icon in sorted(rows):
            button = _RoundButton(
                self.skin.itemText(row), self.sprites, 54, sprite=icon or None, text=str(self.skin.itemData(row) or "·")
            )
            button.setCheckable(True)
            button.fill = True
            self.skin_buttons.addButton(button, row)
            self.skin_layout.addWidget(button)
        self._update_skin_buttons()
        self._layout_overlays()

    def _update_skin_buttons(self, *_args):
        button = self.skin_buttons.button(self.skin.currentIndex())
        if button is not None:
            button.setChecked(True)
            self.skin_column.ensureWidgetVisible(button)

    def _dye_original(self):
        self.hair_color2.setCurrentIndex(0)
        self.hair_color1.setCurrentIndex(0)
        self._update_dye_buttons()

    def _pick_dye(self, number):
        combo = (self.hair_color1, self.hair_color2)[number]
        if combo.count() <= 1:
            return
        popup = _SwatchPopup(
            self, combo, self.sprites, "Original colour" if number == 0 else "Same as colour 1 (one colour)",
            self._dye_seal,
        )
        anchor = self.dye_buttons[number] if self.dye_buttons[number].isVisible() else self.dye_add
        popup.adjustSize()
        popup.move(anchor.mapToGlobal(QtCore.QPoint(anchor.width() + 8, 0)))
        popup.show()

    def _settings(self):
        app = QtWidgets.QApplication.instance()
        return app.property("settings_manager") if app is not None else None


    def _shading_toggled(self, on):
        settings = self._settings()
        if settings is not None:
            settings.set(SHADING_SETTING, on, True)
        self._update_shading()

    def _update_shading(self):
        """HPMA shading for the 3D view's pieces, as _update_3d last put them there."""
        if self.view3d is None or self.library is None:
            return
        shown = self._shown_items[1] and self.shading_action.isChecked()
        self.shading.apply(self.view3d, self.library.index, self._shadings() if shown else [])

    def _stage_picked(self, action):
        settings = self._settings()
        if settings is not None:
            settings.set(STAGE_SETTING, action.data(), True)
        self._update_stage()

    def _update_stage(self):
        """Show the picked stage: at once for None, else once its thread has read it."""
        key = self.stage_actions.checkedAction().data()
        if self.view3d is None or self.library is None:
            return
        if not key:
            self.view3d.set_stage(None, self.objects3d)
            return
        args = (self.library.index, key, self._signals)
        threading.Thread(target=load_stage_worker, args=args, daemon=True).start()

    def _stage_loaded(self, key, stage):
        if key != self.stage_actions.checkedAction().data():
            return  # another one was picked meanwhile
        self.view3d.set_stage(stage, self.objects3d)
        if stage is None:  # it can't be read: None is what shows (the choice stays saved, for the next time)
            next(action for action in self.stage_actions.actions() if not action.data()).setChecked(True)

    def _update_size_button(self):
        from gui.widgets.character_exports import body_size_adult

        self.size_button.set_number(2 if body_size_adult() else 1)

    def _size_clicked(self, number):
        from gui.widgets.character_exports import BODY_SIZE_SETTING

        settings = self._settings()
        if settings is not None:
            settings.set(BODY_SIZE_SETTING, "adult" if number == 1 else "original", True)
        self._update_size_button()
        self._update_3d()
        self.body_panel.refresh_height()

    def _body_toggled(self, on: bool):
        if on and not self._panels_hidden:
            self.body_panel.show()
            self.body_panel.refresh_height()
        else:
            self.body_panel.close_animated()
        self._layout_overlays()

    def _tailor_covers(self) -> list:
        """What the tailor screen hides: the window's menus and the stage's overlays (not the 3D view)."""
        found = []
        for parent, keep in ((self, (self.stage, getattr(self, "favourites_book", None))), (self.stage, (self.tabs,))):
            for widget in parent.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly):
                if widget not in keep and not isinstance(widget, QtWidgets.QMenu) and not widget.isWindow():
                    found.append(widget)
        return found

    def _load_tailor_ahead(self):
        """The tailor screen's pictures, read while the player looks at the outfit, so it opens at once."""
        if getattr(self, "library", None) is not None:
            self.tailor.load(self.library.index, ahead=True)

    def _open_tailor(self):
        colormap = self._worn_colormap()
        if colormap is None or self._tailor_hidden is not None:
            return
        self._tailor_hidden = [w for w in self._tailor_covers() if w.isVisible()]
        for widget in self._tailor_hidden:
            widget.hide()
        self._show_in_tailor(colormap)
        self.tailor.load(self.library.index)
        if self.view3d is not None:
            self.view3d.set_covered(0)
            self.view3d.set_stage(None, self.objects3d)
            self.tailor.backdrop.connect(self.view3d.set_backdrop)
        self.tailor.setGeometry(self.tailor.parentWidget().rect())
        self.tailor.show()
        self.tailor.raise_()
        self.tailor._send_backdrop()  # pylint: disable=protected-access
        if self.view3d is not None:
            camera = self.view3d.camera
            self._camera_before_tailor = (camera.yaw, camera.pitch, camera.roll, camera.pos(), camera.dist, camera.fov_y,
                                          camera.perspective)
            self._grid_before_tailor = self.view3d.show_grid
            self.view3d.show_grid = False  # the game's room, not the editor's floor grid
            self.view3d.spin_only = True  # as in the game: the character turns round, the camera stays
        self._tailor_camera_size = None
        self._place_tailor_camera()

    def _show_in_tailor(self, colormap):
        self.tailor.set_outfit(colormap, self.outfit_dyes.get(self._worn_dye_key()), self._outfit_title())
        self.tailor.sharing.outfit = (_mesh_name(self._worn_outfit()), colormap.version)

    def _outfit_named(self, outfit: str, version: str) -> str:
        """The name of the outfit a dye code is for (its mesh's name and colour version), "" when it isn't listed."""
        clothes = self.wardrobe.get("clothes")
        for row in range(clothes.count() if clothes is not None else 0):
            path = clothes.itemData(row)
            if (isinstance(path, str) and _mesh_name(path) == outfit.lower()
                    and colour_version(self.library, path, clothes.itemData(row, TEXTURE_ROLE)) == version):
                return self._outfit_title(row)
        return ""

    def _outfit_title(self, row: int | None = None) -> str:
        """An outfit's name (the worn one's), in the app's language, without the file name after it."""
        clothes = self.wardrobe.get("clothes")
        row = clothes.currentIndex() if row is None and clothes is not None else row
        text = item_text(clothes, row) if clothes is not None and clothes.count() else ""
        return re.split(r"\s+[\u00b7|]\s+", text)[0].strip()

    def _place_tailor_camera(self):
        """
        The 3D view's camera where the game's tailor screen has its own (tailor_room's camera_27). Again only when the
        screen's size changes, so turning the character stays.
        """
        if self.view3d is None or self._tailor_hidden is None or not self.objects3d:
            return
        size = (self.tailor.width(), self.tailor.height())
        seen = self.tailor.camera
        if seen is None or size == self._tailor_camera_size:
            return
        self._tailor_camera_size = size
        eye, ahead = seen["eye"], seen["forward"]
        flat = math.hypot(ahead[0], ahead[2])
        # it turns round the character's upright axis: look at the point of the view's middle nearest to that
        distance = -(eye[0] * ahead[0] + eye[2] * ahead[2]) / (flat * flat)
        camera = self.view3d.camera
        camera.perspective, camera.fov_y = True, seen["fov"]
        camera.yaw = math.degrees(math.atan2(ahead[0], -ahead[2]))
        camera.pitch = math.degrees(math.asin(-ahead[1]))
        camera.roll = 0.0
        camera.focus([0.0, float(eye[1] + ahead[1] * distance), 0.0])  # (focus sets the distance to its least)
        camera.dist = float(distance)
        self.view3d.update()

    def _close_tailor(self):
        if self._tailor_hidden is None:
            return
        self.tailor.hide()
        hidden, self._tailor_hidden = self._tailor_hidden, None
        for widget in hidden:
            widget.show()
        if self.view3d is not None:
            try:
                self.tailor.backdrop.disconnect(self.view3d.set_backdrop)
            except (RuntimeError, TypeError):
                pass
            self.view3d.set_backdrop(None)
            self.view3d.spin_only = False
            self.view3d.show_grid = getattr(self, "_grid_before_tailor", True)
            before = getattr(self, "_camera_before_tailor", None)
            if before is not None:  # the camera as it was before the tailor
                camera = self.view3d.camera
                camera.yaw, camera.pitch, camera.roll = before[:3]
                camera.focus([before[3].x(), before[3].y(), before[3].z()])
                camera.dist = before[4]
                camera.fov_y, camera.perspective = before[5:]
            self._update_stage()
        self._show_category(self.pages.currentIndex())
        self._layout_overlays()

    def _keep_tailor_clear(self):
        """While the tailor screen is open, menus that other code shows again stay hidden."""
        if self._tailor_hidden is None:
            return
        for widget in self._tailor_covers():
            if widget.isVisible():
                widget.hide()
                if widget not in self._tailor_hidden:
                    self._tailor_hidden.append(widget)
        if self.view3d is not None:
            self.view3d.set_covered(0)
        self.tailor.setGeometry(self.tailor.parentWidget().rect())
        self.tailor.raise_()
        self._place_tailor_camera()

    def _worn_outfit(self) -> str | None:
        """The worn outfit's mesh path (shown, not hidden), or None."""
        clothes = getattr(self, "wardrobe", {}).get("clothes")
        if clothes is None or "clothes" in getattr(self, "hidden_slots", ()):
            return None
        return clothes.currentData() or None

    def _worn_colour(self) -> str | None:
        """The worn outfit's recolour texture (None: its first colours)."""
        return self.wardrobe["clothes"].currentData(TEXTURE_ROLE)

    def _worn_dye_key(self) -> str:
        """What the worn outfit's dye is kept under in outfit_dyes ("": none worn)."""
        path = self._worn_outfit()
        if not path or getattr(self, "library", None) is None:
            return ""
        return outfit_dye_key(self.library, path, self._worn_colour())

    def _worn_colormap(self):
        """The worn outfit's dye in its colour version, or None when it can't be dyed."""
        path = self._worn_outfit()
        if not path or getattr(self, "library", None) is None:
            return None
        return outfit_colormap(self.library, path, self._worn_colour())

    def _refresh_dye(self):
        if getattr(self, "dye_button", None) is None:
            return
        path = self._worn_outfit()
        colormap = self._worn_colormap()
        shown = colormap is not None and not self._panels_hidden
        self.dye_button.setVisible(shown and self._tailor_hidden is None)
        if colormap is not None and not self._tailor_ahead:  # an outfit that can be dyed: the screen is made ready
            self._tailor_ahead = True
            self._tailor_timer.start()
        if self._tailor_hidden is not None:
            if colormap is None:
                self._close_tailor()
            elif colormap is not self.tailor.colormap:
                self._show_in_tailor(colormap)
        if path != self._dye_path:
            self._dye_path = path
            self._layout_overlays()

    def set_outfit_dyes(self, dyes: dict):
        """The outfit dyes as a saved look has them ({outfit_dye_key: {slot: colour}}), once it is worn."""
        picked = [_choice_of(combo, self.flipped) for combo in self.wardrobe.values() if combo.currentData()]
        self.outfit_dyes = saved_dyes(self.library, dyes, picked)
        self._dye_path = None
        if self._tailor_hidden is not None:
            self.tailor.colormap = None  # shown again with the look's colours
        self._refresh_dye()
        self._bake_dyes()

    def _outfit_dye_changed(self, colours: dict):
        key = self._worn_dye_key()
        if not key:
            return
        if colours:
            self.outfit_dyes[key] = dict(colours)
        else:
            self.outfit_dyes.pop(key, None)
        self._bake_dyes()

    def _dye_unbaked(self):
        self._bake_dyes()

    def _bake_dyes(self):
        """Bake the worn outfit's dye away from the window; the 3D view updates when it is ready."""
        library, path, texture, colours, items = self._worn_dye()
        if not colours or items is None:
            self._update_3d()
            return
        self.dye_baker.start(lambda: dye_outfit_items(library, items, path, colours, texture=texture))

    def _worn_dye(self) -> tuple:
        """The worn outfit for dye_outfit_items: (library, mesh path, recolour texture, dye, loaded items or None)."""
        path = self._worn_outfit()
        cache = getattr(self, "part_items", {})
        loaded = [cache[self._part_key(p, t, s)] for p, t, s in self.wardrobe_choices()
                  if p == path and self._part_key(p, t, s) in cache]
        colours = self.outfit_dyes.get(self._worn_dye_key())
        texture = self._worn_colour() if path else None
        return getattr(self, "library", None), path, texture, colours, loaded[0] if loaded else None

    def _save_outfit_texture(self):
        """The worn outfit's dyed textures as PNG (one per texture the dye changes)."""
        title = tr("Save outfit texture")
        library, path, texture, colours, items = self._worn_dye()
        if not colours or items is None:
            QtWidgets.QMessageBox.information(self, title, tr("Pick a dye colour for the outfit first."))
            return
        images = {}
        for item in dye_outfit_items(library, items, path, colours, texture=texture):
            for part in item["parts"]:
                name = str(part.get("texture") or "")
                if name.endswith("_dyed.png") and part.get("image") is not None:
                    images.setdefault(name, part["image"])
        if not images:
            QtWidgets.QMessageBox.information(self, title, tr("Pick a dye colour for the outfit first."))
            return
        if len(images) == 1:
            name, image = next(iter(images.items()))
            target, _ = QtWidgets.QFileDialog.getSaveFileName(self, title, name, tr("PNG image (*.png)"))
            self._save_image(image, target, title)
            return
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, title)
        if not folder:
            return
        try:
            for name, image in images.items():
                image.save(os.path.join(folder, name))
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, title, str(exc))
            return
        self.show_toast(tr("Saved the texture successfully at") + "\n" + folder)

    def set_body_shape(self, shape: dict):
        """The body sliders as a saved look has them (an empty dict: as modelled)."""
        self.body_panel.set_shape(shape)
        self._body_shape_changed(self.body_panel.shape)

    def _body_shape_changed(self, shape: dict):
        from core.mesh_converter import body_size

        shape = body_size.clean_shape(shape)
        if shape == self._body_shape():
            return
        self.body_shape = shape
        self._update_3d()

    def _body_height(self):
        """The body's height in model units as shown (rest pose, with body size II and the sliders), or None."""
        if getattr(self, "face_items", None) is None or getattr(self, "library", None) is None:
            return None
        deformer = self._size_deformer()
        key = (id(self.face_items[1]), self._size_two(), tuple(sorted(self._body_shape().items())),
               tuple(self.wardrobe_paths()))
        cached = getattr(self, "_height_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        tops = []
        for item in self.face_items[1]:
            mesh = deformer.apply(item["mesh"]) if deformer is not None else item["mesh"]
            if mesh.position:
                tops.append(float(np.asarray(mesh.position, float)[:, 1].max()))
        height = max(tops) if tops else None
        self._height_cache = (key, height)
        return height

    def _size_two(self) -> bool:
        from gui.widgets.character_exports import body_size_adult

        return body_size_adult()

    def _draw_favourite(self):
        """The Favourite's icon, as large as it is now."""
        disc, book = _sprite(self.sprites, "btn_mfxj_diban"), _sprite(self.sprites, "icon_yimaojian_dapeizhinan")
        if disc is not None and book is not None:  # the game's Favourite: its book page on the dark round disc
            icon = QtGui.QPixmap(104, 104)
            icon.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(icon)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            grown = self.favourite_button.grown()  # the disc's own edges are clear: there is room
            painter.translate(52, 52)
            painter.scale(grown, grown)
            painter.translate(-52, -52)
            painter.drawPixmap(QtCore.QRectF(0, 0, 104, 104), disc, QtCore.QRectF(disc.rect()))
            fitted = book.size().scaled(QtCore.QSize(57, 57), QtCore.Qt.AspectRatioMode.KeepAspectRatio)
            target = QtCore.QRectF(0, 0, fitted.width(), fitted.height())
            target.moveCenter(QtCore.QPointF(52, 52))
            painter.drawPixmap(target, book, QtCore.QRectF(book.rect()))
            painter.end()
            self.favourite_button.setIcon(QtGui.QIcon(icon))

    def _ui_sprites_loaded(self, sprites):
        from gui.widgets.scene_render import pil_to_qimage

        for name, image in sprites.items():
            self.sprites[name] = QtGui.QPixmap.fromImage(pil_to_qimage(image))
        if self.library is not None:
            self._update_dye_buttons()  # the dyes' seals are drawn from these
        QtCore.QTimer.singleShot(0, self._place_rail_glow)
        QtCore.QTimer.singleShot(0, self.entrance.play)  # only the first time
        self._draw_favourite()
        for button in self.flip_buttons.values():
            button.update()
        for number, category in enumerate(self.categories):
            pixmap = _trimmed(_sprite(self.sprites, category["sprite"]))
            button = self.category_buttons.button(number)
            if pixmap is not None:
                button.setIcon(QtGui.QIcon(pixmap))
                button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        for widget in self.findChildren(QtWidgets.QWidget):
            if isinstance(widget, (_Tiles,)):
                widget.viewport().update()
            elif isinstance(widget, _ItemTitle):
                widget.update()
                for tag in widget.tags:
                    tag.update()
            elif isinstance(widget, _LayerPanel):
                widget.refresh()
                widget.title.update()
                widget.arrow.update()
            elif isinstance(widget, _DetailsSmoke):
                widget.update()
            elif isinstance(
                widget,
                (
                    SexSwitch,
                    _ArrowButton,
                    _RoundButton,
                    _ExpandArrow,
                    _SearchBox,
                    _FilterRow,
                    _FilterButton,
                    _SlotTabs,
                    _FilterPanel,
                    _WordTab,
                    _WordTabBar,
                ),
            ):
                widget.update()

    def _loaded(self, payload, error):
        if error:
            self.empty_note.text = tr("Could not read the makeup data: {}").format(error)
            self.empty_note.update()
            self._set_notes(self.empty_note.text)
            return
        self.empty_note.text = tr("Nothing here matches the search or the Filter.")
        self.library, self.faces, self.files, self.options = payload
        for folder in self.faces:
            self.face.addItem(folder.rsplit("\\", 1)[-1], folder)
        wanted = False
        if self.wanted_folder:
            found = self.face.findData(next((f for f in self.faces if f.lower() == self.wanted_folder.lower()), None))
            if found >= 0:
                self.face.setCurrentIndex(found)
                wanted = True
        from core.npk.hair_dye import hex_color

        for combo, first in ((self.hair_color1, "Original colour"), (self.hair_color2, "Same as colour 1")):
            combo.addItem(first, None)
            for color_id, rgb, _main in self.options["hair"]["colors"]:
                swatch = QtGui.QPixmap(28, 16)
                swatch.fill(QtGui.QColor(hex_color(rgb)))
                combo.addItem(QtGui.QIcon(swatch), f"Dye {color_id}  {hex_color(rgb)}", rgb)
        self._all_presets = list(self.options.get("presets", []))  # shown for the chosen sex (_fill_presets)
        self._sort_lists()
        self.face.currentIndexChanged.connect(self._face_changed)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        self.face.currentIndexChanged.connect(self._sync_preset)
        self.face.currentIndexChanged.connect(self._rebuild_skin_buttons)
        self.shape.currentIndexChanged.connect(self._sync_preset)
        for combo in [self.shape, self.skin, self.hair, self.hair_color1, self.hair_color2] + list(
            self.choices.values()
        ):
            combo.currentIndexChanged.connect(self._schedule)
        self.choices["blush"].currentIndexChanged.connect(self._update_flip)
        for combo in self.wardrobe.values():  # no re-bake: only the changed piece reloads
            combo.currentIndexChanged.connect(self._wardrobe_changed)
        if "owl" in self.wardrobe:
            self.wardrobe["owl"].currentIndexChanged.connect(self._owl_picked)
        self.pose.currentIndexChanged.connect(self._pose_changed)
        self._face_changed()
        self._update_stage()
        for button in (*self.export_buttons, self.favourite_button):
            button.setEnabled(True)
        threading.Thread(target=_load_icons, args=(self.library, self.options, self._signals), daemon=True).start()
        self._sync_preset()
        self._rebuild_skin_buttons()
        self._update_dye_buttons()
        self._update_title()
        if not wanted:
            self._random_look("female")
        QtCore.QTimer.singleShot(0, self._pop_lists)  # the list has its tiles now: they slide in, as in the game

    def _set_icons(self, icons):
        self._icons_cache = icons
        for combo in self.choices.values():
            for row in range(combo.count()):
                option = combo.itemData(row)
                image = icons.get((option.kind, option.id)) if option is not None else None
                if image is not None:
                    combo.setItemIcon(row, QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
        self._update_title()

    def _preset_changed(self, _index=None):
        self._apply_preset(self.preset.currentData())

    def _apply_preset(self, key):
        """A face preset: its face model, then its shape (the face change refills the shape list first)."""
        if not key:
            return
        folder, shape = key.split("|", 1)
        row = self.face.findData(folder)
        if row < 0:
            return
        if self.face.currentIndex() != row:
            self.face.setCurrentIndex(row)  # -> _face_changed fills this face's shapes
        target = 0
        for number in range(self.shape.count()):
            if (self.shape.itemData(number) or "") == shape:
                target = number
                break
        self.shape.setCurrentIndex(target)

    def _sync_preset(self, _index=None):
        """Keep the preset tile on the face and shape shown (also when they were set another way)."""
        key = f"{self.face.currentData() or ''}|{self.shape.currentData() or ''}"
        row = self.preset.findData(key)
        if row >= 0 and row != self.preset.currentIndex():
            blocker = QtCore.QSignalBlocker(self.preset)
            self.preset.setCurrentIndex(row)
            del blocker
            self._update_title()

    def _item_combos(self):
        return [self.hair, self.preset, self.pose] + list(self.wardrobe.values())

    def _request_item_icons(self):
        cache = cache_of(self, "item_icons")
        asked = cache_of(self, "_icons_asked", kind=set)
        wanted = []
        for combo in self._item_combos():
            for row in range(combo.count()):
                icon = combo.itemData(row, ICON_ROLE)
                if icon and icon not in cache and icon not in asked:
                    asked.add(icon)
                    wanted.append(icon)
        if wanted:
            threading.Thread(
                target=_load_item_icons, args=(self.library.index, wanted, self._signals), daemon=True
            ).start()

    def _item_icons_loaded(self, icons):
        self.item_icons.update(icons)
        self._apply_item_icons()

    def _apply_item_icons(self):
        cache = getattr(self, "item_icons", {})
        for combo in self._item_combos():
            for row in range(combo.count()):
                icon = combo.itemData(row, ICON_ROLE)
                image = cache.get(icon) if icon else None
                if image is not None and combo.itemIcon(row).isNull():
                    combo.setItemIcon(row, QtGui.QIcon(QtGui.QPixmap.fromImage(image)))
        self._update_title()
        if getattr(self, "all_tiles", None) is not None:
            self.all_tiles.tiles_changed()

    def _switch_state(self) -> str:
        """What the switch shows: "all" (non-binary: both catalogues), else the body's sex."""
        return "all" if self.all_catalogues else (self._sex() if self.face.currentData() else "female")

    def _sex_picked(self, state):
        """
        The switch has played: the boy, the girl (this body's lists only; another body is a random new look) or
        non-binary (both catalogues and both sexes' faces; the face picks the body). Nothing loaded yet: it goes back.
        """
        if not self.face.currentData():
            self.sex_switch.show_sex(self._switch_state())
            return
        if state == "all":
            self._all_toggled(True)
        else:
            if self.all_catalogues and state == self._sex():
                self._all_toggled(False)  # the same body, its own lists again
            else:
                self.all_catalogues = False
                self._switch_sex(state)
        self.sex_switch.show_sex(self._switch_state())

    def _switch_sex(self, sex):
        if sex != self._sex():
            self._random_look(sex)

    def _random_look(self, sex):
        """
        A random face preset, hairstyle and outfit of this sex (named items only, when there are any). Not a face
        whose skin this install lacks: at the start there would be no character at all.
        """
        import random
        from core.npk.face_makeup import face_sex

        keys = [p["key"] for p in getattr(self, "_all_presets", []) if face_sex(p["key"].split("|", 1)[0]) == sex]
        if not keys:
            return
        random.shuffle(keys)  # only the faces up to the first usable one are looked up
        self._apply_preset(next((key for key in keys if self._has_skin(key.split("|", 1)[0])), keys[0]))
        for combo in (self.hair, self.wardrobe.get("clothes")):
            if combo is None or combo.count() < 2:
                continue
            rows = [row for row in range(1, combo.count()) if combo.itemData(row, ICON_ROLE)] or list(
                range(1, combo.count())
            )
            combo.setCurrentIndex(random.choice(rows))

    def _has_skin(self, folder) -> bool:
        """Whether the game files have this face's texture in every skin tone the Creator offers for it."""
        from core.npk.face_makeup import face_sex

        offered = (self.options or {}).get("skin_icons", {}).get(face_sex(folder), {})
        tones = self.library.skins(folder)
        textures = {base for number, _label, base, _tint in tones if not offered or number in offered}
        textures = textures or {self._face_texture(folder)}
        return all(path and self.library.index.locate(path) is not None for path in textures)

    def _fill_presets(self, sex):
        """The face presets of this body's sex, or both sexes' (non-binary: the face picks the body)."""
        from core.npk.face_makeup import face_sex

        blocker = QtCore.QSignalBlocker(self.preset)
        picked = self.preset.currentData()
        self.preset.clear()
        presets = getattr(self, "_all_presets", [])
        of_sex = [face_sex(preset["key"].split("|", 1)[0]) == sex for preset in presets]
        for preset, own in sorted(zip(presets, of_sex), key=lambda pair: not pair[1]):  # this body's first
            if not own and not self.all_catalogues:
                continue
            self.preset.addItem(preset["name"], preset["key"])
            self.preset.setItemData(self.preset.count() - 1, preset.get("local"), LOCAL_ROLE)
            self.preset.setItemData(self.preset.count() - 1, preset.get("icon"), ICON_ROLE)
            self.preset.setItemData(self.preset.count() - 1, preset.get("rarity"), RARITY_ROLE)
            self.preset.setItemData(self.preset.count() - 1, tuple(preset.get("traits") or ()), TRAIT_ROLE)
            self.preset.setItemData(self.preset.count() - 1, tuple(preset.get("tags") or ()), TAGS_ROLE)
        row = self.preset.findData(picked) if picked is not None else -1
        if row >= 0:
            self.preset.setCurrentIndex(row)
        del blocker
        self._preset_sex = (sex, self.all_catalogues)

    def _face_changed(self):
        folder = self.face.currentData()
        if not folder:
            return
        sex = self._sex()
        self.sex_switch.show_sex(self._switch_state())
        if getattr(self, "_preset_sex", None) != (sex, self.all_catalogues):
            self._fill_presets(sex)
        blockers = [QtCore.QSignalBlocker(w) for w in [self.shape, self.skin] + list(self.choices.values())]
        previous = {
            kind: (combo.currentData().row.get("id") if combo.currentData() is not None else None)
            for kind, combo in self.choices.items()
        }
        self.shape.clear()
        self.shape.addItem("Base face", None)
        shape_files = {
            p.rsplit("\\", 1)[-1][:-3].rsplit("_", 1)[-1]: p
            for p in sorted(p for p in self.files.get(folder, []) if p.lower().endswith(".mb"))
        }
        offered = [s for s in self.options.get("shapes", {}).get(folder.rsplit("\\", 1)[-1], []) if s in shape_files]
        if not self.options.get("shapes"):
            offered = list(shape_files)  # no table: offer every shape file
        for suffix in offered:  # shape files the game never offers are left out
            self.shape.addItem(f"Shape {suffix}", shape_files[suffix])
        previous_skin = self.skin.currentData()
        self.skin.clear()
        offered = (self.options or {}).get("skin_icons", {}).get(sex, {})  # the tones the game offers
        skins = [skin for skin in self.library.skins(folder) if not offered or skin[0] in offered]
        if not skins:
            self.skin.addItem("Face's own texture", None)
        for number, label, _base, _tint in skins:
            self.skin.addItem(label, number)
        numbers = [self.skin.itemData(row) for row in range(self.skin.count())]
        if previous_skin in numbers:
            self.skin.setCurrentIndex(numbers.index(previous_skin))
        elif offered and numbers:  # else the first tone in the game's order
            self.skin.setCurrentIndex(min(range(len(numbers)), key=lambda r: offered.get(numbers[r], (9999,))[0]))
        other = "male" if sex == "female" else "female"
        for kind, combo in self.choices.items():
            combo.clear()
            combo.addItem("None", None)
            # non-binary: the other sex's makeup too, after this body's (it bakes onto this face: the face places it)
            others = list(self.options.get(other, {}).get(kind, ())) if self.all_catalogues else []
            for option in list(self.options[sex][kind]) + others:
                combo.addItem(option.name, option)
                combo.setItemData(combo.count() - 1, getattr(option, "local", None), LOCAL_ROLE)
                combo.setItemData(combo.count() - 1, getattr(option, "rarity", None), RARITY_ROLE)
                combo.setItemData(combo.count() - 1, tuple(getattr(option, "traits", ()) or ()), TRAIT_ROLE)
                combo.setItemData(combo.count() - 1, tuple(getattr(option, "tags", ()) or ()), TAGS_ROLE)
            # keep the same look when switching between faces of the same sex
            if previous[kind] is not None:
                for row in range(1, combo.count()):
                    if combo.itemData(row).row.get("id") == previous[kind]:
                        combo.setCurrentIndex(row)
        catalogue = (sex, self.all_catalogues)
        if getattr(self, "_wardrobe_sex", None) != catalogue:
            for kind, combo in self.wardrobe.items():
                ward_blocker = QtCore.QSignalBlocker(combo)
                worn = (combo.currentData(), combo.currentData(TEXTURE_ROLE)) if combo.currentData() else None
                combo.clear()
                combo.addItem("None", None)
                for entry in self._catalogue(sex, kind):
                    combo.addItem(entry["name"], entry["path"])
                    combo.setItemData(combo.count() - 1, entry.get("local"), LOCAL_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("icon"), ICON_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("texture"), TEXTURE_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("colours"), COLOURS_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("sockets") or [], SOCKETS_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("rarity"), RARITY_ROLE)
                    combo.setItemData(combo.count() - 1, tuple(entry.get("traits") or ()), TRAIT_ROLE)
                    combo.setItemData(combo.count() - 1, tuple(entry.get("tags") or ()), TAGS_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("idle"), POSE_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("leisure"), LEISURE_ROLE)
                    combo.setItemData(combo.count() - 1, entry.get("ghost"), GHOST_ROLE)
                before = getattr(self, "_wardrobe_sex", (None, False))
                if worn is not None and (catalogue[0] == before[0] or (catalogue[1] and before[1])):
                    # the same body with more or fewer lists, or non-binary on another body: what is on stays
                    self._keep_worn(combo, kind, *worn)
                del ward_blocker
            self._wardrobe_sex = catalogue
        if getattr(self, "_hair_sex", None) != catalogue:
            hair_blocker = QtCore.QSignalBlocker(self.hair)
            before = getattr(self, "_hair_sex", (None, False))
            worn = self.hair.currentData() if catalogue[0] == before[0] or (catalogue[1] and before[1]) else None
            self.hair.clear()
            self.hair.addItem("None", None)
            for hair in self._hairs(sex):
                self.hair.addItem(hair["name"], hair)
                self.hair.setItemData(self.hair.count() - 1, hair.get("local"), LOCAL_ROLE)
                self.hair.setItemData(self.hair.count() - 1, hair.get("icon"), ICON_ROLE)
                self.hair.setItemData(self.hair.count() - 1, hair.get("rarity"), RARITY_ROLE)
                self.hair.setItemData(self.hair.count() - 1, tuple(hair.get("traits") or ()), TRAIT_ROLE)
                self.hair.setItemData(self.hair.count() - 1, tuple(hair.get("tags") or ()), TAGS_ROLE)
            if worn is not None:
                # by what the hairstyle is, not by identity: Qt hands back a copy of the entry each time
                same = lambda h: [h.get(k) for k in ("folder", "mesh", "dress_id")]  # noqa: E731
                rows = [row for row in range(1, self.hair.count()) if same(self.hair.itemData(row)) == same(worn)]
                rows = rows or [row for row in range(1, self.hair.count()) if self.hair.itemData(row).get("sex") == sex]
                self.hair.setCurrentIndex(rows[0] if rows else 0)
            self._hair_sex = catalogue
            del hair_blocker
        if getattr(self, "_pose_sex", None) != sex:
            self._fill_poses(sex)
        self._sort_lists()
        if hasattr(self, "_icons_cache"):
            self._set_icons(self._icons_cache)
        del blockers
        self._apply_item_icons()
        self._request_item_icons()
        self._update_flip()
        self._schedule()

    def _catalogue(self, sex, kind) -> list[dict]:
        """A wardrobe list's entries: this sex's, then in both-catalogues mode the other's (each piece once)."""
        items = self.options["wardrobe"]["items"]
        own = list(items[sex][kind])
        if not self.all_catalogues:
            return own
        seen = {(entry["path"], entry.get("texture")) for entry in own}
        other = "male" if sex == "female" else "female"
        return own + [entry for entry in items.get(other, {}).get(kind, ()) if (entry["path"], entry.get("texture")) not in seen]

    def _hairs(self, sex) -> list[dict]:
        hairs = self.options["hair"]["hairs"]
        own = [hair for hair in hairs if hair["sex"] == sex]
        return own + [hair for hair in hairs if hair["sex"] != sex] if self.all_catalogues else own

    def _keep_worn(self, combo, kind, path, texture):
        """After a list is filled again: the piece that was on, else (an outfit of the other list) one of this body's."""
        import random

        rows = [row for row in range(1, combo.count()) if combo.itemData(row) == path]
        row = next((r for r in rows if combo.itemData(r, TEXTURE_ROLE) == texture), rows[0] if rows else None)
        if row is None and kind == "clothes" and combo.count() > 1:
            named = [r for r in range(1, combo.count()) if combo.itemData(r, ICON_ROLE)]
            row = random.choice(named or list(range(1, combo.count())))
        combo.setCurrentIndex(row or 0)

    def _all_toggled(self, on):
        """Non-binary (the switch's third disc, a saved look): both catalogues in the lists, or this body's only."""
        if on == self.all_catalogues:
            return
        self.all_catalogues = on
        self.sex_switch.show_sex(self._switch_state())
        if not self.face.currentData():
            return
        self._face_changed()
        self._wardrobe_changed()
        self._schedule()

    def _randomize(self):
        import random

        for combo in [self.skin] + list(self.choices.values()):
            if combo.count() > 1:
                combo.setCurrentIndex(random.randrange(1 if combo is not self.skin else 0, combo.count()))

    def _clear(self):
        for combo in list(self.choices.values()) + [self.hair_color1, self.hair_color2]:
            combo.setCurrentIndex(0)

    def _wardrobe_changed(self, _index=None):
        self._refresh_dye()
        for key in self.__dict__.pop("_failed_parts", set()):  # a piece that failed to load gets another try
            getattr(self, "part_items", {}).pop(key, None)
        self._update_flip()
        if getattr(self, "_hood_switch", None) and not self._worn_change_clips():
            self._stop_hood_switch()
        if getattr(self, "_pose_sex", None) is not None and (
            self._worn_change_clips() != getattr(self, "_offered_changes", set())
        ):
            self._fill_poses(self._sex())  # the outfit's change pose comes or goes with it
        if not self.pose.currentData():  # the outfit's own idle may have changed
            self._pose_changed()
        elif self._clip_files(self.pose.currentData()):  # a clip may bring the worn outfit's own models
            key = self._pose_key(self.pose.currentData())
            if key not in getattr(self, "_loading_poses", set()):
                getattr(self, "pose_clips", {}).pop(key, None)
                getattr(self, "pose_props", {}).pop(key, None)
            self._pose_changed()
        elif self._shown_pose() is None:  # an outfit of the other sex plays its own version of the pose
            self._pose_changed()
        if self.dressed is None or self._transformed() is not None:
            self._schedule()  # an outfit's other look may change the hairstyle: the dye is baked again
            return
        if not self._bake_is_current():
            # the worn outfit changed the skin (a ghost's) or took its own hairstyle with it
            self._schedule()
        self._ensure_meshes()
        self._update_3d()

    FLIPPABLE = (  # slot, tip, the game's switch icon (the face detail's is FLIP_DETAIL_PARTS)
        ("blush", "Put the face detail on the other side", "icon_mianbuxijie"),
        ("earring", "Switch the position of earring on the other ear", "pic_ershi_qiehuan"),
        ("brooch", "Wear brooch on the other side", "pic_xiongzhen_qiehuan"),
    )

    def _update_flip(self, _index=None):
        """
        A flip button for each worn earring or brooch whose game row has sockets on the other side, and for a face
        detail that is on one side.
        """
        from core.npk.accessory_sockets import for_library

        hidden = getattr(self, "hidden_slots", ())
        for kind, button in self.flip_buttons.items():
            path = None
            try:
                if kind == "blush":
                    detail, folder = self.choices[kind].currentData(), self.face.currentData()
                    path = _detail_key(detail)
                    offered = bool(path and folder) and self.library.can_flip(detail, folder, self._sex())
                else:
                    combo = self.wardrobe.get(kind)
                    path = combo.currentData() if combo is not None and kind not in hidden else None
                    offered = bool(path) and for_library(self.library).can_flip(path)
            except Exception:
                get_logger().debug("Could not read whether %s can flip", path, exc_info=True)
                offered = False
            button.path = path if offered else None
        self._show_flips()
        self._layout_overlays()

    def _show_flips(self):
        """
        Each flip button on its own list only, as in the game: while what is worn from it can flip.
        """
        shown = self._current_combo()
        for kind, button in self.flip_buttons.items():
            combo = self.choices[kind] if kind == "blush" else self.wardrobe.get(kind)
            button.setVisible(bool(button.path) and combo is shown)
        self.flip_controls.setVisible(any(not button.isHidden() for button in self.flip_buttons.values()))

    def _flip(self, path: str | None):
        """Each press puts the piece on the other side, as in the game."""
        if not path:
            return
        self.flipped ^= {path}
        self._flips_changed()

    def _flips_changed(self):
        """Show what is flipped now: pieces and the face's detail."""
        self._wardrobe_changed()
        self._schedule()


    def _look(self) -> list:
        """Everything picked except the owl: when it changes, the owl's landing preview ends (as in the game)."""
        combos = [self.face, self.shape, self.skin, self.hair_color1, self.hair_color2, self.pose]
        combos += list(self.choices.values()) + [self.hair, self.preset]
        combos += [combo for kind, combo in self.wardrobe.items() if kind not in ("owl", "pet")]
        return [self._sex()] + [combo.currentData() for combo in combos]


    def _ensure_parts(self):
        cache = cache_of(self, "part_items")
        loading = cache_of(self, "_loading_parts", kind=set)
        for path, texture, sockets in self.wardrobe_choices():
            key = self._part_key(path, texture, sockets)
            if key not in cache and key not in loading:
                loading.add(key)
                threading.Thread(
                    target=_load_part_worker,
                    daemon=True,
                    args=(self.library, path, texture, sockets, self._signals, self._sex(), key),
                ).start()

    def _part_loaded(self, path, items, error):
        self._loading_parts.discard(path)
        if error:
            get_logger().warning("Main Character Creator: could not load %s: %s", path.split("|")[0], error)
            self._set_notes(f"{ntpath.basename(path.split('|')[0])}: {error}")
            items = []
            cache_of(self, "_failed_parts", kind=set).add(path)  # tried again on the next pick
        self.part_items[path] = items
        self._update_3d()

    def _schedule(self):
        self._timer.start()

    def _bake(self):
        folder = self.face.currentData()
        if not folder or self.library is None:
            return
        self.generation += 1
        args = (
            self.generation,
            self.library,
            folder,
            self._sex(),
            self.look(),
            None,
            self._face_texture(folder),
            self.options["hair"],
            self.hair_choice(),
        )
        threading.Thread(target=_bake_worker, args=args + (self._signals,), daemon=True).start()

    def _baked(self, generation, image, split, error):
        if generation != self.generation:
            return
        if error:
            self.preview.setText(error)
            self._set_notes(error)
            self._ensure_meshes()  # the shape and outfit still load; the last good look stays on
            self._update_3d()
            return
        self.preview_image = image
        self.dressed = split
        if not self._bake_is_current():
            self._schedule()  # the hairstyle or the outfit's skin changed while this was baked
        self._ensure_meshes()
        self._update_3d()
        eye = split.get("eye")
        self.eye_image = eye[0] if isinstance(eye, tuple) else eye
        self.brow_image = split.get("eyebrow")
        self._show_preview()
        notes = split.get("notes", [])
        if split.get("split"):
            notes = [
                "This look has a one-cheek decal: the export gives the face a left and a right material, "
                "each with its own texture."
            ] + notes
        self._set_notes("\n".join(notes))

    def _ensure_hair(self):
        path = self.hair_path()
        if (
            self.view3d is None
            or path is None
            or (getattr(self, "hair_items", None) or (None,))[0] == path
            or getattr(self, "_loading_hair", None) == path
        ):
            return
        self._loading_hair = path
        threading.Thread(target=_load_hair_worker, args=(self.library, path, self._signals), daemon=True).start()

    def _hair_loaded(self, path, items, error):
        self._loading_hair = None
        if error:
            self._set_notes(f"Hairstyle: {error}")
            return
        self.hair_items = (path, items)
        self._update_3d()

    def _ensure_meshes(self):
        self._ensure_hair()
        self._ensure_parts()
        key = self._mesh_key()
        if (
            self.view3d is None
            or not key[0]
            or (self.face_items is not None and self.face_items[0] == key)
            or getattr(self, "_loading_key", None) == key
        ):
            return
        self._loading_key = key
        folder, shape = key
        threading.Thread(
            target=_load_meshes_worker,
            args=(self.library, key, self.faces.get(folder, []), self.files.get(folder, []), shape, self._signals),
            daemon=True,
        ).start()

    def _meshes_loaded(self, key, items, error):
        if getattr(self, "_loading_key", None) == key:
            self._loading_key = None
        if key != self._mesh_key():
            self._ensure_meshes()
            return
        if error:
            self._set_notes(f"3D preview: {error}")
            return
        self.face_items = (key, items)
        if getattr(self, "body_panel", None) is not None and self.body_panel.isVisible():
            self.body_panel.refresh_height()
        self._update_3d()

    def _update_3d(self):
        if (
            self.view3d is None
            or self.face_items is None
            or self.dressed is None
            or self.face_items[0] != self._mesh_key()
        ):
            return
        items, clip, groups = self._scene_items()
        self._set_layers(*groups)
        items = [item for item in items if item["name"] not in self.layers.hidden]
        if not self.objects3d and not hasattr(self, "_grid_before_tailor"):
            self.view3d.show_grid = True
        self.objects3d = self._sync_objects(self.view3d, items, clip)
        self._update_effects(clip, items)
        faces = {item["name"] for item in groups[0]}
        self._shown_items = (self.face.currentData(), list(zip(items, self.objects3d)), faces)
        self._update_shading()
        self._forget_old()
        if clip is not None:
            book = getattr(self, "favourites_book", None)
            self.view3d.set_playing(book is None or not book.isVisible())  # still behind the Favourite book
            if getattr(self, "_owl_restart", False) and self.pose_clip_name() == OWL_PREVIEW:
                self._owl_restart = False
                self.view3d.restart_animation()  # the landing from its first frame
            if getattr(self, "_hood_restart", False) and self.pose_clip_name() == getattr(self, "_hood_switch", None):
                self._hood_restart = False
                self.view3d.restart_animation()  # the hood from the clip's first frame
                length = getattr(getattr(clip, "clip", clip), "duration", 0) or 0
                self._hood_timer().start(max(100, int(length * 1000) - 40))  # just before it would start over
        if self._focused_face is None:
            # Framed once, when the first character appears; switching faces, outfits or sizes keeps the
            # camera where it is (the reset button and F frame the character again)
            self._focused_face = self.face.currentData()
            self.view3d.focus(self.objects3d)
        self.view3d.update()

    def _forget_old(self):
        """
        Let go of the pieces and pose clips no longer in use, but for a few recent ones: each piece takes about
        10 MB. One picked again loads as it did the first time. A hidden hat or scarf is still picked, so it stays.
        """
        picked = [_choice_of(combo, self.flipped) for combo in self.wardrobe.values() if combo.currentData()]
        used = {self._part_key(*choice) for choice in picked}
        _keep_recent(cache_of(self, "part_items"), used, RECENT_PIECES)
        clips = cache_of(self, "pose_clips")
        playing = {self._pose_key(self.pose_clip_name())}
        _keep_recent(clips, playing, RECENT_CLIPS)
        props = cache_of(self, "pose_props")
        for key in [key for key in props if key not in clips]:
            del props[key]
        _keep_recent(cache_of(self, "_prop_clips"), (), 2 * RECENT_CLIPS)
        sized = self.__dict__.get("_size_cache", {}).get("clips", {})
        kept = {id(clip) for clip in clips.values()}
        for key in [key for key in sized if key not in kept]:
            del sized[key]

    def _set_layers(self, face_items, hair_items, wardrobe):
        """The Layers box: the face's meshes, the hair's, each worn piece under its slot's name, the pose's props."""
        groups = [("Face", [item["name"] for item in face_items]), ("Hair", [item["name"] for item in hair_items])]
        slots = {
            self.wardrobe[kind].currentData(): label
            for kind, label in WARDROBE
            if kind in self.wardrobe and self.wardrobe[kind].currentData()
        }
        by_slot: dict[str, list[str]] = {}
        props = [item["name"] for item in wardrobe if is_pose_prop(item)]
        for item in wardrobe:
            if is_pose_prop(item):
                continue
            by_slot.setdefault(slots.get(item.get("path"), dict(WARDROBE).get("clothes", "Outfit")), []).append(
                item["name"]
            )
        groups += [*by_slot.items(), (self.layers.PROPS, props)]
        self.layers.set_layers(groups)
        self._layout_overlays()

    def _show_preview(self):
        image = self.preview_image
        if image is None:
            return
        from gui.widgets.scene_render import pil_to_qimage

        self.preview.setPixmap(
            QtGui.QPixmap.fromImage(pil_to_qimage(image)).scaled(
                self.preview.size() - QtCore.QSize(8, 8),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
        )
        # The small textures in the corner bottom right
        brow = self.brow_image
        if brow is not None:
            brow = brow.crop((brow.width // 2, 0, brow.width, brow.height))
        hair = self._dyed_hair()  # set only when a dye or preset colour changes the hair
        slot = 0
        insets = ((self.eye_preview, self.eye_image), (self.brow_preview, brow), (self.hair_preview, hair))
        for label, inset in insets:
            if inset is None:
                label.hide()
                continue
            label.setPixmap(
                QtGui.QPixmap.fromImage(pil_to_qimage(inset)).scaled(
                    148,
                    148,
                    QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation,
                )
            )
            slot += 1
            label.move(self.preview.width() - 158, self.preview.height() - 158 * slot)
            label.show()

    def place_view_controls(self, shift=None, fade=None):
        """Where reset, the eye and the arrow go; shift and fade are for the window's opening and stay until changed."""
        self._view_shift = getattr(self, "_view_shift", QtCore.QPoint()) if shift is None else shift
        top = self.stage.height() - gu(VIEW_BUTTONS_UP) - self.view_controls.height() // 2
        spot = QtCore.QPoint(self.menu_width() + gu(VIEW_BUTTONS_X[0] - RESET_UNITS[0] / 2), top)
        self.view_controls.move(spot + self._view_shift)
        if fade is not None:
            for button in self.view_button_row:
                button.fade = fade
                button.update()

    def _place_view_buttons(self):
        """Reset, the eye and the arrow the game's distances apart, at the window's scale."""
        start = VIEW_BUTTONS_X[0] - RESET_UNITS[0] / 2
        width = VIEW_BUTTONS_X[-1] + ARROW_UNITS[0] / 2 - start
        self.view_controls.setFixedSize(gu(width), gu(RESET_UNITS[0]))
        for button, x in zip(self.view_button_row, VIEW_BUTTONS_X):
            button.move(gu(x - start) - button.width() // 2, (self.view_controls.height() - button.height()) // 2)

    def _apply_scale(self):
        """
        Size everything as the game does on PC: its layout scaled with the window against a 1920 x 1080 screen. The
        rail, its tabs, the list, the Filter and the Favourite take the game's own sizes; the rest scales along.
        """
        scale = min(self.height() / PC_SCREEN.height(), self.width() / PC_SCREEN.width())
        if self._scaled_to is not None and abs(scale - self._scaled_to) < 0.004:
            return
        self._scaled_to = scale
        set_ui_scale(scale)
        font = QtGui.QFont(self.font())
        font.setPixelSize(tuned(13))
        self.setFont(font)
        self._apply_style()
        self.rail.setFixedWidth(rail_width())
        self.rail_buttons.layout().setSpacing(gu(TAB_GAP_UNITS))
        for button in self.category_buttons.buttons():
            button.setIconSize(QtCore.QSize(gu(TAB_ICON_UNITS), gu(TAB_ICON_UNITS)))
            button.setFixedSize(rail_width(), gu(TAB_UNITS - TAB_GAP_UNITS))
        self.favourite_button.setIconSize(QtCore.QSize(gu(FAVOURITE_UNITS), gu(FAVOURITE_UNITS)))
        self.panel.setFixedWidth(list_width(self.list_expanded))
        # the list's margins scale too; the Filter is level with reset and the eye, as in the game
        below = gu(VIEW_BUTTONS_UP) - gu(SORT_UNITS[0]) // 2
        self.panel.layout().setContentsMargins(0, tuned(8), tuned(4), below)
        # as the list's: the title and the Filter's buttons, which move there and back, stay where they are
        self.filter_overlay.layout().setContentsMargins(0, tuned(8), 0, below)
        self.panel_title.setContentsMargins(tuned(8), 0, 0, 0)
        self._fit_title()
        self.search_row.setContentsMargins(tuned(8), 0, 0, 0)
        self.slot_strip.layout().setContentsMargins(tuned(16), tuned(12), tuned(4), 0)
        for layout in self.page_layouts:
            layout.setContentsMargins(tuned(16), tuned(12), tuned(4), 0)
        for widget in self.findChildren(QtWidgets.QWidget):
            if callable(getattr(widget, "rescale", None)):
                widget.rescale()
        self._place_view_buttons()
        box = self.filter_button.box()
        reset = self.filter_reset
        middle = box.left() + FILTER_X_AT * ui_scale()
        reset.move(round(middle - reset.width() / 2), round(box.center().y() - reset.height() / 2))
        if getattr(self, "favourites_book", None) is not None:
            self.favourites_book.update()
        self._layout_overlays()
        QtCore.QTimer.singleShot(0, self._place_rail_glow)
        QtCore.QTimer.singleShot(0, self._place_filter)

    def _fit_title(self):
        """The list's title at its size, made smaller if it would not fit across the list."""
        self.panel_title.setStyleSheet("")
        self.panel_title.ensurePolished()
        font = QtGui.QFont(self.panel_title.font())
        room = list_width(self.list_expanded) - tuned(20)
        size = tuned(21)
        while size > 9:
            font.setPixelSize(size)
            if QtGui.QFontMetrics(font).horizontalAdvance(self.panel_title.text()) + tuned(8) <= room:
                break
            size -= 1
        self.panel_title.setStyleSheet(f"font-size: {size}px;")
        # the Chinese face is not as tall as the English one: the list starts at the same place
        self.panel_title.setMinimumHeight(0 if language.current() == "en" else tuned(58))

    def resizeEvent(self, event):
        self._scale_timer.start()
        QtCore.QTimer.singleShot(0, self._place_rail_glow)
        QtCore.QTimer.singleShot(0, self._place_filter)
        super().resizeEvent(event)
        self.stage.setGeometry(self.rect())
        self._show_preview()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_scale()
        self._layout_overlays()
        if not event.spontaneous():
            self.entrance.wait()  # only the first time

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():  # not just minimised
            self.departure.reset()

    def _leave(self) -> bool:
        """Whether the closing animation plays first: not over anything that covers the panels."""
        book = getattr(self, "favourites_book", None)
        covered = self.filter_overlay.isVisible() or (book is not None and book.isVisible())
        if not self.isVisible() or self.isMinimized() or covered or self.entrance.state != "done":
            return False
        return self.departure.start()

    def closeEvent(self, event):
        # Only a close asked for at the window itself (its X, Alt+F4, the taskbar) waits for the animation. The app's
        # own (its main window closing, or quitting, which a window that stays open would cancel) is done at once.
        if event.spontaneous() and self._leave():
            event.ignore()
            return
        self._close_now = True
        try:
            super().closeEvent(event)  # it calls reject()
        finally:
            self._close_now = False

    def reject(self):
        """Esc, which closes the window without asking it (or cancels an export first), or closeEvent."""
        running = self.toast.progress
        if running is not None and not self._close_now:
            running.cancel()
            return
        if self._close_now or not self._leave():
            super().reject()

    def show_toast(self, text):
        """A notice in the game's band over the Creator (character_exports tells a finished export this way)."""
        self.toast.show_text(text)

    def export_progress(self, text):
        """An export's progress in the game's band, in place of a progress window (character_exports)."""
        from gui.widgets.creator_toast import ToastProgress  # pylint: disable=import-outside-toplevel

        return ToastProgress(self.toast, text)

    def _save_image(self, image, target, title):
        """Save a texture where it was asked for and say so in the game's band (a window only when it fails)."""
        if not target:
            return
        try:
            saved = image.save(target)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, title, str(exc))
            return
        if saved is False:  # QImage tells failure this way
            QtWidgets.QMessageBox.warning(self, title, tr("Could not save {}").format(target))
            return
        self.show_toast(tr("Saved the texture successfully at") + "\n" + os.path.dirname(os.path.abspath(target)))

    def _save_texture(self):
        if self.preview_image is None:
            return
        name = self.face.currentText() + "_makeup.png"
        target, _ = QtWidgets.QFileDialog.getSaveFileName(self, tr("Save texture"), name, tr("PNG image (*.png)"))
        self._save_image(self.preview_image, target, tr("Save texture"))

    def _save_makeup_layers(self):
        title = tr("Save makeup only")
        folder = self.face.currentData()
        if not folder or self.library is None:
            return
        notes: list[str] = []
        try:
            texture = self._face_texture(folder)
            layers = self.library.makeup_layers(folder, self._sex(), self.look(), texture, notes)
        except Exception as exc:
            get_logger().exception("Could not make the makeup images")
            QtWidgets.QMessageBox.warning(self, title, tr("Could not make the makeup images: {}").format(exc))
            return
        if set(layers) <= {"face"}:
            text = tr("Pick an eyeshadow, a blush, a lip colour or an eyebrow colour first.")
            QtWidgets.QMessageBox.information(self, title, "\n".join([text, *notes]))
            return
        place = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Choose where to put the makeup's folder"))
        if not place:
            return
        stem = f"{self.face.currentText()}_makeup_layers"
        target, number = os.path.join(place, stem), 1
        while os.path.exists(target):  # nothing is written over
            number += 1
            target = os.path.join(place, f"{stem}_{number}")
        try:
            os.makedirs(target)
            for count, (name, image) in enumerate(layers.items()):  # numbered in the order they go on
                file_name = f"{count:02d}_{name}.png" if not name.startswith("all") else f"{name}.png"
                image.save(os.path.join(target, file_name))
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, title, tr("Could not save the makeup images: {}").format(exc))
            return
        for note in notes:
            get_logger().info("%s: %s", title, note)
        # numbered in the order they go over the face; the folder in the game's band
        self.show_toast(tr("Saved {} makeup images successfully at").format(len(layers)) + "\n" + target)

    def _save_eye_texture(self):
        if self.eye_image is None:
            QtWidgets.QMessageBox.information(
                self,
                tr("Save eye texture"),
                tr("Pick an eye type or an eye colour first: the plain eye texture is the game's own eye_01.png."),
            )
            return
        parts = [self.choices["eyetype"].currentText(), self.choices["eyecolor"].currentText()]
        name = "_".join(re.sub(r"[^A-Za-z0-9]+", "_", p).strip("_") for p in parts if p and p != "None") or "eye"
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Save eye texture"), f"eye_{name}.png", tr("PNG image (*.png)")
        )
        self._save_image(self.eye_image, target, tr("Save eye texture"))

    def _still_loading(self, title) -> bool:
        """Whether a piece of the character shown has not loaded yet (it says so then)."""
        hair_items = getattr(self, "hair_items", None)
        text = ""
        if (
            not self.face.currentData()
            or self.dressed is None
            or self.face_items is None
            or self.face_items[0] != self._mesh_key()
        ):
            text = tr("Wait a moment for the 3D preview to finish loading, then try again.")
        elif (
            self.worn_hair() is not None and (hair_items is None or hair_items[0] != self.hair_path())
        ) or self.wardrobe_items(self._sides()) is None:
            text = tr("Some pieces are still loading; try again in a moment.")
        if text:
            QtWidgets.QMessageBox.information(self, title, text)
        return bool(text)

    def _add_to_scene(self):
        """The face as shown in 3D (shape, makeup, eyes, brows, dyed hair) into the Scene Viewer."""
        if self._still_loading(tr("Add to Scene Viewer")):
            return
        from gui.widgets.scene_viewer import show_viewer

        folder = self.face.currentData()
        hair = self.worn_hair()
        wardrobe = self.wardrobe_items(self._sides())
        face = folder.rsplit("\\", 1)[-1]
        items = self._dressed_face()
        if hair is not None:
            items += dress_hair_items(self.hair_items[1], hair, self._dyed_hair(), self.library, self._sex())
        shape = self.shape.currentText()
        outfit = (
            self.wardrobe["clothes"].currentText().split("  ·  ")[0] if self.wardrobe["clothes"].currentData() else ""
        )
        group = f"{face}" + (f" ({shape})" if self.shape.currentData() else "") + (f" + {outfit}" if outfit else "")
        for item in items:
            item["path"] = folder + "\\" + f"{item['name']}.mesh"
            item["source"] = "Main Character Creator"
        wardrobe = self._posed_wardrobe(wardrobe)
        for item in wardrobe:
            item["source"] = "Main Character Creator"
        items += wardrobe
        items = [item for item in items if item["name"] not in self.layers.hidden]
        viewer = show_viewer(self.main_window)
        viewer.add_baked_items(items, group, shape=self._body_shape())

    def _save_hair_texture(self):
        dyed = self._dyed_hair()
        if dyed is None:
            QtWidgets.QMessageBox.information(
                self, tr("Save hair texture"), tr("Pick a hairstyle and at least one hair colour first.")
            )
            return
        stem = self.hair.currentData()["folder"].rsplit("\\", 1)[-1]
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Save hair texture"), f"{stem}_dyed.png", tr("PNG image (*.png)")
        )
        self._save_image(dyed, target, tr("Save hair texture"))

    def _save_eyebrow_texture(self):
        if self.brow_image is None:
            QtWidgets.QMessageBox.information(
                self,
                tr("Save eyebrow texture"),
                tr("Pick an eyebrow colour first. (Some faces have no separate eyebrow "
                "mesh or no eyebrow colour mask in the game.)"),
            )
            return
        colour = re.sub(r"[^A-Za-z0-9]+", "_", self.choices["eyebrow"].currentText()).strip("_")
        name = f"{self.face.currentText().replace('_body_', '_eyebrow_')}_h_{colour}.png"
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Save eyebrow texture"), name, tr("PNG image (*.png)")
        )
        self._save_image(self.brow_image, target, tr("Save eyebrow texture"))

    def _export(self, fmt):
        folder = self.face.currentData()
        if not folder:
            return
        played = {}  # what the props, the pet and the owl play: an FBX takes it along, a PMX has the props' as VMD
        if fmt in ("fbx", "pmx") and self._shown_pose() is not None and self.face_items and self.dressed:
            items, clip, _groups = self._scene_items()
            played = {prop_key(item): self._item_clip(item, clip) for item in items if item.get("attach")}
        export_face(
            self,  # its file dialog and progress stay over the creator (on the main window they would cover it)
            self.library,
            folder,
            self.faces.get(folder, []),
            self.options["hair"],
            self.hair_choice(),
            self.hair_path(),
            self.wardrobe_choices(),
            self.files.get(folder, []),
            self._sex(),
            self.look(),
            self.shape.currentData(),
            self._face_texture(folder),
            fmt,
            hidden=tuple(self.layers.hidden),
            pose=self._pose_settings(),
            body_shape=self._body_shape(),
            outfit_dyes=dict(getattr(self, "outfit_dyes", {})),
            played=played,
            emote=self._emote_sex(),
        )

    def _export_group(self, names, fmt):
        """
        Export a group of Layers (its pieces that are not hidden) as it is shown, where it is on the character. An FBX
        also has what each piece plays.
        """
        if self._still_loading(tr("Export as {}").format(fmt.upper())):
            return
        items, clip, _groups = self._scene_items()
        animated = clip is not None and fmt == "fbx"
        if clip is not None and not animated:  # the clip brings body size II; without it, the pieces do
            items = self._sized_items(items)
        items = [item for item in items if item["name"] in names and item["name"] not in self.layers.hidden]
        if not items:  # what was right-clicked is not worn any more
            return
        if animated:
            items = [
                dict(item, animation=self._item_clip(item, clip)) if item["mesh"].has_bones else item for item in items
            ]
        from gui.widgets.character_exports import start_export

        name = re.sub(r"\.(mesh|gim)$", "", items[0]["name"], flags=re.I)
        from pathlib import Path

        from gui.widgets.face_makeup_data import (
            save_flow_effects, save_flow_textures, save_lens_effects, save_mmd_shading,
        )

        library, worn = self.library, (self.face.currentData(), self._sex(), self.look())

        def after(written, target, report, _progress, _cancelled):  # the shading, the outfits' flow light, the lenses
            target = Path(target)
            if fmt == "pmx":  # the game's shading for MME, and ray-mmd materials, with their own pictures
                save_mmd_shading(library, written, target, *worn, report)
                save_lens_effects(library, written, str(target.parent / f"{target.stem}_textures"), report)
                save_flow_effects(library, written, str(target.parent / f"{target.stem}_textures"), report)
            else:
                save_flow_textures(library, written, str(target.parent / f"{target.stem}_textures"), report)

        start_export(self, fmt, name, lambda _progress, _cancelled, _report: items, after)

    def _export_alone(self, slot, kind):
        """The Owl's or the Pet's Layers line: its model on its own as PMX, or its motion as VMD (they fit together)."""
        if slot == "pet":
            self._export_pet(kind)
        else:
            self._export_owl(kind)

    def _export_props(self, names, kind):
        """The pose's props on their own, each as <prop>.pmx or its motion as <prop>.vmd, in the chosen folder."""
        if self._still_loading(tr("Export as {}").format(kind.upper())):
            return
        items, clip, _groups = self._scene_items()
        items = [
            dict(item, animation=self._item_clip(item, clip))
            for item in items
            if item["name"] in names and item["name"] not in self.layers.hidden and is_pose_prop(item)
        ]
        if not items or clip is None:  # the pose has changed since
            return
        from gui.widgets.character_exports import start_export

        library = self.library

        def build(_progress, _cancelled, report, target):
            written = write_props(library, items, target, kind, report)
            return f"{', '.join(file.name for file in written)} in {target}"

        start_export(self, f"each:{kind}", items[0]["name"], build)

    def _export_owl(self, kind):
        """The chosen owl as <model>.pmx, or its clip in the playing pose (else its landing) as <model>.vmd."""
        from gui.widgets.character_exports import start_export

        combo = self.wardrobe.get("owl")
        path = combo.currentData() if combo is not None else None
        if not path:
            return
        library, sex = self.library, self._emote_sex()
        gim = path.rsplit(".", 1)[0] + ".gim"
        name = self.pose_clip_name() or ""
        clip_name = name if name and owl_clip(library, gim, name, sex) is not None else OWL_PREVIEW

        def build(_progress, _cancelled, _report, target):
            clip = owl_clip(library, gim, clip_name, sex)
            written = next(file for file in write_alone_pmx_vmd(library, path, clip, 1.0, target, only=kind) if file)
            return f"{written.name} in {target}"

        start_export(self, f"each:{kind}", path.rsplit("\\", 1)[-1].rsplit(".", 1)[0], build)

    def _export_pet(self, kind):
        """Export the chosen pet's model as <model>.pmx, or its idle as <model>.vmd, in the chosen folder."""
        from gui.widgets.character_exports import start_export

        combo = self.wardrobe.get("pet")
        path = combo.currentData() if combo is not None else None
        entries = (combo.itemData(combo.currentIndex(), SOCKETS_ROLE) or ()) if path else ()
        pet = next((e for e in entries if isinstance(e, (list, tuple)) and e and e[0] == "pet"), None)
        texture = combo.itemData(combo.currentIndex(), TEXTURE_ROLE) if pet is not None else None  # its colour
        if pet is None:
            QtWidgets.QMessageBox.information(self, tr("Export pet"), tr("Pick a pet first."))
            return
        library = self.library

        def build(_progress, _cancelled, _report, target):
            written = next(file for file in write_pet_pmx_vmd(library, path, pet, target, kind, texture) if file)
            return f"{written.name} in {target}"

        start_export(self, f"each:{kind}", path.rsplit("\\", 1)[-1].rsplit(".", 1)[0], build)

    def _export_pose(self, fmt):
        """The chosen pose through the character animation export (VMD for the exported PMX, or GLB)."""
        from gui.widgets.character_anim_export import _game_options, export_animations

        name = self.pose_clip_name()
        if not name:
            QtWidgets.QMessageBox.information(
                self, tr("Export pose"), tr("Pick a pose first (or an outfit that has its own idle).")
            )
            return
        names = name.split("+")  # the owl preview: its landing and its holding idle
        from core.npk.accessory_sockets import AttachedClip

        # Props, the owl and the pet are exported to the VMD too, if the view shows them
        props = [(o.mesh, o.clip) for o in getattr(self, "objects3d", []) if isinstance(o.clip, AttachedClip)]
        export_animations(self, self.game, self._emote_sex(), names, fmt, _game_options(), props, self._sex())

def open_dialog(main_window, folder=None, game=None) -> None:
    from gui.widgets.character_anim_export import _game_folder

    game = game or _game_folder()
    if game is None:
        QtWidgets.QMessageBox.information(
            main_window,
            tr("Main Character Creator"),
            tr("Open any Harry Potter: Magic Awakened .npk first, so the game folder is known.")
        )
        return
    dialog = FaceMakeupDialog(main_window, game, folder)
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    _keep_with(main_window, dialog)
    dialog.destroyed.connect(lambda *_args, w=main_window: _release_when_all_closed(w))
    dialog.show()
    # Opened from the main window's menu: once the menu has closed, Windows may hand the focus back to the main
    # window, which then covers the creator. Bring it to the front again after that.
    QtCore.QTimer.singleShot(150, lambda: _to_front(dialog))


def _to_front(window) -> None:
    try:
        if window.isVisible():
            window.raise_()
            window.activateWindow()
    except RuntimeError:  # closed (and deleted) already
        pass


def _creators(main_window) -> list:
    """The open Main Character Creators."""
    windows = getattr(main_window, "__dict__", {}).get("_creator_windows", [])
    return [window for window in windows if isinstance(window, FaceMakeupDialog)]


def _release_when_all_closed(main_window) -> None:
    """The last creator window is gone: its game data and trimmed meshes go too, freeing their memory."""
    if not _creators(main_window):
        _TRIMMED.clear()
        release_caches()


def _keep_with(main_window, window) -> None:
    """Hold an ownerless window on the main window, and close it once the main window closes (as its viewer windows)."""
    windows = cache_of(main_window, "_creator_windows", kind=list)
    windows.append(window)
    window.destroyed.connect(lambda *_args, w=window: w in windows and windows.remove(w))
    if getattr(main_window, "_creator_close_watch", None) is None:

        class _CloseWatch(QtCore.QObject):
            def eventFilter(self, obj, event):
                if event.type() == QtCore.QEvent.Type.Close:
                    # after the main window's own close handling, which may still cancel the close
                    QtCore.QTimer.singleShot(
                        0,
                        lambda: (
                            None
                            if obj.isVisible()
                            else [w.close() for w in list(obj.__dict__.get("_creator_windows", []))]
                        ),
                    )
                return False

        main_window._creator_close_watch = _CloseWatch(main_window)
        main_window.installEventFilter(main_window._creator_close_watch)
