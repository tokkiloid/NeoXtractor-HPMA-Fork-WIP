"""
The Creator's body sliders, on the right under the item's name. Each row is a name and its value over a gold line with
the Adjust Colour wheel's star as the knob; behind them the Filter's dark backdrop, mirrored; the game's cream Reset
button below. Each stretches bones as the game's body size II plans do (body_size.SLIDERS). Values are the change from
the modelled body, height is in centimetres; a click on a value opens it for writing.
"""

from __future__ import annotations

import re

from PySide6 import QtCore, QtGui, QtWidgets

from core.language import tr
from core.mesh_converter import body_size
from gui.widgets.face_makeup_widgets import DETAILS_HEADING, _draw_details_heading, gu

# (slider name, label) of the rows, from top to bottom
ROWS = (
    ("height", "Height"),
    ("head", "Head Size"),
    ("neck", "Neck Length"),
    ("neck_width", "Neck Thickness"),
    ("shoulders", "Shoulders"),
    ("arms", "Arm Length"),
    ("torso", "Torso Length"),
    ("legs", "Leg Length"),
)
LINE = "pic_mofacaifeng_tiaose_xian01_fen01"
LINE_CUT = QtCore.QRect(14, 131, 106, 9)  # its left arm: the 1 px rule with its glow
STAR = "pic_mofacaifeng_tiaose_xian01_fen02"
# sizes in the design's units (the Figma frame), drawn at SCALE game units each
SCALE = 1.6
WIDTH = 194.0
ROW = 38.0
TEXT = 10.0
LINE_DOWN = 19.0  # the line under the top of its row
STAR_SIZE = 20.0
MARGIN = (60.0, 14.0, 12.0, 12.0)
RESET_GAP = 10.0
GOLD = QtGui.QColor("#e6cf9c")
SHADE = QtGui.QColor(30, 17, 10)
BACKDROP = "bg_huixiang_youdi"  # the game's Filter backdrop (ui\\_bigbg), as the Filter draws it
TEXT_EDGE = QtGui.QColor(20, 10, 4, 200)
# the game's panels come in from the side and fade in (senior_tailor_main "in": 30 frames to slide, 15 to show)
SLIDE_MS, FADE_MS, SLIDE = 500, 250, 50.0


def _u(units: float) -> float:
    """Design units in pixels."""
    return gu(units * SCALE)


def backdrop_shade(sprites, size: QtCore.QSize, fade: float) -> QtGui.QImage:
    """
    The dark behind the Body sliders and Layers: the game's Filter backdrop (bg_huixiang_youdi) mirrored, clear toward
    the character over its first fade pixels, fading out above and below.
    """
    image = QtGui.QImage(size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    backdrop = sprites.get(BACKDROP) if sprites else None
    if backdrop is not None and not backdrop.isNull():
        # the Filter's backdrop, mirrored: its solid part at the window's edge, its fade toward the character
        w, h = backdrop.width(), backdrop.height()
        split = w * 0.55
        solid = size.width() - fade
        painter.translate(size.width(), 0)
        painter.scale(-1, 1)
        painter.drawPixmap(QtCore.QRectF(0, 0, solid, size.height()), backdrop, QtCore.QRectF(0, 0, split, h))
        painter.drawPixmap(QtCore.QRectF(solid, 0, fade, size.height()), backdrop,
                           QtCore.QRectF(split, 0, w - split, h))
        painter.resetTransform()
    else:
        across = QtGui.QLinearGradient(0, 0, size.width(), 0)
        for stop, alpha in ((0.0, 0), (0.25, 120), (0.6, 175), (1.0, 195)):
            colour = QtGui.QColor(SHADE)
            colour.setAlpha(alpha)
            across.setColorAt(stop, colour)
        painter.fillRect(image.rect(), across)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_DestinationIn)
    down = QtGui.QLinearGradient(0, 0, 0, size.height())
    for stop, alpha in ((0.0, 0), (0.12, 255), (0.88, 255), (1.0, 0)):
        down.setColorAt(stop, QtGui.QColor(0, 0, 0, alpha))
    painter.fillRect(image.rect(), down)
    painter.end()
    return image


def value_text(factor: float) -> str:
    """A slider's factor as the change it makes: 0.0, 0.1, -0.15 (never -0.0)."""
    change = round(factor - 1.0, 2)
    if abs(change) < 0.005:
        return "0.0"
    text = f"{change:.2f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def read_number(text: str) -> float | None:
    """A typed number (a comma or a point; 'cm' and spaces are fine), or None."""
    found = re.search(r"[-+]?\d+(?:[.,]\d*)?|[-+]?[.,]\d+", text.replace(" ", ""))
    if not found:
        return None
    try:
        return float(found.group(0).replace(",", "."))
    except ValueError:
        return None


class BodyPanel(QtWidgets.QWidget):
    """The sliders. changed(dict) carries the cleaned shape (slider name -> factor) when a value is let go or typed."""

    closed = QtCore.Signal()
    changed = QtCore.Signal(dict)

    def __init__(self, sprites: dict | None = None, fonts: dict | None = None, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.sprites = sprites if sprites is not None else {}
        self.fonts = fonts if fonts is not None else {}  # the Scene Viewer fills its own later
        self.shape: dict = {}
        self._measure = None  # () -> the body's height in model units as it is shown now
        self._height = None  # that height, kept for the text
        self._drag = None  # (row name, factor while dragging)
        self._editor: QtWidgets.QLineEdit | None = None
        self._editing = None
        self._line = None
        self._shade = None
        self.reveal = 1.0
        self.shaded = True  # draw the dark behind the sliders (the Creator has the details' smoke there)
        self._heading = None
        self._closing = False
        self._motion = QtCore.QVariantAnimation(self)
        self._motion.setStartValue(0.0)
        self._motion.setEndValue(1.0)
        self._motion.valueChanged.connect(self._moved)
        self._motion.finished.connect(self._motion_done)
        from gui.widgets.creator_buttons import _PlateButton

        self.reset = _PlateButton(self.sprites, tr("Reset"), arrow=False)
        self.reset.fonts = self.fonts
        self.reset.setParent(self)
        self.reset.clicked.connect(lambda: self.set_shape({}, notify=True))
        self._reset_fade = QtWidgets.QGraphicsOpacityEffect(self.reset)
        self.reset.setGraphicsEffect(self._reset_fade)
        self.rescale()

    def rescale(self):
        if hasattr(self.reset, "rescale"):
            self.reset.rescale()
        self.reset.adjustSize()
        self.resize(self.sizeHint())
        self._place_reset()
        self.update()

    def set_heading(self, text: str):
        if self._heading != text:
            self._heading = text
            self.rescale()

    def _rows_top(self) -> float:
        return gu(DETAILS_HEADING) + _u(11) if self._heading else _u(MARGIN[1])

    def _rows_height(self) -> float:
        return _u(ROW) * len(ROWS)

    def sizeHint(self):
        left, _top, right, bottom = MARGIN
        width = _u(left + WIDTH + right)
        height = self._rows_top() + self._rows_height() + _u(RESET_GAP) + self.reset.sizeHint().height() + _u(bottom)
        return QtCore.QSize(round(width), round(height))

    def _place_reset(self):
        hint = self.reset.sizeHint()
        y = self._rows_top() + self._rows_height() + _u(RESET_GAP)
        self.reset.setGeometry(self._reset_x(hint.width()), round(y), hint.width(), hint.height())

    def _reset_x(self, width: int | None = None) -> int:
        width = self.reset.width() if width is None else width
        return round(_u(MARGIN[0]) + (_u(WIDTH) - width) / 2)

    def _font(self) -> QtGui.QFont:
        family = self.fonts.get("body")
        font = QtGui.QFont(family) if family else QtGui.QFont()
        font.setPixelSize(max(9, round(_u(TEXT))))
        return font

    def _row_top(self, index: int) -> float:
        return self._rows_top() + index * _u(ROW)

    def words_left(self) -> int:
        """How far the heading and the sliders are from the panel's left side."""
        return round(self._line_span()[0])

    def _line_span(self) -> tuple[float, float]:
        left = _u(MARGIN[0])
        return left, left + _u(WIDTH)

    def _value_rect(self, index: int) -> QtCore.QRectF:
        _left, right = self._line_span()
        return QtCore.QRectF(right - _u(70), self._row_top(index), _u(70), _u(LINE_DOWN) - _u(3))

    @staticmethod
    def _range(name: str) -> tuple[float, float]:
        return body_size.HEIGHT_RANGE if name == "height" else body_size.SLIDER_RANGE

    def _factor(self, name: str) -> float:
        if self._drag is not None and self._drag[0] == name:
            return self._drag[1]
        return self.shape.get(name, 1.0)

    def _text(self, name: str) -> str:
        factor = self._factor(name)
        if name == "height":
            if not self._height:
                return "— cm"
            centimetres = self._height * body_size.CM_PER_UNIT * factor / self.shape.get("height", 1.0)
            return f"{centimetres:.0f} cm"
        return value_text(factor)

    def set_measure(self, measure) -> None:
        """measure(): the body's height in model units as shown (None while nothing is loaded)."""
        self._measure = measure
        self.refresh_height()

    def refresh_height(self) -> None:
        self._height = self._measure() if self._measure is not None else None
        self.update()

    def set_shape(self, shape: dict, notify: bool = False) -> None:
        self.shape = body_size.clean_shape(shape)
        self._drag = None
        if notify:
            self.changed.emit(dict(self.shape))
        self.refresh_height()

    def close_animated(self):
        if not self.isVisible():
            return
        self._closing = True
        self._motion.stop()
        self._motion.setDuration(round(FADE_MS * 0.8))
        self._motion.setStartValue(self.reveal)
        self._motion.setEndValue(0.0)
        self._motion.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._closing = False
        self._motion.stop()
        self._motion.setDuration(SLIDE_MS)
        self._motion.setStartValue(0.0)
        self._motion.setEndValue(1.0)
        self._moved(0.0)
        self._motion.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._close_editor(False)
        self._motion.stop()
        self._closing = False
        self.reveal = 1.0

    def _moved(self, value):
        self.reveal = float(value)
        self._reset_fade.setOpacity(self._opacity())
        self.reset.move(round(self._place_offset()) + self._reset_x(), self.reset.y())
        self.update()

    def _motion_done(self):
        if self._closing:
            self._closing = False
            self.hide()
            self.closed.emit()

    def _opacity(self) -> float:
        """Fading in takes half the slide (the game: 15 of 30 frames); fading out is the whole way."""
        if self._closing:
            return self.reveal
        return min(1.0, self.reveal * SLIDE_MS / FADE_MS)

    def _place_offset(self) -> float:
        """How far right of its place it still is (it comes in from the right)."""
        return (1.0 - self.reveal) * _u(SLIDE)

    def _line_picture(self):
        art = self.sprites.get(LINE)
        if art is None or art.isNull():
            return None
        if self._line is None or self._line[0] is not art:
            self._line = (art, art.copy(LINE_CUT))
        return self._line[1]

    def _shade_picture(self) -> QtGui.QImage:
        size = self.size()
        if self._shade is None or self._shade.size() != size:
            self._shade = backdrop_shade(self.sprites, size, _u(MARGIN[0]))  # the fade ends where the words begin
        return self._shade

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(self._opacity())
        painter.translate(self._place_offset(), 0)
        if self.shaded:
            painter.drawImage(0, 0, self._shade_picture())
        if self._heading:
            box = QtCore.QRectF(self._line_span()[0], 0, gu(317), gu(DETAILS_HEADING))
            _draw_details_heading(painter, box, self.sprites, self.fonts, self._heading)
        painter.setFont(self._font())
        line = self._line_picture()
        star = self.sprites.get(STAR)
        left, right = self._line_span()
        for index, (name, label) in enumerate(ROWS):
            top = self._row_top(index)
            text_box = QtCore.QRectF(left, top, right - left, _u(LINE_DOWN) - _u(3))
            left_side = int(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
            right_side = int(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            words = [(left_side, tr(label))] + ([(right_side, self._text(name))] if self._editing != name else [])
            for colour, shift in ((TEXT_EDGE, 1.0), (GOLD, 0.0)):
                painter.setPen(colour)
                for side, text in words:
                    painter.drawText(text_box.translated(shift, shift), side, text)
            y = top + _u(LINE_DOWN)
            if line is not None:
                thick = _u(LINE_CUT.height())
                painter.drawPixmap(QtCore.QRectF(left, y - thick / 2, right - left, thick), line,
                                   QtCore.QRectF(line.rect()))
            else:
                painter.setPen(QtGui.QPen(GOLD, 1))
                painter.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
            low, high = self._range(name)
            share = (min(high, max(low, self._factor(name))) - low) / (high - low)
            x = left + share * (right - left)
            size = _u(STAR_SIZE)
            if star is not None and not star.isNull():
                painter.drawPixmap(QtCore.QRectF(x - size / 2, y - size / 2, size, size), star,
                                   QtCore.QRectF(star.rect()))
            else:
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(GOLD)
                painter.drawEllipse(QtCore.QPointF(x, y), size / 4, size / 4)
        painter.end()

    def _row_at(self, point: QtCore.QPointF):
        left, right = self._line_span()
        index = int((point.y() - self._rows_top()) // _u(ROW))
        if not 0 <= index < len(ROWS) or not left - _u(8) <= point.x() <= right + _u(8):
            return None, None
        if self._value_rect(index).contains(point):
            return index, "value"
        if point.y() - self._row_top(index) >= _u(LINE_DOWN) - _u(9):
            return index, "line"
        return index, None

    def _factor_at(self, name: str, x: float) -> float:
        left, right = self._line_span()
        low, high = self._range(name)
        share = min(1.0, max(0.0, (x - left) / (right - left)))
        return round(low + share * (high - low), 2)

    def mousePressEvent(self, event):
        index, part = self._row_at(event.position())
        if part is None or event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        name = ROWS[index][0]
        if part == "value":
            self._open_editor(index)
        else:
            self._drag = (name, self._factor_at(name, event.position().x()))
            self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            name = self._drag[0]
            self._drag = (name, self._factor_at(name, event.position().x()))
            self.update()
            return
        _index, part = self._row_at(event.position())
        cursor = {"value": QtCore.Qt.CursorShape.IBeamCursor, "line": QtCore.Qt.CursorShape.PointingHandCursor}
        self.setCursor(cursor.get(part, QtCore.Qt.CursorShape.ArrowCursor))

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            super().mouseReleaseEvent(event)
            return
        name, factor = self._drag
        self._drag = None
        self._set(name, factor)

    def _set(self, name: str, factor: float):
        low, high = self._range(name)
        shape = body_size.clean_shape(dict(self.shape, **{name: min(high, max(low, factor))}))
        if shape != self.shape:
            self.shape = shape
            self.changed.emit(dict(self.shape))
        self.refresh_height()

    def _open_editor(self, index: int):
        self._close_editor(False)
        name = ROWS[index][0]
        editor = QtWidgets.QLineEdit(self)
        editor.setFont(self._font())
        editor.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        editor.setStyleSheet(
            "QLineEdit { background: rgba(30, 17, 10, 200); color: #e6cf9c; border: none;"
            " border-bottom: 1px solid #e6cf9c; selection-background-color: #8a6a35; }"
        )
        editor.setText(self._text(name).replace(" cm", ""))
        editor.selectAll()
        editor.setGeometry(self._value_rect(index).adjusted(0, 0, 0, _u(2)).toRect())
        editor.editingFinished.connect(lambda: self._close_editor(True))
        editor.installEventFilter(self)
        self._editor, self._editing = editor, name
        editor.show()
        editor.setFocus()
        self.update()

    def eventFilter(self, obj, event):
        if obj is self._editor and event.type() == QtCore.QEvent.Type.KeyPress \
                and event.key() == QtCore.Qt.Key.Key_Escape:
            self._close_editor(False)
            return True
        return super().eventFilter(obj, event)

    def type_value(self, name: str, text: str) -> None:
        number = read_number(text)
        if number is None:
            return
        if name == "height":
            self._height_typed(number)
        else:
            self._set(name, 1.0 + number)

    def _close_editor(self, keep: bool):
        editor, name = self._editor, self._editing
        if editor is None:
            return
        self._editor, self._editing = None, None
        text = editor.text()
        editor.hide()
        editor.deleteLater()
        self.update()
        if keep:
            self.type_value(name, text)

    def _height_typed(self, centimetres: float) -> None:
        height = self._measure() if self._measure is not None else None
        if not height or centimetres <= 0:
            return
        factor = self.shape.get("height", 1.0) * centimetres / (height * body_size.CM_PER_UNIT)
        self._set("height", factor)
