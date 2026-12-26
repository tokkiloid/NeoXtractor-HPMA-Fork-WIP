"""
The Creator's buttons, drawn with the game's art: round buttons, the common plate buttons (Wear, ...) and their
bar, arrow buttons, the Favourite book's button, the list's expand arrow, the body size switch and the hair
colours' seals.
"""

from __future__ import annotations

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from core.language import tr
from gui.widgets.creator_motion import HOVER_SCALE, HoverMotion
from gui.widgets.creator_pointer import follow
from gui.widgets.face_makeup_widgets import (
    DYE_PARTS,
    DYE_PICKED,
    DYE_PITCH,
    DYE_SEAL,
    DYE_SEALS,
    DYE_TEMPLATE,
    GOLD,
    PLATE,
    PLATE_AREA,
    PLATE_END,
    PLATE_SIZE,
    PLATE_TEXT,
    PLATE_TEXT_EDGE,
    _draw_chevron,
    _draw_fit,
    _draw_round,
    _drawn_bounds,
    _sprite,
    _tall_box,
    _wide,
    gu,
    tuned,
    ui_scale,
)


class _ExpandArrow(QtWidgets.QAbstractButton):
    """The game's golden arrowhead on the edge of the item list: points right to expand, left to fold back."""

    def __init__(self, sprites, parent=None):
        super().__init__(parent)
        self.sprites = sprites
        self.expanded = False
        self.rescale()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(tr("Show more items at once"))

    def rescale(self):
        self.setFixedSize(tuned(30), tuned(64))

    def set_expanded(self, expanded):
        self.expanded = expanded
        self.setAccessibleName(tr("Show fewer items" if expanded else "Show more items at once"))
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        painter.setOpacity(1.0 if self.underMouse() else 0.85)
        arrow = _sprite(self.sprites, "pic_selected_arrow")
        if arrow is not None:
            if getattr(self, "_piece_of", None) is not arrow:
                # the sprite points down in a mostly empty square: crop it once to what is drawn
                bounds = _drawn_bounds(arrow)
                self._piece = arrow.copy(bounds.intersected(arrow.rect())) if bounds.isValid() else arrow
                self._piece_of = arrow
            turned = self._piece.transformed(QtGui.QTransform().rotate(90 if self.expanded else -90))
            _draw_fit(painter, rect.adjusted(4, 14, -6, -14), turned)
        else:
            painter.setPen(QtGui.QPen(QtGui.QColor(GOLD), 2.4))
            cx, cy = rect.center().x() - 1, rect.center().y()
            dx = -5 if self.expanded else 5
            painter.drawPolyline(
                [QtCore.QPointF(cx - dx, cy - 9), QtCore.QPointF(cx + dx, cy), QtCore.QPointF(cx - dx, cy + 9)]
            )


class _ArrowButton(QtWidgets.QToolButton):
    """A button with the glowing arrow after its text (or before it), for its menu or for what it unfolds."""

    def __init__(self, sprites, text="", before=False):
        super().__init__()
        self.sprites, self.before = sprites, before
        self.menu_open = False
        self.setText(text)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setProperty("arrow", "before" if before else "after")  # the style makes room for it

    def setMenu(self, menu):
        super().setMenu(menu)
        menu.aboutToShow.connect(lambda: self._menu_turned(True))
        menu.aboutToHide.connect(lambda: self._menu_turned(False))

    def _menu_turned(self, opened):
        self.menu_open = opened
        self.update()

    def opened(self) -> bool:
        return self.menu_open if self.menu() is not None else self.isChecked()

    def arrow_rect(self) -> QtCore.QRectF:
        width, height = tuned(22), min(tuned(20), self.height())
        if not self.text():
            x = (self.width() - width) / 2
        elif self.before:  # the text is in the middle of what the style leaves it
            text = self.fontMetrics().horizontalAdvance(self.text())
            x = (self.width() + tuned(34) - tuned(8) - text) / 2 - tuned(5) - width
        else:
            x = self.width() - tuned(7) - width
        return QtCore.QRectF(x, (self.height() - height) / 2, width, height)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(1.0 if self.isEnabled() else 0.4)
        _draw_chevron(painter, self.arrow_rect(), self.sprites, self.opened())
        painter.end()


class _Grows:
    """For a button that grows when pointed at, once it has called set_grows(); changed() draws it as it does."""

    _motion: HoverMotion | None = None

    def set_grows(self, changed):
        self._motion = HoverMotion(self, changed)

    def grown(self) -> float:
        """How much larger it is now."""
        return self._motion.scale() if self._motion is not None else 1.0

    def _point(self, at):
        if self._motion is not None:
            self._motion.point(at)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._point(self.isEnabled())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._point(False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.EnabledChange:
            self._point(self.isEnabled() and self.underMouse())

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._motion is not None:
            self._motion.reset()


class _FavouriteButton(_Grows, QtWidgets.QToolButton):
    """The Favourite book's button: its icon grows when pointed at, not its name."""


class _PlateButton(_Grows, _ArrowButton):
    """
    The game's common button, as the Favourite book's Wear: dark words on its cream plate, as wide as they need. It
    grows a little when pointed at, with no glow (as in the game), and is grey when it can't be used.
    """

    def __init__(self, sprites, text, arrow=True):
        super().__init__(sprites, text)
        self.arrow = arrow
        self.hover = 0.0  # 1 when pointed at
        self._art = {}
        self.fonts = None  # the game's faces, for a button outside the style that gives the action bar its title face
        self.set_grows(self._hovered)

    @staticmethod
    def unit() -> float:
        return ui_scale() * PLATE_SIZE

    def rescale(self):
        self.updateGeometry()

    def _font(self):
        font = QtGui.QFont(self.font())
        if (self.fonts or {}).get("title"):
            font.setFamily(self.fonts["title"])
        font.setPixelSize(max(8, round(PLATE_TEXT * self.unit())))
        return font

    def _words(self) -> tuple[float, float]:
        """How wide the words are and, with the arrow after them, how much more that needs."""
        words = QtGui.QFontMetricsF(self._font()).horizontalAdvance(self.text())
        return words, (30 * self.unit() if self.arrow else 0.0)

    def sizeHint(self):
        unit, edges = self.unit(), PLATE_AREA[0] - PLATE[0]
        plate = max(PLATE[0] * unit, sum(self._words()) + 2 * PLATE_TEXT_EDGE * unit)
        return QtCore.QSize(math.ceil(plate + edges * unit), math.ceil(PLATE_AREA[1] * unit))

    def minimumSizeHint(self):
        return self.sizeHint()

    def plate(self) -> QtCore.QRectF:
        """The plate as it is now, grown or not."""
        grown = 1 + (HOVER_SCALE - 1) * self.hover
        edges = PLATE_AREA[0] - PLATE[0]
        rect = QtCore.QRectF(0, 0, (self.width() - edges * self.unit()) * grown, PLATE[1] * self.unit() * grown)
        rect.moveCenter(QtCore.QRectF(self.rect()).center())
        return rect

    def stretched(self, name: str, width: float, end: int):
        """A picture of the button at this width in game units, kept for the next time."""
        art = _sprite(self.sprites, name)
        if art is None:
            return None
        kept = self._art.get(name)
        if kept is None or kept[0] is not art or kept[1] != round(width):
            kept = self._art[name] = (art, round(width), _wide(art, round(width), end))
        return kept[2]

    def _hovered(self):
        self.hover = self._motion.level
        self.update()

    def arrow_rect(self) -> QtCore.QRectF:
        unit, centre = self.unit(), QtCore.QRectF(self.rect()).center()
        words, more = self._words()
        return QtCore.QRectF(centre.x() + (words + more) / 2 - 24 * unit, centre.y() - 12 * unit, 26 * unit, 24 * unit)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        plate, enabled = self.plate(), self.isEnabled()
        width = (self.width() / self.unit()) - (PLATE_AREA[0] - PLATE[0])
        art = self.stretched("btn_tongyong_changgui" if enabled else "btn_tongyong_jinyong", width, PLATE_END)
        if art is not None:
            painter.drawPixmap(plate, art, QtCore.QRectF(art.rect()))
        else:
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor("#efe3c8" if enabled else "#9a968e"))
            painter.drawRoundedRect(plate, 6, 6)
        centre = QtCore.QRectF(self.rect()).center()
        grown = 1 + (HOVER_SCALE - 1) * self.hover
        painter.translate(centre)
        painter.scale(grown, grown)  # the words grow with it
        painter.translate(-centre)
        painter.setFont(self._font())
        ink = QtGui.QColor(64, 45, 25) if enabled else QtGui.QColor(55, 55, 54)
        painter.setPen(ink)
        words, more = self._words()
        place = QtCore.QRectF(centre.x() - (words + more) / 2, 0, words + 2, self.height())
        painter.drawText(place, int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
                         self.text())
        if self.arrow:
            _draw_chevron(painter, self.arrow_rect(), self.sprites, self.opened(), ink)
        painter.end()


class _PlateBar(QtWidgets.QFrame):
    """A row of _PlateButtons, with room round it for the one pointed at to grow."""

    def __init__(self):
        super().__init__()
        self.setObjectName("creatorActionBar")
        self.row = QtWidgets.QHBoxLayout(self)
        self.row.setSpacing(0)  # their own edges keep them apart
        self.rescale()

    def rescale(self):
        unit = _PlateButton.unit()
        across, down = math.ceil(20 * unit), math.ceil(16 * unit)
        self.row.setContentsMargins(across, down, across, down)

    def box(self) -> QtCore.QRect:
        """The plates' place in the parent, without the glow's room."""
        unit, margins = _PlateButton.unit(), self.row.contentsMargins()
        across = margins.left() + round((PLATE_AREA[0] - PLATE[0]) / 2 * unit)
        down = margins.top() + round((PLATE_AREA[1] - PLATE[1]) / 2 * unit)
        return self.geometry().adjusted(across, down, -across, -down)


class _BodySizeButton(QtWidgets.QAbstractButton):
    """
    The game's body size switch beside the outfit's name (com_details_right btn_shape): the figure on its disc, the
    size's number at the bottom left and the switch arrows at the bottom right. Each click goes to the other size.
    """

    def __init__(self, sprites, parent=None):
        super().__init__(parent)
        self.sprites = sprites
        self.number = 1  # body size I or II
        self.rescale()
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def rescale(self):
        self.setFixedSize(tuned(46), tuned(46))

    def set_number(self, number: int):
        self.number = number
        self.setAccessibleName(tr("Body size 1 is original game size, size 2 is grown up"))
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(1.0 if self.underMouse() else 0.92)
        rect = QtCore.QRectF(self.rect())
        disc = _sprite(self.sprites, "pic_gangqin_di_01")
        if disc is not None:
            painter.drawPixmap(rect, disc, QtCore.QRectF(disc.rect()))
        else:
            _draw_round(painter, rect.adjusted(2, 2, -2, -2), self.sprites, False, self.underMouse())
        figure = _sprite(self.sprites, "pic_tixing_xuanzhong")
        if figure is not None:
            place = QtCore.QRectF(rect.width() * 0.3, rect.height() * 0.14, rect.width() * 0.4, rect.height() * 0.56)
            _draw_fit(painter, place, figure)
        arrows = _sprite(self.sprites, "pic_jd_qiehuan")
        if arrows is not None:
            side = rect.width() * 0.44
            _draw_fit(painter, QtCore.QRectF(rect.width() * 0.52, rect.height() * 0.5, side, side), arrows)
        font = painter.font()
        font.setPixelSize(tuned(13))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#f3e6c6"))
        by_the_feet = QtCore.QRectF(rect.width() * 0.18, rect.height() * 0.46, rect.width() * 0.22, rect.height() * 0.3)
        painter.drawText(
            by_the_feet,
            int(QtCore.Qt.AlignmentFlag.AlignCenter),
            str(self.number),
        )


def dye_seal(sprites, colour) -> QtGui.QPixmap | None:
    """
    The game's seal for a hair dye of a colour, (r, g, b) 0..1 (its shader hair_color_multiply: the white seal, tinted
    as far as the mask says); None without its art.
    """
    base, mask = (_sprite(sprites, name) for name in DYE_SEALS)
    if base is None or mask is None:
        return None

    def pixels(pixmap):
        image = pixmap.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
        rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
        return rows[:, : image.width() * 4].reshape(image.height(), image.width(), 4) / 255.0

    out = pixels(base).copy()
    out[..., :3] *= 1.0 + (np.asarray(colour[:3], float) - 1.0) * pixels(mask)[..., :1]
    data = (np.clip(out, 0, 1) * 255.0 + 0.5).astype(np.uint8)
    height, width = data.shape[:2]
    image = QtGui.QImage(data.tobytes(), width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888)
    return QtGui.QPixmap.fromImage(image.copy())


class _RoundButton(_Grows, QtWidgets.QAbstractButton):
    """A round button like the game's: a disc with a sprite, a colour or a short label; gold ring when on."""

    def __init__(self, tip: str, sprites, size: int = 58, sprite: str | None = None, text: str = ""):
        super().__init__()
        self.sprites, self.sprite, self.label = sprites, sprite, text
        self.color = None
        self.fill = False  # the sprite covers the whole disc (skin swatches)
        # With one of these two, the button also needs its units (set_units)
        self.backdrop = None  # a game disc sprite under the icon, instead of the drawn round frame
        self.bare = False  # the icon alone, no disc (the game's collapse chevron)
        self.parts = ()  # several sprites instead of the one, as FLIP_DETAIL_PARTS
        self.flipped = False  # the icon mirrored left-right
        self.base = size  # its size in a window 860 px tall
        self.fade = 1.0
        self.units = None  # the game's sizes for it (as RESET_UNITS), instead of base
        self.dye = None  # a key of DYE_PARTS: drawn as the game's hair dye button
        self.seal = None  # a "seal" button's picture: a sprite's name, or a pixmap
        self.dye_scale = None  # its size in the window of all dyes, in a square place; None: the column's
        self.rescale()
        self.setAccessibleName(tip)  # for screen readers: the Creator's buttons have no pop-ups, as in the game
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def set_units(self, units):
        self.units = units
        self.rescale()

    def rescale(self):
        if self.dye is not None:  # the game's column: the buttons touch
            size = self.dye_scale
            self.setFixedSize(gu(DYE_PITCH * size if size else DYE_TEMPLATE[0]), gu(DYE_PITCH * (size or 1)))
            return
        side = gu(self.units[0]) if self.units else tuned(self.base)
        self.setFixedSize(side, side)

    def _paint_units(self, painter, backdrop, icon):
        """The disc and the icon at the game's sizes, in the middle of the button."""
        _room, disc, (width, height), up = self.units
        scale, middle = ui_scale() * self.grown(), QtCore.QRectF(self.rect()).center()
        if backdrop is not None:
            side = disc * scale
            box = QtCore.QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side)
            painter.drawPixmap(box, backdrop, QtCore.QRectF(backdrop.rect()))
        for name, side, (x, y), turn in self.parts:
            part = _sprite(self.sprites, name)
            if part is not None:
                painter.save()
                painter.translate(middle)
                painter.scale(disc / 80 * scale, disc / 80 * scale)
                painter.translate(x, y)
                painter.rotate(turn)
                painter.drawPixmap(QtCore.QRectF(-side / 2, -side / 2, side, side), part, QtCore.QRectF(part.rect()))
                painter.restore()
        if self.parts:
            return
        if self.flipped:
            icon = icon.transformed(QtGui.QTransform().scale(-1, 1))
        width, height = width * scale, height * scale
        box = QtCore.QRectF(middle.x() - width / 2, middle.y() - up * scale - height / 2, width, height)
        painter.drawPixmap(box, icon, QtCore.QRectF(icon.rect()))

    def _paint_dye(self, painter) -> bool:
        """The game's hair colour button, part by part as its template places them; False without its art."""
        parts = list(DYE_PARTS[self.dye])
        if self.dye == "seal":
            parts.append((self.seal, *DYE_SEAL))
        if self.isChecked():
            parts.append(DYE_PICKED)
        parts = [(_sprite(self.sprites, part[0]) if isinstance(part[0], str) else part[0], *part[1:]) for part in parts]
        if any(part[0] is None for part in parts):
            return False
        width, height, scale = DYE_TEMPLATE
        unit = ui_scale() * self.grown() * (self.dye_scale or 1)
        middle = QtCore.QRectF(self.rect()).center()
        for pixmap, (w, h), size, (x, y) in parts:
            w, h = w * size * scale * unit, h * size * scale * unit
            at = QtCore.QPointF(
                middle.x() + (x - width / 2) * scale * unit, middle.y() - (y - height / 2) * scale * unit
            )
            painter.drawPixmap(QtCore.QRectF(at.x() - w / 2, at.y() - h / 2, w, h), pixmap, QtCore.QRectF(pixmap.rect()))
        return True

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        if self.dye is not None:
            painter.setOpacity(self.fade)
            if self._paint_dye(painter):
                return
        d = self.width() / self.base  # its margins were set out at its tuned size
        circle = QtCore.QRectF(self.rect()).adjusted(3 * d, 3 * d, -3 * d, -3 * d)
        icon = _sprite(self.sprites, self.sprite) if self.sprite else None
        backdrop = _sprite(self.sprites, self.backdrop) if self.backdrop else None
        if self.units and (self.bare or backdrop is not None) and icon is not None:
            painter.setOpacity(self.fade)  # as bright before it is pointed at as after, as in the game
            self._paint_units(painter, backdrop, icon)
            return
        painter.setOpacity(self.fade)
        frame = _sprite(self.sprites, "pic_chuangjue_xuanzhong") if self.isChecked() else None
        _draw_round(painter, circle, self.sprites, self.isChecked() and frame is None, self.underMouse())
        if self.color is not None:
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(self.color))
            painter.drawEllipse(circle.adjusted(6 * d, 6 * d, -6 * d, -6 * d))
        pixmap = _sprite(self.sprites, self.sprite) if self.sprite else None
        if pixmap is not None and self.fill:
            inner = circle.adjusted(3 * d, 3 * d, -3 * d, -3 * d)
            clip = QtGui.QPainterPath()
            clip.addEllipse(inner)
            painter.setClipPath(clip)
            middle = pixmap.copy(
                pixmap.rect().adjusted(
                    pixmap.width() // 4, pixmap.height() // 4, -pixmap.width() // 4, -pixmap.height() // 4
                )
            )
            painter.drawPixmap(inner, middle, QtCore.QRectF(middle.rect()))  # the swatch's colour, edge to edge
            painter.setClipping(False)
        elif pixmap is not None:
            _draw_fit(painter, circle.adjusted(8 * d, 8 * d, -8 * d, -8 * d), pixmap)
        elif self.color is None and self.label:
            painter.setPen(QtGui.QColor("#e6cf9c"))
            painter.drawText(circle, QtCore.Qt.AlignmentFlag.AlignCenter, self.label)
        if frame is not None:  # the game's "picked" frame (gold ring, corner brackets) around it, its size kept
            painter.drawPixmap(QtCore.QRectF(self.rect()), frame, QtCore.QRectF(frame.rect()))
        painter.end()


class _SwatchPopup(QtWidgets.QFrame):
    """Every dye of a hair colour list as the column's seals; a click picks it. Boxed like the Layers panel."""

    SCALE = 0.75  # of the column's seals, so that all of them fit

    def __init__(self, parent, combo: QtWidgets.QComboBox, sprites, first_tip: str, seal):
        """seal(rgb): a dye's picture."""
        super().__init__(
            parent,
            QtCore.Qt.WindowType.Popup
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.NoDropShadowWindowHint,
        )
        from core.npk.hair_dye import hex_color

        self.setObjectName("creatorSwatches")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)  # the box's stepped corners
        self.sprites = sprites
        self._box = None
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(tuned(14), tuned(14), tuned(14), tuned(14))
        grid.setSpacing(2)
        columns = 7
        for row in range(combo.count()):
            rgb = combo.itemData(row)
            button = _RoundButton(first_tip if rgb is None else combo.itemText(row), sprites, 46, text="")
            button.dye, button.dye_scale = "original" if rgb is None else "seal", self.SCALE
            if rgb is not None:
                button.color, button.seal = hex_color(rgb), seal(rgb)
            button.rescale()
            button.setCheckable(True)
            button.setChecked(row == combo.currentIndex())
            button.clicked.connect(lambda _checked=False, row=row: (combo.setCurrentIndex(row), self.close()))
            grid.addWidget(button, row // columns, row % columns)

    def showEvent(self, event):
        super().showEvent(event)
        follow(self)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        art = _sprite(self.sprites, "pic_shaixuan_di")
        if art is None:
            painter.fillRect(self.rect(), QtGui.QColor(29, 26, 23, 235))
            return
        if self._box is None or self._box[0] is not art or self._box[1].size() != self.size():
            self._box = (art, _tall_box(art, self.size()))
        for _ in range(2):  # the same doubling as the Layers panel's, so the two boxes match
            painter.drawPixmap(0, 0, self._box[1])


TAILOR_ICON = "icon_rukou_shizhuangranse"  # the game's way into the tailor (qte_icon), kept in data/creator/tailor
TAILOR_BAND = "pic_tailor_entry_band"  # the dark band behind its words, kept beside it


class TailorEntry(_Grows, QtWidgets.QAbstractButton):
    """
    The way into the tailor, as the game's prompt: its spool icon and "Alice's Attire Alterations" beside it in two
    lines. Shown while the worn outfit can be dyed; grows when pointed at as the other buttons.
    """

    ICON, TEXT_WIDTH, GAP = 84, 190, 2  # in the window's units (gu); the spool fills about half its picture

    def __init__(self, sprites, fonts, parent=None):
        super().__init__(parent)
        self.sprites, self.fonts = sprites, fonts or {}
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(tr("Alice's Attire Alterations"))
        self.set_grows(self.update)
        self.rescale()

    def _font(self) -> QtGui.QFont:
        font = QtGui.QFont(self.fonts.get("body") or self.font().family())  # the game's plain serif, as its prompt
        font.setPixelSize(max(9, gu(24)))
        return font

    def rescale(self):
        self.setFixedSize(gu(self.ICON * 1.1 + self.GAP + self.TEXT_WIDTH), gu(self.ICON * 1.1))
        self.update()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        grown = self.grown()
        side = gu(self.ICON) * grown
        middle = QtCore.QPointF(gu(self.ICON * 0.55), self.height() / 2)
        band = _sprite(self.sprites, TAILOR_BAND)
        if band is not None:  # behind the spool and the words, its ends fading out
            high = gu(self.ICON * 0.86) * grown
            painter.drawPixmap(QtCore.QRectF(middle.x() - side * 0.2, middle.y() - high / 2,
                                             self.width() - middle.x() + side * 0.2, high),
                               band, QtCore.QRectF(band.rect()))
        icon = _sprite(self.sprites, TAILOR_ICON)
        if icon is not None:
            painter.drawPixmap(QtCore.QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side), icon,
                               QtCore.QRectF(icon.rect()))
        painter.translate(middle.x() + gu(self.ICON * 0.55 + self.GAP), middle.y())
        painter.scale(grown, grown)
        font = self._font()
        painter.setFont(font)
        box = QtCore.QRectF(0, -self.height() / 2 / grown, gu(self.TEXT_WIDTH), self.height() / grown)
        flags = int(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
                    | QtCore.Qt.TextFlag.TextWordWrap)
        text = tr("Alice's Attire Alterations")
        painter.setPen(QtGui.QColor(0, 0, 0, 150))  # the game's soft shadow under the words
        painter.drawText(box.translated(0, max(1, gu(1.5))), flags, text)
        painter.setPen(QtGui.QColor("#efe3c6"))
        painter.drawText(box, flags, text)
        painter.end()
