"""
The game's switch between a boy and a girl (create_role_panel_gender_switch), and the glow where the game is tapped
(common_click).
"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets
from core.language import tr
from core.logger import get_logger
from gui.widgets.creator_motion import Player, tinted, value

# The switch's "switch", from the boy in front (10) to the girl (25); the other way it plays backwards. In game units,
# from the switch's middle, y up. The third disc, non-binary, offers both catalogues. A click goes girl -> boy -> non-
# binary -> girl, all moving one place round.
SWITCH = (10, 25)
SWITCH_SIZE = 0.85  # the switch and the taps' glow are a little smaller than the game's
ORDER = ("female", "male", "all")
SLOTS = (0, 42, -42)  # the discs' middles (x): the picked one, the next, the last (as far apart as the game's two)
SLIDE = ((10, 0, "sine in out"), (25, 1, "linear"))  # how far along each disc is to its next place
BADGE_X, BADGE_Y = 0, -60
SWAP = ((17, 0, "linear"), (25, 1, "linear"))  # the new disc comes in front of the old one
TURN = ((10, 0, "sine out"), (25, 180, "linear"))  # the badge
FRONT_SIZE, BACK_SIZE, FRONT_ALPHA, BACK_ALPHA = 1.0, 0.8, 1.0, 76 / 255  # the figures, changing evenly all along
FIGURE = (-1.25, 3.25)  # the figures' middle, from their disc's (y down here)
PICTURE, DISC, BADGE = 162, 130, 42  # the pictures' size, the discs in them and the badge
FIGURES = {"male": ("pic_xuanjue_nan", 1.0), "female": ("pic_xuanjue_nv", 1.0), "all": ("pic_xuanjue_all", 0.88)}
NAMES = {"male": "boy", "female": "girl", "all": "non-binary"}
# kept with the app (data/creator/switch), so all three show at once; the game's sheet (create_role_panel_gender_switch)
# is the fallback
LOCAL_FOLDER = ("data", "creator", "switch")
LOCAL_PICTURES = ("pic_xuanjue_nan", "pic_xuanjue_nv", "pic_xuanjue_all", "pic_xuanjue_di_02", "pic_xuanjue_di_03",
                  "btn_xuanjue_qiehuan")

TAP_LAYOUT = "ui\\common_click_panel\\common_click.csb"
TAP = (1, 60)
TAP_SIZE = 200
TAP_SCALE = 1080 / 750  # it keeps the layouts' own size (750 tall), the switch the 1080 tall PC one
POPUP_GLOW = "creatorTapGlow"  # the glow a popup is given, made the first time it is clicked
TAP_EASES = {  # the layout reader leaves these out; the others are even
    ("sprite_ripple", "Scale"): ("quad out", "sine in out"),
    ("sprite_current_smoke", "Scale"): ("quad out", "sine in out"),
}

_LOCAL: dict = {}


def local_pictures() -> dict:
    """The switch's pictures kept with the app (name -> QPixmap), read once."""
    if not _LOCAL:
        import os

        from core.utils import get_application_path

        folder = os.path.join(get_application_path(), *LOCAL_FOLDER)
        for name in LOCAL_PICTURES:
            picture = QtGui.QPixmap(os.path.join(folder, name + ".png"))
            if not picture.isNull():
                _LOCAL[name] = picture
        _LOCAL.setdefault("", None)  # read: don't look again
    return _LOCAL


class SexSwitch(QtWidgets.QAbstractButton):
    """
    The girl's, the boy's and the non-binary discs, the picked one in front, over the badge that turns. A click plays
    the switch to the next, then picked() tells: what it loads would hold the animation up.
    """

    picked = QtCore.Signal(str)  # "male", "female" or "all"

    def __init__(self, sprites, scale, parent=None):
        super().__init__(parent)
        self.sprites, self.scale = sprites, scale  # scale(): pixels per game unit
        self.state, self.before = "female", None
        self.turned = 0.0  # the badge turns half round each switch and stays so
        self.frame = float(SWITCH[1])
        self._player = Player(self, SWITCH, self._apply, self._over)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.clicked.connect(self._switch)
        self.rescale()
        self._name()

    @property
    def sex(self) -> str:
        """The body the switch stands for ("all": both catalogues, the face's body)."""
        return self.state

    def rescale(self):
        side = PICTURE / 2 + max(abs(x) for x in SLOTS)
        self.setFixedSize(round(2 * side * self.scale()), round(PICTURE * self.scale()) + 2)
        self._trim()

    def _point(self, x: float, y: float = 0.0) -> QtCore.QPointF:
        """A place in the switch: game units from its middle, y up."""
        middle = QtCore.QRectF(self.rect()).center()
        return QtCore.QPointF(middle.x() + x * self.scale(), middle.y() - y * self.scale())

    def edge(self) -> int:
        """How far the discs' left edge is from the widget's, when they are at rest."""
        return round(self._point(min(SLOTS) - DISC / 2).x())

    def playing(self) -> bool:
        return self._player.playing()

    def disc_right(self) -> QtCore.QPoint:
        return self._point(max(SLOTS) + DISC / 2).toPoint()

    def show_sex(self, state: str):
        """Show this one in front, at once ("male", "female" or "all")."""
        if state != self.state or self.playing():
            self._player.stop()
            self.state, self.before = state, None
            self._apply(SWITCH[1])
            self._trim()
            self._name()

    def _next(self) -> str:
        return ORDER[(ORDER.index(self.state) + 1) % len(ORDER)]

    def _name(self):
        names = {"male": tr("Switch to boy characters"), "female": tr("Switch to girl characters"),
                 "all": tr("Switch to non-binary characters")}
        self.setAccessibleName(names[self._next()])

    def _switch(self):
        if not self.playing():
            self.before, self.state = self.state, self._next()
            self.clearMask()  # the discs move past where they rest
            self._player.play()

    def _apply(self, played):
        self.frame = float(played)
        self.update()

    def _over(self):
        self.before = None
        self.turned = (self.turned + value(TURN, SWITCH[1])) % 360
        self._trim()
        self._name()
        self.picked.emit(self.state)

    def _trim(self):
        """At rest only the discs and the badge are there: the mouse gets to the 3D view round them."""
        if self.playing():
            return
        area = QtGui.QRegion()
        for x, y, size in [(x, 0, PICTURE) for x in SLOTS] + [(BADGE_X, BADGE_Y, BADGE + 6)]:
            side = round(size * self.scale()) + 2
            box = QtCore.QRect(0, 0, side, side)
            box.moveCenter(self._point(x, y).toPoint())
            area += QtGui.QRegion(box, QtGui.QRegion.RegionType.Ellipse)
        self.setMask(area)

    def hitButton(self, pos):
        for x, y, size in [(x, 0, DISC) for x in SLOTS] + [(BADGE_X, BADGE_Y, BADGE)]:
            if QtCore.QLineF(self._point(x, y), QtCore.QPointF(pos)).length() <= size / 2 * self.scale():
                return True
        return False

    def slot(self, state: str, front: str | None = None) -> int:
        """Where a disc is: 0 in front (picked), 1 the next a click brings, 2 the last."""
        return (ORDER.index(state) - ORDER.index(front or self.state)) % len(ORDER)

    def _picture(self, name):
        picture = local_pictures().get(name)
        return picture if picture is not None else self.sprites.get(name)

    def _draw(self, painter, name, at, size, opacity) -> bool:
        picture = self._picture(name)
        if picture is None or picture.isNull():
            return False
        if opacity > 0:
            box = QtCore.QRectF(0, 0, picture.width() * size * self.scale(), picture.height() * size * self.scale())
            box.moveCenter(at)
            painter.setOpacity(opacity)
            painter.drawPixmap(box, picture, QtCore.QRectF(picture.rect()))
        return True

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        new, old = self.state, self.before
        swap = value(SWAP, self.frame)
        progress = (self.frame - SWITCH[0]) / (SWITCH[1] - SWITCH[0])  # 0: the old disc in front, 1: the new
        moved = QtCore.QPointF(*FIGURE) * self.scale()
        along = value(SLIDE, self.frame) if old is not None else 1.0
        places = {}
        for state in ORDER:
            start, end = SLOTS[self.slot(state, old or new)], SLOTS[self.slot(state, new)]
            places[state] = self._point(start + (end - start) * along)
        if old is None:
            progress, swap = 1.0, 1.0

        def disc(state, at, picked, opacity, front):
            self._draw(painter, "pic_xuanjue_di_02" if front else "pic_xuanjue_di_03", at, 1.0, opacity)
            name, size = FIGURES[state]
            size *= BACK_SIZE + (FRONT_SIZE - BACK_SIZE) * picked
            return self._draw(painter, name, at + moved, size,
                              (BACK_ALPHA + (FRONT_ALPHA - BACK_ALPHA) * picked) * opacity)

        # back to front: the last disc going round behind, the new one at the back, the old one going to the left, then
        # the new one in front
        for state in (s for s in ORDER if s not in (new, old)):
            if old is None:
                disc(state, places[state], 0.0, 1.0, False)
            else:
                disc(state, self._point(SLOTS[2]), 0.0, 1 - along, False)
                disc(state, self._point(SLOTS[1]), 0.0, along, False)
        disc(new, places[new], progress, 1 - swap, False)
        if old is not None:
            disc(old, places[old], 0.0, swap, False)
            disc(old, places[old], 1 - progress, 1 - swap, True)
        drawn = disc(new, places[new], progress, swap, True)
        painter.setOpacity(1.0)
        if not drawn:
            side = DISC * self.scale()
            box = QtCore.QRectF(0, 0, side, side)
            box.moveCenter(places[new])
            painter.setPen(QtGui.QColor("#d6aa5a"))
            painter.setBrush(QtGui.QColor(29, 26, 23, 225))
            painter.drawEllipse(box)
            painter.drawText(box, int(QtCore.Qt.AlignmentFlag.AlignCenter), tr(NAMES[new].capitalize()))
        painter.translate(self._point(BADGE_X, BADGE_Y))
        painter.rotate(self.turned + (value(TURN, self.frame) if old is not None else 0.0))
        self._draw(painter, "btn_xuanjue_qiehuan", QtCore.QPointF(), 1.0, 1.0)
        painter.end()


def load_tap(index) -> list[dict]:
    """
    The tap's parts, back to front, from its layout (call it on a thread). Each has its pictures (frame, name), its
    colour, its anchor and its keyframe tracks: x, y (from the tap, y up), across, down (its scale), turn and alpha.
    """
    from gui.widgets.viewers.cocos_viewer.cocos_parser import CocosBinaryParser

    found = index.read(TAP_LAYOUT)
    data = found[0] if isinstance(found, tuple) else found
    if not data:
        return []
    layout = CocosBinaryParser(SimpleNamespace(data=data)).parse()
    lines: dict[int, dict[str, list]] = {}
    for line in layout["animation"]["timelines"]:
        lines.setdefault(line.get("actionTag", 0), {})[line["property"]] = line["frames"]

    def short(resource):
        return resource["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0]

    def track(node, name, pick, still):
        """A value's keyframes: its timeline's, or the one it always has."""
        frames = lines.get(node.get("actionTag", 0), {}).get(name)
        if not frames:
            return ((TAP[0], still, "linear"),)
        eases = TAP_EASES.get((node["name"], name), ())
        return tuple(
            (frame.get("frameIndex", 0), pick(frame.get("value", 0)), eases[i] if i < len(eases) else "linear")
            for i, frame in enumerate(frames)
        )

    parts = []

    def walk(node):
        if node.get("classname") == "Sprite":
            place, scale, turn = node["position"], node["scale"], node["rotationSkew"]
            colour, anchor = node["color"], node["anchorPoint"]
            pictures = [(TAP[0], short(node["details"]["resource"]))]
            for frame in lines.get(node.get("actionTag", 0), {}).get("FileData", ()):
                if isinstance(frame.get("value"), dict) and frame["value"].get("path"):
                    pictures.append((frame.get("frameIndex", 0), short(frame["value"])))
            half = TAP_SIZE / 2
            parts.append({
                "pictures": pictures,
                "colour": (colour["r"], colour["g"], colour["b"]),
                "anchor": (anchor["x"], anchor["y"]),
                "x": track(node, "Position", lambda v: v["x"] - half, place["x"] - half),
                "y": track(node, "Position", lambda v: v["y"] - half, place["y"] - half),
                "across": track(node, "Scale", lambda v: v["x"], scale["x"]),
                "down": track(node, "Scale", lambda v: v["y"], scale["y"]),
                "turn": track(node, "RotationSkew", lambda v: v["x"], turn["x"]),
                "alpha": track(node, "Alpha", lambda v: v / 255, node["alpha"] / 255),
            })
        for child in node.get("children") or ():
            walk(child)

    walk(layout["root"])
    return parts


def load_tap_worker(index, signals) -> None:
    """On a thread: emits the tap's parts (none when they can't be read: there is no glow then)."""
    try:
        parts = load_tap(index)
    except Exception:
        get_logger().exception("Could not load the tap effect")
        parts = []
    try:
        signals.tap.emit(parts)
    except RuntimeError:  # the window closed meanwhile
        pass


class TapGlows:
    """A few TapEffects over a window, so that a quick tap does not cut the one before it short."""

    COUNT = 3

    def __init__(self, sprites, scale, window):
        self.sprites, self.scale, self._coloured = sprites, scale, {}
        self.window = window
        self.parts: list[dict] = []
        self.effects = [TapEffect(sprites, scale, window, self._coloured) for _ in range(self.COUNT)]

    def set_parts(self, parts):
        self.parts = parts
        for effect in self.effects:
            effect.parts = parts

    def play(self, at: QtCore.QPoint):
        """
        Glow round a place on the screen, if the window is there: all playing, the one furthest on plays again. Over
        one of the window's popups (a menu, the colour list) it glows on the popup too, which is a window of its own
        above this one; should the click close it, the glow under it shows.
        """
        place = self.window.mapFromGlobal(at)
        if self.window.rect().contains(place):
            max(self.effects, key=lambda effect: effect.frame if effect.playing() else TAP[1] + 1).play(place)
        under = QtWidgets.QApplication.widgetAt(at)
        popup = under.window() if under is not None else None
        if popup is None or popup is self.window or popup.windowType() != QtCore.Qt.WindowType.Popup:
            return
        effect = popup.findChild(TapEffect, POPUP_GLOW)
        if effect is None:
            effect = TapEffect(self.sprites, self.scale, popup, self._coloured)
            effect.setObjectName(POPUP_GLOW)
        effect.parts = self.parts
        effect.play(popup.mapFromGlobal(at))


class TapEffect(QtWidgets.QWidget):
    """The game's glow where it is tapped: its light is added to what is there, and clicks go through it."""

    def __init__(self, sprites, scale, parent, coloured=None):
        super().__init__(parent)
        self.sprites, self.scale = sprites, lambda: scale() * TAP_SCALE
        self.parts: list[dict] = []
        self.frame = float(TAP[0])
        self._coloured: dict = {} if coloured is None else coloured  # the TapGlows' own, which they share
        self._player = Player(self, TAP, self._apply, self.hide)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def play(self, at: QtCore.QPoint):
        """Play it round a point of the parent."""
        if self.parts:
            side = round(TAP_SIZE * self.scale())
            self.setGeometry(at.x() - side // 2, at.y() - side // 2, side, side)
            self.show()
            self.raise_()
            self._player.play()

    def playing(self) -> bool:
        return self._player.playing()

    def hideEvent(self, event):
        self._player.stop()
        if not self.isHidden():  # its window closed under it (a menu that was clicked): not back when it opens again
            QtCore.QTimer.singleShot(0, self, self.hide)
        super().hideEvent(event)

    def _apply(self, frame):
        self.frame = frame
        self.update()

    def _picture(self, name, colour):
        """A picture in a part's colour (kept)."""
        picture = self.sprites.get(name)
        if picture is None or picture.isNull() or colour == (255, 255, 255):
            return picture
        kept = self._coloured.get((name, colour))
        if kept is None or kept[0] is not picture:
            kept = self._coloured[(name, colour)] = (picture, tinted(picture, QtGui.QColor(*colour)))
        return kept[1]

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
        middle, scale, frame = QtCore.QRectF(self.rect()).center(), self.scale(), self.frame
        for part in self.parts:
            alpha = value(part["alpha"], frame)
            name = [picture for start, picture in part["pictures"] if start <= frame][-1]
            picture = self._picture(name, part["colour"]) if alpha > 0 else None
            if picture is None or picture.isNull():
                continue
            painter.save()
            painter.setOpacity(min(alpha, 1.0))
            painter.translate(middle + QtCore.QPointF(value(part["x"], frame), -value(part["y"], frame)) * scale)
            painter.rotate(value(part["turn"], frame))
            painter.scale(value(part["across"], frame) * scale, value(part["down"], frame) * scale)
            across, up = part["anchor"]
            painter.drawPixmap(QtCore.QPointF(-across * picture.width(), -(1 - up) * picture.height()), picture)
            painter.restore()
        painter.end()
