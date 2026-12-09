"""
The game's mouse pointer over the Main Character Creator: its animated wand, and the quill over text boxes, read from
the game's own cursor files (res/cursor). Their names tell what each is for. It also tells of each click, for the glow.
"""

from __future__ import annotations

import os
import struct

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from core.logger import get_logger

IDLE, CLICK, TEXT = "idle", "click", "text"
FILES = {  # pc_normal_hover.ani, the wand with a glowing circle, is not used in the wardrobe
    IDLE: "pc_loop_normal.ani",
    CLICK: "pc_click_normal.ani",  # once, as the mouse is pressed
    TEXT: "pc_edit_input.ani",
}
LARGEST = 256  # pixels: a cursor file's limit
TICK = 33  # milliseconds: the files' own rate, 30 frames a second


# -- the files


def _chunks(data: bytes, at: int, end: int):
    """(name, where it starts, length) of each RIFF chunk."""
    while at + 8 <= end:
        size = struct.unpack_from("<I", data, at + 4)[0]
        if at + 8 + size > end:
            raise ValueError("a chunk is cut off")
        yield data[at : at + 4], at + 8, size
        at += 8 + size + (size & 1)


def _picture(data: bytes) -> tuple[QtGui.QImage, QtCore.QPoint]:
    """The first picture of a .cur (32 bits, as all the game's are) and its click point."""
    _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind not in (1, 2) or not count:
        raise ValueError("not a cursor")
    _size, x, y, _length, at = struct.unpack_from("<IHHII", data, 6)
    head, width, height, _planes, bits, packing = struct.unpack_from("<IiiHHI", data, at)
    height //= 2  # the mask comes after the picture
    if bits != 32 or packing or not (0 < width <= LARGEST and 0 < height <= LARGEST):
        raise ValueError(f"a {width} x {height} cursor of {bits} bits")
    pixels = np.frombuffer(data, np.uint8, width * height * 4, at + head).reshape(height, width, 4)
    rows = pixels[::-1].tobytes()  # stored from the bottom up, as blue, green, red and alpha
    image = QtGui.QImage(rows, width, height, width * 4, QtGui.QImage.Format.Format_ARGB32).copy()
    return image, QtCore.QPoint(x, y)


def read_ani(data: bytes) -> list[tuple[QtGui.QImage, QtCore.QPoint, float]]:
    """An animated cursor's steps: (picture, click point, seconds). ValueError or struct.error when it is broken."""
    if data[:4] != b"RIFF" or data[8:12] != b"ACON":
        raise ValueError("not an animated cursor")
    frames, rates, order, rate = [], (), (), 0
    for name, at, size in _chunks(data, 12, len(data)):
        if name == b"anih":
            rate = struct.unpack_from("<9I", data, at)[7]
        elif name == b"rate":
            rates = struct.unpack_from(f"<{size // 4}I", data, at)
        elif name == b"seq ":
            order = struct.unpack_from(f"<{size // 4}I", data, at)
        elif name == b"LIST" and data[at : at + 4] == b"fram":
            icons = [data[a : a + s] for kind, a, s in _chunks(data, at + 4, at + size) if kind == b"icon"]
            frames = [_picture(icon) for icon in icons]
    steps = []
    for number, frame in enumerate(order or range(len(frames))):
        if frame >= len(frames):
            raise ValueError("a frame is missing")
        lasts = rates[number] if number < len(rates) else rate
        steps.append((*frames[frame], max(1, lasts) / 60))  # rates are in sixtieths of a second
    if not steps:
        raise ValueError("no frames")
    return steps


def load_pointers(game) -> dict[str, list]:
    """{what it is for: its steps} of the game's pointers, or {} when any is missing: then Windows' own stays."""
    from core.npk.stage_export import game_layers

    folders = [os.path.join(str(layer), "res", "cursor") for layer in game_layers(game)]
    pointers = {}
    for use, name in FILES.items():
        path = next((os.path.join(f, name) for f in folders if os.path.isfile(os.path.join(f, name))), None)
        if path is None:
            get_logger().info("The game's pointer is not there: %s", name)
            return {}
        with open(path, "rb") as stream:
            pointers[use] = read_ani(stream.read())
    return pointers


def load_pointers_worker(game, signals) -> None:
    """On a thread: emits the pointers (none when they can't be read)."""
    try:
        pointers = load_pointers(game)
    except Exception:
        get_logger().exception("Could not read the game's pointers")
        pointers = {}
    try:
        signals.pointers.emit(pointers)
    except RuntimeError:  # the window closed meanwhile
        pass


# -- the pointer


def use_over(widget) -> str:
    """Which pointer there is over a widget: the quill where text can be typed, else the wand."""
    typed = isinstance(widget, QtWidgets.QLineEdit) and widget.isEnabled() and not widget.isReadOnly()
    return TEXT if typed else IDLE


def follow(popup) -> None:
    """A Creator's popup has been shown: its pointer is over it too, and clicks there glow."""
    owner = popup.parentWidget()
    while owner is not None and getattr(owner, "game_pointer", None) is None:
        owner = owner.parentWidget()
    if owner is not None:
        owner.game_pointer.watch(popup)


class GamePointer(QtCore.QObject):
    """
    Shows the game's pointer while the mouse is over the Creator or one of its popups. It is the app's override
    cursor only meanwhile, so that it goes before the parts' own cursors and the rest of the app keeps its own.
    It hears from the windows, not from each widget in them, and does nothing while the mouse is elsewhere.
    """

    clicked = QtCore.Signal(QtCore.QPoint)  # pressed, here on the screen
    _shown: GamePointer | None = None  # the one that has the override cursor

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.use = IDLE
        self._steps: dict[str, list] = {}  # use: [(pixmap, click point, seconds)]
        self._cursors: dict = {}  # (use, step): its cursor, for one pixel ratio
        self._ratio = 0.0
        self._step = None  # the (use, step) shown
        self._pressed = False  # the click's pointer is playing
        self._clock = QtCore.QElapsedTimer()  # since the use changed
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self._timer.setInterval(TICK)
        self._timer.timeout.connect(self._tick)
        window.installEventFilter(self)
        self.watch(window)

    def set_pointers(self, pointers: dict[str, list]):
        """What load_pointers found."""
        self.stop()
        self._cursors.clear()
        self._steps = {
            use: [(QtGui.QPixmap.fromImage(image), point, seconds) for image, point, seconds in steps]
            for use, steps in pointers.items()
        }
        if self._steps.get(IDLE):  # the resting wand keeps still, as in the game (its file sways it, which shook)
            self._steps[IDLE] = self._steps[IDLE][:1]
        self.start()

    def watch(self, widget):
        """Hear the mouse in the widget's window (Qt makes a new one when the window gets its 3D view)."""
        handle = widget.windowHandle()
        if handle is not None:
            handle.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        kinds = QtCore.QEvent.Type
        if obj is self.window:
            if kind in (kinds.Show, kinds.WinIdChange):
                QtCore.QTimer.singleShot(0, self, lambda: self.watch(self.window))
            elif kind == kinds.Hide:
                self.stop()
        elif kind in (kinds.Enter, kinds.MouseMove):
            if not self._timer.isActive():
                self.start()
        elif kind == kinds.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._pressed = True
            self._set_use(CLICK)
            self.start()
            self.clicked.emit(event.globalPosition().toPoint())
        return False

    def _is_over(self, widget) -> bool:
        """Whether a widget (None: not the app's) is in the Creator or a popup of its own, not in a message."""
        if widget is None:
            return False
        top = widget.window()
        if top is self.window:
            return True
        popup = top.windowType() == QtCore.Qt.WindowType.Popup
        while popup and top is not None and top is not self.window:
            top = top.parentWidget()
        return popup and top is not None

    def start(self):
        if self._steps and self.window.isVisible():
            self._tick()

    def stop(self):
        """Give the app its own cursor back."""
        self._timer.stop()
        self._pressed = False
        self._step = None
        if GamePointer._shown is self:
            GamePointer._shown = None
            QtWidgets.QApplication.restoreOverrideCursor()

    def _set_use(self, use):
        self.use = use
        self._clock.restart()

    def _tick(self):
        widget = QtWidgets.QApplication.widgetAt(QtGui.QCursor.pos())
        if not self._is_over(widget):  # also in a drag: Qt can miss its end, and the pointer would stay
            self.stop()
            return
        if self._pressed and self._clock.elapsed() / 1000 >= sum(step[2] for step in self._steps[CLICK]):
            self._pressed = False
        if not self._pressed:
            use = use_over(widget)
            if use != self.use or not self._clock.isValid():
                self._set_use(use)
        self._show()
        if not self._timer.isActive():
            self._timer.start()

    def _show(self):
        steps = self._steps[self.use]
        now = self._clock.elapsed() / 1000 % sum(step[2] for step in steps)
        number = 0
        while number < len(steps) - 1 and now >= steps[number][2]:
            now -= steps[number][2]
            number += 1
        if GamePointer._shown is self and self._step == (self.use, number) and self._ratio == self._screen_ratio():
            return
        cursor = self._cursor(number)
        self._step = (self.use, number)
        if GamePointer._shown is self:
            QtWidgets.QApplication.changeOverrideCursor(cursor)
            return
        if GamePointer._shown is not None:
            GamePointer._shown.stop()
        GamePointer._shown = self
        QtWidgets.QApplication.setOverrideCursor(cursor)

    def _screen_ratio(self) -> float:
        return self.window.devicePixelRatioF()

    def _cursor(self, number) -> QtGui.QCursor:
        """A step's cursor, at the files' own size in the screen's pixels, as the game shows it."""
        ratio = self._screen_ratio()
        if ratio != self._ratio:
            self._cursors.clear()
            self._ratio = ratio
        key = (self.use, number)
        if key not in self._cursors:
            pixmap, point, _seconds = self._steps[self.use][number]
            if ratio != 1:
                pixmap = QtGui.QPixmap(pixmap)
                pixmap.setDevicePixelRatio(ratio)
            self._cursors[key] = QtGui.QCursor(pixmap, round(point.x() / ratio), round(point.y() / ratio))
        return self._cursors[key]
