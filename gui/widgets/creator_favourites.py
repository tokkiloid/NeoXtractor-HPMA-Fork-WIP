"""
The Creator's Favourite book: looks saved by name and put back on, as the game's costume collection
(ui/storeroom/AStoreroomCollectionPanel), but kept in the settings.

Drawn from the game's layout (storeroom_wardrobe_collocation_panel): the look list on the left, two pages of slots
round the character, and its timelines ("in", "handoff", "handoff_2/3", "out1/2"; 60 frames a second, with their own
easing).
"""

from __future__ import annotations

import copy
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from core.caches import cache_of
from core.language import shown, tr
from core.logger import get_logger
from gui.widgets.face_makeup_data import hair_is, saved_preset
from gui.widgets.face_makeup_widgets import COLOURS_ROLE, GOLD, ICON_ROLE, TEXTURE_ROLE, _sprite, item_text, ui_scale

SETTING = "creator.favourite_looks"
# The list of looks (the layout's ScrollView): its top, how much of it shows and how much each look takes, in game units
LIST_TOP, LIST_SHOWN, LIST_LOOK = 283, 500, 88
# Each page's slots, from the game's layout (game units, y up): its place in the page, label, the Creator's list it
# shows, its empty picture; inside it the marker's centre, the empty picture's offset and size, the icon's centre and
# box, the title's anchor, and whether the title reads from the left
PAGES = (
    (
        ((42.7, 440.8), "Hat", ("wardrobe", "hat"), "pic_dapei_kong_maozi",
         (247, 75), (5, 17, 144, 120), (247, 83, 171), (157, 95), False),
        ((681, 360), "Scarf", ("wardrobe", "scarf"), "pic_dapei_kong_maojin",
         (231, 72), (0, -20, 80, 168), (229, 67, 192), (157, 95), False),
        ((620, 55), "Bag", ("wardrobe", "bag"), "pic_dapei_kong_kuabao",
         (279, 72), (0, 14, 164, 152), (279, 85, 192), (157, 95), False),
        ((65, 130), "Outfit", ("wardrobe", "clothes"), "pic_dapei_kong_fuzhuang",
         (262, 70), (0, -14, 176, 168), (254, 66, 182), (157, 95), False),
        ((43, 296), "Hair", ("hair",), "pic_dapei_kong_faxing",
         (66, 79), (-2, -12, 76, 124), (64, 71, 173), (114, 87), True),
        ((-5, -20), "Wand", ("wardrobe", "wand"), "pic_dapei_kong_mozhang",
         (274, 85), (-49, -2, 316, 24), (239, 84, 120), (114, 87), True),
        ((661, 221), "Owl", ("wardrobe", "owl"), "pic_dapei_kong_maotouying",
         (58, 65), (-11, -7, 108, 112), (62, 61, 138), (114, 87), True),
    ),
    (
        ((34.7, 447), "Earrings", ("wardrobe", "earring"), "pic_dapei_kong_ershi",
         (214, 44), (0, -2, 24, 72), (215, 44, 80), (153, 49), False),
        ((710, 382), "Face", ("preset",), "pic_dapei_kong_lianxing",
         (247, 69), (-7, 3, 96, 116), (245, 74, 159), (157, 95), False),
        ((712, 61), "Eye Colour", ("choices", "eyecolor"), "pic_dapei_kong_tongkong",
         (238, 85), (1, -5, 84, 60), (239, 86, 115), (157, 95), False),
        ((34, 17), "Glasses", ("wardrobe", "glasses"), "pic_dapei_kong_yanjing",
         (243, 81), (0, 5, 120, 44), (245, 88, 125), (157, 95), False),
        ((-12, 259), "Lips", ("choices", "lips"), "pic_dapei_kong_chunse",
         (79, 57), (0, -2, 84, 72), (77, 58, 96), (114, 87), True),
        ((645, 236), "Eye Type", ("choices", "eyetype"), "pic_dapei_kong_mianbuxijie",
         (86, 67), (-6, 5, 96, 44), (74, 72, 115), (114, 87), True),
    ),
)
# The game's popup backgrounds (com_popup_com_bg_min / _max), in game units from the window's centre, y up: the
# paper, its texture and light layers (size, scale, height), the title band (sprite, width, height) and its flourishes
# (distance, scale), and the close mark's centre
POPUPS = {
    "min": {
        "paper": (740, 480, -6),
        "material": (0.62, 0),
        "light": (0.65, 10),
        "band": ("pic_tongyongtanchuang_biaotidiban03", 650, 189),
        "deco": (242, 0.85),
        "close": (280, 186),
    },
    "max": {
        "paper": (1138, 714, 0),
        "material": (1.0, 22),
        "light": (1.0, 35),
        "band": ("pic_tongyongtanchuang_biaotidiban01", 1048, 311),
        "deco": (407, 1.0),
        "close": (479, 310),
    },
}
# How a popup opens and closes, from the layouts' timelines (60 frames a second). "in" (frames 5-35): node_popup scales
# up over 5-25, the torn paper steps every 2 frames, then paper, title and contents fade in. "out" (80-95): it all
# fades; Rename closes at once
for _size, _start, _scrap in (("min", 0.3, (-0.81, 16.48, 2.331, 2.3777)), ("max", 0.25, (1.0, 24.0, 3.647, 3.645))):
    POPUPS[_size].update(start=_start, scrap=_scrap)
POPUP_IN, POPUP_OUT = 35, 15  # frames until a popup is open, and a closing one has gone
POPUP_STEP = 3.0  # the most frames an opening popup moves on at once: a late picture slows it, and never skips the paper
BUTTON = (156, 68)  # the game's common button (com_button_normal_comm_4)
CONFIRM_PIECES = (  # the Replace popup's column of pieces, as the game's
    (("hair",), "Hair"),
    (("wardrobe", "clothes"), "Outfit"),
    (("choices", "eyetype"), "Eye Type"),
    (("choices", "eyeshadow"), "Eyeshadow"),
    (("preset",), "Face"),
    (("wardrobe", "wand"), "Wand"),
)
PAGE_ORIGIN = QtCore.QPointF(-469, -304)  # pnl_page1/2, from the book's centre
# Where the book's character stands (around node_rtt), down to the page's bottom edge; wide enough for its sleeves,
# the slots beside it showing behind it
CHARACTER = (65, -24.5, 570, 573)
REPLACE_CHARACTER = (95, -252, 315, 486)  # in a Replace frame, right of its icons (from the frame's x, bottom left)
CHARACTER_FADE = 200  # milliseconds a loaded character takes to fade in
SHADING_WAIT = 1500  # milliseconds it waits for its shading's textures before that, at most
PAPER = "#efe3c8"
FPS = 60.0
NAME_LIMIT = 24  # characters in a look's name
IN_FRAMES, SWITCH_FRAMES, OUT_FRAMES = 55, 30, 20  # "in" 5-60, "handoff_2/3" 30 frames, "out1/2" 20
HANDOFF_FRAMES = 35  # "handoff" 100-135: another look picked, its page curls in again

# The pages' shader (shader/cocossplendor/page03_01, a Splendor UI material) with the book's settings for it: the
# page folds along a slanted line (Ramp x 0.1 across, leaning by RotateX / RotateY), the part past the fold mirrored
# back over the page and bent (Radian), a shadow along the fold (ShadowsRange). Ported from its GLSL.
CURL_UV = (1.3, 1.0)  # UVX, UVY
CURL_TURN = (-0.52, -0.17)  # RotateX, RotateY
CURL_SHADOW = 0.1  # ShadowsRange
CURL_BEND = 0.2  # Radian
CURL_FLAT = 13.0  # Ramp with the page lying flat (the fold past its corner)
CURL_START = 5.2  # Ramp as a page starts to curl in
CURL_WIDTH = 360  # the curl is worked out at this width and drawn scaled up (it lasts a fraction of a second)


# -- saving and wearing a look


def _value(combo):
    data = combo.currentData()
    if data is None or isinstance(data, (str, int, float)):
        return data
    if isinstance(data, dict):  # a hairstyle
        return data.get("mesh") or data.get("folder")
    row = getattr(data, "row", None)  # a makeup option
    return row.get("id") if isinstance(row, dict) else str(data)


def _matches(combo, row, wanted) -> bool:
    data = combo.itemData(row)
    if data is None:
        return wanted is None
    if isinstance(data, dict):
        return hair_is(data, wanted)
    item_row = getattr(data, "row", None)
    if isinstance(item_row, dict):
        return item_row.get("id") == wanted
    return data == wanted


def _select(combo, wanted) -> bool:
    for row in range(combo.count()):
        if _matches(combo, row, wanted):
            combo.setCurrentIndex(row)
            return True
    return False


def _select_or_none(combo, wanted) -> None:
    """Pick it, or None when the game files don't have it (any more), as the book shows the look."""
    if not _select(combo, wanted):
        _select(combo, None)


def _wardrobe_row(combo, wanted, texture) -> int:
    """The row of a worn piece in its recolour, else of the piece in any colour (-1: not in the list)."""
    rows = [row for row in range(combo.count()) if _matches(combo, row, wanted)]
    return next((row for row in rows if combo.itemData(row, TEXTURE_ROLE) == texture), rows[0] if rows else -1)


def capture(dialog) -> dict:
    """Everything the Creator shows, as plain values that can be saved."""
    from gui.widgets.character_exports import body_size_adult

    hair = dialog.hair.currentData()
    return {
        "face": dialog.face.currentData(),
        "preset": dialog.preset.currentData(),
        "shape": dialog.shape.currentData(),
        "skin": dialog.skin.currentData(),
        "choices": {kind: _value(combo) for kind, combo in dialog.choices.items()},
        "hair": _value(dialog.hair),
        "hair_preset": hair.get("preset") if isinstance(hair, dict) and hair.get("presets") else None,
        "hair_colours": [dialog.hair_color1.currentText(), dialog.hair_color2.currentText()],
        "wardrobe": {kind: combo.currentData() for kind, combo in dialog.wardrobe.items()},
        "recolours": {
            kind: combo.currentData(TEXTURE_ROLE)
            for kind, combo in dialog.wardrobe.items()
            if combo.currentData(TEXTURE_ROLE)
        },
        "flipped": sorted(dialog.flipped),
        "pose": None if dialog._is_change_pose(dialog.pose.currentData()) else dialog.pose.currentData(),
        "body_size": 2 if body_size_adult() else 1,
        **({"all_catalogues": True} if getattr(dialog, "all_catalogues", False) else {}),
        **({"body_shape": dict(shape)} if (shape := dialog._body_shape()) else {}),  # pylint: disable=protected-access
        **({"outfit_dyes": dyes} if (dyes := _worn_dyes(dialog)) else {}),
    }


def _worn_dyes(dialog) -> dict:
    """The dyes of the worn outfits, as saved looks keep them ({outfit_dye_key: {slot: [colour, up, down]}})."""
    from core.npk import outfit_dye
    from gui.widgets.face_makeup_data import outfit_dye_key

    dyes = getattr(dialog, "outfit_dyes", None)
    if not dyes:
        return {}
    worn = {outfit_dye_key(dialog.library, path, texture) for path, texture, _sockets in dialog.wardrobe_choices()}
    return {key: outfit_dye.saved(colours) for key, colours in dyes.items() if key in worn and colours}


def wear(dialog, state: dict) -> bool:
    """
    Put a saved look back on: the face first (it refills the other lists for its sex), then the rest. What the look
    lacks, or the game files do, is taken off, as the book shows it. False, with nothing changed, without its face.
    """
    if not state.get("face") or not _select(dialog.face, state["face"]):
        return False
    if state.get("all_catalogues") and not getattr(dialog, "all_catalogues", False):
        dialog._all_toggled(True)  # non-binary: its pieces of the other list are in the lists then
    _select_or_none(dialog.shape, state.get("shape"))
    if state.get("skin") is not None:
        _select(dialog.skin, state["skin"])
    for kind, combo in dialog.choices.items():
        _select_or_none(combo, (state.get("choices") or {}).get(kind))
    _select_or_none(dialog.hair, state.get("hair"))
    hair = dialog.hair.currentData()
    if isinstance(hair, dict) and hair.get("presets"):
        dialog._pick_hair_preset(saved_preset(hair, state.get("hair"), state.get("hair_preset")))
    texts = [*(state.get("hair_colours") or ()), None, None]
    for combo, text in zip((dialog.hair_color1, dialog.hair_color2), texts):
        combo.setCurrentIndex(max(0, combo.findText(text) if text else 0))
    before, dialog.flipped = dialog.flipped, set(state.get("flipped") or ())
    for kind, combo in dialog.wardrobe.items():
        wanted, texture = ((state.get(name) or {}).get(kind) for name in ("wardrobe", "recolours"))
        row = max(0, _wardrobe_row(combo, wanted, texture) if wanted else combo.findData(None))
        colours = [shown for shown, _hex in combo.itemData(row, COLOURS_ROLE) or ()]
        if colours:  # a pet's colour lives on its row
            kept = texture if texture in colours else None
            if combo.itemData(row, TEXTURE_ROLE) != kept:
                combo.setItemData(row, kept, TEXTURE_ROLE)
                if row == combo.currentIndex():
                    dialog._schedule()  # pylint: disable=protected-access
        combo.setCurrentIndex(row)
    if dialog.flipped != before:  # the lists may be as they were, and not tell
        dialog._flips_changed()  # pylint: disable=protected-access
    pose = state.get("pose")  # an outfit's change pose is a switch (Cautious Camouflage): its result is in flipped
    _select_or_none(dialog.pose, None if dialog._is_change_pose(pose) else pose)
    if hasattr(dialog, "set_body_shape"):
        dialog.set_body_shape(state.get("body_shape") or {})
    if hasattr(dialog, "set_outfit_dyes"):
        dialog.set_outfit_dyes(state.get("outfit_dyes") or {})
    size = state.get("body_size")
    if size in (1, 2) and size != getattr(dialog.size_button, "number", size):
        dialog._size_clicked(size - 1)  # pylint: disable=protected-access
    return True


def load_looks() -> list[dict]:
    settings = _settings()
    looks = settings.get(SETTING, []) if settings is not None else []
    return [look for look in looks if isinstance(look, dict) and isinstance(look.get("state"), dict)]


def save_looks(looks: list[dict]) -> None:
    settings = _settings()
    if settings is not None:
        settings.set(SETTING, looks, True)


def look_sex(look: dict) -> str | None:
    """Whether a saved look is "female" or "male", from its face, or None when it does not tell."""
    from core.npk.face_makeup import face_sex

    state = look["state"]
    face = state.get("face") or str(state.get("preset") or "").split("|")[0]
    return face_sex(face) if face else None


def looks_of(sex: str) -> list[dict]:
    """The saved looks of one sex, in their order (and any that does not tell, so that it is in both lists)."""
    return [look for look in load_looks() if look_sex(look) in (sex, None)]


def save_looks_of(sex: str, looks: list[dict]) -> None:
    """Save one sex's looks: the other's stay as they are saved now."""
    save_looks([look for look in load_looks() if look_sex(look) not in (sex, None)] + looks)


def _settings():
    app = QtWidgets.QApplication.instance()
    return app.property("settings_manager") if app is not None else None


# -- the book


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _ramp(frame: float, start: float, end: float) -> float:
    """The shader's Ramp on a page's timeline: 5.2 at start, easing (cubic out) to 13 (flat) at end."""
    t = _clamp((frame - start) / (end - start))
    return CURL_START + (CURL_FLAT - CURL_START) * (1 - (1 - t) ** 3)


def _inside(u, v):
    """The shader's border test: 1 inside the texture (less a 0.5 % rim), else 0."""
    return ((u >= 0.005) & (u <= 0.995) & (v >= 0.005) & (v <= 0.995)).astype(np.float32)


def _sample(flat, width, height, u, v):
    """Texels (nearest) at u, v of a texture flattened to (height * width, 4)."""
    x = np.clip((u * width).astype(np.int32), 0, width - 1)
    y = np.clip((v * height).astype(np.int32), 0, height - 1)
    return np.take(flat, y * width + x, axis=0)


_GRIDS: dict = {}


def _grid(height: int, width: int):
    """The texture coordinates of each pixel's centre, and the inside test there (kept per size)."""
    if (height, width) not in _GRIDS:
        _GRIDS.clear()
        v, u = np.mgrid[0:height, 0:width].astype(np.float32)
        u, v = (u + 0.5) / width, (v + 0.5) / height
        _GRIDS[(height, width)] = (u, v, _inside(u, v))
    return _GRIDS[(height, width)]


def page_curl(texture: np.ndarray, ramp: float, alpha: float) -> np.ndarray:
    """
    The page shader (page03_01) on a texture (float RGBA, 0-1, straight alpha), both sides being the page's picture:
    the RGBA it draws, colour already weighted by its alpha. Names follow the shader's.
    """
    height, width = texture.shape[:2]
    flat = texture.reshape(-1, 4)
    u, v, page_in = _grid(height, width)
    nx, ny = -CURL_TURN[0] * CURL_UV[0], -CURL_TURN[1] * CURL_UV[1]
    length = (nx * nx + ny * ny) ** 0.5
    nx, ny = np.float32(nx / length), np.float32(ny / length)
    x2, y2 = u * np.float32(CURL_UV[0]), v * np.float32(CURL_UV[1])
    k = np.float32(ramp * 0.1)
    h = (x2 - k) * nx + (y2 - k) * ny  # the distance from the fold: the page lies flat where it is below 0
    t = np.maximum(1 - np.minimum(np.abs(h), 1), np.float32(1e-6))
    t8 = t * t
    t8 *= t8
    t8 *= t8
    t40 = t8 * t8
    t40 *= t40
    t40 *= t8  # (1 - |h|) ** 40: the fold's lift, only right along it
    bulge = t40 * np.float32(0.05) * v
    fu, fv = u + bulge, v + bulge  # the front, lifted a little along the fold
    front_in = _inside(fu, fv)
    qx, qy = x2 - 2 * nx * h, y2 - 2 * ny * h  # the part past the fold, mirrored back over the page
    grow = 1 + np.power(np.maximum(np.abs(h), np.float32(1e-6)), np.float32(0.2)) * np.float32(CURL_BEND)
    bu, bv = qx * grow, qy * grow  # and bent away from the fold
    back_in = _inside(bu, bv)
    front = _sample(flat, width, height, fu * front_in, fv * front_in).reshape(height, width, 4)
    back = _sample(flat, width, height, bu * back_in, bv * back_in).reshape(height, width, 4)
    fa, ba = front[..., 3:4], back[..., 3:4]
    colour = front[..., :3] * (fa * (1 - ba)) + back[..., :3] * (ba * ba)
    lit = np.clip((-h + np.float32(CURL_SHADOW)) / np.float32(2 * CURL_SHADOW), 0, 1)
    lit = (lit * lit * (3 - 2 * lit))[..., None]  # smoothstep(-ShadowsRange, ShadowsRange, -h)
    shown = (lit >= 0.5) * np.maximum(front_in * page_in, back_in)[..., None]
    weight = np.maximum(fa, ba) * (np.float32(alpha) * shown)
    out = np.empty_like(texture)
    out[..., :3] = weight * colour * (np.float32(0.2) + np.float32(0.8) * lit)
    out[..., 3:4] = np.minimum(weight, 1)
    return out


def _linear(frame: float, start: float, end: float) -> float:
    """0 before start, 1 after end, straight in between: the timelines' linear tweens."""
    return _clamp((frame - start) / max(end - start, 1e-6))


def _cubic(frame: float, start: float, end: float) -> float:
    """As _linear, eased (cubic out): the timelines' moves and scales."""
    return 1 - (1 - _linear(frame, start, end)) ** 3


def _sine(frame: float, start: float, end: float) -> float:
    """As _linear, eased (sine out): the list, the close button and some closing fades."""
    return math.sin(_linear(frame, start, end) * math.pi / 2)


class _ButtonsInFront(QtWidgets.QWidget):
    """Replace and Wear over the character, as in the game (the book's own are behind its view)."""

    def __init__(self, book):
        super().__init__(book)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # clicks go to the book
        self.hide()

    def paintEvent(self, _event):
        book = self.parentWidget()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(-self.pos())
        hits = list(book._hits)  # the book's own buttons take the clicks
        book._draw_buttons(painter, 1000.0, 1.0)
        book._hits = hits
        painter.end()


class FavouritesBook(QtWidgets.QWidget):
    """The Favourite book over the Creator: pick a saved look, save the current one, wear, rename or delete."""

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.sex = dialog._sex()  # whose looks are shown
        self.looks = self._saved_looks()  # a copy, only ever changed together with the saved ones
        self.selected = 0
        self._last = {}  # the look last shown of each sex
        self._scroll = 0.0  # how far down the list of looks is, in game units
        self._press = None  # the mouse is down on the list: [where, its scroll then, what it clicks (None: dragged)]
        self.page = 0  # 0: clothes and accessories, 1: face and makeup
        self._hits: list[tuple[QtCore.QRectF, str]] = []
        self._clock = QtCore.QElapsedTimer()
        self._mode = "in"  # in, idle, switch, out
        self._popup = None  # the game popup asking: {"kind": "name" / "rename" / "delete" / "replace", ...}
        self._edit = QtWidgets.QLineEdit(self)  # the name box of the Name / Rename popup
        self._edit.setMaxLength(NAME_LIMIT)
        self._edit.setFrame(False)
        self._edit.setStyleSheet("QLineEdit { background: transparent; color: #3b2a1a; border: none; }")
        self._edit.returnPressed.connect(lambda: self._act("popup_ok"))
        self._edit.textChanged.connect(lambda _text: self.update())
        self._edit.hide()
        # The characters: "look" (the selected look) and "current" (the Replace popup's new one)
        self._views: dict = {}  # its look_scene.LookView, made when first needed
        self._scenes: dict = {}  # its look_scene.LookScene, loading or loaded
        self._fades: dict = {}  # how long each view has been shown
        self._waits: dict = {}  # how long each view has waited for its shading
        self._front = _ButtonsInFront(self)
        self._loading = QtCore.QTimer(self)  # looks for loaded characters while any is loading
        self._loading.setInterval(50)
        self._loading.timeout.connect(self._check_loaded)
        self._toast, self._toast_clock = "", QtCore.QElapsedTimer()
        self._popup_clock = QtCore.QElapsedTimer()  # since the opening popup last moved on
        self._popup_at = float(POPUP_IN)  # the frame of its "in" timeline the popup is at
        self._opening = None  # the opening popup's pictures, made once: (what they were made for, pictures)
        self._popup_spec = None  # while one opens: the frame its kind asks for, drawn in layers
        self._closing = None  # a popup fading away: (its popup, its clock)
        self._closing_picture = None  # that popup, drawn once
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.setMouseTracking(True)
        self.hide()

    # opening and closing

    def open(self):
        self._last[self.sex] = self.selected
        self.sex = self.dialog._sex()
        self.looks = self._saved_looks()
        self.selected = min(self._last.get(self.sex, 0), len(self.looks))
        self._press = None
        self._show_selected()
        self.page = 0
        self.setGeometry(self.dialog.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self._start("in")

    def close_book(self):
        self._start("out")

    def _start(self, mode):
        self._mode = mode
        self._clock.restart()
        self._timer.start()
        self._place_characters()
        self.update()

    def _frames(self) -> float:
        return self._clock.elapsed() / 1000.0 * FPS

    def _done(self) -> bool:
        """The animation playing has come to its end."""
        lengths = {"in": IN_FRAMES + 5, "switch": SWITCH_FRAMES, "out": OUT_FRAMES, "handoff": HANDOFF_FRAMES}
        return self._frames() >= lengths.get(self._mode, 0)

    def _popup_frames(self) -> float:
        """The frame of the popup's "in" timeline it is at (it starts at 5)."""
        return self._popup_at

    def _popup_opening(self) -> bool:
        return self._popup is not None and self._popup_frames() < POPUP_IN

    def _move_popup(self):
        """Move the opening popup on by the time that went by, a few frames at most."""
        if self._popup_opening():
            passed = self._popup_clock.restart() / 1000.0 * FPS
            self._popup_at = min(float(POPUP_IN), self._popup_at + min(POPUP_STEP, passed))

    def _popup_moving(self) -> bool:
        return self._popup_opening() or self._closing is not None

    def _open_popup(self, popup):
        """Ask with the game's popup, unfolding as the game's does."""
        self._popup = popup
        self._closing = self._opening = None
        self._popup_at = 5.0
        self._popup_clock.restart()
        self._timer.start()

    def _close_popup(self):
        """Put the popup away: the delete question fades out (the game's "out"), the others go at once."""
        popup, self._popup, self._opening = self._popup, None, None
        if popup is not None and popup["kind"] == "delete":
            clock = QtCore.QElapsedTimer()
            clock.start()
            self._closing = (popup, clock)
            self._closing_picture = None
            self._timer.start()
        return popup

    def _tick(self):
        self._move_popup()
        if self._popup_opening() and self._done() and not self._toast and self._opening is not None:
            self.update(self._popup_bounds().toAlignedRect())  # nothing else in the window changes
            return
        if self._done() and not self._toast and not self._popup_moving():
            self._timer.stop()
            if self._mode == "out":
                self.hide()
            self._mode = "idle"
        self._place_characters()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self._pause_creator(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():  # not just minimised
            for slot in list(self._scenes):
                self._drop_character(slot)
            self._pause_creator(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_characters()

    def rescale(self):
        self._place_characters()
        self.update()

    # the characters

    def _pause_creator(self, paused):
        """The Creator's own character stands still behind the book: only one is animated at a time."""
        view = getattr(self.dialog, "view3d", None)
        if view is not None:
            view.set_playing(not paused)

    def _selected_look(self) -> dict | None:
        return self.looks[self.selected] if self.selected < len(self.looks) else None

    def _wanted_characters(self) -> dict:
        """
        Slot: (look, box, animated) of the characters to show: none until the pages lie flat (nothing loads or draws
        during the curl), nor behind a popup that asks something else. In the Replace popup only the new one moves.
        """
        look, popup = self._selected_look(), (self._popup or {}).get("kind")
        settled = self._mode in ("idle", "switch") or (self._mode != "out" and self._done())
        if look is None or not self.isVisible() or not settled:
            return {}
        if popup is None:
            return {"look": (look["state"], self._box(*CHARACTER), True)}
        if popup != "replace":
            return {}
        x, y, w, h = REPLACE_CHARACTER
        return {
            "look": (look["state"], self._box(-452 + x, y, w, h, 0.0, 0.0), False),
            "current": (self._popup["state"], self._box(100 + x, y, w, h, 0.0, 0.0), True),
        }

    def _zoom(self) -> float:
        """
        The camera: the whole character on the clothes page (0), the cowboy shot on the face page (1). The game has a
        character with a still camera per page: the second shows from frame 10, and turning back stays until 15.
        """
        if self._popup is not None:
            return 0.0
        if self._mode != "switch":
            return float(self.page)
        return float(self._frames() >= 10 if self.page == 1 else self._frames() < 15)

    def _page_shares(self) -> tuple:
        """How much of (each page's slots, each page's picture) shows, through "handoff_2" and "handoff_3" too."""
        frame = self._frames()
        if self._mode != "switch":
            shown = (float(self.page == 0), float(self.page == 1))
            return shown, shown
        if self.page == 1:
            slots = (1 - _linear(frame, 0, 10), _linear(frame, 10, 20))
            return slots, (1 - _linear(frame, 0, 30), _linear(frame, 0, 20))
        second = 1 - _linear(frame, 0, 15)
        return (_linear(frame, 10, 20), second), (_linear(frame, 0, 30), second)

    def _drop_character(self, slot):
        scene, view = self._scenes.pop(slot, None), self._views.get(slot)
        self._fades.pop(slot, None)
        self._waits.pop(slot, None)
        if view is not None:
            view.hide()
            view.clear()
        if scene is not None:
            scene.cancel()

    def _place_characters(self):
        """Load, show, move or hide the 3D characters for what the book shows now."""
        dialog = self.dialog
        if getattr(dialog, "view3d", None) is None or getattr(dialog, "library", None) is None:
            return
        wanted = self._wanted_characters()
        look = self._selected_look()
        for slot, scene in list(self._scenes.items()):  # let go of what is no longer asked for first
            kept = wanted[slot][0] if slot in wanted else (look or {}).get("state") if slot == "look" else None
            if scene.state != kept:
                self._drop_character(slot)
        for slot, view in self._views.items():
            if slot not in wanted:
                view.hide()
                self._fades.pop(slot, None)
        shown = []
        for slot, (state, box, animated) in wanted.items():
            if slot not in self._scenes:
                if self._popup_opening():  # it loads once the popup is open: loading makes the opening stutter
                    continue
                self._load_character(slot, state)
            if self._scenes[slot].ready:
                shown.append((slot, box, animated))
        if self._popup_opening() and self._popup["kind"] == "replace":
            for slot, _box, _animated in shown:  # they fade in on the Replace popup once it has opened
                if slot in self._views:
                    self._views[slot].hide()
                self._fades.pop(slot, None)
            shown = []
        for slot, box, animated in shown:
            self._show_character(slot, box, animated)
        for slot, _box, _animated in shown:  # once all are up: the page leaves out what they stand in for
            if slot not in self._fades:  # still waiting for its shading
                continue
            view = self._views[slot]
            view.set_backdrop(self._page_behind(view.geometry()))
            view.set_veil(1 - _clamp(self._fades[slot].elapsed() / CHARACTER_FADE))
            if self._fades[slot].elapsed() < CHARACTER_FADE:
                self._timer.start()
        if self._popup is None and shown and self._character_shown("look"):
            buttons = self._box(264, -274, *BUTTON).united(self._box(432, -272, *BUTTON))
            self._front.setGeometry(buttons.toAlignedRect())
            self._front.show()
            self._front.raise_()
        else:
            self._front.hide()

    def _load_character(self, slot, state):
        from gui.widgets.look_scene import LookScene

        scene = self._scenes[slot] = LookScene(self.dialog, state)
        scene.start()
        self._loading.start()

    def _check_loaded(self):
        loaded = [scene.poll() for scene in self._scenes.values()]
        if all(scene.ready or scene.failed for scene in self._scenes.values()):
            self._loading.stop()
        if any(loaded):
            self._place_characters()
            self.update()

    def _show_character(self, slot, box, animated):
        from gui.widgets.look_scene import LookView

        view = self._views.get(slot)
        if view is None:
            view = self._views[slot] = LookView(self)
            view.shading.changed.connect(self._place_characters)
        try:
            view.show_scene(self._scenes[slot])
        except Exception:
            get_logger().exception("Favourite book: could not show a look's character")
            self._scenes[slot].ready, self._scenes[slot].failed = False, True
            view.clear()
            view.hide()
            self._fades[slot] = QtCore.QElapsedTimer()
            self._fades[slot].start()
            return
        if slot not in self._fades and view.shading.waiting:  # or it would show plain first
            if slot not in self._waits:
                self._waits[slot] = QtCore.QElapsedTimer()
                self._waits[slot].start()
                QtCore.QTimer.singleShot(SHADING_WAIT + 10, self, self._place_characters)
            if self._waits[slot].elapsed() < SHADING_WAIT:
                return
        view.set_playing(animated)
        view.frame_character(self._zoom())
        if view.geometry() != box.toAlignedRect():
            view.setGeometry(box.toAlignedRect())
        if slot not in self._fades:
            self._fades[slot] = QtCore.QElapsedTimer()
            self._fades[slot].start()
            view.set_veil(1.0)
            view.show()

    def _page_behind(self, rect: QtCore.QRect) -> QtGui.QImage:
        """What the book paints in a box, for the character's view there to stand on."""
        ratio = self.devicePixelRatioF()
        size = QtCore.QSize(max(1, round(rect.width() * ratio)), max(1, round(rect.height() * ratio)))
        image = QtGui.QImage(size, QtGui.QImage.Format.Format_RGBA8888)
        image.setDevicePixelRatio(ratio)
        image.fill(QtGui.QColor(PAPER))
        painter = QtGui.QPainter(image)
        painter.translate(-rect.topLeft())
        self._paint(painter)
        painter.end()
        return image

    def _character_shown(self, slot) -> bool:
        view = self._views.get(slot)
        return view is not None and view.isVisible()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self._act("popup_cancel" if self._popup else "close")
        else:
            super().keyPressEvent(event)

    # geometry

    def _scale(self) -> float:
        """The game's layout fitted to the window, as the rest of the Creator (one scale for everything)."""
        return ui_scale()

    def _at(self, x: float, y: float) -> QtCore.QPointF:
        """A point of the game's layout (from the window's centre, where the book sits, y up) in the widget."""
        s = self._scale()
        return QtCore.QPointF(self.width() / 2 + x * s, self.height() / 2 - y * s)

    def _corner(self, x: float, y: float, w: float, h: float) -> QtCore.QRectF:
        """A box centred at (x, y) game units from the window's top right corner (y up)."""
        s = self._scale()
        return QtCore.QRectF(self.width() + (x - w / 2) * s, (-y - h / 2) * s, w * s, h * s)

    def _box(self, x: float, y: float, w: float, h: float, ax: float = 0.5, ay: float = 0.5) -> QtCore.QRectF:
        """A box of the game's layout: (x, y) is its anchor point (ax, ay from the bottom left)."""
        s = self._scale()
        anchor = self._at(x, y)
        return QtCore.QRectF(anchor.x() - w * ax * s, anchor.y() - h * (1 - ay) * s, w * s, h * s)

    # the list of looks

    def _list_box(self) -> QtCore.QRectF:
        """What shows of the list, with room at its sides for its tabs to slide in."""
        return self._box(-573, LIST_TOP, 300, LIST_SHOWN, 0.5, 1.0)

    def _scroll_to(self, units: float):
        """Scroll the list, no further than its looks and the empty tab after them."""
        longest = max(0, (len(self.looks) + 1) * LIST_LOOK - LIST_SHOWN)
        self._scroll = min(max(float(units), 0.0), float(longest))
        self.update()

    def _show_selected(self):
        """Scroll the list as little as it takes for the selected tab to show."""
        top = self.selected * LIST_LOOK
        self._scroll_to(min(max(self._scroll, top + LIST_LOOK - LIST_SHOWN), top))

    def _saved_looks(self) -> list[dict]:
        return copy.deepcopy(looks_of(self.sex))

    def _look_name(self, number: int) -> str:
        return self.looks[number].get("name") or shown(f"My look {number + 1}")

    # drawing

    def _pixmap(self, name):
        return _sprite(self.dialog.sprites, name)

    def _draw(self, painter, name, rect, opacity=1.0):
        pixmap = self._pixmap(name)
        if pixmap is not None and opacity > 0:
            painter.setOpacity(opacity)
            painter.drawPixmap(rect, pixmap, QtCore.QRectF(pixmap.rect()))
            painter.setOpacity(1.0)

    def _font(self, size, title=False):
        font = QtGui.QFont(self.font())
        family = (getattr(self.dialog, "fonts", {}) or {}).get("title" if title else "body")
        if family:
            font.setFamily(family)
        font.setPixelSize(max(8, int(size * self._scale())))
        return font

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        self._paint(painter)
        painter.end()

    def _paint(self, painter):
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        if self._popup_opening():
            self._draw_popup_opening(painter, self._selected_look(), self._popup_frames())
            return
        self._paint_book(painter)
        look = self._selected_look()
        if self._popup is not None:
            self._draw_popup(painter, look)
        else:
            self._edit.hide()
            self._draw_popup_closing(painter, look)

    def _paint_book(self, painter):
        frame = self._frames() + 5 if self._mode == "in" else 1000.0
        handoff = self._frames() + 100 if self._mode == "handoff" else None
        out = self._frames() if self._mode == "out" else 0.0
        closing = 1 - _linear(out, 0, 20)  # the paper, the pages' pictures and the close button
        if self.page == 0:  # "out1"
            sheet_closing, page_closing, buttons_closing = closing, closing, 1 - _sine(out, 0, 20)
        else:  # "out2"
            sheet_closing = 1 - _sine(out, 0, 20)
            page_closing = buttons_closing = 1 - _linear(out, 0, 15)
        painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 60))  # the game's dark layer has no animation
        self._hits = []
        # the pages, in the layout's order, each through the page shader: the back sheet (frames 5-45), the paper, then
        # the page's picture (10-50; again when another look is picked). Each also settles from 106 % to 100 %.
        grow = 1.06 - 0.06 * _cubic(frame, 5, 50)
        sheet = self._box(40, -8.7, 1092 * grow, 676 * grow)
        ramp, page_alpha = _ramp(frame, 5, 45), _linear(frame, 5, 20)
        self._draw_page_shader(painter, "pic_dapei_diban06", sheet, ramp, page_alpha, sheet_closing)
        self._draw(painter, "pic_dapei_zhizhang01", self._box(40, -2, 1068, 644), _linear(frame, 40, 55) * closing)
        slots_shown = blank_shown = 1.0
        if handoff is None:
            ramp, page_alpha = _ramp(frame, 10, 50), _linear(frame, 10, 25)
            grow = 1.06 - 0.06 * _cubic(frame, 10, 55)
        else:  # the flat page fades out over 100-105, then curls in again; the slots follow it
            gone = 1 - _linear(handoff, 100, 105)
            page_alpha = gone + _linear(handoff, 105, 114)
            slots_shown, blank_shown = gone + _linear(handoff, 115, 135), gone + _linear(handoff, 110, 125)
            if handoff < 106:
                ramp = CURL_FLAT - (CURL_FLAT - CURL_START) * _linear(handoff, 105, 106)
            else:
                ramp = _ramp(handoff, 106, 130)
            grow = 1 + 0.06 * (_linear(handoff, 104, 105) - _cubic(handoff, 105, 130))
        picture = self._box(39, -3, 1100 * grow, 676 * grow)
        slots, pictures = self._page_shares()
        for name, share in zip(("pic_dapei_diban03", "pic_dapei_diban04"), pictures):
            self._draw_page_shader(painter, name, picture, ramp, page_alpha, share * closing)
        self._draw_list(painter, frame, 1 - _sine(out, 0, 20))
        look = self._selected_look()
        if look is None:
            self._draw_blank(painter, frame, blank_shown * buttons_closing)
        else:
            for page, share in enumerate(slots):
                self._draw_page(painter, look, page, frame, share * slots_shown * page_closing)
            self._draw_loading(painter, slots_shown * page_closing)
            self._draw_buttons(painter, frame, buttons_closing)
        close = self._box(513, 287, 72, 88)  # pnl_btn_close
        self._draw(painter, "pic_tongyong_guanbi_03", close, _sine(frame, 25, 50) * closing)
        self._hits.append((close, "close"))
        if look is not None:  # right_btn: slides down from above the window, and back up
            rise = 80 * (1 - _cubic(frame, 20, 45) + _cubic(out, 0, 20))
            self._draw_side_tools(painter, _linear(frame, 20, 35) * (1 - _linear(out, 0, 10)), rise)
        self._draw_toast(painter, closing)

    def _draw_loading(self, painter, closing):
        scene = self._scenes.get("look")
        if scene is None or scene.ready:
            return
        painter.setOpacity(closing)
        painter.setFont(self._font(20))
        painter.setPen(QtGui.QColor("#7a6448"))
        text = tr("This look's character could not be loaded." if scene.failed else "Loading...")
        flags = QtCore.Qt.AlignmentFlag.AlignCenter | QtCore.Qt.TextFlag.TextWordWrap
        painter.drawText(self._box(65, -7, 180, 90), int(flags), text)
        painter.setOpacity(1.0)

    def _draw_page_shader(self, painter, name, rect, ramp, alpha, opacity):
        """A page sprite through the game's page shader (alpha: its Alpha); drawn plainly once flat."""
        if opacity <= 0 or alpha <= 0:
            return
        if ramp >= CURL_FLAT - 1e-3:
            self._draw(painter, name, rect, opacity * alpha)
            return
        texture = self._curl_texture(name, rect)
        if texture is None:
            return
        out = np.ascontiguousarray((page_curl(texture, ramp, alpha) * 255).astype(np.uint8))
        image = QtGui.QImage(out.data, out.shape[1], out.shape[0], out.strides[0], QtGui.QImage.Format.Format_RGBA8888)
        painter.save()
        painter.setOpacity(opacity)
        painter.drawImage(rect, image)
        painter.restore()

    def _curl_texture(self, name, rect):
        """A page's picture as the shader reads it (float RGBA), at the width the curl is worked out at."""
        pixmap = self._pixmap(name)
        if pixmap is None:
            return None
        width = int(min(CURL_WIDTH, rect.width()))
        height = max(1, round(width * rect.height() / max(rect.width(), 1)))
        key = (name, pixmap.cacheKey(), width, height)
        cache = cache_of(self, "_curl_textures")
        if key not in cache:
            image = pixmap.toImage().scaled(
                width, height, QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            ).convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
            data = np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes()).reshape(height, image.bytesPerLine())
            cache.clear()  # one page size at a time
            cache[key] = data[:, : width * 4].reshape(height, width, 4).astype(np.float32) / 255
        return cache[key]

    def _draw_side_tools(self, painter, opacity, rise):
        """Delete and Rename as the game shows them: on its strip hanging from the window's top right corner."""
        self._draw(painter, "pic_chucangshi_anniu_di", self._corner(-45, 238 - 248 + rise, 88, 496), opacity)
        tools = (
            ("pic_chucangshi_anniu_qingkong", "Delete", "delete", -55),
            ("pic_chucangshi_anniu_gengming", "Rename", "rename", -158),
        )
        for name, label, action, y in tools:
            y += rise
            button = self._corner(-45, y, 80, 80)
            self._draw(painter, name, self._corner(-45, y, 56 * 0.8, 64 * 0.8), opacity)
            label_box = self._corner(-45, y - 46, 88, 30)
            painter.setOpacity(opacity)
            painter.setFont(self._font(18))
            painter.setPen(QtGui.QColor("#f3e6c6"))
            painter.drawText(label_box, int(QtCore.Qt.AlignmentFlag.AlignCenter), tr(label))
            painter.setOpacity(1.0)
            self._hits.append((button.united(label_box), action))

    def _draw_toast(self, painter, closing):
        """The game's "Look applied!" line along the book's top, fading out."""
        if not self._toast:
            return
        left = 1.0 - self._toast_clock.elapsed() / 1800.0
        if left <= 0:
            self._toast = ""
            return
        band = self._box(40, 300, 720, 44)
        painter.setOpacity(min(1.0, left * 3) * closing)
        gradient = QtGui.QLinearGradient(band.topLeft(), band.topRight())
        for stop, alpha in ((0.0, 0), (0.25, 190), (0.75, 190), (1.0, 0)):
            gradient.setColorAt(stop, QtGui.QColor(28, 22, 16, alpha))
        painter.fillRect(band, gradient)
        painter.setFont(self._font(22))
        painter.setPen(QtGui.QColor(GOLD))
        painter.drawText(band, int(QtCore.Qt.AlignmentFlag.AlignCenter), self._toast)
        painter.setOpacity(1.0)

    def _popup_frame(self, painter, size, title=None):
        """The game's popup background (com_popup_com_bg_min / _max): its paper, title band and close mark."""
        if self._popup_spec is not None:  # opening: _draw_popup_opening draws it, layer by layer
            self._popup_spec.update(size=size, title=title)
            return
        painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 110))
        self._popup_paper(painter, size)
        self._popup_title(painter, size, title)

    def _popup_paper(self, painter, size):
        spec = POPUPS[size]
        w, h, y = spec["paper"]
        self._draw(painter, "pic_tongyong_01", self._box(0, y, w, h))
        scale, y = spec["material"]
        self._draw(painter, "pic_tongyong_caizhi", self._box(0, y, 1087 * scale, 671 * scale))
        scale, y = spec["light"]
        self._draw(painter, "pic_tongyong_guang", self._box(0, y, 1048 * scale, 642 * scale))

    def _popup_title(self, painter, size, title):
        spec = POPUPS[size]
        if title:
            name, width, y = spec["band"]
            band = self._box(0, y, width, 70)
            self._draw(painter, name, band)
            deco = self._pixmap("bg_tongyongtanchuang_diwen_04")
            if deco is not None:
                distance, scale = spec["deco"]
                mirrored = deco.transformed(QtGui.QTransform().scale(-1, 1))  # the left one is flipped
                self._draw_pixmap(painter, mirrored, self._box(-distance, y, 74 * scale, 30 * scale))
                self._draw_pixmap(painter, deco, self._box(distance, y, 74 * scale, 30 * scale))
            painter.setFont(self._font(30, title=True))
            painter.setPen(QtGui.QColor("#3b2a1a"))
            painter.drawText(band, int(QtCore.Qt.AlignmentFlag.AlignCenter), tr(title))
        x, y = spec["close"]
        close = self._box(x, y, 70 * 1.3, 87 * 1.3)
        self._draw(painter, "pic_tongyong_guanbi_01", close)
        self._draw(painter, "pic_tongyong_guanbi_02", self._box(x, y + 8 * 1.3, 49 * 1.3, 52 * 1.3))
        self._hits.append((close, "popup_cancel"))

    def _draw_pixmap(self, painter, pixmap, rect):
        painter.drawPixmap(rect, pixmap, QtCore.QRectF(pixmap.rect()))

    def _popup_bounds(self) -> QtCore.QRectF:
        """The part of the window a popup takes, its close mark included."""
        width, height, y = POPUPS["max" if self._popup is not None and self._popup["kind"] == "replace" else "min"]["paper"]
        return self._box(0, y, width + 80, height + 80)

    def _layer(self, draw, box=None) -> tuple:
        """
        What draw(painter) paints in box (all of the book), on a see-through picture of its own (to fade it as one):
        (the picture, where it goes).
        """
        ratio = self.devicePixelRatioF()
        box = (QtCore.QRectF(self.rect()) if box is None else box).toAlignedRect()
        image = QtGui.QImage(
            max(1, round(box.width() * ratio)), max(1, round(box.height() * ratio)),
            QtGui.QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.setDevicePixelRatio(ratio)
        image.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHints(QtGui.QPainter.RenderHint.Antialiasing | QtGui.QPainter.RenderHint.SmoothPixmapTransform
                               | QtGui.QPainter.RenderHint.TextAntialiasing)
        painter.translate(-box.topLeft())
        try:
            draw(painter)
        finally:
            painter.end()
        return image, QtCore.QPointF(box.topLeft())

    def _scale_popup(self, painter, scale):
        centre = self._box(0, 0, 0, 0).center()
        painter.translate(centre)
        painter.scale(scale, scale)
        painter.translate(-centre)

    def _put_layer(self, painter, layer, opacity, scale=1.0):
        if opacity <= 0:
            return
        painter.save()
        self._scale_popup(painter, scale)
        painter.setOpacity(opacity)
        painter.drawImage(layer[1], layer[0])
        painter.restore()

    def _opening_pictures(self, look, frame) -> dict:
        """
        What the opening popup is put together from, made once: the book behind, the paper, title and close mark, the
        contents (again when its text box takes over from the drawn text).
        """
        text = self._popup["kind"] in ("name", "rename") and frame < 25
        key = (self.size(), self.devicePixelRatioF(), text)
        if self._opening is not None and self._opening[0] == key:
            return self._opening[1]
        bounds = self._popup_bounds()
        made = {}
        if self._opening is not None and self._opening[0][:2] == key[:2]:
            made["book"] = self._opening[1]["book"]
        else:
            made["book"] = self._layer(self._paint_book)
        self._popup_spec = {}
        try:
            made["content"] = self._layer(lambda layer: self._draw_popup(layer, look, frame), bounds)
            spec = self._popup_spec
        finally:
            self._popup_spec = None
        size = made["size"] = spec.get("size") or "min"
        hits = self._hits
        made["paper"] = self._layer(lambda layer: self._popup_paper(layer, size), bounds)
        made["title"] = self._layer(lambda layer: self._popup_title(layer, size, spec.get("title")), bounds)
        made["hits"] = hits  # the close mark's was added to them
        self._opening = (key, made)
        return made

    def _draw_popup_opening(self, painter, look, frame):
        """
        The popup unfolding, as the game's "in" (POPUP_IN): the torn paper growing, the window scaling up over it, its
        parts fading in. Its text box shows once the contents are full size.
        """
        made = self._opening_pictures(look, frame)
        self._hits = list(made["hits"])
        if self._toast:
            self._paint_book(painter)
            self._hits = list(made["hits"])
        else:
            self._put_layer(painter, made["book"], 1.0)
        painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 110))
        popup = POPUPS[made["size"]]
        grow = popup["start"] + (1 - popup["start"]) * _linear(frame, 5, 25)
        shown = _linear(frame, 5, 15)
        step = min(11, max(0, int((frame - 5) // 2)))
        x, y, across, down = popup["scrap"]
        painter.save()
        self._scale_popup(painter, grow)
        self._draw(painter, f"common_window_big_{296 + 2 * step:05d}", self._box(x, y, 312 * across, 192 * down),
                   shown * _linear(frame, 5, 6) * (1 - _linear(frame, 27, 35)))
        painter.restore()
        self._put_layer(painter, made["paper"], shown * _linear(frame, 15, 30), grow)
        self._put_layer(painter, made["title"], shown * _linear(frame, 20, 30), grow)
        self._put_layer(painter, made["content"], _linear(frame, 15, 35), 0.3 + 0.7 * _linear(frame, 5, 25))

    def _draw_popup_closing(self, painter, look):
        """A popup that was put away fading out (the game's "out", POPUP_OUT frames), with nothing to click."""
        if self._closing is None:
            return
        popup, clock = self._closing
        frame = clock.elapsed() / 1000.0 * FPS
        if frame >= POPUP_OUT:
            self._closing = None
            return
        if self._closing_picture is None or self._closing_picture[0].size() != self.size() * self.devicePixelRatioF():
            hits, self._popup = self._hits, popup
            try:
                self._closing_picture = self._layer(lambda layer: self._draw_popup(layer, look))
            finally:
                self._popup, self._hits = None, hits
        self._put_layer(painter, self._closing_picture, 1 - frame / POPUP_OUT)

    def _draw_popup(self, painter, look, opening=None):
        """The popup asking; opening: the frame it is at while it unfolds (its text box isn't shown yet)."""
        self._hits = []
        kind = self._popup["kind"]
        if kind in ("name", "rename"):
            # input_box_panel: its box (pic_tongyong_kuang_3) with the text at the top and the count at the bottom right
            self._popup_frame(painter, "min", "Name this look" if kind == "name" else "Rename")
            self._draw(painter, "pic_tongyong_kuang_3", self._box(-9, 23, 626, 200))
            field = self._box(-309, 118, 600, 46, 0.0, 1.0)
            self._edit.setGeometry(field.adjusted(0, field.height() * 0.15, 0, 0).toRect())
            self._edit.setFont(self._font(24))
            if opening is not None and opening < 25:  # still growing: its text is drawn with it
                self._edit.hide()
                painter.setFont(self._edit.font())
                painter.setPen(QtGui.QColor("#3b2a1a"))
                painter.drawText(field.adjusted(4, field.height() * 0.15, 0, 0),
                                 int(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter),
                                 self._edit.text())
            elif not self._edit.isVisible():
                self._edit.show()
                self._edit.setFocus()
            painter.setFont(self._font(20))
            painter.setPen(QtGui.QColor("#9a8466"))
            counter = self._box(297, -63, 84, 24, 1.0, 0.5)
            painter.drawText(counter, int(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter),
                             f"{len(self._edit.text())}/{NAME_LIMIT}")
            self._button(painter, self._box(-9, -134, *BUTTON), "Confirm", "popup_ok", 1.0)
        elif kind == "delete":
            self._edit.hide()
            self._popup_frame(painter, "min")
            painter.setFont(self._font(26))
            painter.setPen(QtGui.QColor("#3b2a1a"))
            painter.drawText(self._box(0, 40, 600, 60), int(QtCore.Qt.AlignmentFlag.AlignCenter),
                             tr("Delete this look?"))
            self._button(painter, self._box(-120, -134, *BUTTON), "Cancel", "popup_cancel", 1.0)
            self._button(painter, self._box(120, -134, *BUTTON), "Confirm", "popup_ok", 1.0)
        elif kind == "replace":
            self._edit.hide()
            self._draw_replace(painter, look)

    def _draw_replace(self, painter, look):
        """
        The game's Replace popup (a_storeroom_wardrobe_replace_panel): the saved look, the arrow, the new one in its
        glowing frame; each with its pieces' icons down the side (and names until its character has loaded).
        """
        self._popup_frame(painter, "max", "Replace look")
        for slot, state, x, frame in (
            ("look", look.get("state") or {}, -452, "pic_dapei_diban"),
            ("current", self._popup["state"], 100, "pic_dapei_diban_xin"),
        ):
            self._draw(painter, frame, self._box(x, -262, 424, 508, 0.0, 0.0))
            for n, (where, _label) in enumerate(CONFIRM_PIECES):
                item = self._slot_item({"state": state}, where)
                cy = 169 - n * 73
                self._draw(painter, "pic_zhuangrong_pinzhidi_normal", self._box(x + 54, cy, 96 * 0.7, 96 * 0.7))
                if item is not None and item[1] is not None:
                    self._draw_pixmap(painter, item[1], self._box(x + 54, cy, 96 * 0.6, 96 * 0.6))
                if self._character_shown(slot):
                    continue
                painter.setFont(self._font(20))
                painter.setPen(QtGui.QColor("#3b2a1a"))
                text_box = self._box(x + 100, cy, 230, 40, 0.0)
                text = item[0] if item is not None else tr("None")
                text = painter.fontMetrics().elidedText(text, QtCore.Qt.TextElideMode.ElideRight, int(text_box.width()))
                left = int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft)
                painter.drawText(text_box, left, text)
        self._draw(painter, "pic_rijiben_zhuangshi", self._box(-94, -93, 244 * 0.8, 233 * 0.8, 0.0, 0.0))
        self._draw(painter, "pic_wannengka_jiantou", self._box(-47.6, -0.2, 190 * 0.56, 52 * 0.56, 0.0, 0.0))
        painter.setFont(self._font(24))
        painter.setPen(QtGui.QColor("#5a4630"))
        painter.drawText(self._box(-2, -18, 160, 36), int(QtCore.Qt.AlignmentFlag.AlignCenter),
                         tr("Replace with"))
        self._button(painter, self._box(1, -283, *BUTTON), "Confirm", "popup_ok", 1.0)

    def _draw_list(self, painter, frame, closing):
        """The looks on the left, each on the game's tab, and an empty tab to save a new one."""
        slide = 43 * (1 - _sine(frame, 10, 35))
        opacity = _sine(frame, 10, 35) * closing
        names = [self._look_name(n) for n in range(len(self.looks))] + [None]
        seen = self._list_box()
        painter.save()
        painter.setClipRect(seen)
        for n, name in enumerate(names):
            x, y = -573 + slide, LIST_TOP - 40 - n * LIST_LOOK + self._scroll
            rect = self._box(x, y, 172, 68)
            if not rect.intersects(seen):
                continue
            # white when picked, else brown (the layout names them the other way round; the game's script swaps them)
            self._draw(painter, "pic_dapei_biaoqian01" if n == self.selected else "pic_dapei_biaoqian02", rect, opacity)
            if name is None:  # the empty tab: the game's plus
                self._draw(painter, "pic_renwuban_jiahao", self._box(x, y, 58, 61), opacity)
            else:
                painter.setOpacity(opacity)
                painter.setFont(self._font(24, title=True))
                painter.setPen(QtGui.QColor("#59351f" if n == self.selected else "#e8cea5"))
                text = self._box(x, y, 162, 50)
                name = painter.fontMetrics().elidedText(name, QtCore.Qt.TextElideMode.ElideRight, int(text.width()))
                painter.drawText(text, int(QtCore.Qt.AlignmentFlag.AlignCenter), name)
                painter.setOpacity(1.0)
            self._hits.append((rect.intersected(seen), f"look:{n}"))
        painter.restore()

    def _slot_item(self, look, where):
        """(name, icon pixmap) of what a saved look has in a slot, or None when it is empty."""
        state = look.get("state") or {}
        dialog = self.dialog
        if where[0] == "wardrobe":
            combo, wanted = dialog.wardrobe.get(where[1]), (state.get("wardrobe") or {}).get(where[1])
        elif where[0] == "choices":
            combo, wanted = dialog.choices.get(where[1]), (state.get("choices") or {}).get(where[1])
        elif where[0] == "hair":
            combo, wanted = dialog.hair, state.get("hair")
        else:
            combo, wanted = dialog.preset, state.get("preset")
        if combo is None or wanted is None:
            return None
        texture = (state.get("recolours") or {}).get(where[1]) if where[0] == "wardrobe" else None
        row = _wardrobe_row(combo, wanted, texture)
        if row >= 0:
            icon = combo.itemIcon(row)
            pixmap = icon.pixmap(128, 128) if not icon.isNull() else None
            if pixmap is None:
                image = combo.itemData(row, ICON_ROLE)
                pixmap = QtGui.QPixmap.fromImage(image) if isinstance(image, QtGui.QImage) else None
            return item_text(combo, row).split("  ·  ")[0].strip(), pixmap
        return (str(wanted).rsplit("\\", 1)[-1], None)  # not in this sex's lists (yet)

    def _draw_page(self, painter, look, page, frame, opacity):
        if opacity <= 0:
            return
        slide = 5 * (1 - _cubic(frame, 20, 50))
        ox, oy = PAGE_ORIGIN.x(), PAGE_ORIGIN.y()
        for (x, y), label, where, empty, marker, shade, icon, title, left in PAGES[page]:
            bx, by = ox + x, oy + y  # the slot's bottom left
            if label == "Wand":  # fades in as one, and its text slides as the right-hand ones do
                icons = titles = _linear(frame, 20, 40) * opacity
            else:
                icons, titles = _linear(frame, 20, 35) * opacity, _linear(frame, 25, 45) * opacity
            shift = -slide if left and label != "Wand" else slide
            item = self._slot_item(look, where)
            if item is not None and item[1] is not None:
                pixmap = item[1]
                box = self._box(bx + icon[0], by + icon[1], icon[2], icon[2])
                fitted = pixmap.size().scaled(box.size().toSize(), QtCore.Qt.AspectRatioMode.KeepAspectRatio)
                target = QtCore.QRectF(0, 0, fitted.width(), fitted.height())
                target.moveCenter(box.center())
                painter.setOpacity(icons)
                painter.drawPixmap(target, pixmap, QtCore.QRectF(pixmap.rect()))
                painter.setOpacity(1.0)
            else:
                mx, my = bx + marker[0], by + marker[1]
                self._draw(painter, empty, self._box(mx + shade[0], my + shade[1], shade[2], shade[3]), icons)
                self._draw(painter, "pic_renwuban_wenhao", self._box(mx, my, 66 * 0.8, 95 * 0.8), icons)
            tx, ty = bx + title[0], by + title[1]
            line = self._pixmap("pic_dapei_diban_wenzixian01")
            if line is not None and titles > 0:
                if left:  # the game flips the line for titles reading from the left
                    line = line.transformed(QtGui.QTransform().scale(-1, 1))
                painter.setOpacity(titles)
                where_line = self._box(tx + 15, ty, 176, 8, 0.0 if left else 1.0, 0.5)  # under its text
                painter.drawPixmap(where_line, line, QtCore.QRectF(line.rect()))
                painter.setOpacity(1.0)
            deco = self._box(tx + (13 if left else 19), ty - 23, 172, 42, 0.0 if left else 1.0, 1.0)
            painter.save()
            painter.setClipRect(deco)
            flourish = QtCore.QRectF(0, 0, deco.width(), deco.width() * 176 / 172)
            flourish.moveTopLeft(deco.topLeft())
            self._draw(painter, "pic_dapei_diban_zhuangshizi02", flourish, titles)
            painter.restore()
            side = 0.0 if left else 1.0
            align = QtCore.Qt.AlignmentFlag.AlignLeft if left else QtCore.Qt.AlignmentFlag.AlignRight
            painter.setOpacity(titles)
            painter.setFont(self._font(22))
            painter.setPen(QtGui.QColor("#3b2a1a"))
            name_box = self._box(tx + 15 + shift, ty + 3, 172, 36, side, 0.0)
            name = painter.fontMetrics().elidedText(
                item[0] if item is not None else tr("None"), QtCore.Qt.TextElideMode.ElideRight, int(name_box.width())
            )
            painter.drawText(name_box, int(align | QtCore.Qt.AlignmentFlag.AlignBottom), name)
            painter.setFont(self._font(17))
            painter.setPen(QtGui.QColor("#7a6448"))
            kind_box = self._box(tx + 15 + shift, ty - 1, 172, 25, side, 1.0)
            painter.drawText(kind_box, int(align | QtCore.Qt.AlignmentFlag.AlignTop), tr(label))
            painter.setOpacity(1.0)
        # the look's name at the top right of the page, and the page switch under it
        titles = _linear(frame, 20, 45) * opacity
        painter.setOpacity(titles)
        painter.setFont(self._font(32, title=True))
        painter.setPen(QtGui.QColor("#3b2a1a"))
        title = self._box(ox + 700, oy + 535, 320, 48, 0.0, 0.0)
        painter.drawText(title, int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
                         self._look_name(self.selected))
        painter.setOpacity(1.0)
        self._draw(painter, "pic_dapei_diban_biaotixian", self._box(ox + 830, oy + 530, 380, 10), titles)
        switch = self._box(ox + 674, oy + 559, 52, 52)  # the round badge left of the title turns the page
        self._draw(painter, "btn_dapei_zhuangrongdapeiqiehua" if page == 0 else "btn_dapei_fuzhuangdapeiqiehua",
                   switch, titles)
        self._hits.append((switch, "page"))

    def _button(self, painter, rect, text, action, opacity, red=False):
        """The game's common button (com_button_normal_comm_4): cream, or red for Replace, with its word on it."""
        pixmap = self._pixmap("btn_tongyong_jingshi" if red else "btn_tongyong_changgui")
        if pixmap is not None and opacity > 0:
            painter.setOpacity(opacity)
            painter.drawPixmap(rect, pixmap, QtCore.QRectF(pixmap.rect()))
        painter.setOpacity(opacity)
        painter.setFont(self._font(24, title=True))
        painter.setPen(QtGui.QColor("#f6ead2" if red else "#3b2a1a"))
        painter.drawText(rect, int(QtCore.Qt.AlignmentFlag.AlignCenter), tr(text))
        painter.setOpacity(1.0)
        self._hits.append((rect, action))

    def _draw_buttons(self, painter, frame, closing):
        opacity = _linear(frame, 24, 39) * closing
        self._button(painter, self._box(264, -274, *BUTTON), "Replace", "replace", opacity, red=True)
        self._button(painter, self._box(432, -272, *BUTTON), "Wear", "wear", opacity)

    def _draw_blank(self, painter, frame, closing):
        """An empty slot: the game's "nothing saved here" line and its button to save the current look."""
        opacity = _linear(frame, 20, 35) * closing
        painter.setOpacity(opacity)
        painter.setFont(self._font(24))
        painter.setPen(QtGui.QColor("#a83a2c"))  # the game's red line over an empty slot
        painter.drawText(self._box(42, 50, 500, 40), int(QtCore.Qt.AlignmentFlag.AlignCenter),
                         tr("No look saved."))
        painter.setOpacity(1.0)
        self._button(painter, self._box(42, 0, *BUTTON), "Create look", "create", opacity)

    # clicks

    def mousePressEvent(self, event):
        if self._mode == "out":
            return
        point = event.position()
        action = next((action for rect, action in reversed(self._hits) if rect.contains(point)), None)
        if self._popup is None and self._list_box().contains(point) and (action is None or action.startswith("look:")):
            self._press = [point, self._scroll, action]  # clicked when let go, unless it is dragged
        elif action is not None:
            self._act(action)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None:
            super().mouseMoveEvent(event)
            return
        start, scroll, action = self._press
        moved = start.y() - event.position().y()
        if action is None or abs(moved) >= QtWidgets.QApplication.startDragDistance():
            self._press[2] = None
            self._scroll_to(scroll + moved / self._scale())

    def mouseReleaseEvent(self, event):
        press, self._press = self._press, None
        if press is None:
            super().mouseReleaseEvent(event)
        elif press[2] is not None and self._popup is None and self._mode != "out":
            self._act(press[2])

    def wheelEvent(self, event):
        """Over the list, scroll it by a look at a time. Nothing behind the book scrolls."""
        if self._popup is None and self._mode != "out" and self._list_box().contains(event.position()):
            self._scroll_to(self._scroll - event.angleDelta().y() / 120 * LIST_LOOK)
        event.accept()

    def _act(self, action):
        if self._popup is not None and action not in ("popup_ok", "popup_cancel"):
            return  # a popup asks first
        if action == "close":
            self.close_book()
        elif action.startswith("look:"):
            self.selected, self.page = int(action[5:]), 0
            self._show_selected()
            self._start("handoff" if self.isVisible() else "in")
        elif action == "page":
            self.page = 1 - self.page
            self._start("switch")
        elif action == "create":
            self._ask("name", shown(f"My look {len(self.looks) + 1}"))
        elif action == "rename" and self.selected < len(self.looks):
            self._ask("rename", self._look_name(self.selected))
        elif action == "delete" and self.selected < len(self.looks):
            self._open_popup({"kind": "delete"})
        elif action == "replace" and self.selected < len(self.looks):
            self._open_popup({"kind": "replace", "state": capture(self.dialog)})
        elif action == "wear" and self.selected < len(self.looks):
            worn = wear(self.dialog, self.looks[self.selected]["state"])
            self._show_toast("Look applied!" if worn else "This look's face isn't in the game files.")
        elif action == "popup_ok":
            self._popup_done()
        elif action == "popup_cancel":
            self._close_popup()
        self._place_characters()
        self.update()

    def _ask(self, kind, name):
        self._open_popup({"kind": kind})
        self._edit.setText(name)
        self._edit.selectAll()

    def _popup_done(self):
        popup = self._close_popup()
        kind = popup["kind"]
        # Another Creator window may have saved looks since: change what is saved now, never the older list shown here
        look, saved = self._selected_look(), self._saved_looks()
        if kind != "name":
            places = [number for number, one in enumerate(saved) if one == look]
            if not places:
                self.looks = saved
                self.selected = min(self.selected, len(saved))
                self._show_selected()
                self._show_toast("This look was changed in another window. Nothing was saved.")
                return
            self.selected = min(places, key=lambda number: abs(number - self.selected))
        self.looks = saved
        if kind in ("name", "rename"):
            name = self._edit.text().strip() or shown(f"My look {len(self.looks) + 1}")
            if kind == "name":
                self.looks.append({"name": name, "state": capture(self.dialog)})
                self.selected = len(self.looks) - 1
                self._start("in")
            else:
                self.looks[self.selected]["name"] = name
        elif kind == "delete":
            del self.looks[self.selected]
            self.selected = min(self.selected, len(self.looks))
            self._start("in")
        elif kind == "replace":
            self.looks[self.selected]["state"] = popup["state"]
            self._show_toast("Look replaced!")
        save_looks_of(self.sex, self.looks)
        self._show_selected()

    def _show_toast(self, text):
        self._toast = tr(text)
        self._toast_clock.restart()
        self._timer.start()
