"""
The Creator's panels and menus: the rail's tab sparkles, icon and word tabs, the left menu's see-through back,
the Layers outliner, the item's title and tags, dividers, the game's menus and the Hide popup.
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from core.language import shown, tr
from gui.widgets.creator_motion import FadingCopy, MENU_IN, MENU_IN_ALPHA, Player, tinted, value
from gui.widgets.creator_pointer import follow
from gui.widgets.face_makeup_widgets import (
    DETAILS_ARROW,
    DETAILS_HEADING,
    DETAILS_SMOKE,
    DIVIDER_ROOM,
    _capped,
    _draw_details_heading,
    _draw_divider,
    _draw_fit,
    _draw_nine,
    _draw_toggle,
    _sprite,
    _vary,
    gu,
    scaled_style,
    tuned,
    ui_scale,
)


class _TabSparkles(QtWidgets.QWidget):
    """
    The warm dots drifting over the picked rail tab: the game's com_tab_left emitter (particle_button_choose_01.plist),
    turned a quarter with the rail, so they drift right to left. In the game's pixels, scaled to the rail.
    """

    LIMIT = 10
    LIFE, LIFE_SPREAD = 4.0, 1.0
    SPEED, SPEED_SPREAD = 20.0, 10.0
    SPREAD = 40.0
    SIZE, SIZE_SPREAD = 30.0, 15.0
    START = (0.984314, 0.886275, 0.639216)
    FINISH = (0.976471, 0.666667, 0.109804)
    GAME_TAB = 108.0

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground)
        self.level = 1.0  # how much they show, all together
        self._tints: list = []
        self._dots: list = []  # [x, y, age, life, speed, size, alpha] in game pixels about the tab's centre
        self._spawn = 0.0
        self._clock = QtCore.QElapsedTimer()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._tab = QtCore.QRect()
        self.hide()

    def set_texture(self, pixmap):
        """Tinted copies of the dot from the start colour to the finish colour (the game tints it as it ages)."""
        if pixmap is None or pixmap.isNull():
            self._tints = []
            return
        self._tints = []
        for step in range(8):
            t = step / 7
            colour = QtGui.QColor.fromRgbF(*(a + (b - a) * t for a, b in zip(self.START, self.FINISH)))
            self._tints.append(tinted(pixmap, colour))

    def place(self, tab: QtCore.QRect):
        """Cover the picked tab (and room to its left for the drifting dots); a new tab starts the dots afresh."""
        if not self._tints:
            self.hide()
            return
        scale = tab.width() / self.GAME_TAB
        room = int((self.SPREAD + self.SIZE) * scale) + 4
        rise = int((self.SPEED + self.SPEED_SPREAD) * (self.LIFE + self.LIFE_SPREAD) * scale)
        self.setGeometry(tab.adjusted(-room - rise, -room, room, room))
        if tab != self._tab:
            self._tab = QtCore.QRect(tab)
            self._dots = []
            self._spawn = 1.0  # the first dot right away
        self._clock.restart()
        self.show()
        self.raise_()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self):
        if not self.isVisible() or self.visibleRegion().isEmpty():
            return
        step = min(0.1, self._clock.restart() / 1000.0)
        for dot in self._dots:
            dot[2] += step
            dot[1] += dot[4] * step
        self._dots = [dot for dot in self._dots if dot[2] < dot[3]]
        self._spawn += step * self.LIMIT / self.LIFE  # cocos emits maxParticles / lifespan a second
        spread = _vary
        while self._spawn >= 1.0 and len(self._dots) < self.LIMIT:
            self._spawn -= 1.0
            self._dots.append(
                [
                    self.SPREAD * spread(),
                    self.SPREAD * spread(),
                    0.0,
                    max(0.1, self.LIFE + self.LIFE_SPREAD * spread()),
                    max(0.0, self.SPEED + self.SPEED_SPREAD * spread()),
                    max(0.0, self.SIZE + self.SIZE_SPREAD * spread()),
                    min(1.0, 1.0 + spread()),  # start alpha 1 ± 1, clamped as cocos does
                ]
            )
        self._spawn = min(self._spawn, 1.0)
        self.update()

    def paintEvent(self, _event):
        if not self._dots or not self._tints:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)  # additive, as the game
        scale = self._tab.width() / self.GAME_TAB
        centre = QtCore.QPointF(self._tab.center() - self.pos())
        for x, y, age, life, _speed, size, alpha in self._dots:
            t = age / life
            side = size * (1.0 - t) * scale
            if side < 0.5:
                continue
            painter.setOpacity((alpha + (1.0 - alpha) * t) * self.level)  # the alpha ends at the finish's 1
            tint = self._tints[min(len(self._tints) - 1, int(t * len(self._tints)))]
            point = centre + QtCore.QPointF(-y * scale, -x * scale)  # the node's up is the screen's left
            target = QtCore.QRectF(point.x() - side / 2, point.y() - side / 2, side, side)
            painter.drawPixmap(target, tint, QtCore.QRectF(tint.rect()))


class _MenuBack(QtWidgets.QWidget):
    """
    The game's dark, see-through picture behind a part of its left menu, over the 3D view. It follows the part, and
    clicks go through it to the view.
    """

    FOLLOWED = (QtCore.QEvent.Type.Move, QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.ShowToParent,
                QtCore.QEvent.Type.HideToParent)

    def __init__(self, sprites, part, parent, picture):
        super().__init__(parent)
        self.sprites, self.part = sprites, part
        self.name, self.middle, self.past, self.copies = picture
        self.opacity = 1.0
        self._drawn = None  # (the art, the widget's size, the pixel ratio, the finished picture)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        part.installEventFilter(self)
        self.rescale()

    def eventFilter(self, obj, event):
        if event.type() in self.FOLLOWED:
            self.rescale()
        return False

    def rescale(self):
        left, top, right, bottom = (round(units * ui_scale()) for units in self.past)
        self.setGeometry(self.part.geometry().adjusted(-left, -top, right, bottom))
        self.setVisible(not self.part.isHidden())

    def set_opacity(self, opacity: float):
        if opacity != self.opacity:
            self.opacity = opacity
            self.update()

    def _picture(self, art):
        kept, ratio = self._drawn, self.devicePixelRatioF()
        if kept is None or kept[0] is not art or kept[1:3] != (self.size(), ratio):
            scale = ui_scale()
            units = QtCore.QSize(max(1, round(self.width() / scale)), max(1, round(self.height() / scale)))
            stretched = _capped(art, units, self.middle)
            picture = QtGui.QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(picture)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            for opacity in self.copies:
                painter.setOpacity(opacity)
                painter.drawPixmap(QtCore.QRectF(self.rect()), stretched, QtCore.QRectF(stretched.rect()))
            painter.end()
            self._drawn = kept = (art, self.size(), ratio, picture)
        return kept[3]

    def paintEvent(self, _event):
        art = _sprite(self.sprites, self.name)
        painter = QtGui.QPainter(self)
        painter.setOpacity(self.opacity)
        if art is not None:
            painter.drawPixmap(0, 0, self._picture(art))
        else:
            painter.fillRect(self.part.geometry().translated(-self.pos()), QtGui.QColor(0, 0, 0, 175))
        painter.end()


class _SlotTabs(QtWidgets.QWidget):
    """
    The icon tabs over a paired list (glasses | earrings, scarf | brooch, ...): the chosen one bright on the game's
    gold glow, the other dimmed, a dotted divider between them and a fine line under the row.
    """

    currentChanged = QtCore.Signal(int)

    def __init__(self, sprites):
        super().__init__()
        self.sprites = sprites
        self.tabs: list[tuple[str, str | None]] = []
        self._current = 0
        self.rescale()
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def rescale(self):
        self.setFixedHeight(tuned(58))

    def addTab(self, label, sprite=None):
        self.tabs.append((label, sprite))
        self.update()

    def count(self):
        return len(self.tabs)

    def currentIndex(self):
        return self._current

    def setCurrentIndex(self, index):
        if index != self._current and 0 <= index < len(self.tabs):
            self._current = index
            self.update()
            self.currentChanged.emit(index)

    def tab_rect(self, index) -> QtCore.QRectF:
        width = self.width() / max(1, len(self.tabs))
        return QtCore.QRectF(index * width, 0, width, self.height() - 4)

    def mousePressEvent(self, event):
        for index in range(len(self.tabs)):
            if self.tab_rect(index).contains(event.position()):
                self.setCurrentIndex(index)
                return

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        line = _sprite(self.sprites, "pic_tongyong_xialafenxian")
        if line is not None:
            painter.drawPixmap(
                QtCore.QRectF(4, self.height() - 3, self.width() - 8, 1.5), line, QtCore.QRectF(line.rect())
            )
        glow = _sprite(self.sprites, "pic_zhuangrong_xuanzhong")
        divider = _sprite(self.sprites, "pic_zhuangrong_xian")
        for index, (label, sprite) in enumerate(self.tabs):
            rect = self.tab_rect(index)
            chosen = index == self._current
            if chosen and glow is not None:
                _draw_fit(painter, rect.adjusted(2, 4, -2, -2), glow)
            if index and divider is not None:
                painter.drawPixmap(
                    QtCore.QRectF(rect.left() - 3, rect.top() + 8, 6, rect.height() - 14),
                    divider,
                    QtCore.QRectF(divider.rect()),
                )
            icon = _sprite(self.sprites, sprite) if sprite else None
            painter.setOpacity(1.0 if chosen else 0.5)
            if icon is not None:
                _draw_fit(painter, QtCore.QRectF(rect.center().x() - 20, rect.center().y() - 20, 40, 40), icon)
            else:
                painter.setPen(QtGui.QColor("#e6cf9c"))
                painter.drawText(rect, int(QtCore.Qt.AlignmentFlag.AlignCenter), tr(label))
            painter.setOpacity(1.0)


class _WordTab(QtWidgets.QToolButton):
    """A tab with a word where _SlotTabs has an icon: bright on the game's gold glow when chosen, dimmed when not."""

    def __init__(self, sprites, text):
        super().__init__()
        self.sprites = sprites
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def rescale(self):
        self.updateGeometry()

    def sizeHint(self):
        words = self.fontMetrics().horizontalAdvance(self.text())
        return QtCore.QSize(max(tuned(96), words + tuned(34)), tuned(48))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        glow = _sprite(self.sprites, "pic_zhuangrong_xuanzhong")
        if self.isChecked() and glow is not None:
            _draw_fit(painter, rect, glow)
        painter.setOpacity(1.0 if self.isChecked() or self.underMouse() else 0.75)
        painter.setFont(self.font())
        painter.setPen(QtGui.QColor("#f6e6bd"))
        painter.drawText(rect, int(QtCore.Qt.AlignmentFlag.AlignCenter), self.text())
        painter.end()


class _WordTabBar(QtWidgets.QFrame):
    """
    The bar of _WordTabs, as _SlotTabs: the game's divider between them and its line under them, on its soft dark
    shape, as the 3D view behind may be bright.
    """

    def __init__(self, sprites):
        super().__init__()
        self.sprites = sprites
        self.row = QtWidgets.QHBoxLayout(self)
        self.row.setSpacing(0)
        self.rescale()

    def rescale(self):
        self.row.setContentsMargins(tuned(26), tuned(4), tuned(26), tuned(10))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        shape = _sprite(self.sprites, "pic_xianlu_heidi")
        if shape is not None:
            painter.drawPixmap(QtCore.QRectF(self.rect()), shape, QtCore.QRectF(shape.rect()))
        else:
            painter.fillRect(self.rect(), QtGui.QColor(29, 26, 23, 200))
        line = _sprite(self.sprites, "pic_tongyong_xialafenxian")
        if line is not None:
            edge = tuned(30)  # on the shape, which fades out at its edges
            place = QtCore.QRectF(edge, self.height() - tuned(21), self.width() - 2 * edge, 1.5)
            painter.drawPixmap(place, line, QtCore.QRectF(line.rect()))
        divider = _sprite(self.sprites, "pic_zhuangrong_xian")
        for tab in self.findChildren(_WordTab)[1:]:
            if divider is not None:
                place = QtCore.QRectF(tab.x() - 3, tab.y() + tuned(8), 6, tab.height() - tuned(14))
                painter.drawPixmap(place, divider, QtCore.QRectF(divider.rect()))
        painter.end()


class _DetailsSmoke(QtWidgets.QWidget):
    """
    The dark smoke behind the item's name and Layers: the game's own (com_details_right_main's img_bg), stretched by its
    slices.
    """

    SLICES = (192, 148, 340, 267)  # the part that stretches (capInsets): x, y, width, height
    PAST = (300, 243, 242)  # how far it reaches past the details' left, and over the window's top and right
    LOWEST, BELOW = 657, 260  # it ends as low as in the game, or this far below a longer list

    def __init__(self, sprites, parent=None):
        super().__init__(parent)
        self.sprites = sprites
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._drawn = None  # (the picture, the size, the scale, the smoke)

    def cover(self, left: int, bottom: int):
        """Behind details that start at left and end at bottom, up to the parent's top right corner."""
        x = max(0, left - gu(self.PAST[0]))
        self.setGeometry(x, 0, self.parentWidget().width() - x,
                         max(gu(self.LOWEST), bottom + gu(self.BELOW)))

    def paintEvent(self, _event):
        art = _sprite(self.sprites, DETAILS_SMOKE)
        if art is None:
            return
        key = (art, self.size(), ui_scale())
        if self._drawn is None or self._drawn[0] is not art or self._drawn[1:3] != key[1:]:
            smoke = QtGui.QPixmap(self.size())
            smoke.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(smoke)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            x, y, w, h = self.SLICES
            columns, rows = (0, x, x + w, art.width()), (0, y, y + h, art.height())
            right, top = self.width() + gu(self.PAST[2]), -gu(self.PAST[1])
            across = (0, gu(x), right - gu(art.width() - x - w), right)
            down = (top, top + gu(y), self.height() - gu(art.height() - y - h), self.height())
            for i in range(3):
                for j in range(3):
                    painter.drawPixmap(
                        QtCore.QRect(across[i], down[j], across[i + 1] - across[i], down[j + 1] - down[j]),
                        art,
                        QtCore.QRect(columns[i], rows[j], columns[i + 1] - columns[i], rows[j + 1] - rows[j]),
                    )
            painter.end()
            self._drawn = (*key, smoke)
        QtGui.QPainter(self).drawPixmap(0, 0, self._drawn[3])


class _DetailsHeading(QtWidgets.QAbstractButton):
    def __init__(self, sprites, fonts, text):
        super().__init__()
        self.sprites, self.fonts = sprites, fonts
        self.setText(text)
        self.setCheckable(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.rescale()

    def rescale(self):
        self.setFixedHeight(gu(DETAILS_HEADING))

    def sizeHint(self):
        return QtCore.QSize(gu(317), gu(DETAILS_HEADING))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setFont(self.font())
        _draw_details_heading(painter, QtCore.QRectF(self.rect()), self.sprites, self.fonts, self.text())
        painter.end()


class _DetailsArrow(QtWidgets.QAbstractButton):
    def __init__(self, sprites):
        super().__init__()
        self.sprites, self.opened = sprites, True
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.rescale()

    def rescale(self):
        self.setFixedHeight(gu(40))

    def sizeHint(self):
        return QtCore.QSize(gu(80), gu(40))

    def turn(self, opened: bool):
        self.opened = opened
        self.update()

    def paintEvent(self, _event):
        art = _sprite(self.sprites, DETAILS_ARROW)
        if art is None:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.rotate(-90 if self.opened else 90)
        side = gu(30)
        painter.drawPixmap(QtCore.QRectF(-side / 2, -side / 2, side, side), art, QtCore.QRectF(art.rect()))
        painter.end()


class _LayerPanel(QtWidgets.QFrame):
    """
    The character's pieces as a small outliner: groups (Face, Hair, Outfit...) and their meshes, each with the game's
    eye to hide or show it. Made of the parts of the game's item description; its arrow and its heading fold it away.
    """

    changed = QtCore.Signal()
    EYE = 1  # the eye column
    FORMATS = ("fbx", "pmx", "obj")  # a group's right-click menu (GLB: through the Scene Viewer)
    ALONE = {"Owl": "owl", "Pet": "pet"}  # groups also exported on their own, with their motion
    export_wanted = QtCore.Signal(list, str)  # a group's pieces that are not hidden, and the format
    alone_wanted = QtCore.Signal(str, str)  # "owl" / "pet", and "pmx" (its model alone) or "vmd" (its motion)
    PROPS = "Props"  # what the playing pose brings: the group, and each of its lines, exported on their own
    props_wanted = QtCore.Signal(list, str)  # the props that are not hidden, and "pmx" or "vmd"

    def __init__(self, sprites, parent=None, fonts=None):
        super().__init__(parent)
        self.setObjectName("creatorLayers")
        self.sprites = sprites
        self.hidden: set[str] = set()
        self._groups: list = []
        self._eyes = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.title = _DetailsHeading(sprites, fonts, tr("Layers"))
        self.title.setChecked(True)
        self.title.toggled.connect(self._fold)
        layout.addWidget(self.title)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(16)
        self.tree.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.tree.setIconSize(QtCore.QSize(20, 20))
        self.tree.setTextElideMode(QtCore.Qt.TextElideMode.ElideMiddle)  # keep the telling end (..._pijian)
        self.tree.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # the wheel scrolls
        self.tree.setAutoScroll(False)  # a click on an eye must not slide the list sideways
        self.tree.horizontalScrollBar().rangeChanged.connect(lambda *_: self.tree.horizontalScrollBar().setValue(0))
        self.tree.horizontalScrollBar().valueChanged.connect(
            lambda value: self.tree.horizontalScrollBar().setValue(0) if value else None
        )
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setMinimumSectionSize(1)  # the style's own would make the eyes' column half the panel
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.tree.header().setSectionResizeMode(self.EYE, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._group_menu)
        self.tree.viewport().installEventFilter(self)  # keeps the eyes on the right edge
        layout.addWidget(self.tree)
        self.arrow = _DetailsArrow(sprites)
        self.arrow.setAccessibleName(tr("Layers"))
        self.arrow.clicked.connect(self.title.toggle)
        layout.addWidget(self.arrow)
        self.rescale()
        self._fold(True)

    def rescale(self):
        self.setFixedWidth(gu(317))  # the game's details column
        self.title.rescale()
        self.arrow.rescale()
        self.tree.setIconSize(QtCore.QSize(tuned(20), tuned(20)))
        self.tree.header().resizeSection(self.EYE, tuned(30))
        self._fit_names()

    def _fit_names(self):
        self.tree.setColumnWidth(0, max(40, self.tree.viewport().width() - self.tree.columnWidth(self.EYE)))

    def eventFilter(self, obj, event):
        if obj is self.tree.viewport() and event.type() == QtCore.QEvent.Type.Resize:
            self._fit_names()
        return False

    def _fold(self, shown):
        self.tree.setVisible(shown)
        self.arrow.turn(shown)
        self.adjustSize()

    def _eye(self, shown: bool):
        """The game's eye, full for shown pieces, faded for hidden ones."""
        eye = _sprite(self.sprites, "pic_waiguan_yulan1")
        if eye is None:
            return QtGui.QIcon()
        if self._eyes is None or self._eyes[0] is not eye:
            faded = QtGui.QPixmap(eye.size())
            faded.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(faded)
            painter.setOpacity(0.22)
            painter.drawPixmap(0, 0, eye)
            painter.end()
            self._eyes = (eye, QtGui.QIcon(eye), QtGui.QIcon(faded))
        return self._eyes[1] if shown else self._eyes[2]

    def set_layers(self, groups):
        """groups: [(title, [piece name, ...])]; the tree is rebuilt only when the pieces change."""
        groups = [(tr(title), list(dict.fromkeys(names))) for title, names in groups if names]
        if groups == self._groups:
            return
        folded = {
            self.tree.topLevelItem(i).text(0)
            for i in range(self.tree.topLevelItemCount())
            if not self.tree.topLevelItem(i).isExpanded()
        }
        self._groups = groups
        self.tree.clear()
        keys = {tr(key): key for key in (*self.ALONE, self.PROPS)}
        for title, names in groups:
            top = QtWidgets.QTreeWidgetItem([title, ""])
            top.setData(0, QtCore.Qt.ItemDataRole.UserRole, keys.get(title, ""))
            for name in names:
                child = QtWidgets.QTreeWidgetItem([name, ""])
                child.setData(0, QtCore.Qt.ItemDataRole.UserRole, name)
                child.setToolTip(0, name)
                top.addChild(child)
            self.tree.addTopLevelItem(top)
            top.setExpanded(title not in folded)
        self.refresh()

    def refresh(self):
        """The eyes (and the dimmed names) for the current hidden set."""
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            any_shown = False
            for j in range(top.childCount()):
                child = top.child(j)
                shown = child.data(0, QtCore.Qt.ItemDataRole.UserRole) not in self.hidden
                any_shown |= shown
                child.setIcon(self.EYE, self._eye(shown))
                child.setForeground(0, QtGui.QColor("#e8cea5" if shown else "#6f6658"))
            top.setIcon(self.EYE, self._eye(any_shown))
            top.setForeground(0, QtGui.QColor("#ffb93b" if any_shown else "#6f6658"))

    @staticmethod
    def _names(item) -> list[str]:
        """The pieces of a group, or a piece's own name."""
        items = [item.child(j) for j in range(item.childCount())] or [item]
        return [one.data(0, QtCore.Qt.ItemDataRole.UserRole) for one in items]

    def _group_menu(self, place):
        """On a group's line, or a prop's: export that group (or prop) alone."""
        item = self.tree.itemAt(place)
        if item is None:
            return
        group = (item if item.childCount() else item.parent()).data(0, QtCore.Qt.ItemDataRole.UserRole) or ""
        props = group == self.PROPS
        if not item.childCount() and not props:
            return
        names = [name for name in self._names(item) if name not in self.hidden]
        menu = _GameMenu(self.sprites, "dropdown", self)
        menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        slot = self.ALONE.get(group)
        if slot or props:  # the model alone as PMX, its motion as VMD (they fit together), or both in one FBX
            for label, kind in (("Export as PMX", "pmx"), ("Export motion as VMD", "vmd")):
                action = menu.addAction(tr(label))
                if props:
                    action.setEnabled(bool(names))
                    action.triggered.connect(lambda _checked=False, kind=kind: self.props_wanted.emit(names, kind))
                else:
                    action.triggered.connect(lambda _checked=False, kind=kind: self.alone_wanted.emit(slot, kind))
        for fmt in ("fbx",) if slot or props else self.FORMATS:
            action = menu.addAction(tr("Export as {}").format(fmt.upper()))
            action.setEnabled(bool(names))  # all of it is hidden: there is nothing to export
            action.triggered.connect(lambda _checked=False, fmt=fmt: self.export_wanted.emit(names, fmt))
        menu.popup(self.tree.viewport().mapToGlobal(place))

    def _clicked(self, item, column):
        if column != self.EYE:
            return
        names = self._names(item)
        if all(name in self.hidden for name in names):
            self.hidden.difference_update(names)
        else:
            self.hidden.update(names)
        self.refresh()
        self.changed.emit()

    def sizeHint(self):
        return QtCore.QSize(self.width(), self.full_height(self.title.isChecked()))

    def full_height(self, unfolded: bool = True) -> int:
        """Its height with the list open (or folded), whichever it is now."""
        rows = self.tree.topLevelItemCount() + sum(
            self.tree.topLevelItem(i).childCount()
            for i in range(self.tree.topLevelItemCount())
            if self.tree.topLevelItem(i).isExpanded()
        )
        height = self.title.height() + self.arrow.height()
        if unfolded and rows:  # unfolded, even while the panel is hidden
            self.tree.ensurePolished()
            height += rows * self.tree.sizeHintForRow(0) + 2 * self.tree.frameWidth()
        return height


class _Tag(QtWidgets.QLabel):
    """One of the game's tag boxes under an item's name (pic_tongyong_biaoqian, stretched to the text)."""

    def __init__(self, text, sprites, font_family=None):
        super().__init__(text)
        self.sprites, self.font_family = sprites, font_family
        self.rescale()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def rescale(self):
        self.setStyleSheet(
            scaled_style("color: #f0e3c4; background: transparent; padding: 3px 14px 4px 14px; font-size: 17px;")
            + (f' font-family: "{self.font_family}";' if self.font_family else "")
        )

    def paintEvent(self, event):
        box = _sprite(self.sprites, "pic_tongyong_biaoqian")
        if box is not None:
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            _draw_nine(painter, QtCore.QRectF(self.rect()), box, 10)
            painter.end()
        super().paintEvent(event)


class _ItemTitle(QtWidgets.QWidget):
    """
    The picked item on the stage, as the game shows it: its name, the fine rule, its tags in boxes (wrapping like
    words), and a small line with the rarity and the file. fit(width) places everything and returns the height.
    """

    GAP = 10

    def __init__(self, sprites, fonts, parent=None):
        super().__init__(parent)
        self.sprites, self.fonts = sprites, fonts
        self.setObjectName("creatorItemTitle")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.name = QtWidgets.QLabel(self)
        self.name.setWordWrap(True)
        self.name.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        self.rescale()
        self.tags: list = []
        self._text = ""
        self._rule_y = None

    def rescale(self):
        fonts = self.fonts
        face = f'font-family: "{fonts["title"]}"; letter-spacing: 1px;' if fonts.get("title") else "font-weight: bold;"
        self.name.setStyleSheet(f"color: #e6cf9c; font-size: {tuned(30)}px; background: transparent; {face}")

    def text(self) -> str:
        return self._text

    def set_item(self, name: str, tags):
        self._text = name
        safe = name.replace("&", "&amp;").replace("<", "&lt;")
        # the title face has tall built-in line spacing: a two-line name is drawn tighter
        tight = "line-height:62%" if self.fonts.get("decorative") else "line-height:100%"  # see TITLE_FACE_FILE
        self.name.setText(f"<div style='{tight}'>{safe}</div>" if name else "")
        for tag in self.tags:
            tag.hide()
            tag.setParent(None)
            tag.deleteLater()
        self.tags = [_Tag(tag, self.sprites, self.fonts.get("body")) for tag in tags]
        for tag in self.tags:
            tag.setParent(self)
            tag.show()
        self.fit(self.width())

    def fit(self, width: int) -> int:
        """Place the name, rule and tags for this width; returns the height they need."""
        width = max(120, width)
        y = 0
        name_height = self.name.heightForWidth(width) if self._text else 0
        self.name.setGeometry(0, 0, width, max(0, name_height))
        y += name_height + 4
        self._rule_y = y
        y += 6 + self.GAP
        x, row_height = 0, 0
        for tag in self.tags:  # tags flow like words, onto more lines when needed
            hint = tag.sizeHint()
            tag_width = min(hint.width(), width)
            if x and x + tag_width > width:
                x, y = 0, y + row_height + 8
                row_height = 0
            tag.setGeometry(x, y, tag_width, hint.height())
            x += tag_width + 8
            row_height = max(row_height, hint.height())
        y += row_height + (self.GAP if self.tags else 0)
        self.update()
        return y

    def used_width(self, width: int) -> int:
        """The width the wrapped name and the tag rows actually take within `width` (their widest line)."""
        width = max(120, width)
        used = 0
        if self._text:
            self.name.ensurePolished()
            document = QtGui.QTextDocument()
            document.setDefaultFont(self.name.font())
            document.setDocumentMargin(0)
            document.setHtml(self.name.text())
            document.setTextWidth(width)
            used = int(document.idealWidth()) + 2
        x = row = 0
        for tag in self.tags:
            tag_width = min(tag.sizeHint().width(), width)
            if x and x + tag_width > width:
                x = 0
            x += tag_width
            row = max(row, x)
            x += 8
        return max(120, min(width, max(used, row)))

    def paintEvent(self, _event):
        line = _sprite(self.sprites, "pic_tongyong_xian")
        if line is not None and self._rule_y is not None and self._text:
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(QtCore.QRectF(0, self._rule_y, self.width(), 6), line, QtCore.QRectF(line.rect()))


class _Divider(QtWidgets.QWidget):
    """The game's ornament line (DIVIDER), between two parts of a panel."""

    def __init__(self, sprites):
        super().__init__()
        self.sprites = sprites
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.rescale()

    def rescale(self):
        self.setFixedHeight(tuned(DIVIDER_ROOM))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        _draw_divider(painter, QtCore.QRectF(self.rect()), self.sprites)
        painter.end()


class _GameMenu(QtWidgets.QMenu):
    """
    A menu in the game's dark box: "hide" as the Hide popup, with smaller lines (it has more of them), "dropdown" as
    the game's dropdown (com_dropdown_box_2, the tailor's share menu), lower lines too: words in the middle, a thin
    line between two. What can be on or off has the Hide popup's round box on the right, and its words on the left.
    """

    # The text, the round box and how far in the words start, in a window 860 px tall
    LOOKS = {"hide": (17, 26, 11), "dropdown": (18, 24, 18)}

    def __init__(self, sprites, look: str, parent=None, title: str = ""):
        super().__init__(title, parent)
        self.sprites, self.look = sprites, look
        self.setObjectName("creatorPopover")
        self.setProperty("look", look)
        self.setWindowFlag(QtCore.Qt.WindowType.FramelessWindowHint)
        self.setWindowFlag(QtCore.Qt.WindowType.NoDropShadowWindowHint)  # it would be square
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)

    def _draw_back(self, painter):
        art = _sprite(self.sprites, "pic_tongyong_xialadi")
        if art is None:
            painter.fillRect(self.rect(), QtGui.QColor(20, 18, 16, 235))
        else:
            _draw_nine(painter, QtCore.QRectF(self.rect()), art, 18)

    def _over_button(self):
        """A dropdown opens above the middle of its button, inside the window."""
        button = self.parentWidget()
        if self.look != "dropdown" or not isinstance(button, QtWidgets.QAbstractButton):
            return
        window = button.window()
        left, top = window.mapToGlobal(QtCore.QPoint(0, 0)).toTuple()
        x, y = button.mapToGlobal(QtCore.QPoint(button.width() // 2, 0)).toTuple()
        y -= self.height() + tuned(8)
        if y >= top:  # else where Qt put it
            self.move(max(left, min(x - self.width() // 2, left + window.width() - self.width())), y)

    # Qt's Windows 11 style gives menus a shadow, again with each new style sheet. It shows through this one, unevenly
    # as its lines are redrawn.
    def showEvent(self, event):
        self.setGraphicsEffect(None)
        self._over_button()
        super().showEvent(event)
        follow(self)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.StyleChange:
            self.setGraphicsEffect(None)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        self._draw_back(painter)
        text, side, start = (tuned(size) for size in self.LOOKS[self.look])
        font = QtGui.QFont(self.font())
        font.setPixelSize(text)
        painter.setFont(font)
        dropdown = self.look == "dropdown"
        shown = [action for action in self.actions() if not self.actionGeometry(action).isEmpty()]
        line = _sprite(self.sprites, "pic_tongyong_xialafenxian")
        for action in shown:
            rect = QtCore.QRectF(self.actionGeometry(action))
            if action.isSeparator():
                _draw_divider(painter, rect, self.sprites)
                continue
            picked = action is self.activeAction() and action.isEnabled()
            if dropdown and line is not None and action is not shown[-1]:
                wide = rect.width() * 0.78
                painter.drawPixmap(QtCore.QRectF(rect.center().x() - wide / 2, rect.bottom() - 1, wide, tuned(2)), line,
                                   QtCore.QRectF(line.rect()))
            painter.setOpacity(1.0 if action.isEnabled() else 0.4)
            painter.setPen(QtGui.QColor("#ffffff" if picked else "#e9d3a9" if dropdown else "#eadfc8"))
            middle = dropdown and not action.isCheckable()
            across = QtCore.Qt.AlignmentFlag.AlignHCenter if middle else QtCore.Qt.AlignmentFlag.AlignLeft
            painter.drawText(
                rect.adjusted(0 if middle else start, 0, 0, 0),
                int(QtCore.Qt.AlignmentFlag.AlignVCenter | across)
                | int(QtCore.Qt.TextFlag.TextHideMnemonic),
                action.text(),
            )
            mark = QtCore.QRectF(rect.right() - tuned(12) - side, rect.center().y() - side / 2, side, side)
            arrow = _sprite(self.sprites, "pic_wushihuzhu_shaixuan_jiantou")
            if action.isCheckable():
                _draw_toggle(painter, mark, self.sprites, action.isChecked())
            elif action.menu() is not None and arrow is not None:
                turned = QtGui.QTransform().rotate(90)  # towards its menu
                _draw_fit(painter, mark, arrow.transformed(turned, QtCore.Qt.TransformationMode.SmoothTransformation))
            painter.setOpacity(1.0)
        painter.end()


class _ToggleRow(QtWidgets.QAbstractButton):
    """A line of the game's Hide popup: the name, and its round box (gold tick when on) on the right."""

    def rescale(self):
        self.setFixedHeight(tuned(54))
        self.setMinimumWidth(tuned(240))

    def __init__(self, text, sprites):
        super().__init__()
        self.sprites = sprites
        self.setText(text)
        self.setCheckable(True)
        self.rescale()
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        middle = rect.center().y()
        box = QtCore.QRectF(rect.right() - tuned(46), middle - tuned(17), tuned(34), tuned(34))
        _draw_toggle(painter, box, self.sprites, self.isChecked())
        font = painter.font()
        font.setPixelSize(tuned(21))
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#ffffff" if self.underMouse() else "#eadfc8"))
        painter.drawText(
            QtCore.QRectF(14, 0, box.left() - 20, rect.height()),
            int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
            self.text(),
        )


class _HidePopup(QtWidgets.QFrame):
    """The game's eye-button popup: hide the hat or the scarf from the view (and the exports)."""

    toggled = QtCore.Signal(str, bool)

    def __init__(self, sprites, parent=None):
        super().__init__(parent, QtCore.Qt.WindowType.Popup | QtCore.Qt.WindowType.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.sprites = sprites
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(0)
        self.rows = {}
        for kind, label in (("hat", "Hide Hat"), ("scarf", "Hide Scarf")):
            row = _ToggleRow(tr(label), sprites)
            row.toggled.connect(lambda on, kind=kind: self.toggled.emit(kind, on))
            layout.addWidget(row)
            self.rows[kind] = row
        self.fade_in = Player(self, MENU_IN, lambda frame: self.setWindowOpacity(value(MENU_IN_ALPHA, frame)))
        self.leaving = FadingCopy(parent)

    def showEvent(self, event):
        super().showEvent(event)
        follow(self)

    def hideEvent(self, event):
        owner = self.parentWidget()
        self.fade_in.stop()
        if not event.spontaneous() and owner is not None and owner.isVisible():
            self.leaving.fade(self.grab(), self.geometry(), value(MENU_IN_ALPHA, self.fade_in.frame))
        super().hideEvent(event)

    def paintEvent(self, _event):
        frame = _sprite(self.sprites, "pic_tongyong_xialadi")
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        if frame is not None:
            _draw_nine(painter, QtCore.QRectF(self.rect()), frame, 18)
        else:
            painter.fillRect(self.rect(), QtGui.QColor(20, 18, 16, 235))

    def show_above(self, button):
        self.adjustSize()
        corner = button.mapToGlobal(QtCore.QPoint(button.width() // 2, 0))
        self.move(corner.x() - 40, corner.y() - self.height() - 8)
        self.leaving.hide()
        self.fade_in.play()
        self.show()
        for row in self.rows.values():
            row.update()
