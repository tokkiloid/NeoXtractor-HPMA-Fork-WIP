"""
The Creator's item lists: the round tiles over a combo box's items (and the All tab's grid of everything), the
picked tiles' halo layer, the empty-list crest, drag scrolling and the game's list scroller.
"""

from __future__ import annotations

import functools

from PySide6 import QtCore, QtGui, QtWidgets

from core.language import current, shown, tr
from gui.widgets.creator_motion import HoverMotion, value
from gui.widgets.face_makeup_widgets import (
    BLANK_UNITS,
    CLICK_UNITS,
    DISC_UNITS,
    EMPTY_SPRITE,
    FACE_ITEM,
    HALO_UNITS,
    LOCAL_ROLE,
    PLAIN_DISC_UNITS,
    POP_LAST,
    POP_RISE,
    POP_STEP,
    POP_TIME,
    RARITY_ROLE,
    RARITY_SPRITES,
    SOURCE_ROLE,
    TAGS_ROLE,
    TICK_UNITS,
    TRAIT_ROLE,
    _draw_check,
    _draw_fit,
    _draw_halo,
    _draw_round,
    _draw_tick,
    _draw_tile_icon,
    _sprite,
    _tile_part,
    gu,
    tile_size,
    tuned,
)


class _RoundTileDelegate(QtWidgets.QStyledItemDelegate):
    """Round wardrobe tiles: the item icon in a disc; the worn one on the game's halo (drawn by the view) and tick."""

    def __init__(self, parent, sprites):
        super().__init__(parent)
        self.sprites = sprites

    def sizeHint(self, option, index):
        size = tile_size()
        return QtCore.QSize(size.width() - 2, size.height() - 2)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rarity = index.data(RARITY_ROLE)
        circle = _tile_part(option.rect, DISC_UNITS if rarity in RARITY_SPRITES else PLAIN_DISC_UNITS)
        view = self.parent()
        pop = view.pop(index.row()) if hasattr(view, "pop") else None
        if pop is not None:  # the list's opening pop-in: slide up into place and fade in
            below, opacity = pop
            if opacity <= 0.0:
                painter.restore()
                return
            painter.setOpacity(opacity)
            painter.translate(0.0, below * option.rect.height())
        selected = bool(option.state & QtWidgets.QStyle.StateFlag.State_Selected) or (
            hasattr(view, "is_chosen") and view.is_chosen(index)
        )
        hover = bool(option.state & QtWidgets.QStyle.StateFlag.State_MouseOver)
        # the game's tiles have no drawn ring: the disc art alone, the halo (painted by the view) when picked
        _draw_round(
            painter,
            circle,
            self.sprites,
            selected,
            hover,
            rarity,
            ring=_sprite(self.sprites, "pic_fushi_diban") is None,
        )
        none_item = (
            index.row() == 0
            and index.data(QtCore.Qt.ItemDataRole.UserRole) is None
            and not hasattr(self.parent(), "is_chosen")
        )
        face_item = hasattr(view, "is_face_item") and view.is_face_item(index)
        zoom = view.zoom(index.row()) if hasattr(view, "zoom") else 1.0
        if _draw_tile_icon(painter, option.rect, index, face_item, zoom):
            pass
        elif none_item and _sprite(self.sprites, "pic_chuangjue_wu") is not None:
            _draw_fit(painter, _tile_part(option.rect, BLANK_UNITS), self.sprites["pic_chuangjue_wu"])
        else:
            text = (index.data() or "").split("·")[0].strip()
            painter.setPen(QtGui.QColor("#cbb68e"))
            font = painter.font()
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
            painter.setFont(font)
            painter.drawText(
                _tile_part(option.rect, (94, 94, 0, 0)),
                QtCore.Qt.AlignmentFlag.AlignCenter | QtCore.Qt.TextFlag.TextWordWrap,
                text,
            )
        if selected and (_sprite(self.sprites, "pic_xuanzhong") is None or _sprite(self.sprites, "pic_gou") is None):
            _draw_check(painter, _tile_part(option.rect, TICK_UNITS).center())  # until the sprites arrive
        painter.restore()  # with the sprites, _HaloLayer draws the halo, the icon again and the tick above the tiles


class _EmptyNote(QtWidgets.QWidget):
    """The game's crest and a line under it, over a list whose search or Filter leaves nothing to show."""

    CREST = 361 * 0.7  # img_none's width; all in game units
    HEIGHT = 300  # the crest and two lines of text
    WIDTH = 300

    def __init__(self, sprites, parent):
        super().__init__(parent)
        self.sprites = sprites
        self.text = tr("Loading...")
        self.top = 0  # never above this (the first row, whose "None" tile always stays)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        parent.installEventFilter(self)
        self.hide()

    def place(self):
        """In the middle of the list area, as in the game, but below the first row."""
        area = self.parentWidget().rect()
        width, height = min(area.width() - gu(24), gu(self.WIDTH)), gu(self.HEIGHT)
        top = max(self.top, (area.height() - height) // 2)
        self.setGeometry((area.width() - width) // 2, top, width, height)
        self.raise_()

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QtCore.QEvent.Type.Resize and self.isVisible():
            self.place()
        return False

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        crest = _sprite(self.sprites, EMPTY_SPRITE)
        top = 0.0
        if crest is not None:
            width = min(self.width(), gu(self.CREST))
            height = width * crest.height() / crest.width()
            target = QtCore.QRectF((self.width() - width) / 2, 0, width, height)
            painter.drawPixmap(target, crest, QtCore.QRectF(crest.rect()))
            top = height + tuned(8)
        painter.setPen(QtGui.QColor("#cbb68e"))
        font = painter.font()
        font.setPixelSize(tuned(16))
        painter.setFont(font)
        painter.drawText(
            QtCore.QRectF(8, top, self.width() - 16, self.height() - top),
            int(
                QtCore.Qt.AlignmentFlag.AlignHCenter
                | QtCore.Qt.AlignmentFlag.AlignTop
                | QtCore.Qt.TextFlag.TextWordWrap
            ),
            self.text,
        )


class _HaloLayer(QtWidgets.QWidget):
    """
    A clear layer over a list page that draws the picked tiles' halo, icon and tick above the tiles, as
    the game does, free of the grids' own edges. It repaints only the halos' spots, the old ones included.
    """

    def __init__(self, host, sprites):
        super().__init__(host)
        self.sprites = sprites
        self.views: list = []
        self._last: list = []
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(host.rect())
        host.installEventFilter(self)
        self._clock = QtCore.QElapsedTimer()
        self._clock.start()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(120)  # only to follow the pick (and clear its old spot)
        self._timer.timeout.connect(self._turn)
        self._timer.start()
        self.raise_()
        self.show()

    @classmethod
    def of(cls, host, sprites):
        layer = getattr(host, "_halo_layer", None)
        if layer is None:
            layer = host._halo_layer = cls(host, sprites)
        return layer

    def add(self, view):
        if view not in self.views:
            self.views.append(view)
        self.raise_()

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QtCore.QEvent.Type.Resize:
            self.setGeometry(obj.rect())
            self.raise_()
        return False

    def picked(self) -> list:
        """(where it is on the page, its index, whether it is a face item, its icon's zoom) of each picked tile."""
        out = []
        for view in self.views:
            try:
                if not view.isVisible():
                    continue
                for rect, index, face_item in view.halo_rects():
                    top_left = view.viewport().mapTo(
                        self.parentWidget(), rect.topLeft()
                    )  # the page (the layer covers it)
                    out.append((QtCore.QRect(top_left, rect.size()), index, face_item, view.zoom(index.row())))
            except RuntimeError:  # a view already deleted
                continue
        return out

    def _spot(self, rect) -> QtCore.QRect:
        return _tile_part(rect, HALO_UNITS).adjusted(-4, -4, 4, 4).toAlignedRect()  # the tick lies inside it

    def _turn(self):
        if not self.isVisible() or self.visibleRegion().isEmpty():
            return
        spots = [self._spot(rect) for rect, *_rest in self.picked()]
        if spots == self._last:  # a still halo: repaint only when the pick moves
            return
        for spot in spots + [s for s in self._last if s not in spots]:
            self.update(spot)
        self._last = spots

    def redraw(self, view, rect):
        """A tile of the view has changed: draw it again, if it is a picked one."""
        self.update(self._spot(QtCore.QRect(view.viewport().mapTo(self.parentWidget(), rect.topLeft()), rect.size())))

    def paintEvent(self, _event):
        picked = self.picked()
        if not picked:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        seconds = self._clock.elapsed() / 1000.0
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        for rect, index, face_item, zoom in picked:
            _draw_halo(painter, rect, self.sprites, seconds)
            _draw_tile_icon(painter, rect, index, face_item, zoom)  # over its halo, as in the game
            _draw_tick(painter, rect, self.sprites)


class _Tiles(QtWidgets.QListView):
    """Round tiles over a combo box's own item list: clicking a tile picks that item."""

    item_filter = None  # index -> bool: the Filter's rarity / trait choice, or None
    pointed = None  # the row whose icon grows, while the mouse is on it
    halo_layer = None

    def _set_up_grid(self, sprites) -> None:
        """The game's tile grid: round tiles, wrapping, fixed size steps, no scroll bars (dragged instead)."""
        self.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.setMovement(QtWidgets.QListView.Movement.Static)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setGridSize(tile_size())
        self.setSpacing(0)
        self.setMouseTracking(True)
        self.setItemDelegate(_RoundTileDelegate(self, sprites))
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def __init__(self, combo: QtWidgets.QComboBox, sprites):
        super().__init__()
        self.combo = combo
        self._filter = ""
        self.setObjectName("creatorTiles")
        self.setModel(combo.model())
        self._set_up_grid(sprites)
        self.clicked.connect(lambda index: self.combo.setCurrentIndex(index.row()))
        combo.currentIndexChanged.connect(self._sync)
        model = combo.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset, model.layoutChanged):
            signal.connect(self._later)
        self._fit()
        self._start_halo(sprites)

    def _start_halo(self, sprites):
        self._zooms: dict[int, HoverMotion] = {}  # row: its icon's, while it is not at rest
        self.sprites = sprites
        QtCore.QTimer.singleShot(0, self._join_halo_layer)  # once the grid sits in its list page

    def _join_halo_layer(self):
        widget = self.parentWidget()
        while widget is not None and not isinstance(widget.parentWidget(), QtWidgets.QStackedWidget):
            widget = widget.parentWidget()
        if widget is not None:
            self.halo_layer = _HaloLayer.of(widget, self.sprites)
            self.halo_layer.add(self)

    def can_zoom(self, index) -> bool:
        """Whether its icon grows when pointed at: the game's smaller ones do, not the face's (nor the None tile)."""
        return index.data(QtCore.Qt.ItemDataRole.UserRole) is not None and not self.is_face_item(index)

    def zoom(self, row: int) -> float:
        """How much larger a tile's icon is now."""
        return self._zooms[row].scale() if row in self._zooms else 1.0

    def _row_at(self, point) -> int | None:
        """The tile to grow the icon of, with the mouse here: in its click area, once the list has popped in."""
        index = self.indexAt(point)
        if not index.isValid() or self.pop(index.row()) is not None or not self.can_zoom(index):
            return None
        area = _tile_part(self.visualRect(index), CLICK_UNITS)
        return index.row() if area.contains(QtCore.QPointF(point)) else None

    def _point_at(self, row: int | None):
        if row == self.pointed:
            return
        left, self.pointed = self.pointed, row
        if left in self._zooms:
            self._zooms[left].point(False)
        if row is not None:
            if row not in self._zooms:
                self._zooms[row] = HoverMotion(self, lambda: self._zoomed(row))
            self._zooms[row].point(True)

    def _zoomed(self, row):
        rect = self.visualRect(self.model().index(row, 0))
        self.viewport().update(rect)
        if self.halo_layer is not None and row in self.chosen_rows():
            self.halo_layer.redraw(self, rect)
        if row != self.pointed and row in self._zooms and not self._zooms[row].level:
            self._zooms.pop(row).deleteLater()

    def _clear_zooms(self):
        """Every icon at rest at once: the list is hidden, or its rows are not the same any more."""
        self.pointed, zooms = None, list(self._zooms.values())
        self._zooms.clear()
        for motion in zooms:
            motion.stop()
            motion.deleteLater()
        if zooms:
            self.viewport().update()

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QtCore.QEvent.Type.MouseMove:
            self._point_at(self._row_at(event.position().toPoint()))
        elif kind == QtCore.QEvent.Type.Leave:
            self._point_at(None)
        return super().viewportEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._clear_zooms()

    def chosen_rows(self) -> list[int]:
        row = self.combo.currentIndex()
        return [row] if row >= 0 and not self.isRowHidden(row) else []

    def play_pop(self):
        """Pop the shown tiles in one after another, as the game's lists do when they open."""
        rows = [row for row in range(self.model().rowCount()) if not self.isRowHidden(row)]
        self._pop_order = {row: min(n * POP_STEP, POP_LAST) for n, row in enumerate(rows)}
        self._pop_clock = QtCore.QElapsedTimer()
        self._pop_clock.start()
        if getattr(self, "_pop_timer", None) is None:
            self._pop_timer = QtCore.QTimer(self)
            self._pop_timer.setInterval(16)
            self._pop_timer.timeout.connect(self._pop_tick)
        self._pop_timer.start()
        self.viewport().update()

    def _pop_tick(self):
        if self._pop_clock.elapsed() / 1000.0 > POP_LAST + POP_TIME:
            self._pop_timer.stop()
            self._pop_order = {}
        self.viewport().update()

    def pop(self, row):
        """(distance below its place in tile heights, opacity) while the list pops in; None once settled."""
        delay = getattr(self, "_pop_order", {}).get(row)
        if delay is None:
            return None
        t = (self._pop_clock.elapsed() / 1000.0 - delay) / POP_TIME
        if t >= 1.0:
            return None
        if t <= 0.0:
            return POP_RISE, 0.0
        return POP_RISE * (1.0 - t) ** 3, t  # cubic ease-out for the slide, a linear fade

    def has_shown_items(self) -> bool:
        """Whether the search and Filter leave any real item (not the "None" tile) shown; stops at the first."""
        model = self.model()
        return any(
            not self.isRowHidden(row) and model.index(row, 0).data(QtCore.Qt.ItemDataRole.UserRole) is not None
            for row in range(model.rowCount())
        )

    def is_face_item(self, _index) -> bool:
        """Whether a tile is one of the face's, which the game gives a larger icon."""
        return bool(self.combo.property(FACE_ITEM))

    def halo_rects(self):
        """(rectangle, index, whether it is a face item) of each picked tile in view."""
        rects = []
        for row in self.chosen_rows():
            if self.pop(row) is not None:
                continue  # the halo comes back once its tile has popped in
            index = self.model().index(row, 0)
            rect = self.visualRect(index)
            if rect.isValid() and rect.intersects(self.viewport().rect()):
                rects.append((rect, index, self.is_face_item(index)))
        return rects

    def _later(self, *_args):
        """Refresh once for all the changes made together: a list being filled tells of every tile it gets."""
        if not getattr(self, "_refresh_queued", False):
            self._refresh_queued = True
            QtCore.QTimer.singleShot(0, self._refresh)

    def _refresh(self):
        self._refresh_queued = False
        self._clear_zooms()
        self.apply_filter(self._filter)
        self._sync()

    def _sync(self, *_args):
        row = self.combo.currentIndex()
        if row >= 0:
            self.setCurrentIndex(self.model().index(row, 0))
        else:
            self.clearSelection()

    def apply_filter(self, text: str):
        """Only the tiles whose name or file contains text and that pass the Filter ("None" always stays)."""
        self._filter = text.strip().lower()
        for row in range(self.model().rowCount()):
            self._filter_row(row)
        self._filtered()

    def _filter_row(self, row: int):
        index, passes = self.model().index(row, 0), self.item_filter
        # the "None" tile always stays; a list whose first tile is a real item (the faces) filters it too
        keep = row == 0 and getattr(self, "keep_first", True) and index.data(QtCore.Qt.ItemDataRole.UserRole) is None
        shown = keep or passes is None or passes(index)
        if shown and self._filter and not keep:
            words = (index.data(), index.data(LOCAL_ROLE), index.data(QtCore.Qt.ItemDataRole.UserRole))
            haystack = " ".join(str(word) for word in words if word).lower()  # found in either language
            shown = self._filter in haystack
        self.setRowHidden(row, not shown)

    def _filtered(self):
        self._fit()
        recheck = getattr(self.window(), "queue_empty_note", None)  # the crest follows a list that fills later
        if recheck is not None:
            recheck()

    def reflow(self):
        """Lay the tiles out again for the current width (after the list is expanded or folded back)."""
        self.doItemsLayout()
        self._fit()
        self.viewport().update()

    def _fit(self):
        shown = sum(1 for row in range(self.model().rowCount()) if not self.isRowHidden(row))
        tile = tile_size()
        columns = max(1, self.viewport().width() // tile.width()) if self.viewport().width() > 10 else 2
        rows = max(1, -(-shown // columns))
        self.setFixedHeight(rows * tile.height() + 4)

    def rescale(self):
        self.setGridSize(tile_size())
        self.reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def wheelEvent(self, event):
        event.ignore()  # the panel scrolls, not each grid


class _AllTiles(_Tiles):
    """
    Every wearable item in one grid, like the game's "All" tab: what is worn comes first (ringed, checked),
    then everything else in the categories' order. Clicking a tile wears it; clicking a worn one takes it off.
    """

    keep_first = False

    def __init__(self, sources, sprites):
        QtWidgets.QListView.__init__(self)
        self.sources = sources  # [(combo, can be taken off)]
        self.last_combo = None
        self._filter = ""
        self.setObjectName("creatorTiles")
        self.item_model = QtGui.QStandardItemModel(self)
        self.setModel(self.item_model)
        self._set_up_grid(sprites)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.clicked.connect(self._clicked)
        self._start_halo(sprites)
        self._pending = False
        self._all_changed = True  # the lists themselves changed: every tile is made again
        self._changed: set = set()  # (source number, row) of single tiles that did
        self._entries: list = []  # (source number, row, chosen) of each tile
        for number, (combo, _optional) in enumerate(sources):
            combo.currentIndexChanged.connect(self._queue)
            model = combo.model()
            for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset, model.layoutChanged):
                signal.connect(self.schedule)
            model.dataChanged.connect(functools.partial(self._tiles_changed, number))
        self.rebuild()

    def schedule(self, *_args):
        """Make every tile again, soon."""
        self._all_changed = True
        self._queue()

    def tiles_changed(self):
        """Single tiles of the lists got their pictures: those are shown, soon."""
        self._queue()

    def _tiles_changed(self, number, first, last, *_roles):
        self._changed.update((number, row) for row in range(first.row(), last.row() + 1))
        self._queue()

    def _queue(self, *_args):
        if not self._pending:
            self._pending = True
            QtCore.QTimer.singleShot(0, self._catch_up)

    def rebuild(self):
        self._all_changed = True
        self._catch_up()

    def _catch_up(self):
        """
        Show what the lists hold and what is worn now. Putting something on moves a few tiles: only those are made
        again, unless the lists themselves changed.
        """
        self._pending = False
        everything, self._all_changed = self._all_changed, False
        changed, self._changed = self._changed, set()
        worn, rest = [], []
        for number, (combo, _optional) in enumerate(self.sources):
            current = combo.currentIndex()
            for row in range(combo.count()):
                if combo.itemData(row) is None:
                    continue  # the "None" tiles stay on their own pages
                (worn if row == current else rest).append((number, row, row == current))
        # Filled through the model's own indexes, never Python-made QStandardItems: those stay registered with
        # PySide after clear() frees them, and an event Qt later puts at the same address arrives as a stale
        # QStandardItem (that crashed the app on face changes, which rebuild this grid)
        model = self.item_model
        entries, before = worn + rest, self._entries
        self._entries = entries
        self._worn_rows = len(worn)  # the chosen tiles come first (chosen_rows, asked several times a second)
        if everything or len(entries) != len(before):
            model.clear()
            model.setColumnCount(1)
            model.setRowCount(len(entries))
            for position in range(len(entries)):
                self._fill(position)
            self.apply_filter(self._filter)
            return
        kept = set(entries)
        for position in [at for at, entry in enumerate(before) if entry not in kept][::-1]:
            model.removeRow(position)
        before = [entry for entry in before if entry in kept]
        for position, entry in enumerate(entries):  # both in the same order, but for the tiles missing here
            new = position >= len(before) or before[position] != entry
            if new:
                model.insertRow(position)
                before.insert(position, entry)
            if new or entry[:2] in changed:
                self._fill(position)
                self._filter_row(position)
        self._filtered()

    def _fill(self, position: int):
        """What the tile at a place in the grid shows and stands for, from its own list."""
        number, row, _chosen = entry = self._entries[position]
        model, combo = self.item_model, self.sources[number][0]
        index, data = model.index(position, 0), combo.itemData(row)
        model.setData(index, combo.itemText(row), QtCore.Qt.ItemDataRole.DisplayRole)
        model.setData(index, combo.itemData(row, LOCAL_ROLE), LOCAL_ROLE)
        icon = combo.itemIcon(row)
        if not icon.isNull():
            model.setData(index, icon, QtCore.Qt.ItemDataRole.DecorationRole)
        model.setData(index, data if isinstance(data, str) else str(data), QtCore.Qt.ItemDataRole.UserRole)
        model.setData(index, entry, SOURCE_ROLE)
        model.setData(index, combo.itemData(row, RARITY_ROLE), RARITY_ROLE)
        model.setData(index, combo.itemData(row, TRAIT_ROLE), TRAIT_ROLE)
        model.setData(index, combo.itemData(row, TAGS_ROLE), TAGS_ROLE)

    def is_chosen(self, index) -> bool:
        source = index.data(SOURCE_ROLE)
        return bool(source and source[2])

    def can_zoom(self, _index) -> bool:
        return False  # nothing grows in All

    def is_face_item(self, index) -> bool:
        source = index.data(SOURCE_ROLE)
        return bool(source and self.sources[source[0]][0].property(FACE_ITEM))

    def chosen_rows(self) -> list[int]:
        worn = min(getattr(self, "_worn_rows", 0), self.item_model.rowCount())
        return [row for row in range(worn) if not self.isRowHidden(row)]

    def _clicked(self, index):
        source = index.data(SOURCE_ROLE)
        if not source:
            return
        number, row, chosen = source
        combo, optional = self.sources[number]
        self.last_combo = combo  # the stage title names what was picked last here
        if chosen:
            if optional and combo.count() and combo.itemData(0) is None:
                combo.setCurrentIndex(0)  # take it off
        else:
            combo.setCurrentIndex(row)

    def _sync(self, *_args):
        pass

    def _refresh(self):
        self.rebuild()


class _DragScroll(QtCore.QObject):
    """
    Scrolls a scroll area by dragging anywhere in it, tiles included, like the game's lists: a press that moves more
    than a few pixels is a drag and its release no click. The wheel keeps working through the area itself.
    """

    THRESHOLD = 6

    def __init__(self, area: QtWidgets.QAbstractScrollArea):
        super().__init__(area)
        self.area = area
        self._start = None
        self._value = 0
        self._dragging = False
        self.watch(area.viewport())

    def watch(self, widget):
        widget.removeEventFilter(self)  # once per widget, however often it is asked
        widget.installEventFilter(self)

    def watch_children(self):
        """Every item view and button inside the area (they get the mouse before the area does)."""
        for view in self.area.findChildren(QtWidgets.QAbstractScrollArea):
            if view is not self.area:
                self.watch(view.viewport())
        for button in self.area.findChildren(QtWidgets.QAbstractButton):
            self.watch(button)

    def eventFilter(self, obj, event):
        kind = event.type()
        try:
            bar = self.area.verticalScrollBar()
        except RuntimeError:  # the list is gone (window closing)
            return False
        if kind == QtCore.QEvent.Type.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().y()
            self._value = bar.value()
            self._dragging = False
        elif (
            kind == QtCore.QEvent.Type.MouseMove
            and self._start is not None
            and event.buttons() & QtCore.Qt.MouseButton.LeftButton
        ):
            moved = event.globalPosition().y() - self._start
            if not self._dragging and abs(moved) > self.THRESHOLD and bar.maximum() > 0:
                self._dragging = True
                self.area.viewport().setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
            if self._dragging:
                bar.setValue(int(self._value - moved))
                return True
        elif kind == QtCore.QEvent.Type.MouseButtonRelease and event.button() == QtCore.Qt.MouseButton.LeftButton:
            dragged = self._dragging
            self._start, self._dragging = None, False
            if dragged:
                self.area.viewport().unsetCursor()
                if isinstance(obj, QtWidgets.QAbstractButton):
                    obj.setDown(False)
                view = obj.parent()
                if hasattr(view, "_sync"):
                    view._sync()  # put the selection back on the worn item
                return True  # the end of a drag is not a click on a tile
        return False


class _ScrollMarker(QtWidgets.QWidget):
    """
    The game's list scroller: its thin gold line with the compass knob, shown while the list scrolls and a moment
    after. The knob can be dragged, a click on the line jumps there; faded out it is hidden and never covers tiles.
    """

    WIDTH = 40

    def __init__(self, area: QtWidgets.QAbstractScrollArea, sprites, parent):
        super().__init__(parent)
        self.area, self.sprites = area, sprites
        self._line_of = self._knob_of = None  # the sprites last turned: _turned reads them by name
        self._grab = None  # where on the knob the drag took hold, while dragging
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.opacity = QtWidgets.QGraphicsOpacityEffect(self)
        self.opacity.setOpacity(0.0)
        self.setGraphicsEffect(self.opacity)
        self.fade = QtCore.QPropertyAnimation(self.opacity, b"opacity", self)
        self.fade.setDuration(450)
        self.rest = QtCore.QTimer(self)
        self.rest.setSingleShot(True)
        self.rest.setInterval(1400)
        self.rest.timeout.connect(self._rest_over)
        self.fade.finished.connect(lambda: self.hide() if self.opacity.opacity() <= 0.01 else None)
        area.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.hide()

    def _fade_to(self, value):
        self.fade.stop()
        self.fade.setStartValue(self.opacity.opacity())
        self.fade.setEndValue(value)
        self.fade.start()

    def place(self):
        rect = self.area.geometry()
        self.setGeometry(rect.right() - self.WIDTH + 6, rect.top(), self.WIDTH, rect.height())
        self.raise_()

    def _scrolled(self, *_args):
        if self.area.verticalScrollBar().maximum() <= 0 or not self.area.isVisible():
            return
        self.place()
        self.show()
        if self.opacity.opacity() < 1.0 and self.fade.endValue() != 1.0:
            self._fade_to(1.0)
        self.rest.start()
        self.update()

    def _rest_over(self):
        if self._grab is None and not self.underMouse():  # kept while held or hovered
            self._fade_to(0.0)

    def _knob_span(self):
        """(knob height, the height the knob travels over) in this widget."""
        knob = self._turned("pro_huixiang_line2_huang", "_knob")
        knob_h = self.width() * knob.height() / max(1, knob.width()) if knob is not None else self.width()
        return knob_h, max(1.0, self.height() - knob_h)

    def _scroll_to(self, knob_top):
        bar = self.area.verticalScrollBar()
        _knob_h, travel = self._knob_span()
        bar.setValue(round(max(0.0, min(1.0, knob_top / travel)) * bar.maximum()))

    def mousePressEvent(self, event):
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        bar = self.area.verticalScrollBar()
        knob_h, travel = self._knob_span()
        top = (bar.value() / bar.maximum() if bar.maximum() > 0 else 0.0) * travel
        y = event.position().y()
        if not top <= y <= top + knob_h:  # on the line: the knob jumps there first
            top = y - knob_h / 2
            self._scroll_to(top)
        self._grab = y - top
        self.rest.stop()

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            self._scroll_to(event.position().y() - self._grab)

    def mouseReleaseEvent(self, _event):
        self._grab = None
        self.rest.start()

    def leaveEvent(self, _event):
        if self._grab is None:
            self.rest.start()

    def _turned(self, name, attr):
        sprite = _sprite(self.sprites, name)
        if sprite is None:
            return None
        if getattr(self, attr + "_of") is not sprite:  # stored lying down: stand it up once
            setattr(self, attr, sprite.transformed(QtGui.QTransform().rotate(90)))
            setattr(self, attr + "_of", sprite)
        return getattr(self, attr)

    def paintEvent(self, _event):
        line = self._turned("pro_huixiang_line_huang", "_line")
        knob = self._turned("pro_huixiang_line2_huang", "_knob")
        if line is None or knob is None:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(self.rect())
        painter.drawPixmap(rect, line, QtCore.QRectF(line.rect()))
        bar = self.area.verticalScrollBar()
        knob_w = rect.width()
        knob_h = knob_w * knob.height() / max(1, knob.width())
        share = bar.value() / bar.maximum() if bar.maximum() > 0 else 0.0
        top = share * (rect.height() - knob_h)
        painter.drawPixmap(QtCore.QRectF(0, top, knob_w, knob_h), knob, QtCore.QRectF(knob.rect()))
