"""
The Creator's search bar and Filter: the Filter button under the list, its Rarity / Trait checklists and their
rows, and the fading backdrop behind them.
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from core.language import tr
from gui.widgets.face_makeup_widgets import (
    FILTER_ARROW,
    FILTER_ARROW_OPEN,
    FILTER_ARROW_SHUT,
    FILTER_LIT,
    FILTER_TEXT,
    FILTER_TEXT_AT,
    FILTER_TEXT_COLOR,
    FILTER_TRAITS,
    FILTER_UNITS,
    RARITY_COLORS,
    RARITY_GEMS,
    RARITY_NAMES,
    RARITY_ROLE,
    ROW,
    TRAIT_ROLE,
    _draw_fit,
    _sprite,
    gu,
    tuned,
    ui_scale,
)


class _SearchBox(QtWidgets.QFrame):
    """The game's search bar: its bordered dark box with a line edit in it and a magnifier on the right."""

    def __init__(self, line_edit, sprites, parent=None):
        super().__init__(parent)
        self.sprites = sprites
        self.line_edit = line_edit
        QtWidgets.QHBoxLayout(self).addWidget(line_edit)
        line_edit.setFrame(False)
        self.rescale()

    def rescale(self):
        self.setFixedHeight(tuned(46))
        self.layout().setContentsMargins(tuned(14), tuned(4), tuned(44), tuned(4))
        self.line_edit.setStyleSheet(
            f"background: transparent; border: none; color: #eadfc8; font-size: {tuned(20)}px;"
        )

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = self.rect()
        box = _sprite(self.sprites, "pic_wskj_shurukuang")
        if box is not None:
            # three slices, so the corners keep their shape at any width
            edge = min(18, box.width() // 3)
            source_h = box.height()
            painter.drawPixmap(QtCore.QRectF(0, 0, edge, rect.height()), box, QtCore.QRectF(0, 0, edge, source_h))
            painter.drawPixmap(
                QtCore.QRectF(edge, 0, rect.width() - 2 * edge, rect.height()),
                box,
                QtCore.QRectF(edge, 0, box.width() - 2 * edge, source_h),
            )
            painter.drawPixmap(
                QtCore.QRectF(rect.width() - edge, 0, edge, rect.height()),
                box,
                QtCore.QRectF(box.width() - edge, 0, edge, source_h),
            )
        else:
            painter.setPen(QtGui.QPen(QtGui.QColor("#6b5838"), 1.2))
            painter.setBrush(QtGui.QColor(30, 27, 24))
            painter.drawRoundedRect(QtCore.QRectF(rect).adjusted(1, 1, -1, -1), 6, 6)
        glass = _sprite(self.sprites, "icon_zhiboxin_sousuo")
        if glass is not None:
            side = min(34.0, rect.height() - 8.0)
            _draw_fit(painter, QtCore.QRectF(rect.width() - side - 6, (rect.height() - side) / 2, side, side), glass)


class _FilterRow(QtWidgets.QAbstractButton):
    """One line of the Filter: the game's box (its gold tick in it when on), a rarity gem (if any) and the name."""

    def rescale(self):
        self.setFixedHeight(tuned(ROW))
        self.setMinimumWidth(tuned(120))

    def __init__(self, text, sprites, gem=None, color=None):
        super().__init__()
        self.sprites, self.gem, self.color = sprites, gem, color
        self.on = False
        self.setText(text)
        self.rescale()
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def sizeHint(self):
        return QtCore.QSize(180, ROW)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        middle = rect.center().y()
        scale = max(1.0, min(1.45, self.height() / ROW))  # taller rows (a tall window) get bigger marks and text
        glow = _sprite(self.sprites, "pic_tongyong_xialaxuanzhong01")
        if glow is not None and self.underMouse():
            painter.setOpacity(0.55)
            painter.drawPixmap(
                rect.adjusted(0, rect.height() * 0.15, 0, -rect.height() * 0.15), glow, QtCore.QRectF(glow.rect())
            )
            painter.setOpacity(1.0)
        side = 30 * scale
        box = QtCore.QRectF(10, middle - side / 2, side, side)
        tick = _sprite(self.sprites, "pic_ktjs_gou")
        frame = _sprite(self.sprites, "pic_duijiaoxiang_di1")
        if frame is not None:  # 48 x 36 in the game: wider than tall
            _draw_fit(painter, box.adjusted(-6, 0, 6, 0), frame)
        if self.on and tick is not None:
            _draw_fit(painter, box.adjusted(-2, -5, 6, 1), tick)
        x = box.right() + 14 * scale
        gem = _sprite(self.sprites, self.gem) if self.gem else None
        gem_side = 28 * scale
        if gem is not None:
            _draw_fit(painter, QtCore.QRectF(x, middle - gem_side / 2, gem_side, gem_side), gem)
            x += gem_side + 8
        elif self.gem:
            x += gem_side + 8  # keep the names lined up until the gems arrive
        font = painter.font()
        font.setPixelSize(int(18 * scale))
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#f3e6c6" if self.on else "#b8a988"))
        painter.drawText(
            QtCore.QRectF(x, 0, rect.width() - x - 4, rect.height()),
            int(
                QtCore.Qt.AlignmentFlag.AlignVCenter
                | QtCore.Qt.AlignmentFlag.AlignLeft
                | QtCore.Qt.TextFlag.TextWordWrap
            ),
            self.text(),
        )


class _FilterPanel(QtWidgets.QFrame):
    """
    The wardrobe's Filter: a Rarity and a Trait checklist: every line starts ticked; clicking a line
    ticks or unticks just that line; "All" ticks every line again (or unticks them all when they all are).
    """

    changed = QtCore.Signal()

    def __init__(self, sprites):
        super().__init__()
        self.setObjectName("creatorFilterPanel")
        self.columns = {}  # "rarity" / "trait" -> (heading, "All" row, {key: row})
        entries = {
            "rarity": [
                (number, RARITY_NAMES[number], RARITY_GEMS[number], RARITY_COLORS[number])
                for number in sorted(RARITY_NAMES)
            ],
            "trait": [(key, name, None, None) for key, name in FILTER_TRAITS],
        }
        for name, title in (("rarity", "Rarity"), ("trait", "Trait")):
            heading = QtWidgets.QLabel(tr(title))
            heading.setObjectName("creatorFilterHeading")
            heading.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            all_row = _FilterRow(tr("All"), sprites)
            all_row.clicked.connect(lambda _checked=False, name=name: self._pick(name, None))
            rows = {}
            for key, label, gem, color in entries[name]:
                row = _FilterRow(tr(label), sprites, gem, color)
                row.clicked.connect(lambda _checked=False, name=name, key=key: self._pick(name, key))
                rows[key] = row
            self.columns[name] = (heading, all_row, rows)
        self.selected = {name: set(rows) for name, (_heading, _all, rows) in self.columns.items()}
        self.grid = QtWidgets.QGridLayout(self)
        self.grid.setContentsMargins(16, 12, 16, 12)
        self.grid.setHorizontalSpacing(28)
        self.grid.setVerticalSpacing(2)
        self.sprites = sprites
        self.wide = None
        self.set_wide(False)
        self._show()

    def paintEvent(self, _event):
        """The game's fine rules under the headings and between the columns (the overlay draws the backdrop)."""
        line = _sprite(self.sprites, "pic_tongyong_xialafenxian")
        if line is None:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        for heading, _all, _rows in self.columns.values():
            g = heading.geometry()
            painter.drawPixmap(
                QtCore.QRectF(g.left() + 10, g.bottom() - 2, g.width() - 20, 1.5), line, QtCore.QRectF(line.rect())
            )
        if self.wide:
            first, second = (h.geometry() for h, _a, _r in self.columns.values())
            x = (first.right() + second.left()) / 2
            turned = line.transformed(QtGui.QTransform().rotate(90))
            bottom = max(r.geometry().bottom() for _h, _a, rows in self.columns.values() for r in rows.values())
            painter.drawPixmap(
                QtCore.QRectF(x - 0.75, first.top() + 6, 1.5, bottom - first.top()),
                turned,
                QtCore.QRectF(turned.rect()),
            )

    def set_wide(self, wide: bool):
        """Two columns side by side (the expanded list), or Rarity above Trait (the narrow one)."""
        if wide == self.wide:
            return
        self.wide = wide
        for row in range(self.grid.rowCount()):
            self.grid.setRowStretch(row, 0)
        line = 0
        for column, (heading, all_row, rows) in enumerate(self.columns.values()):
            col, top = (column, 0) if wide else (0, line)
            for offset, widget in enumerate([heading, all_row] + list(rows.values())):
                self.grid.addWidget(widget, top + offset, col)
            line = top + 2 + len(rows) + (0 if wide else 1)
        self.grid.setRowStretch(self.grid.rowCount(), 1)

    def set_row_height(self, height: int):
        """The lines' height (the game spreads them down the whole list)."""
        height = max(ROW, min(80, int(height)))
        for _heading, all_row, rows in self.columns.values():
            for row in [all_row] + list(rows.values()):
                if row.height() != height:
                    row.setFixedHeight(height)

    def _pick(self, name, key):
        everything = set(self.columns[name][2])
        chosen = self.selected[name]
        if key is None:
            chosen = set() if chosen == everything else everything
        else:
            chosen = chosen ^ {key}
        self.selected[name] = set(chosen)
        self._show()
        self.changed.emit()

    def _show(self):
        for name, (_heading, all_row, rows) in self.columns.items():
            everything = self.selected[name] == set(rows)
            all_row.on = everything
            all_row.update()
            for key, row in rows.items():
                row.on = key in self.selected[name]
                row.update()
        self._rarities = self.wanted("rarity")
        self._traits = self.wanted("trait")

    def wanted(self, name):
        """The keys picked in a column; None when it is on "All"."""
        rows = self.columns[name][2]
        return None if self.selected[name] == set(rows) else set(self.selected[name])

    def active(self) -> bool:
        return self._rarities is not None or self._traits is not None

    def reset(self):
        self.selected = {name: set(rows) for name, (_heading, _all, rows) in self.columns.items()}
        self._show()
        self.changed.emit()

    def passes(self, index) -> bool:
        """Whether a tile's item fits the picked rarities and traits (items without a rarity count as Basic)."""
        if self._rarities is not None and (index.data(RARITY_ROLE) or 1) not in self._rarities:
            return False
        if self._traits is not None:
            traits = index.data(TRAIT_ROLE) or ()
            if not (self._traits.intersection(traits) or (not traits and "none" in self._traits)):
                return False
        return True


class _FilterButton(QtWidgets.QToolButton):
    """The game's "Filter" under the list: its box, lit while it filters, and its arrow (up when open)."""

    def __init__(self, sprites):
        super().__init__()
        self.sprites = sprites
        self.active = False  # the lit box, while the Filter hides something
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)
        self.rescale()

    MARGIN = (19, 13)  # the clear border round the box, where its light spills, in game units

    def rescale(self):
        self.setFixedSize(*(gu(side) + 2 * gu(margin) for side, margin in zip(FILTER_UNITS, self.MARGIN)))

    def box(self) -> QtCore.QRectF:
        """The button's box, inside the clear border."""
        mx, my = gu(self.MARGIN[0]), gu(self.MARGIN[1])
        return QtCore.QRectF(self.rect()).adjusted(mx, my, -mx, -my)

    def hitButton(self, pos):
        return self.box().contains(QtCore.QPointF(pos))

    def paintEvent(self, event):
        frame, opened = self.box(), self.isChecked()
        unit = ui_scale()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        box = _sprite(self.sprites, "pic_haogandu_di04" if self.active else "pic_haogandu_di03")
        if box is not None:
            across, down = ((FILTER_LIT[i] - FILTER_UNITS[i]) / 2 * unit if self.active else 0 for i in range(2))
            painter.drawPixmap(frame.adjusted(-across, -down, across, down), box, QtCore.QRectF(box.rect()))
        arrow = _sprite(self.sprites, "btn_yeqian_qiehuan_jiantou 1")  # it points up
        if arrow is not None:
            right, down = FILTER_ARROW_OPEN if opened else FILTER_ARROW_SHUT
            width, height = (side * unit for side in FILTER_ARROW)
            painter.save()
            painter.translate(frame.left() + right * unit, frame.center().y() + down * unit)
            painter.rotate(0 if opened else 180)
            place = QtCore.QRectF(-width / 2, -height / 2, width, height)
            painter.drawPixmap(place, arrow, QtCore.QRectF(arrow.rect()))
            painter.restore()
        font = QtGui.QFont(self.font())
        font.setPixelSize(max(8, round(unit * FILTER_TEXT)))
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#ffffff" if self.underMouse() else FILTER_TEXT_COLOR))
        painter.drawText(
            frame.adjusted(unit * FILTER_TEXT_AT, 0, 0, 0),
            int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
            self.text(),
        )
        del event


class _Backdrop(QtWidgets.QWidget):
    """The game's Filter backdrop (ui\\_bigbg\\bg_huixiang_youdi): dark, fading out at the right edge."""

    def __init__(self, sprites, parent=None):
        super().__init__(parent)
        self.sprites = sprites

    def paintEvent(self, _event):
        backdrop = _sprite(self.sprites, "bg_huixiang_youdi")
        if backdrop is None:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        # its solid left part stretched, its fading right part kept at the right edge
        w, h = backdrop.width(), backdrop.height()
        split, fade = w * 0.55, min(200.0, self.width() * 0.4)
        solid_w = max(0.0, self.width() - fade)
        painter.drawPixmap(QtCore.QRectF(0, 0, solid_w, self.height()), backdrop, QtCore.QRectF(0, 0, split, h))
        painter.drawPixmap(
            QtCore.QRectF(solid_w, 0, fade, self.height()), backdrop, QtCore.QRectF(split, 0, w - split, h)
        )
