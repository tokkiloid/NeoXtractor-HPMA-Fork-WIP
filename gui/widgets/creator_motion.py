"""
The Main Character Creator's game animations: the wardrobe's keyframes (60 frames a second, with their own easing)
and what plays them. Parts fade with Qt's opacity effect, only while they need it; the 3D view never does.
"""

from __future__ import annotations

import math
import threading

from PySide6 import QtCore, QtGui, QtWidgets

FPS = 60.0
LONGEST_STEP = 4.0  # frames: after the window was held up, an animation goes on from where it was

EASES = {
    "linear": lambda t: t,
    "quad out": lambda t: 1 - (1 - t) ** 2,
    "cubic out": lambda t: 1 - (1 - t) ** 3,
    "sine out": lambda t: math.sin(math.pi * t / 2),
    "sine in out": lambda t: (1 - math.cos(math.pi * t)) / 2,
}

# Keyframes: (frame, value, the easing from here to the next one). Places are in game units from where a part ends
# up, right and up.
# b_storeroom_wardrobe_panel's "in" (frames 10-30; all of these are done by 25): tab_panel, clothe_list and
# left_panel's node_btn_group
ENTRANCE = (10, 25)
RAIL_X = ((10, -80, "cubic out"), (16, -13.99, "linear"), (24, 0, "linear"))
RAIL_ALPHA = ((10, 0, "linear"), (16, 1, "linear"))
LIST_X = ((10, -27, "sine in out"), (25, 0, "linear"))
LIST_ALPHA = ((10, 0, "linear"), (18, 1, "linear"))
BUTTONS_X = ((10, -18, "sine in out"), (15, -13.5, "linear"), (25, 0, "linear"))
BUTTONS_UP = ((10, 0, "sine in out"), (15, 1.75, "linear"), (25, 0, "linear"))
BUTTONS_ALPHA = ((15, 0, "linear"), (25, 1, "linear"))
# Its "out" (frames 325-340; all of these are done by 337). The buttons' own track starts it 147 units from where they
# are, at a place left over from another layout: only how far it moves from there is used.
DEPARTURE = (325, 337)
RAIL_OUT_X = ((325, 0, "quad out"), (337, -40, "linear"))
RAIL_OUT_ALPHA = ((325, 1, "linear"), (330, 0, "linear"))
LIST_OUT_X = ((325, 0, "sine in out"), (335, -27, "linear"))
LIST_OUT_ALPHA = ((325, 1, "linear"), (330, 0, "linear"))
BUTTONS_OUT_X = ((325, 0, "sine in out"), (335, -17, "linear"))
BUTTONS_OUT_UP = ((325, 0, "linear"), (335, 0, "linear"))
BUTTONS_OUT_ALPHA = ((325, 1, "linear"), (335, 0, "linear"))
# d_choose_list (the eye button's menu): "list_in" and "list_out"
MENU_IN, MENU_IN_ALPHA = (5, 20), ((5, 0, "linear"), (20, 1, "linear"))
MENU_OUT, MENU_OUT_ALPHA = (30, 40), ((30, 1, "linear"), (40, 0, "linear"))
# com_tab_left's node_com_teb1, "in": the highlight; the glow on it; and what holds the glow and the drifting dots
TAB = (5, 30)
TAB_HIGHLIGHT = ((5, 0, "linear"), (12, 1, "linear"))
TAB_GLOW = ((5, 0, "linear"), (10, 153 / 255, "linear"), (30, 76 / 255, "linear"))
TAB_PANEL = ((5, 0, "linear"), (15, 1, "linear"), (30, 204 / 255, "linear"))
TAB_GLOW_UNITS = (168, 176)  # pic_button_choose_guang, drawn twice its size
TAB_GLOW_RIGHT = 20  # its middle, from the highlight's right edge
TAB_GLOW_CUT = 18  # it ends here, at the highlight's bar
TAB_GLOW_COLOUR = QtGui.QColor(255, 192, 82)
# What is pointed at grows to this and back: the layouts' "hover:scale:105". The wardrobe's tiles and round buttons do
# not say it (its script does it): on a recording of the game, their icons do just this, in this time (milliseconds).
HOVER_SCALE, HOVER_TIME = 1.05, 100


def value(keys, frame: float) -> float:
    """A keyframe track's value at a frame: its first before it starts, its last once it is over."""
    if frame <= keys[0][0]:
        return float(keys[0][1])
    for (start, first, ease), (end, last, _ease) in zip(keys, keys[1:]):
        if frame <= end:
            return first + (last - first) * EASES[ease]((frame - start) / (end - start))
    return float(keys[-1][1])


def tinted(picture: QtGui.QPixmap, colour: QtGui.QColor) -> QtGui.QPixmap:
    """A picture multiplied by a colour, as the game tints its sprites."""
    image = picture.toImage().convertToFormat(QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    painter = QtGui.QPainter(image)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Multiply)
    painter.fillRect(image.rect(), colour)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.drawPixmap(image.rect(), picture)
    painter.end()
    return QtGui.QPixmap.fromImage(image)


class Player(QtCore.QObject):
    """Plays frames first to last, calling apply(frame) for each one shown, then done()."""

    def __init__(self, parent, span, apply, done=None):
        super().__init__(parent)
        self.first, self.last = span
        self.frame = float(self.first)
        self.apply, self.done = apply, done
        self._clock = QtCore.QElapsedTimer()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def play(self):
        self.frame = float(self.first)
        self._clock.restart()
        self._timer.start()
        self.apply(self.frame)

    def stop(self):
        self._timer.stop()

    def playing(self) -> bool:
        return self._timer.isActive()

    def _tick(self):
        step = min(self._clock.restart() / 1000.0 * FPS, LONGEST_STEP)
        self.frame = min(self.frame + step, float(self.last))
        over = self.frame >= self.last
        if over:
            self._timer.stop()
        self.apply(self.frame)
        if over and self.done is not None:
            self.done()


class HoverMotion(QtCore.QVariantAnimation):
    """Grows something while it is pointed at: point() starts it, changed() is called as it goes and as it ends."""

    def __init__(self, parent, changed):
        super().__init__(parent)
        self.level = 0.0  # 1: grown
        self.changed = changed
        self.setDuration(HOVER_TIME)
        self.valueChanged.connect(self._moved)
        self.finished.connect(self._ended)  # one that is already where it goes has no changes

    def _moved(self, level):
        self.level = float(level)
        self.changed()

    def _ended(self):
        self.changed()

    def point(self, at: bool):
        self.stop()
        self.setStartValue(self.level)
        self.setEndValue(1.0 if at else 0.0)
        self.start()

    def reset(self):
        """Back at once, as when it is hidden: the mouse is not told to leave what it can't see."""
        self.stop()
        if self.level:
            self._moved(0.0)

    def scale(self) -> float:
        return 1 + (HOVER_SCALE - 1) * self.level


class _PanelMotion(QtCore.QObject):
    """
    Slides and fades the rail, the list and the round buttons along their keyframes (rail, panel: places and alphas;
    buttons: places, heights and alphas). The panels themselves move, so whatever happens in them meanwhile shows.
    The pictures behind them follow them, and the 3D view shows through as they fade.
    """

    def __init__(self, dialog, scale, rail, panel, buttons):
        super().__init__(dialog)
        self.dialog, self.scale = dialog, scale  # scale(): pixels per game unit
        self._parts = ((dialog.rail, (dialog.rail_back, dialog.strip_back), *rail),
                       (dialog.panel, (dialog.list_back,), *panel))
        self._buttons = buttons

    def _show(self, frame, moving=True):
        scale, left = self.scale(), 0
        for widget, backs, places, alphas in self._parts:
            self._fade(widget, backs, value(alphas, frame))
            if not widget.isHidden():
                if moving:
                    widget.move(left + round(value(places, frame) * scale), widget.y())
                left += widget.width()
        places, heights, alphas = self._buttons
        shift = QtCore.QPointF(value(places, frame), -value(heights, frame)) * scale
        self.dialog.place_view_controls(shift.toPoint(), value(alphas, frame))

    @staticmethod
    def _fade(widget, backs, opacity):
        """The part and its pictures at an opacity; the part's effect is there only while it needs it."""
        for back in backs:
            back.set_opacity(opacity)
        effect = widget.graphicsEffect()
        if opacity >= 1:
            if effect is not None:
                widget.setGraphicsEffect(None)
            return
        if effect is None:
            effect = QtWidgets.QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
        effect.setOpacity(opacity)

    def _clear(self):
        for widget, backs, _places, _alphas in self._parts:
            self._fade(widget, backs, 1.0)


class Entrance(_PanelMotion):
    """
    The wardrobe's opening: the rail and the list slide and fade in, then the round buttons. It waits (a moment at
    most) for the game's sprites. The rest of the loading waits for over (a plain event, as threads use it): it would
    hold the animation up.
    """

    LONGEST_WAIT = 1500  # milliseconds

    def __init__(self, dialog, scale):
        super().__init__(dialog, scale, (RAIL_X, RAIL_ALPHA), (LIST_X, LIST_ALPHA),
                         (BUTTONS_X, BUTTONS_UP, BUTTONS_ALPHA))
        self.state = "new"  # new, waiting, playing, done
        self.over = threading.Event()
        self._player = Player(self, ENTRANCE, self._apply, self._over)
        self._wait = QtCore.QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(self.LONGEST_WAIT)
        self._wait.timeout.connect(self.play)

    def wait(self):
        """The window is shown: everything stays hidden until play()."""
        if self.state == "new":
            self.state = "waiting"
            self._apply(ENTRANCE[0])
            self._wait.start()

    def play(self):
        if self.state == "waiting":
            self._wait.stop()
            self.state = "playing"
            self.dialog.panel.stackUnder(self.dialog.rail)  # the list slides out from under the rail
            self._player.play()

    def _apply(self, frame):
        self._show(frame, self.state == "playing")

    def _over(self):
        self.state = "done"
        self.over.set()
        self._clear()


class Departure(_PanelMotion):
    """
    The wardrobe's closing, played when the user closes the window: it stays open meanwhile, then closes. start()
    says whether it plays. Only the first close waits for it (a second one closes the window at once), and never for
    long.
    """

    LONGEST = 600  # milliseconds

    def __init__(self, dialog, scale):
        super().__init__(dialog, scale, (RAIL_OUT_X, RAIL_OUT_ALPHA), (LIST_OUT_X, LIST_OUT_ALPHA),
                         (BUTTONS_OUT_X, BUTTONS_OUT_UP, BUTTONS_OUT_ALPHA))
        self.state = "ready"  # ready, playing, done
        self._player = Player(self, DEPARTURE, self._show, self._finish)
        self._limit = QtCore.QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.setInterval(self.LONGEST)
        self._limit.timeout.connect(self._finish)

    def start(self) -> bool:
        if self.state != "ready":
            return False
        self.state = "playing"
        self._limit.start()
        self.dialog.panel.stackUnder(self.dialog.rail)
        self._player.play()
        return True

    def _finish(self):
        if self.state == "playing":
            self.state = "done"
            self._player.stop()
            self._limit.stop()
            self.dialog.close()

    def reset(self):
        """The window is gone: everything goes back to its place, should it be shown again."""
        if self.state != "ready":
            self._player.stop()
            self._limit.stop()
            self._show(DEPARTURE[0])
            self._clear()
            self.state = "ready"


class FadingCopy(QtWidgets.QWidget):
    """
    A picture of a menu that has just closed, fading out where it was. The menu itself is already gone, so the click
    that closed it, and any other, goes to what is under the picture.
    """

    def __init__(self, parent):
        flags = QtCore.Qt.WindowType
        super().__init__(parent, flags.ToolTip | flags.FramelessWindowHint | flags.WindowTransparentForInput
                         | flags.NoDropShadowWindowHint)
        for attribute in ("WA_TranslucentBackground", "WA_ShowWithoutActivating", "WA_TransparentForMouseEvents"):
            self.setAttribute(getattr(QtCore.Qt.WidgetAttribute, attribute))
        self._picture = QtGui.QPixmap()
        self._from = self.opacity = 1.0
        self._player = Player(self, MENU_OUT, self._apply, self.hide)

    def fade(self, picture: QtGui.QPixmap, where: QtCore.QRect, opacity: float):
        self._picture, self._from = picture, opacity
        self.setGeometry(where)
        self._player.play()
        self.show()

    def _apply(self, frame):
        self.opacity = self._from * value(MENU_OUT_ALPHA, frame)
        self.update()

    def hideEvent(self, event):
        self._player.stop()
        self._picture = QtGui.QPixmap()
        super().hideEvent(event)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setOpacity(self.opacity)
        painter.drawPixmap(0, 0, self._picture)
        painter.end()


class TabGlow(QtWidgets.QLabel):
    """
    The picked rail tab's highlight (the label's picture) with the game's gold glow added on it. picked() plays the
    game's "in" when another tab is picked.
    """

    def __init__(self, parent, scale, sparkles):
        super().__init__(parent)
        self.scale, self.sparkles = scale, sparkles  # scale(): pixels per game unit; the drifting dots
        self.setScaledContents(True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._tab = None
        self._glow = QtGui.QPixmap()
        self._glow_of = None
        self.player = Player(self, TAB, self._apply)
        self.frame_shown = float(TAB[1])
        self.hide()

    def set_glow(self, sprite):
        """The glow's sprite, tinted as the game tints it."""
        if sprite is None or sprite is self._glow_of:
            return
        self._glow_of = sprite
        self._glow = tinted(sprite, TAB_GLOW_COLOUR)
        self.update()

    def picked(self, tab):
        if tab is not self._tab:
            self._tab = tab
            self.player.play()

    def _apply(self, frame):
        self.frame_shown = frame
        self.sparkles.level = value(TAB_PANEL, frame)
        self.sparkles.update()
        self.update()

    def paintEvent(self, _event):
        frame, scale = self.frame_shown, self.scale()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        picture = self.pixmap()
        if not picture.isNull():
            painter.setOpacity(value(TAB_HIGHLIGHT, frame))
            painter.drawPixmap(self.rect(), picture)
        if not self._glow.isNull():
            painter.setClipRect(self.rect().adjusted(0, 0, -round(TAB_GLOW_CUT * scale), 0))
            painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)  # added on, as the game's
            painter.setOpacity(value(TAB_GLOW, frame) * value(TAB_PANEL, frame))
            width, height = (units * scale for units in TAB_GLOW_UNITS)
            middle = QtCore.QPointF(self.width() - TAB_GLOW_RIGHT * scale, self.height() / 2)
            box = QtCore.QRectF(middle.x() - width / 2, middle.y() - height / 2, width, height)
            painter.drawPixmap(box, self._glow, QtCore.QRectF(self._glow.rect()))
        painter.end()
